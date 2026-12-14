import hashlib
from bisect import bisect_left
from dataclasses import dataclass, field
from datetime import UTC, datetime
from xml.etree import ElementTree

import httpx2 as httpx

from app.services import cache, xtream

SEGUNDOS_GUIA = 3 * 3600
TIEMPO_ESPERA_SEGUNDOS = 120.0
MAXIMO_BYTES = 120 * 1024 * 1024
MAXIMO_PROGRAMAS_POR_CANAL = 2000


@dataclass(frozen=True)
class Programa:
    titulo: str
    descripcion: str | None
    inicio: datetime
    fin: datetime


@dataclass
class Guia:
    programas: dict[str, list[Programa]] = field(default_factory=dict)
    descargada_en: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def canales(self) -> int:
        return len(self.programas)

    @property
    def total(self) -> int:
        return sum(len(lista) for lista in self.programas.values())


def clave_de(credenciales: xtream.CredencialesXtream) -> str:
    huella = hashlib.sha256(
        f"{credenciales.url_base}|{credenciales.nombre_usuario}".encode()
    ).hexdigest()
    return f"guia:{huella[:16]}"


def _url(url_base: str) -> str:
    url = url_base.strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        url = "http://" + url
    return f"{url}/xmltv.php"


def fecha_xmltv(valor: str | None) -> datetime | None:
    texto = (valor or "").strip()
    if len(texto) < 14:
        return None
    resto = texto[14:].strip()
    desfase = "+0000"
    if len(resto) == 5 and resto[0] in "+-" and resto[1:].isdigit():
        desfase = resto
    try:
        return datetime.strptime(texto[:14] + desfase, "%Y%m%d%H%M%S%z").astimezone(UTC)
    except ValueError:
        return None


def _texto(elemento: ElementTree.Element | None) -> str:
    return " ".join((elemento.text or "").split()) if elemento is not None else ""


def analizar(datos: bytes | bytearray) -> Guia:
    programas: dict[str, list[Programa]] = {}
    for _, elemento in ElementTree.iterparse(_Lector(datos), events=("end",)):
        if elemento.tag == "channel":
            programas.setdefault(elemento.get("id") or "", [])
        elif elemento.tag == "programme":
            canal = elemento.get("channel") or ""
            inicio = fecha_xmltv(elemento.get("start"))
            fin = fecha_xmltv(elemento.get("stop"))
            titulo = _texto(elemento.find("title"))
            if canal and inicio and fin and fin > inicio and titulo:
                descripcion = _texto(elemento.find("desc")) or None
                if descripcion and descripcion.lower() == "no description info":
                    descripcion = None
                programas.setdefault(canal, []).append(Programa(titulo, descripcion, inicio, fin))
        else:
            continue
        elemento.clear()
    for lista in programas.values():
        lista.sort(key=lambda p: p.inicio)
        del lista[MAXIMO_PROGRAMAS_POR_CANAL:]
    programas.pop("", None)
    return Guia(programas=programas)


class _Lector:
    def __init__(self, datos: bytes | bytearray) -> None:
        self._datos = datos
        self._posicion = 0

    def read(self, cantidad: int = -1) -> bytes:
        if cantidad < 0:
            cantidad = len(self._datos) - self._posicion
        trozo = bytes(self._datos[self._posicion : self._posicion + cantidad])
        self._posicion += len(trozo)
        return trozo


async def descargar(credenciales: xtream.CredencialesXtream, cliente: httpx.AsyncClient) -> Guia:
    parametros = {"username": credenciales.nombre_usuario, "password": credenciales.contrasena}
    reserva = xtream.ReservaDeDescarga()
    try:
        try:
            datos = await xtream.leer_con_tope(
                cliente,
                _url(credenciales.url_base),
                parametros,
                MAXIMO_BYTES,
                reserva,
                comprobar=_comprobar_respuesta,
                mensaje_tope="La guía del proveedor es demasiado grande",
                timeout=TIEMPO_ESPERA_SEGUNDOS,
            )
        except httpx.HTTPError as error:
            raise xtream.ProveedorNoDisponible(
                "No se pudo descargar la guía del proveedor"
            ) from error
        try:
            return analizar(datos)
        except ElementTree.ParseError as error:
            raise xtream.ProveedorNoDisponible("La guía del proveedor no se pudo leer") from error
    finally:
        reserva.soltar()


def _comprobar_respuesta(respuesta: httpx.Response) -> None:
    if respuesta.status_code in (401, 403):
        raise xtream.CredencialesXtreamInvalidas("El proveedor rechazó las credenciales")
    if respuesta.status_code != 200:
        raise xtream.ProveedorNoDisponible(
            f"El proveedor respondió {respuesta.status_code} al pedir la guía"
        )


async def obtener(credenciales: xtream.CredencialesXtream, cliente: httpx.AsyncClient) -> Guia:
    return await cache.obtener_con_respaldo(
        clave_de(credenciales), lambda: descargar(credenciales, cliente), SEGUNDOS_GUIA
    )


def programas_entre(
    guia: Guia, epg_id: str | None, desde: datetime, hasta: datetime
) -> list[Programa]:
    lista = guia.programas.get(epg_id or "", [])
    if not lista:
        return []
    inicios = [p.inicio for p in lista]
    primero = max(0, bisect_left(inicios, desde) - 1)
    resultado = []
    for programa in lista[primero:]:
        if programa.inicio >= hasta:
            break
        if programa.fin > desde:
            resultado.append(programa)
    return resultado


def ahora_y_despues(
    guia: Guia, epg_id: str | None, ahora: datetime
) -> tuple[Programa | None, Programa | None]:
    lista = guia.programas.get(epg_id or "", [])
    if not lista:
        return None, None
    inicios = [p.inicio for p in lista]
    indice = bisect_left(inicios, ahora)
    actual = None
    if indice > 0 and lista[indice - 1].fin > ahora:
        actual = lista[indice - 1]
    elif indice < len(lista) and lista[indice].inicio <= ahora < lista[indice].fin:
        actual = lista[indice]
        indice += 1
    siguiente = next((p for p in lista[indice:] if p.inicio >= ahora), None)
    return actual, siguiente
