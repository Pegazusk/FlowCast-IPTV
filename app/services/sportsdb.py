import asyncio
import logging
import time
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from typing import Any

import httpx2 as httpx

from app.config import configuracion

URL = "https://www.thesportsdb.com/api/v1/json"
CABECERAS = {"Accept": "application/json", "User-Agent": "FlowCast"}
SEGUNDOS_ESPERA = 10.0
SEGUNDOS_PAUSA = 300.0
SEGUNDOS_PAUSA_MINIMA = 60.0
SEGUNDOS_PAUSA_MAXIMA = 3600.0
SEGUNDOS_MARGEN = 20.0
SEGUNDOS_FRENO = 3600.0
SEGUNDOS_SONDEO = 0.25
FRENO_MAXIMO = 4.0
SEGUNDOS_ENTRE_AVISOS = 600.0

registro = logging.getLogger("flowcast.sportsdb")


class FuenteNoDisponible(Exception):
    pass


@dataclass
class Estado:
    configurada: bool = False
    en_pausa: bool = False
    peticiones: int = 0
    fallas: int = 0
    ultima_respuesta: datetime | None = None
    ultima_falla: datetime | None = None
    motivo: str | None = None


_estado = Estado()
_siguiente_turno = 0.0
_urgentes = 0
_pausa_hasta = 0.0
_freno = 1.0
_freno_hasta = 0.0
_ultimo_aviso = 0.0
_fallando = False


def configurada() -> bool:
    return bool(configuracion.sportsdb_clave_api)


def en_pausa() -> bool:
    return time.monotonic() < _pausa_hasta


def estado() -> Estado:
    return replace(_estado, configurada=configurada(), en_pausa=en_pausa())


def reiniciar() -> None:
    global _estado, _siguiente_turno, _urgentes, _pausa_hasta
    global _freno, _freno_hasta, _ultimo_aviso, _fallando
    _estado = Estado()
    _siguiente_turno = 0.0
    _urgentes = 0
    _pausa_hasta = 0.0
    _freno = 1.0
    _freno_hasta = 0.0
    _ultimo_aviso = 0.0
    _fallando = False


def paso() -> float:
    return _freno * 60.0 / max(1, configuracion.sportsdb_peticiones_por_minuto)


async def _turno(urgente: bool) -> None:
    global _siguiente_turno, _urgentes
    _urgentes += urgente
    try:
        while True:
            ahora = time.monotonic()
            if ahora < _pausa_hasta:
                raise FuenteNoDisponible("TheSportsDB pidió esperar")
            espera = _siguiente_turno - ahora
            if espera > 0:
                await asyncio.sleep(espera)
            elif urgente or not _urgentes:
                _siguiente_turno = ahora + paso()
                return
            else:
                await asyncio.sleep(SEGUNDOS_SONDEO)
    finally:
        _urgentes -= urgente


def _falla(motivo: str) -> FuenteNoDisponible:
    global _ultimo_aviso, _fallando
    ahora = time.monotonic()
    _estado.fallas += 1
    _estado.ultima_falla = datetime.now(UTC)
    cambio = motivo != _estado.motivo or not _fallando
    _estado.motivo = motivo
    _fallando = True
    if cambio or ahora - _ultimo_aviso >= SEGUNDOS_ENTRE_AVISOS:
        _ultimo_aviso = ahora
        registro.warning("TheSportsDB no respondió bien: %s", motivo)
    return FuenteNoDisponible(motivo)


def _frenar(respuesta: httpx.Response) -> None:
    global _pausa_hasta, _freno, _freno_hasta
    try:
        pedida = float(respuesta.headers.get("retry-after", "")) + SEGUNDOS_MARGEN
    except ValueError:
        pedida = SEGUNDOS_PAUSA
    ahora = time.monotonic()
    _pausa_hasta = ahora + min(SEGUNDOS_PAUSA_MAXIMA, max(SEGUNDOS_PAUSA_MINIMA, pedida))
    _freno = min(FRENO_MAXIMO, _freno * 2)
    _freno_hasta = _pausa_hasta + SEGUNDOS_FRENO


def _exito() -> None:
    global _fallando, _freno, _freno_hasta
    _estado.ultima_respuesta = datetime.now(UTC)
    if _freno > 1.0 and time.monotonic() >= _freno_hasta:
        _freno = max(1.0, _freno / 2)
        _freno_hasta = time.monotonic() + SEGUNDOS_FRENO
    if _fallando:
        _fallando = False
        registro.warning("TheSportsDB volvió a responder")


async def pedir(
    cliente: httpx.AsyncClient, recurso: str, urgente: bool = False, **parametros: str
) -> dict[str, Any]:
    clave = configuracion.sportsdb_clave_api
    if not clave:
        raise FuenteNoDisponible("Falta SPORTSDB_CLAVE_API")
    await _turno(urgente)
    _estado.peticiones += 1
    try:
        respuesta = await cliente.get(
            f"{URL}/{clave}/{recurso}.php",
            params=parametros,
            headers=CABECERAS,
            timeout=SEGUNDOS_ESPERA,
        )
    except httpx.HTTPError as error:
        raise _falla(f"{recurso}: {type(error).__name__}") from None
    if respuesta.status_code == 429:
        _frenar(respuesta)
        raise _falla("se alcanzó el límite de peticiones por minuto")
    if respuesta.status_code >= 400:
        raise _falla(f"{recurso}: HTTP {respuesta.status_code}")
    try:
        datos = respuesta.json() if respuesta.content.strip() else {}
    except ValueError:
        raise _falla(f"{recurso}: respuesta ilegible") from None
    _exito()
    return datos if isinstance(datos, dict) else {}


def _lista(datos: dict[str, Any], clave: str) -> list[dict[str, Any]]:
    valor = datos.get(clave)
    return [e for e in valor if isinstance(e, dict)] if isinstance(valor, list) else []


async def eventos_del_dia(cliente: httpx.AsyncClient, liga: str, dia: date) -> list[dict[str, Any]]:
    return _lista(await pedir(cliente, "eventsday", d=f"{dia:%Y-%m-%d}", l=liga), "events")


async def eventos_de_ronda(
    cliente: httpx.AsyncClient, liga: str, ronda: str, temporada: str, urgente: bool = False
) -> list[dict[str, Any]]:
    datos = await pedir(cliente, "eventsround", urgente, id=liga, r=ronda, s=temporada)
    return _lista(datos, "events")


async def evento(cliente: httpx.AsyncClient, identificador: str) -> dict[str, Any] | None:
    lista = _lista(await pedir(cliente, "lookupevent", id=identificador), "events")
    return lista[0] if lista else None


async def ultimos_de_liga(cliente: httpx.AsyncClient, liga: str) -> list[dict[str, Any]]:
    return _lista(await pedir(cliente, "eventspastleague", id=liga), "events")


async def proximos_de_liga(cliente: httpx.AsyncClient, liga: str) -> list[dict[str, Any]]:
    return _lista(await pedir(cliente, "eventsnextleague", id=liga), "events")


async def equipos_de_liga(
    cliente: httpx.AsyncClient, nombre: str, urgente: bool = False
) -> list[dict[str, Any]]:
    return _lista(await pedir(cliente, "search_all_teams", urgente, l=nombre), "teams")


async def liga(
    cliente: httpx.AsyncClient, identificador: str, urgente: bool = False
) -> dict[str, Any] | None:
    lista = _lista(await pedir(cliente, "lookupleague", urgente, id=identificador), "leagues")
    return lista[0] if lista else None
