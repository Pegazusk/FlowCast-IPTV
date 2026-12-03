import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2 as httpx
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import configuracion
from app.models import CalificacionOmdb
from app.services import titulos

URL = "https://www.omdbapi.com/"
TIEMPO_ESPERA_SEGUNDOS = 6.0
DIAS_CON_DATOS = 30
DIAS_SIN_DATOS = 7
PAUSA_POR_LIMITE = timedelta(hours=1)
PAUSA_POR_CLAVE = timedelta(hours=24)
TIPOS = {"pelicula": "movie", "serie": "series"}
_pausa_hasta: datetime | None = None


@dataclass(frozen=True)
class Calificaciones:
    imdb_id: str | None = None
    imdb: float | None = None
    imdb_votos: int | None = None
    rotten_tomatoes: int | None = None
    metacritic: int | None = None

    @property
    def vacia(self) -> bool:
        return self.imdb is None and self.rotten_tomatoes is None and self.metacritic is None


VACIA = Calificaciones()


def configurado() -> bool:
    return bool(configuracion.omdb_clave_api)


def disponible() -> bool:
    return configurado() and (_pausa_hasta is None or datetime.now(UTC) >= _pausa_hasta)


def reanudar() -> None:
    global _pausa_hasta
    _pausa_hasta = None


def _pausar(cuanto: timedelta) -> None:
    global _pausa_hasta
    _pausa_hasta = datetime.now(UTC) + cuanto


def referencia(imdb_id: str | None, nombre: str | None) -> str | None:
    if imdb_id:
        return imdb_id
    if not nombre:
        return None
    titulo = titulos.analizar(nombre)
    if not titulo.titulo:
        return None
    return f"nombre:{titulo.titulo.casefold()}|{titulo.anio or ''}"


def _numero(valor: Any) -> float | None:
    texto = str(valor or "").replace(",", "").strip()
    try:
        return float(texto)
    except ValueError:
        return None


def _porcentaje(valor: Any) -> int | None:
    coincidencia = re.match(r"^\s*(\d{1,3})\s*%", str(valor or ""))
    if not coincidencia:
        return None
    numero = int(coincidencia.group(1))
    return numero if numero <= 100 else None


def analizar(datos: dict[str, Any]) -> Calificaciones:
    if str(datos.get("Response")) != "True":
        return VACIA
    fuentes = {
        str(r.get("Source")): str(r.get("Value"))
        for r in datos.get("Ratings") or []
        if isinstance(r, dict)
    }
    imdb = _numero(datos.get("imdbRating"))
    if imdb is None:
        imdb = _numero(fuentes.get("Internet Movie Database", "").split("/")[0])
    metacritic = _numero(datos.get("Metascore"))
    if metacritic is None:
        metacritic = _numero(fuentes.get("Metacritic", "").split("/")[0])
    votos = _numero(datos.get("imdbVotes"))
    return Calificaciones(
        imdb_id=str(datos.get("imdbID") or "").strip() or None,
        imdb=round(imdb, 1) if imdb is not None and 0 < imdb <= 10 else None,
        imdb_votos=int(votos) if votos is not None and votos > 0 else None,
        rotten_tomatoes=_porcentaje(fuentes.get("Rotten Tomatoes")),
        metacritic=int(metacritic) if metacritic is not None and 0 <= metacritic <= 100 else None,
    )


def _parametros(tipo: str, ref: str) -> dict[str, str]:
    parametros = {"apikey": configuracion.omdb_clave_api or "", "r": "json"}
    if ref.startswith("nombre:"):
        titulo, _, anio = ref.removeprefix("nombre:").rpartition("|")
        parametros["t"] = titulo
        parametros["type"] = TIPOS.get(tipo, "movie")
        if anio:
            parametros["y"] = anio
    else:
        parametros["i"] = ref
    return parametros


async def _obtener(
    parametros: dict[str, str], cliente: httpx.AsyncClient | None = None
) -> dict[str, Any] | None:
    cliente_propio = cliente is None
    if cliente is None:
        cliente = httpx.AsyncClient(timeout=TIEMPO_ESPERA_SEGUNDOS)
    try:
        respuesta = await cliente.get(URL, params=parametros)
    except httpx.HTTPError:
        return None
    finally:
        if cliente_propio:
            await cliente.aclose()
    if respuesta.status_code not in (200, 401):
        return None
    try:
        datos = respuesta.json()
    except ValueError:
        return None
    return datos if isinstance(datos, dict) else None


async def consultar(
    tipo: str, ref: str, cliente: httpx.AsyncClient | None = None
) -> Calificaciones | None:
    if not disponible():
        return None
    datos = await _obtener(_parametros(tipo, ref), cliente)
    if datos is None:
        return None
    if str(datos.get("Response")) == "True":
        return analizar(datos)
    error = str(datos.get("Error") or "").lower()
    if "limit" in error:
        _pausar(PAUSA_POR_LIMITE)
        return None
    if "key" in error:
        _pausar(PAUSA_POR_CLAVE)
        return None
    return VACIA


def _desde_fila(fila: CalificacionOmdb) -> Calificaciones:
    return Calificaciones(
        imdb_id=fila.imdb_id,
        imdb=float(fila.imdb) if fila.imdb is not None else None,
        imdb_votos=fila.imdb_votos,
        rotten_tomatoes=fila.rotten_tomatoes,
        metacritic=fila.metacritic,
    )


def _vigente(fila: CalificacionOmdb) -> bool:
    dias = DIAS_SIN_DATOS if _desde_fila(fila).vacia else DIAS_CON_DATOS
    consultado = fila.consultado_en
    if consultado.tzinfo is None:
        consultado = consultado.replace(tzinfo=UTC)
    return datetime.now(UTC) - consultado < timedelta(days=dias)


async def guardar(
    sesion_bd: AsyncSession, tipo: str, ref: str, calificaciones: Calificaciones
) -> None:
    consulta = insert(CalificacionOmdb).values(
        tipo_contenido=tipo,
        referencia=ref,
        imdb_id=calificaciones.imdb_id,
        imdb=calificaciones.imdb,
        imdb_votos=calificaciones.imdb_votos,
        rotten_tomatoes=calificaciones.rotten_tomatoes,
        metacritic=calificaciones.metacritic,
        consultado_en=datetime.now(UTC),
    )
    await sesion_bd.execute(
        consulta.on_conflict_do_update(
            index_elements=[CalificacionOmdb.tipo_contenido, CalificacionOmdb.referencia],
            set_={
                "imdb_id": consulta.excluded.imdb_id,
                "imdb": consulta.excluded.imdb,
                "imdb_votos": consulta.excluded.imdb_votos,
                "rotten_tomatoes": consulta.excluded.rotten_tomatoes,
                "metacritic": consulta.excluded.metacritic,
                "consultado_en": consulta.excluded.consultado_en,
            },
        )
    )
    await sesion_bd.commit()


async def obtener(
    sesion_bd: AsyncSession, tipo: str, imdb_id: str | None, nombre: str | None
) -> Calificaciones | None:
    ref = referencia(imdb_id, nombre)
    if not ref or not configurado():
        return None
    fila = await sesion_bd.get(CalificacionOmdb, (tipo, ref))
    if fila is not None and _vigente(fila):
        return _desde_fila(fila)
    encontradas = await consultar(tipo, ref)
    if encontradas is None:
        return _desde_fila(fila) if fila is not None else None
    await guardar(sesion_bd, tipo, ref, encontradas)
    return encontradas
