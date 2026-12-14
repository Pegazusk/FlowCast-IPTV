import asyncio
import logging
import re
import uuid
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx2 as httpx
from sqlalchemy import case, func, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app import cifrado
from app.db import FabricaSesiones
from app.models import (
    ConexionXtream,
    CreditosSerie,
    EventoReproduccion,
    Favorito,
    Historial,
    IdentidadContenido,
    PistasSerie,
    ProgresoReproduccion,
    Resena,
    Usuario,
    Visualizacion,
)
from app.services import titulos, xtream

registro = logging.getLogger("flowcast.identidad")

SIN_NOMBRE = "Sin nombre"
TOPE_SMALLINT = 32767
TOPE_ENTERO = 2_147_483_647
TAMANO_LOTE = 500
SEGUNDOS_ESPERA = 120.0
PAUSA_FICHAS = 1.0
TOPE_FICHAS = 200
TOPE_FALLOS_SEGUIDOS = 3
ZONA_HORARIA = ZoneInfo("America/Mexico_City")
HORA_DIARIA = time(4, 30)

_ERRORES_DE_GUARDADO = (
    SQLAlchemyError,
    OSError,
    ValueError,
    TypeError,
    AttributeError,
    LookupError,
    ArithmeticError,
    RuntimeError,
)
_ERRORES_DEL_PROVEEDOR = (xtream.ErrorXtream, httpx.HTTPError, TimeoutError)
ERRORES_DE_CAPTURA = (*_ERRORES_DE_GUARDADO, *_ERRORES_DEL_PROVEEDOR)
_OPCIONALES = (
    "serie_id",
    "anio",
    "idioma",
    "tmdb_id",
    "temporada",
    "episodio",
    "duracion_segundos",
    "epg_id",
    "portada",
    "revisado_en",
)
_DETALLE = re.compile(
    r"^\s*[TS]\s*(\d{1,4})\s*[·:.x\-–— ]*\s*E\s*(\d{1,5})(?!\d)(.*)$",
    re.IGNORECASE | re.DOTALL,
)
_ADORNOS_DE_TITULO = " \t\r\n·:.-–—|«»\"'"
_TITULOS_VACIOS = {"undefined", "null", "none"}


@dataclass(frozen=True)
class Identidad:
    tipo_contenido: str
    contenido_id: str
    nombre: str
    clave_nombre: str
    serie_id: str | None = None
    anio: int | None = None
    idioma: str | None = None
    tmdb_id: str | None = None
    temporada: int | None = None
    episodio: int | None = None
    duracion_segundos: int | None = None
    epg_id: str | None = None
    portada: str | None = None
    revisada: bool = False


@dataclass(frozen=True)
class DetalleEpisodio:
    temporada: int
    episodio: int
    titulo: str | None


def _texto(valor: Any) -> str | None:
    if valor is None:
        return None
    texto = str(valor).replace("\x00", "").strip()
    return texto or None


def _acotado(valor: Any, minimo: int, maximo: int) -> int | None:
    try:
        numero = int(valor)
    except (TypeError, ValueError, OverflowError):
        return None
    return numero if minimo <= numero <= maximo else None


def _tmdb(valor: Any) -> str | None:
    texto = _texto(valor)
    if texto and texto.isascii() and texto.isdigit() and int(texto) > 0:
        return str(int(texto))
    return None


def _anio_de_fecha(fecha: str | None) -> int | None:
    return _acotado((fecha or "").strip()[:4], 1870, 2100)


def _clave(analisis: titulos.Titulo, nombre: str) -> str:
    return "" if nombre == SIN_NOMBRE else titulos.clave_de(analisis)


def _con_titulo(tipo: str, contenido_id: Any, nombre: Any, **datos: Any) -> Identidad:
    nombre = _texto(nombre) or SIN_NOMBRE
    analisis = titulos.analizar(nombre)
    anio_de_respaldo = datos.pop("anio", None)
    return Identidad(
        tipo_contenido=tipo,
        contenido_id=str(contenido_id),
        nombre=nombre,
        clave_nombre=_clave(analisis, nombre),
        anio=analisis.anio or anio_de_respaldo,
        idioma=analisis.idioma or None,
        **datos,
    )


def _de_episodio(
    episodio_id: Any,
    serie_id: Any,
    titulo: Any,
    *,
    temporada: Any = None,
    numero: Any = None,
    duracion: Any = None,
    portada: Any = None,
) -> Identidad:
    nombre = _texto(titulo) or SIN_NOMBRE
    return Identidad(
        tipo_contenido="episodio",
        contenido_id=str(episodio_id),
        serie_id=_texto(serie_id),
        nombre=nombre,
        clave_nombre=_clave(titulos.analizar(nombre), nombre),
        temporada=_acotado(temporada, 0, TOPE_SMALLINT),
        episodio=_acotado(numero, 1, TOPE_SMALLINT),
        duracion_segundos=_acotado(duracion, 1, TOPE_ENTERO),
        portada=_texto(portada),
        revisada=True,
    )


def de_pelicula(pelicula: xtream.Pelicula) -> Identidad:
    return _con_titulo(
        "pelicula",
        pelicula.id,
        pelicula.nombre,
        tmdb_id=_tmdb(pelicula.tmdb_id),
        portada=_texto(pelicula.portada),
        revisada=True,
    )


def de_ficha_pelicula(ficha: xtream.FichaPelicula, pelicula_id: str | None = None) -> Identidad:
    pelicula = ficha.pelicula
    tmdb_id = _tmdb(ficha.tmdb_id) or _tmdb(pelicula.tmdb_id)
    return _con_titulo(
        "pelicula",
        pelicula_id or pelicula.id,
        pelicula.nombre,
        anio=_anio_de_fecha(ficha.fecha_estreno),
        tmdb_id=tmdb_id,
        duracion_segundos=_acotado(ficha.duracion_segundos, 1, TOPE_ENTERO),
        portada=_texto(pelicula.portada) or _texto(ficha.portada_grande),
        revisada=tmdb_id is not None,
    )


def de_serie(serie: xtream.Serie, *, de_ficha: bool = False) -> Identidad:
    tmdb_id = _tmdb(serie.tmdb_id)
    return _con_titulo(
        "serie",
        serie.id,
        serie.nombre,
        anio=_anio_de_fecha(serie.fecha_estreno),
        tmdb_id=tmdb_id,
        portada=_texto(serie.portada),
        revisada=not de_ficha or tmdb_id is not None,
    )


def de_episodio(
    serie_id: str, episodio: xtream.Episodio, episodio_id: str | None = None
) -> Identidad:
    return _de_episodio(
        episodio_id or episodio.id,
        serie_id,
        episodio.titulo,
        temporada=episodio.temporada,
        numero=episodio.numero,
        duracion=episodio.duracion_segundos,
        portada=episodio.imagen,
    )


def de_canal(canal: xtream.Canal) -> Identidad:
    return _con_titulo(
        "en_vivo",
        canal.id,
        canal.nombre,
        epg_id=_texto(canal.epg_id),
        portada=_texto(canal.icono),
        revisada=True,
    )


def de_detalle(
    episodio_id: str,
    serie_id: str | None,
    detalle: DetalleEpisodio,
    *,
    duracion: Any = None,
    portada: Any = None,
) -> Identidad:
    return _de_episodio(
        episodio_id,
        serie_id,
        detalle.titulo or f"Episodio {detalle.episodio}",
        temporada=detalle.temporada,
        numero=detalle.episodio,
        duracion=duracion,
        portada=portada,
    )


def de_biblioteca(
    tipo: str,
    contenido_id: str,
    titulo: str | None,
    *,
    serie_id: str | None = None,
    duracion: Any = None,
    portada: Any = None,
) -> Identidad:
    if tipo == "episodio":
        return _de_episodio(contenido_id, serie_id, titulo, duracion=duracion, portada=portada)
    return _con_titulo(
        tipo,
        contenido_id,
        titulo,
        duracion_segundos=_acotado(duracion, 1, TOPE_ENTERO),
        portada=_texto(portada),
        revisada=True,
    )


def analizar_detalle(detalle: str | None) -> DetalleEpisodio | None:
    encontrado = _DETALLE.match(detalle or "")
    if not encontrado:
        return None
    temporada = _acotado(encontrado.group(1), 0, TOPE_SMALLINT)
    episodio = _acotado(encontrado.group(2), 1, TOPE_SMALLINT)
    if temporada is None or episodio is None:
        return None
    titulo = _texto(encontrado.group(3).strip(_ADORNOS_DE_TITULO))
    if titulo is not None and titulo.lower() in _TITULOS_VACIOS:
        titulo = None
    return DetalleEpisodio(temporada=temporada, episodio=episodio, titulo=titulo)


def _fila(servidor_huella: str, identidad: Identidad, ahora: datetime) -> dict[str, Any]:
    fila = asdict(identidad)
    fila["revisado_en"] = ahora if fila.pop("revisada") else None
    fila["servidor_huella"] = servidor_huella
    fila["actualizado_en"] = ahora
    return fila


def _unir(anterior: dict[str, Any], nueva: dict[str, Any]) -> dict[str, Any]:
    unida = {
        campo: valor if valor is not None else anterior[campo] for campo, valor in nueva.items()
    }
    if nueva["nombre"] == SIN_NOMBRE:
        unida["nombre"], unida["clave_nombre"] = anterior["nombre"], anterior["clave_nombre"]
    return unida


async def guardar(
    sesion_bd: AsyncSession,
    servidor_huella: str,
    identidades: Iterable[Identidad],
    *,
    solo_nuevas: bool = False,
) -> int:
    ahora = datetime.now(UTC)
    filas: dict[tuple[str, str], dict[str, Any]] = {}
    for identidad in identidades:
        clave = (identidad.tipo_contenido, identidad.contenido_id)
        fila = _fila(servidor_huella, identidad, ahora)
        filas[clave] = _unir(filas[clave], fila) if clave in filas else fila
    pendientes = list(filas.values())
    tabla = IdentidadContenido
    clave_primaria = [tabla.servidor_huella, tabla.tipo_contenido, tabla.contenido_id]
    for inicio in range(0, len(pendientes), TAMANO_LOTE):
        consulta = insert(tabla).values(pendientes[inicio : inicio + TAMANO_LOTE])
        if solo_nuevas:
            await sesion_bd.execute(consulta.on_conflict_do_nothing(index_elements=clave_primaria))
            continue
        nueva = consulta.excluded
        sin_nombre = nueva.nombre == SIN_NOMBRE
        cambios: dict[str, Any] = {
            campo: func.coalesce(nueva[campo], getattr(tabla, campo)) for campo in _OPCIONALES
        }
        cambios["nombre"] = case((sin_nombre, tabla.nombre), else_=nueva.nombre)
        cambios["clave_nombre"] = case((sin_nombre, tabla.clave_nombre), else_=nueva.clave_nombre)
        cambios["actualizado_en"] = nueva.actualizado_en
        await sesion_bd.execute(
            consulta.on_conflict_do_update(index_elements=clave_primaria, set_=cambios)
        )
    return len(pendientes)


def motivo(error: BaseException) -> str:
    original = getattr(error, "orig", None) or error
    lineas = str(original).splitlines()
    return f"{type(original).__name__}: {lineas[0] if lineas else ''}"[:300]


async def capturar(url_base: str, construir: Callable[[], Iterable[Identidad]]) -> None:
    try:
        identidades = list(construir())
        async with FabricaSesiones() as sesion_bd:
            await guardar(sesion_bd, cifrado.calcular_huella_servidor(url_base), identidades)
            await sesion_bd.commit()
    except _ERRORES_DE_GUARDADO as error:
        registro.error(
            "No se pudo guardar la identidad del contenido reproducido (%s)", motivo(error)
        )


_TIPOS = {
    "pelicula": "Películas",
    "serie": "Series",
    "en_vivo": "Canales",
    "episodio": "Episodios",
}
_RESULTADOS = {
    "catalogo": "del catálogo",
    "detalle": "por el detalle de reproducción",
    "ficha": "por la ficha de la serie",
    "ausente": "fuera del proveedor, con el título de la biblioteca",
    "pendiente": "pendientes",
}
_LISTAS: dict[str, tuple[str, Callable[..., Any], Callable[[Any], Identidad]]] = {
    "pelicula": ("películas", xtream.obtener_peliculas, de_pelicula),
    "serie": ("series", xtream.obtener_series, de_serie),
    "en_vivo": ("canales", xtream.obtener_canales, de_canal),
}

Clave = tuple[str, str, str]


@dataclass
class ResumenServidor:
    conexiones: int = 0
    cuentas: int = 0
    referencias: int = 0
    por_revisar: Counter[str] = field(default_factory=Counter)
    resultados: Counter[tuple[str, str]] = field(default_factory=Counter)
    listas: int = 0
    fichas: int = 0
    fichas_previstas: int = 0
    series_aplazadas: int = 0
    errores: int = 0

    def total(self, resultado: str) -> int:
        return sum(n for (_, propio), n in self.resultados.items() if propio == resultado)


@dataclass
class ResumenCaptura:
    simulada: bool = False
    servidores: dict[str, ResumenServidor] = field(default_factory=dict)
    conexiones_ilegibles: int = 0
    conexiones_de_usuarios_inactivos: int = 0

    @property
    def errores(self) -> int:
        return self.conexiones_ilegibles + sum(s.errores for s in self.servidores.values())

    def en_breve(self) -> str:
        servidores = list(self.servidores.values())
        guardadas = sum(s.total(r) for s in servidores for r in ("catalogo", "detalle", "ficha"))
        return (
            f"servidores: {len(servidores)}; "
            f"por revisar: {sum(sum(s.por_revisar.values()) for s in servidores)}; "
            f"guardadas: {guardadas}; "
            f"fuera del proveedor: {sum(s.total('ausente') for s in servidores)}; "
            f"pendientes: {sum(s.total('pendiente') for s in servidores)}; "
            f"listas pedidas: {sum(s.listas for s in servidores)}; "
            f"fichas pedidas: {sum(s.fichas for s in servidores)}; "
            f"errores: {self.errores}"
        )

    def lineas(self) -> list[str]:
        lineas = []
        if self.simulada:
            lineas.append("Simulación: no se escribe nada ni se piden fichas de series")
        lineas.append(f"Servidores con conexiones activas: {len(self.servidores)}")
        if self.conexiones_ilegibles:
            lineas.append(f"Conexiones que no se pudieron descifrar: {self.conexiones_ilegibles}")
        if self.conexiones_de_usuarios_inactivos:
            lineas.append(
                "Conexiones de usuarios desactivados (no se recorren): "
                f"{self.conexiones_de_usuarios_inactivos}"
            )
        for numero, servidor in enumerate(self.servidores.values(), 1):
            lineas.append(
                f"Servidor {numero}: conexiones: {servidor.conexiones}; "
                f"cuentas: {servidor.cuentas}; "
                f"contenidos en la biblioteca: {servidor.referencias}; "
                f"por revisar: {sum(servidor.por_revisar.values())}"
            )
            for tipo, nombre in _TIPOS.items():
                if not servidor.por_revisar[tipo]:
                    continue
                partes = [
                    f"{texto}: {servidor.resultados[(tipo, resultado)]}"
                    for resultado, texto in _RESULTADOS.items()
                    if servidor.resultados[(tipo, resultado)]
                ]
                lineas.append(
                    f"  {nombre} por revisar: {servidor.por_revisar[tipo]} → {'; '.join(partes)}"
                )
            lineas.append(
                f"  Llamadas al proveedor: listas: {servidor.listas}; "
                f"fichas de series: {servidor.fichas}"
            )
            if servidor.fichas_previstas:
                lineas.append(
                    f"  Fichas de series que pediría una corrida real: {servidor.fichas_previstas}"
                )
            if servidor.series_aplazadas:
                lineas.append(
                    f"  Series que esperan a la siguiente corrida: {servidor.series_aplazadas}"
                )
            if servidor.errores:
                lineas.append(f"  Errores: {servidor.errores}")
        return lineas


@dataclass(frozen=True)
class _Cuenta:
    servidor: str
    huella: str
    credenciales: xtream.CredencialesXtream


@dataclass
class _Referencia:
    cuentas: set[str] = field(default_factory=set)
    titulo: str | None = None
    portada: str | None = None
    serie_id: str | None = None
    duracion: float | None = None
    fecha: datetime | None = None


@dataclass
class _Pista:
    serie_id: str | None = None
    detalle: DetalleEpisodio | None = None
    titulo_serie: str | None = None
    duracion: float | None = None


async def _dormir(segundos: float) -> None:
    await asyncio.sleep(segundos)


class _Captura:
    def __init__(
        self,
        sesion_bd: AsyncSession,
        cliente: httpx.AsyncClient,
        resumen: ResumenCaptura,
        tope_fichas: int,
    ) -> None:
        self.sesion_bd = sesion_bd
        self.cliente = cliente
        self.resumen = resumen
        self.simular = resumen.simulada
        self.fichas_restantes = tope_fichas
        self.fichas_pedidas = 0
        self.cuentas: list[_Cuenta] = []
        self.por_conexion: dict[uuid.UUID, _Cuenta] = {}
        self.referencias: dict[Clave, _Referencia] = {}
        self.pistas: dict[tuple[str, str], _Pista] = {}
        self.pendientes: dict[Clave, _Referencia] = {}
        self.con_fila: set[Clave] = set()
        self.ausentes: set[Clave] = set()
        self.cotejadas: dict[tuple[str, str, str], set[str]] = {}

    async def correr(self) -> None:
        await self._cargar_cuentas()
        if not self.cuentas:
            return
        await self._cargar_referencias()
        await self._cargar_pistas()
        self._ligar_series()
        await self._cargar_guardadas()
        await self.sesion_bd.commit()
        await self._resolver_por_detalle()
        for cuenta in self.cuentas:
            await self._capturar_cuenta(cuenta)
        for servidor, tipo, _ in self.pendientes:
            self.resumen.servidores[servidor].resultados[(tipo, "pendiente")] += 1

    async def _cargar_cuentas(self) -> None:
        consulta = (
            select(ConexionXtream, Usuario.activo)
            .join(Usuario, Usuario.id == ConexionXtream.usuario_id)
            .where(ConexionXtream.archivada_en.is_(None))
            .order_by(
                ConexionXtream.ultima_autenticacion_en.desc().nulls_last(),
                ConexionXtream.creado_en,
            )
        )
        cuentas: dict[tuple[str, str], _Cuenta] = {}
        activas: set[tuple[str, str]] = set()
        for conexion, usuario_activo in (await self.sesion_bd.execute(consulta)).all():
            if not usuario_activo:
                self.resumen.conexiones_de_usuarios_inactivos += 1
                continue
            try:
                credenciales = xtream.CredencialesXtream(
                    url_base=conexion.url_base,
                    nombre_usuario=conexion.nombre_usuario,
                    contrasena=cifrado.descifrar(conexion.contrasena_cifrada),
                )
            except ValueError:
                self.resumen.conexiones_ilegibles += 1
                continue
            servidor = cifrado.calcular_huella_servidor(credenciales.url_base)
            clave = (servidor, conexion.huella)
            cuenta = cuentas.setdefault(clave, _Cuenta(servidor, conexion.huella, credenciales))
            if conexion.estado_cuenta == "activa":
                activas.add(clave)
            self.por_conexion[conexion.id] = cuenta
            self.resumen.servidores.setdefault(servidor, ResumenServidor()).conexiones += 1
        self.cuentas = sorted(cuentas.values(), key=lambda c: (c.servidor, c.huella) not in activas)
        for cuenta in self.cuentas:
            self.resumen.servidores[cuenta.servidor].cuentas += 1

    def _anotar(
        self,
        conexion_id: uuid.UUID,
        tipo: str,
        contenido_id: Any,
        *,
        titulo: str | None = None,
        portada: str | None = None,
        serie_id: str | None = None,
        duracion: float | None = None,
        fecha: datetime | None = None,
    ) -> None:
        cuenta = self.por_conexion.get(conexion_id)
        identificador = _texto(contenido_id)
        if cuenta is None or identificador is None or tipo not in _TIPOS:
            return
        referencia = self.referencias.setdefault(
            (cuenta.servidor, tipo, identificador), _Referencia()
        )
        referencia.cuentas.add(cuenta.huella)
        referencia.titulo = referencia.titulo or _texto(titulo)
        referencia.portada = referencia.portada or _texto(portada)
        referencia.serie_id = referencia.serie_id or _texto(serie_id)
        referencia.duracion = referencia.duracion or duracion
        if fecha is not None and (referencia.fecha is None or fecha > referencia.fecha):
            referencia.fecha = fecha

    async def _cargar_referencias(self) -> None:
        ids = list(self.por_conexion)
        sesion_bd = self.sesion_bd
        favoritos = select(
            Favorito.conexion_id,
            Favorito.tipo_contenido,
            Favorito.stream_id,
            Favorito.titulo,
            Favorito.url_portada,
            Favorito.creado_en,
        ).where(Favorito.conexion_id.in_(ids))
        for conexion_id, tipo, stream_id, titulo, portada, fecha in await sesion_bd.execute(
            favoritos
        ):
            self._anotar(conexion_id, tipo, stream_id, titulo=titulo, portada=portada, fecha=fecha)
        avances = select(
            ProgresoReproduccion.conexion_id,
            ProgresoReproduccion.tipo_contenido,
            ProgresoReproduccion.stream_id,
            ProgresoReproduccion.serie_id,
            ProgresoReproduccion.titulo,
            ProgresoReproduccion.url_portada,
            ProgresoReproduccion.duracion_segundos,
            ProgresoReproduccion.actualizado_en,
        ).where(ProgresoReproduccion.conexion_id.in_(ids))
        for (
            conexion_id,
            tipo,
            stream_id,
            serie_id,
            titulo,
            portada,
            duracion,
            fecha,
        ) in await sesion_bd.execute(avances):
            self._anotar(
                conexion_id,
                tipo,
                stream_id,
                titulo=titulo,
                portada=portada,
                serie_id=serie_id if tipo == "episodio" else None,
                duracion=duracion,
                fecha=fecha,
            )
        vistos = (
            select(
                Historial.conexion_id,
                Historial.tipo_contenido,
                Historial.stream_id,
                Historial.titulo,
                Historial.url_portada,
                Historial.reproducido_en,
            )
            .where(Historial.conexion_id.in_(ids))
            .order_by(Historial.reproducido_en.desc())
        )
        for conexion_id, tipo, stream_id, titulo, portada, fecha in await sesion_bd.execute(vistos):
            self._anotar(conexion_id, tipo, stream_id, titulo=titulo, portada=portada, fecha=fecha)
        for modelo in (PistasSerie, CreditosSerie):
            series = select(modelo.conexion_id, modelo.serie_id).where(modelo.conexion_id.in_(ids))
            for conexion_id, serie_id in await sesion_bd.execute(series):
                self._anotar(conexion_id, "serie", serie_id)
        resenas = select(
            Resena.servidor_huella, Resena.tipo_contenido, Resena.stream_id, Resena.titulo
        ).where(Resena.servidor_huella.in_(list(self.resumen.servidores)))
        for servidor, tipo, stream_id, titulo in await sesion_bd.execute(resenas):
            identificador = _texto(stream_id)
            if identificador is None or tipo not in _TIPOS:
                continue
            referencia = self.referencias.setdefault((servidor, tipo, identificador), _Referencia())
            referencia.cuentas.update(c.huella for c in self.cuentas if c.servidor == servidor)
            referencia.titulo = referencia.titulo or _texto(titulo)

    def _anotar_pista(
        self,
        conexion_id: uuid.UUID,
        contenido_id: Any,
        serie_id: Any,
        titulo: Any,
        detalle: str | None,
        duracion: float | None = None,
    ) -> None:
        cuenta = self.por_conexion.get(conexion_id)
        identificador = _texto(contenido_id)
        if cuenta is None or identificador is None:
            return
        pista = self.pistas.setdefault((cuenta.servidor, identificador), _Pista())
        pista.serie_id = pista.serie_id or _texto(serie_id)
        pista.duracion = pista.duracion or duracion
        analizado = analizar_detalle(detalle)
        if analizado is not None:
            pista.detalle = pista.detalle or analizado
            pista.titulo_serie = pista.titulo_serie or _texto(titulo)

    async def _cargar_pistas(self) -> None:
        ids = list(self.por_conexion)
        vistas = (
            select(
                Visualizacion.conexion_id,
                Visualizacion.contenido_id,
                Visualizacion.serie_id,
                Visualizacion.titulo,
                Visualizacion.detalle,
                Visualizacion.duracion_segundos,
            )
            .where(Visualizacion.tipo_contenido == "episodio", Visualizacion.conexion_id.in_(ids))
            .order_by(Visualizacion.iniciado_en.desc())
        )
        for fila in await self.sesion_bd.execute(vistas):
            self._anotar_pista(*fila)
        eventos = (
            select(
                EventoReproduccion.conexion_id,
                EventoReproduccion.contenido_id,
                EventoReproduccion.serie_id,
                EventoReproduccion.titulo,
                EventoReproduccion.detalle,
            )
            .where(
                EventoReproduccion.tipo_contenido == "episodio",
                EventoReproduccion.conexion_id.in_(ids),
            )
            .order_by(EventoReproduccion.creado_en.desc())
        )
        for fila in await self.sesion_bd.execute(eventos):
            self._anotar_pista(*fila)

    def _ligar_series(self) -> None:
        episodios = [
            (clave, ref) for clave, ref in self.referencias.items() if clave[1] == "episodio"
        ]
        for (servidor, _, episodio_id), referencia in episodios:
            pista = self.pistas.get((servidor, episodio_id))
            if pista is not None:
                referencia.serie_id = referencia.serie_id or pista.serie_id
                referencia.duracion = referencia.duracion or pista.duracion
            if referencia.serie_id is None:
                continue
            serie = self.referencias.setdefault(
                (servidor, "serie", referencia.serie_id), _Referencia()
            )
            serie.cuentas |= referencia.cuentas
            if pista is not None:
                serie.titulo = serie.titulo or pista.titulo_serie

    async def _cargar_guardadas(self) -> None:
        tabla = IdentidadContenido
        consulta = select(
            tabla.servidor_huella, tabla.tipo_contenido, tabla.contenido_id, tabla.revisado_en
        ).where(tabla.servidor_huella.in_(list(self.resumen.servidores)))
        revisadas: set[Clave] = set()
        for servidor, tipo, contenido_id, revisado_en in await self.sesion_bd.execute(consulta):
            self.con_fila.add((servidor, tipo, contenido_id))
            if revisado_en is not None:
                revisadas.add((servidor, tipo, contenido_id))
        for clave, referencia in self.referencias.items():
            servidor = self.resumen.servidores[clave[0]]
            servidor.referencias += 1
            if clave not in revisadas:
                self.pendientes[clave] = referencia
                servidor.por_revisar[clave[1]] += 1

    def _hecha(self, clave: Clave, resultado: str) -> None:
        self.pendientes.pop(clave, None)
        self.resumen.servidores[clave[0]].resultados[(clave[1], resultado)] += 1
        if resultado == "ausente":
            self.ausentes.add(clave)

    async def _escribir(
        self, servidor: str, identidades: list[Identidad], *, solo_nuevas: bool = False
    ) -> None:
        if self.simular or not identidades:
            return
        await guardar(self.sesion_bd, servidor, identidades, solo_nuevas=solo_nuevas)
        await self.sesion_bd.commit()
        self.con_fila.update((servidor, i.tipo_contenido, i.contenido_id) for i in identidades)

    async def _marcar_revisadas(self, servidor: str, claves: list[Clave]) -> None:
        if self.simular or not claves:
            return
        tabla = IdentidadContenido
        for inicio in range(0, len(claves), TAMANO_LOTE):
            tramo = [
                (tipo, contenido_id) for _, tipo, contenido_id in claves[inicio:][:TAMANO_LOTE]
            ]
            await self.sesion_bd.execute(
                update(tabla)
                .where(
                    tabla.servidor_huella == servidor,
                    tuple_(tabla.tipo_contenido, tabla.contenido_id).in_(tramo),
                )
                .values(revisado_en=func.now())
            )
        await self.sesion_bd.commit()

    async def _dar_por_ausentes(self, servidor: str, claves: list[Clave]) -> None:
        nuevas = []
        for clave in claves:
            referencia = self.pendientes[clave]
            if clave not in self.con_fila:
                nuevas.append(
                    de_biblioteca(
                        clave[1],
                        clave[2],
                        referencia.titulo,
                        serie_id=referencia.serie_id,
                        duracion=referencia.duracion,
                        portada=referencia.portada,
                    )
                )
            self._hecha(clave, "ausente")
        await self._escribir(servidor, nuevas, solo_nuevas=True)
        await self._marcar_revisadas(servidor, claves)

    async def _resolver_por_detalle(self) -> None:
        por_servidor: dict[str, list[Identidad]] = {}
        for clave, referencia in list(self.pendientes.items()):
            servidor, tipo, episodio_id = clave
            pista = self.pistas.get((servidor, episodio_id))
            if tipo != "episodio" or pista is None or pista.detalle is None:
                continue
            por_servidor.setdefault(servidor, []).append(
                de_detalle(
                    episodio_id,
                    referencia.serie_id,
                    pista.detalle,
                    duracion=referencia.duracion,
                    portada=referencia.portada,
                )
            )
            self._hecha(clave, "detalle")
        for servidor, identidades in por_servidor.items():
            await self._escribir(servidor, identidades)

    def _sin_cuenta_por_cotejar(
        self, cuenta: _Cuenta, tipo: str, ambito: str, claves: list[Clave]
    ) -> list[Clave]:
        cotejaron = self.cotejadas.setdefault((cuenta.servidor, tipo, ambito), set())
        cotejaron.add(cuenta.huella)
        return [clave for clave in claves if self.pendientes[clave].cuentas <= cotejaron]

    def _propias(self, cuenta: _Cuenta, tipo: str) -> list[Clave]:
        return [
            clave
            for clave, referencia in self.pendientes.items()
            if clave[0] == cuenta.servidor
            and clave[1] == tipo
            and cuenta.huella in referencia.cuentas
        ]

    async def _capturar_cuenta(self, cuenta: _Cuenta) -> None:
        resumen = self.resumen.servidores[cuenta.servidor]
        for tipo, (nombre, obtener, construir) in _LISTAS.items():
            if not self._propias(cuenta, tipo):
                continue
            resumen.listas += 1
            try:
                lista = await obtener(cuenta.credenciales, None, cliente=self.cliente)
            except _ERRORES_DEL_PROVEEDOR as error:
                resumen.errores += 1
                registro.warning("No se pudo leer la lista de %s (%s)", nombre, motivo(error))
                return
            if not lista:
                resumen.errores += 1
                registro.warning("La lista de %s llegó vacía; no se toma como prueba", nombre)
                continue
            await self._cotejar_lista(cuenta, tipo, {e.id: e for e in lista}, construir)
        await self._pedir_fichas(cuenta)

    async def _cotejar_lista(
        self,
        cuenta: _Cuenta,
        tipo: str,
        indice: dict[str, Any],
        construir: Callable[[Any], Identidad],
    ) -> None:
        encontradas = []
        for clave in [c for c in self.pendientes if c[0] == cuenta.servidor and c[1] == tipo]:
            elemento = indice.get(clave[2])
            if elemento is not None:
                encontradas.append(construir(elemento))
                self._hecha(clave, "catalogo")
        await self._escribir(cuenta.servidor, encontradas)
        restantes = [c for c in self.pendientes if c[0] == cuenta.servidor and c[1] == tipo]
        await self._dar_por_ausentes(
            cuenta.servidor, self._sin_cuenta_por_cotejar(cuenta, tipo, "", restantes)
        )

    async def _pedir_fichas(self, cuenta: _Cuenta) -> None:
        resumen = self.resumen.servidores[cuenta.servidor]
        por_serie: dict[str, list[Clave]] = {}
        sin_serie = []
        for clave in self._propias(cuenta, "episodio"):
            serie_id = self.pendientes[clave].serie_id
            if serie_id is None:
                sin_serie.append(clave)
            else:
                por_serie.setdefault(serie_id, []).append(clave)
        await self._dar_por_ausentes(cuenta.servidor, sin_serie)
        inicio = datetime.min.replace(tzinfo=UTC)
        recientes = sorted(
            por_serie,
            key=lambda serie_id: max(
                self.pendientes[clave].fecha or inicio for clave in por_serie[serie_id]
            ),
            reverse=True,
        )
        fallos_seguidos = 0
        for serie_id in recientes:
            if self.fichas_restantes <= 0:
                resumen.series_aplazadas += 1
                continue
            self.fichas_restantes -= 1
            if self.simular:
                resumen.fichas_previstas += 1
                continue
            if self.fichas_pedidas:
                await _dormir(PAUSA_FICHAS)
            self.fichas_pedidas += 1
            resumen.fichas += 1
            try:
                ficha = await xtream.obtener_ficha_serie(
                    cuenta.credenciales, serie_id, cliente=self.cliente
                )
            except xtream.ContenidoNoEncontrado:
                ficha = None
            except _ERRORES_DEL_PROVEEDOR as error:
                resumen.errores += 1
                registro.warning("No se pudo leer la ficha de una serie (%s)", motivo(error))
                fallos_seguidos += 1
                rechazada = isinstance(error, xtream.CredencialesXtreamInvalidas)
                if rechazada or fallos_seguidos >= TOPE_FALLOS_SEGUIDOS:
                    return
                continue
            fallos_seguidos = 0
            await self._cotejar_ficha(cuenta, serie_id, ficha)

    async def _cotejar_ficha(
        self, cuenta: _Cuenta, serie_id: str, ficha: xtream.FichaSerie | None
    ) -> None:
        episodios = {}
        identidades = []
        if ficha is not None:
            episodios = {
                episodio_id: episodio
                for temporada in ficha.temporadas
                for episodio in temporada.episodios
                for episodio_id in (episodio.id, *episodio.alternos)
            }
            if (cuenta.servidor, "serie", serie_id) in self.ausentes:
                identidades.append(de_serie(ficha.serie, de_ficha=True))
        de_la_serie = [
            clave
            for clave, referencia in self.pendientes.items()
            if clave[0] == cuenta.servidor
            and clave[1] == "episodio"
            and referencia.serie_id == serie_id
        ]
        for clave in de_la_serie:
            episodio = episodios.get(clave[2])
            if episodio is not None:
                identidades.append(de_episodio(serie_id, episodio, clave[2]))
                self._hecha(clave, "ficha")
        await self._escribir(cuenta.servidor, identidades)
        if ficha is not None and not episodios:
            return
        restantes = [clave for clave in de_la_serie if clave in self.pendientes]
        await self._dar_por_ausentes(
            cuenta.servidor,
            self._sin_cuenta_por_cotejar(cuenta, "episodio", serie_id, restantes),
        )


async def capturar_biblioteca(
    *,
    simular: bool = False,
    cliente: httpx.AsyncClient | None = None,
    tope_fichas: int = TOPE_FICHAS,
) -> ResumenCaptura:
    resumen = ResumenCaptura(simulada=simular)
    cliente_propio = cliente is None
    if cliente is None:
        cliente = httpx.AsyncClient(
            timeout=SEGUNDOS_ESPERA, headers=xtream.CABECERAS, follow_redirects=True
        )
    try:
        async with FabricaSesiones() as sesion_bd:
            await _Captura(sesion_bd, cliente, resumen, tope_fichas).correr()
    finally:
        if cliente_propio:
            await cliente.aclose()
    return resumen


def segundos_hasta_la_captura(ahora: datetime) -> float:
    local = ahora.astimezone(ZONA_HORARIA)
    proxima = datetime.combine(local.date(), HORA_DIARIA, tzinfo=ZONA_HORARIA)
    if proxima <= local:
        proxima = datetime.combine(
            local.date() + timedelta(days=1), HORA_DIARIA, tzinfo=ZONA_HORARIA
        )
    return (proxima - local).total_seconds()


def _ahora() -> datetime:
    return datetime.now(UTC)


async def vigilar() -> None:
    ultima: date | None = None
    while True:
        await _dormir(segundos_hasta_la_captura(_ahora()))
        hoy = _ahora().astimezone(ZONA_HORARIA).date()
        if hoy == ultima:
            continue
        ultima = hoy
        try:
            resumen = await capturar_biblioteca()
        except ERRORES_DE_CAPTURA as error:
            registro.error("No se pudo capturar la identidad de la biblioteca (%s)", motivo(error))
        else:
            registro.warning("Identidad de la biblioteca: %s", resumen.en_breve())
