import logging
import math
import re
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx2 as httpx

from app.config import configuracion
from app.services.sportsdb import CABECERAS, FuenteNoDisponible

SITIOS = {
    "futbol": "https://v3.football.api-sports.io",
    "basquet": "https://v1.basketball.api-sports.io",
    "americano": "https://v1.american-football.api-sports.io",
}
CONSULTAS = {"futbol": "fixtures", "basquet": "games", "americano": "games"}
PREFIJOS = {"futbol": "asf-", "basquet": "asb-", "americano": "asa-"}
NOMBRES = {"futbol": "fútbol", "basquet": "básquetbol", "americano": "fútbol americano"}
ZONA = "America/Mexico_City"
SEGUNDOS_ESPERA = 15.0
SEGUNDOS_PAUSA = 300.0
SEGUNDOS_PAUSA_POR_RITMO = 120.0
SEGUNDOS_PAUSA_POR_RECHAZO = 3600.0
SEGUNDOS_VETO = 1800.0
SEGUNDOS_HOY = 3600.0
SEGUNDOS_MANANA = 6 * 3600.0
SEGUNDOS_EQUIPOS = 7 * 24 * 3600.0
SEGUNDOS_SIN_AJUSTE = 900.0
PASO_MINIMO = 60.0
PARTE_EN_VIVO = 0.15
PARTE_RESERVADA = 0.12
RESERVA_MINIMA = 4
LIMITE_DIARIO = 100
TOPE_POR_MINUTO = 8

registro = logging.getLogger("flowcast.deportes")

LIGAS: dict[str, tuple[str, int | None]] = {
    "mex.1": ("futbol", 262),
    "mex.w.1": ("futbol", 673),
    "mex.2": ("futbol", 263),
    "concacaf.champions": ("futbol", 16),
    "uefa.champions": ("futbol", 2),
    "uefa.europa": ("futbol", 3),
    "uefa.europa.conf": ("futbol", 848),
    "eng.1": ("futbol", 39),
    "esp.1": ("futbol", 140),
    "ita.1": ("futbol", 135),
    "ger.1": ("futbol", 78),
    "fra.1": ("futbol", 61),
    "usa.1": ("futbol", 253),
    "conmebol.libertadores": ("futbol", 13),
    "arg.1": ("futbol", 128),
    "fifa.friendly": ("futbol", 10),
    "fifa.world": ("futbol", 1),
    "fifa.u17": ("futbol", 587),
    "concacaf.nations": ("futbol", 536),
    "concacaf.gold": ("futbol", 22),
    "conmebol.america": ("futbol", 9),
    "uefa.nations": ("futbol", 5),
    "nfl": ("americano", 1),
    "nba": ("basquet", 12),
    "lnbp": ("basquet", 63),
    "futbol.resto": ("futbol", None),
    "basquet.resto": ("basquet", None),
    "americano.resto": ("americano", None),
}
_DEL_CATALOGO = {
    deporte: {numero for propio, numero in LIGAS.values() if propio == deporte and numero}
    for deporte in SITIOS
}
_TEMPORADA_DOBLE = {"nba", "lnbp"}
_NOMBRES_DE_EQUIPO = {
    "Guadalajara Chivas": "Guadalajara",
    "Tigres UANL": "Tigres",
    "Club Tijuana": "Tijuana",
    "U.N.A.M. - Pumas": "Pumas",
    "Club America": "América",
    "Leon": "León",
    "Club Queretaro": "Querétaro",
    "CF Pachuca": "Pachuca",
    "FC Juarez": "FC Juárez",
    "Atletico San Luis": "Atlético San Luis",
    "Mexico City Capitanes": "Capitanes",
}
_RANGO = re.compile(r"from (\d{4}) to (\d{4})")


class PlanRestringido(FuenteNoDisponible):
    pass


@dataclass
class _Cuenta:
    dia: date | None = None
    gastadas: int = 0
    limite: int = LIMITE_DIARIO
    pausa_hasta: float = 0.0
    recientes: deque[float] = field(default_factory=deque)
    tope_de_temporada: int | None = None
    avisada: bool = False


_cuentas: dict[str, _Cuenta] = {}
_instantaneas: dict[tuple[str, date], tuple[float, list[dict[str, Any]]]] = {}
_vetados: dict[tuple[str, date], float] = {}
_temporadas: dict[tuple[str, int], str] = {}
_equipos: dict[str, tuple[float, list[dict[str, Any]]]] = {}


def reiniciar() -> None:
    _cuentas.clear()
    _instantaneas.clear()
    _vetados.clear()
    _temporadas.clear()
    _equipos.clear()


def configurada() -> bool:
    return bool(configuracion.apisports_clave_api)


def tiene(liga: str) -> bool:
    return configurada() and liga in LIGAS


def prefijo(liga: str) -> str:
    return PREFIJOS[LIGAS[liga][0]]


def prefijos() -> tuple[str, ...]:
    return tuple(PREFIJOS.values())


def _ahora() -> datetime:
    return datetime.now(UTC)


def _cuenta(deporte: str) -> _Cuenta:
    cuenta = _cuentas.setdefault(deporte, _Cuenta())
    hoy = _ahora().date()
    if cuenta.dia != hoy:
        cuenta.dia, cuenta.gastadas, cuenta.avisada = hoy, 0, False
    return cuenta


def _segundos_al_reinicio() -> float:
    ahora = _ahora()
    manana = datetime(ahora.year, ahora.month, ahora.day, tzinfo=UTC) + timedelta(days=1)
    return (manana - ahora).total_seconds()


def _reserva(cuenta: _Cuenta) -> int:
    return max(RESERVA_MINIMA, round(cuenta.limite * PARTE_RESERVADA))


def en_pausa(liga: str) -> bool:
    cuenta = _cuenta(LIGAS[liga][0])
    return cuenta.pausa_hasta > time.monotonic() or cuenta.gastadas >= cuenta.limite


def vida(de_hoy: bool) -> float:
    return SEGUNDOS_HOY if de_hoy else SEGUNDOS_MANANA


def paso(liga: str) -> float:
    cuenta = _cuenta(LIGAS[liga][0])
    libres = cuenta.limite - cuenta.gastadas - _reserva(cuenta)
    if libres <= 0:
        return math.inf
    return max(PASO_MINIMO, PARTE_EN_VIVO * _segundos_al_reinicio() / libres)


def _falla(deporte: str, motivo: str, segundos: float) -> FuenteNoDisponible:
    _cuenta(deporte).pausa_hasta = time.monotonic() + segundos
    registro.warning(
        "API-Sports (%s) no respondió bien (%s); se vuelve a intentar en %d min",
        NOMBRES[deporte],
        motivo,
        segundos // 60,
    )
    return FuenteNoDisponible(motivo)


def _rechazo(deporte: str, errores: Any) -> FuenteNoDisponible:
    textos = errores if isinstance(errores, dict) else {"error": " ".join(map(str, errores))}
    if "plan" in textos:
        return PlanRestringido(str(textos["plan"]))
    cuenta = _cuenta(deporte)
    if "requests" in textos:
        cuenta.gastadas = cuenta.limite
        if not cuenta.avisada:
            cuenta.avisada = True
            registro.warning(
                "API-Sports (%s): se agotaron las %d peticiones de hoy; vuelve en %d min",
                NOMBRES[deporte],
                cuenta.limite,
                _segundos_al_reinicio() // 60,
            )
        return FuenteNoDisponible("sin peticiones por hoy")
    if "rateLimit" in textos:
        return _falla(deporte, "demasiadas peticiones por minuto", SEGUNDOS_PAUSA_POR_RITMO)
    motivo = "; ".join(f"{clave}: {texto}" for clave, texto in textos.items())[:200]
    return _falla(deporte, motivo, SEGUNDOS_PAUSA_POR_RECHAZO)


def _ajustar(cuenta: _Cuenta, cabeceras: Any) -> None:
    try:
        limite = int(cabeceras.get("x-ratelimit-requests-limit", ""))
        restantes = int(cabeceras.get("x-ratelimit-requests-remaining", ""))
    except ValueError:
        return
    if limite <= 0:
        return
    cuenta.limite = limite
    recien_reiniciada = 86400 - _segundos_al_reinicio() < SEGUNDOS_SIN_AJUSTE
    if not recien_reiniciada and limite - restantes > cuenta.gastadas:
        cuenta.gastadas = limite - restantes


async def _pedir(
    cliente: httpx.AsyncClient, deporte: str, ruta: str, **parametros: str
) -> list[Any]:
    cuenta = _cuenta(deporte)
    momento = time.monotonic()
    if not configurada() or cuenta.pausa_hasta > momento or cuenta.gastadas >= cuenta.limite:
        raise FuenteNoDisponible(f"API-Sports ({NOMBRES[deporte]}) en pausa")
    while cuenta.recientes and momento - cuenta.recientes[0] >= 60:
        cuenta.recientes.popleft()
    if len(cuenta.recientes) >= TOPE_POR_MINUTO:
        raise FuenteNoDisponible(f"API-Sports ({NOMBRES[deporte]}) a su ritmo máximo")
    cuenta.recientes.append(momento)
    try:
        respuesta = await cliente.get(
            f"{SITIOS[deporte]}/{ruta}",
            params=parametros,
            headers={**CABECERAS, "x-apisports-key": configuracion.apisports_clave_api or ""},
            timeout=SEGUNDOS_ESPERA,
        )
    except httpx.HTTPError as error:
        raise _falla(deporte, type(error).__name__, SEGUNDOS_PAUSA) from None
    if respuesta.status_code == 429:
        raise _falla(deporte, "HTTP 429", SEGUNDOS_PAUSA_POR_RITMO)
    if respuesta.status_code in (401, 403):
        raise _falla(deporte, f"HTTP {respuesta.status_code}", SEGUNDOS_PAUSA_POR_RECHAZO)
    if respuesta.status_code >= 400:
        raise _falla(deporte, f"HTTP {respuesta.status_code}", SEGUNDOS_PAUSA)
    try:
        datos = respuesta.json()
    except ValueError:
        raise _falla(deporte, "respuesta ilegible", SEGUNDOS_PAUSA) from None
    if not isinstance(datos, dict):
        raise _falla(deporte, "respuesta inesperada", SEGUNDOS_PAUSA)
    if datos.get("errors"):
        raise _rechazo(deporte, datos["errors"])
    cuenta.gastadas += 1
    _ajustar(cuenta, respuesta.headers)
    lista = datos.get("response")
    return [e for e in lista if isinstance(e, dict)] if isinstance(lista, list) else []


def _texto(valor: Any) -> str:
    return str(valor or "").strip()


def _parte(datos: Any, *claves: str) -> Any:
    for clave in claves:
        datos = datos.get(clave) if isinstance(datos, dict) else None
    return datos


def _lado(deporte: str, lado: str, equipo: Any, puntos: Any) -> dict[str, Any] | None:
    numero, original = _parte(equipo, "id"), _texto(_parte(equipo, "name"))
    if numero is None or not original:
        return None
    nombre = _NOMBRES_DE_EQUIPO.get(original, original)
    return {
        f"id{lado}Team": f"{PREFIJOS[deporte]}{numero}",
        f"str{lado}Team": nombre,
        f"int{lado}Score": puntos,
        f"logo{lado}": _texto(_parte(equipo, "logo")) or None,
        f"alias{lado}": (original,) if original != nombre else (),
    }


def _evento(
    deporte: str,
    numero: Any,
    inicio: str,
    estado: Any,
    liga: Any,
    equipos: Any,
    puntos: tuple[Any, Any],
) -> dict[str, Any] | None:
    local = _lado(deporte, "Home", _parte(equipos, "home"), puntos[0])
    visitante = _lado(deporte, "Away", _parte(equipos, "away"), puntos[1])
    competencia = _parte(liga, "id")
    if numero is None or not inicio or local is None or visitante is None or competencia is None:
        return None
    pais = _parte(liga, "country")
    if competencia in _DEL_CATALOGO[deporte] and _parte(liga, "season"):
        _temporadas[(deporte, competencia)] = _texto(_parte(liga, "season"))
    return {
        "idEvent": f"{PREFIJOS[deporte]}{numero}",
        "strTimestamp": inicio,
        "strStatus": _texto(estado).upper(),
        "competencia": competencia,
        "strLeague": _texto(_parte(liga, "name")),
        "strCountry": _texto(_parte(pais, "name") if isinstance(pais, dict) else pais),
        **local,
        **visitante,
    }


def _de_futbol(datos: dict[str, Any]) -> dict[str, Any] | None:
    encuentro = datos.get("fixture")
    return _evento(
        "futbol",
        _parte(encuentro, "id"),
        _texto(_parte(encuentro, "date")),
        _parte(encuentro, "status", "short"),
        datos.get("league"),
        datos.get("teams"),
        (_parte(datos, "goals", "home"), _parte(datos, "goals", "away")),
    )


def _de_basquet(datos: dict[str, Any]) -> dict[str, Any] | None:
    liga = datos.get("league")
    if isinstance(liga, dict):
        liga = {**liga, "country": datos.get("country")}
    return _evento(
        "basquet",
        datos.get("id"),
        _texto(datos.get("date")),
        _parte(datos, "status", "short"),
        liga,
        datos.get("teams"),
        (_parte(datos, "scores", "home", "total"), _parte(datos, "scores", "away", "total")),
    )


def _de_americano(datos: dict[str, Any]) -> dict[str, Any] | None:
    juego = datos.get("game")
    marca = _parte(juego, "date", "timestamp")
    try:
        inicio = datetime.fromtimestamp(int(marca), UTC).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    return _evento(
        "americano",
        _parte(juego, "id"),
        inicio,
        _parte(juego, "status", "short"),
        datos.get("league"),
        datos.get("teams"),
        (_parte(datos, "scores", "home", "total"), _parte(datos, "scores", "away", "total")),
    )


_TRADUCTORES = {"futbol": _de_futbol, "basquet": _de_basquet, "americano": _de_americano}


async def _del_dia(
    cliente: httpx.AsyncClient, deporte: str, dia: date, referencia: float
) -> tuple[float, list[dict[str, Any]]]:
    clave = (deporte, dia)
    guardada = _instantaneas.get(clave)
    if guardada is not None and guardada[0] > referencia:
        return guardada
    if _vetados.get(clave, 0.0) > time.monotonic():
        raise FuenteNoDisponible(f"API-Sports ({NOMBRES[deporte]}) no da ese día")
    try:
        crudos = await _pedir(
            cliente, deporte, CONSULTAS[deporte], date=f"{dia:%Y-%m-%d}", timezone=ZONA
        )
    except PlanRestringido as error:
        _vetados[clave] = time.monotonic() + SEGUNDOS_VETO
        registro.warning("API-Sports (%s) no da el %s: %s", NOMBRES[deporte], dia, error)
        raise FuenteNoDisponible(str(error)) from None
    traducir = _TRADUCTORES[deporte]
    lista = [evento for evento in map(traducir, crudos) if evento is not None]
    for vieja in [c for c in _instantaneas if c[0] == deporte and c[1] < dia - timedelta(days=1)]:
        del _instantaneas[vieja]
    _instantaneas[clave] = (time.monotonic(), lista)
    return _instantaneas[clave]


async def eventos_del_dia(
    cliente: httpx.AsyncClient, liga: str, dia: date, referencia: float
) -> tuple[float, list[dict[str, Any]]]:
    deporte, numero = LIGAS[liga]
    momento, lista = await _del_dia(cliente, deporte, dia, referencia)
    if numero is None:
        propias = _DEL_CATALOGO[deporte]
        return momento, [dict(e) for e in lista if e["competencia"] not in propias]
    return momento, [dict(e) for e in lista if e["competencia"] == numero]


def _temporada_de(liga: str, deporte: str, numero: int) -> str:
    vista = _temporadas.get((deporte, numero))
    if vista:
        return vista
    ahora = _ahora()
    if liga in _TEMPORADA_DOBLE:
        primero = ahora.year if ahora.month >= 8 else ahora.year - 1
        return f"{primero}-{primero + 1}"
    return str(ahora.year)


def _con_tope(temporada: str, tope: int | None) -> str:
    try:
        primero = int(temporada[:4])
    except ValueError:
        return temporada
    if tope is None or primero <= tope:
        return temporada
    return f"{tope}-{tope + 1}" if "-" in temporada else str(tope)


def _equipo(deporte: str, datos: dict[str, Any]) -> dict[str, Any] | None:
    equipo = datos.get("team") if deporte == "futbol" else datos
    numero, original = _parte(equipo, "id"), _texto(_parte(equipo, "name"))
    if numero is None or not original:
        return None
    if deporte == "basquet" and ("'" in original or "’" in original):
        return None
    if deporte == "americano" and original.isupper() and len(original) <= 4:
        return None
    nombre = _NOMBRES_DE_EQUIPO.get(original, original)
    return {
        "idTeam": f"{PREFIJOS[deporte]}{numero}",
        "strTeam": nombre,
        "strTeamShort": _texto(_parte(equipo, "code")) if deporte == "americano" else "",
        "strTeamAlternate": original if original != nombre else "",
        "logo": _texto(_parte(equipo, "logo")) or None,
    }


async def equipos_de_liga(cliente: httpx.AsyncClient, liga: str) -> list[dict[str, Any]]:
    deporte, numero = LIGAS[liga]
    if numero is None:
        return []
    guardados = _equipos.get(liga)
    if guardados is not None and time.monotonic() - guardados[0] < SEGUNDOS_EQUIPOS:
        return [dict(e) for e in guardados[1]]
    cuenta = _cuenta(deporte)
    if cuenta.limite - cuenta.gastadas <= RESERVA_MINIMA:
        raise FuenteNoDisponible(f"API-Sports ({NOMBRES[deporte]}) casi sin peticiones")
    vista = _temporada_de(liga, deporte, numero)
    temporada = _con_tope(vista, cuenta.tope_de_temporada)
    try:
        crudos = await _pedir(cliente, deporte, "teams", league=str(numero), season=temporada)
    except PlanRestringido as error:
        rango = _RANGO.search(str(error))
        if rango is None or _con_tope(vista, int(rango.group(2))) == temporada:
            raise
        cuenta.tope_de_temporada = int(rango.group(2))
        temporada = _con_tope(vista, cuenta.tope_de_temporada)
        crudos = await _pedir(cliente, deporte, "teams", league=str(numero), season=temporada)
    lista = [equipo for equipo in (_equipo(deporte, c) for c in crudos) if equipo is not None]
    if lista:
        _equipos[liga] = (time.monotonic(), lista)
    return [dict(e) for e in lista]
