import logging
import re
import time
from datetime import date
from typing import Any

import httpx2 as httpx

from app.services.sportsdb import CABECERAS, FuenteNoDisponible

URL_BEISBOL = "https://statsapi.mlb.com/api/v1"
URL_HOCKEY = "https://api-web.nhle.com/v1"
URL_FORMULA = "https://api.jolpi.ca/ergast/f1"
LOGO_BEISBOL = "https://midfield.mlbstatic.com/v1/team/{}/spots/144"
SEGUNDOS_ESPERA = 10.0
SEGUNDOS_PAUSA = 300.0
SEGUNDOS_PAUSA_POR_RECHAZO = 1800.0
SEGUNDOS_TEMPORADA = 6 * 3600.0
SEGUNDOS_GUARDADAS = 24 * 3600.0

registro = logging.getLogger("flowcast.deportes")

SERVICIOS = {
    "mlb": "MLB Stats API",
    "lmp": "MLB Stats API",
    "lmb": "MLB Stats API",
    "nhl": "NHL",
    "f1": "Jolpica F1",
    "beisbol.resto": "MLB Stats API",
}
_PREFIJOS = {"mlb": "mlb-", "lmp": "mlb-", "lmb": "mlb-", "nhl": "nhl-"}
_LIGAS_DE_BEISBOL = {
    "mlb": {"sportId": "1"},
    "lmp": {"sportId": "17", "leagueId": "132"},
    "lmb": {"sportId": "23", "leagueId": "125"},
    "beisbol.resto": {"sportId": "17"},
}
_LIGAS_DE_INVIERNO = {
    131: "LIDOM",
    133: "Liga de Puerto Rico",
    135: "Liga Venezolana",
}
_BEISBOL_DEL_CATALOGO = {132}
_ACENTOS = {
    "Aguilas": "Águilas",
    "Aguila": "Águila",
    "Caneros": "Cañeros",
    "los Mochis": "Los Mochis",
    "Culiacan": "Culiacán",
    "Mazatlan": "Mazatlán",
    "Obregon": "Obregón",
    "Yucatan": "Yucatán",
    "Leon": "León",
    "Mexico": "México",
    "Union": "Unión",
    "Queretaro": "Querétaro",
    "Cibaenas": "Cibaeñas",
    "Mayaguez": "Mayagüez",
    "Anzoategui": "Anzoátegui",
}
_SIN_ACENTO = re.compile(r"\b(" + "|".join(_ACENTOS) + r")\b")
_SESIONES_DE_FORMULA = (
    ("FirstPractice", "Practice 1"),
    ("SecondPractice", "Practice 2"),
    ("ThirdPractice", "Practice 3"),
    ("SprintQualifying", "Sprint Qualifying"),
    ("SprintShootout", "Sprint Qualifying"),
    ("Sprint", "Sprint"),
    ("Qualifying", "Qualifying"),
)

_pausas: dict[str, float] = {}
_guardadas: dict[str, tuple[float, Any]] = {}


def reiniciar() -> None:
    _pausas.clear()
    _guardadas.clear()


def tiene(liga: str) -> bool:
    return liga in SERVICIOS


def es_propio(liga: str, identificador: str) -> bool:
    if tiene(liga) and liga in _PREFIJOS:
        return identificador.startswith(_PREFIJOS[liga])
    return not identificador.startswith(tuple(set(_PREFIJOS.values())))


def en_pausa(liga: str) -> bool:
    return _pausas.get(SERVICIOS.get(liga, ""), 0.0) > time.monotonic()


def _falla(servicio: str, motivo: str, segundos: float) -> FuenteNoDisponible:
    _pausas[servicio] = time.monotonic() + segundos
    registro.warning(
        "%s no respondió (%s); se vuelve a intentar en %d min", servicio, motivo, segundos // 60
    )
    return FuenteNoDisponible(motivo)


async def _pedir(
    cliente: httpx.AsyncClient,
    servicio: str,
    url: str,
    vida: float = 0.0,
    **parametros: str,
) -> Any:
    momento = time.monotonic()
    if _pausas.get(servicio, 0.0) > momento:
        raise FuenteNoDisponible(f"{servicio} en pausa")
    clave = url + "?" + "&".join(f"{k}={v}" for k, v in sorted(parametros.items()))
    guardada = _guardadas.get(clave) if vida else None
    if guardada is not None and momento - guardada[0] < vida:
        return guardada[1]
    try:
        respuesta = await cliente.get(
            url,
            params=parametros,
            headers=CABECERAS,
            timeout=SEGUNDOS_ESPERA,
            follow_redirects=True,
        )
    except httpx.HTTPError as error:
        raise _falla(servicio, type(error).__name__, SEGUNDOS_PAUSA) from None
    if respuesta.status_code in (401, 403, 429):
        raise _falla(servicio, f"HTTP {respuesta.status_code}", SEGUNDOS_PAUSA_POR_RECHAZO)
    if respuesta.status_code >= 400:
        raise _falla(servicio, f"HTTP {respuesta.status_code}", SEGUNDOS_PAUSA)
    try:
        datos = respuesta.json()
    except ValueError:
        raise _falla(servicio, "respuesta ilegible", SEGUNDOS_PAUSA) from None
    if vida:
        for vieja in [c for c, (m, _) in _guardadas.items() if momento - m > SEGUNDOS_GUARDADAS]:
            del _guardadas[vieja]
        _guardadas[clave] = (momento, datos)
    return datos


def _texto(valor: Any) -> str:
    if isinstance(valor, dict):
        valor = valor.get("default")
    return str(valor or "").strip()


def _lista(valor: Any) -> list[dict[str, Any]]:
    return [e for e in valor if isinstance(e, dict)] if isinstance(valor, list) else []


def _con_acentos(nombre: str, liga: str) -> str:
    if liga == "mlb":
        return nombre
    return _SIN_ACENTO.sub(lambda hallado: _ACENTOS[hallado.group(1)], nombre)


def _estado_de_beisbol(juego: dict[str, Any]) -> str:
    estado = juego.get("status") if isinstance(juego.get("status"), dict) else {}
    detalle = str(estado.get("detailedState") or "")
    general = str(estado.get("abstractGameState") or "")
    if detalle.startswith("Postponed"):
        return "POST"
    if detalle.startswith("Cancelled"):
        return "CANC"
    if general == "Final":
        return "FT"
    if general != "Live":
        return "NS"
    if detalle.startswith("Suspended"):
        return "SUSP"
    if detalle.startswith("Delayed"):
        return "INT"
    marcador = juego.get("linescore") if isinstance(juego.get("linescore"), dict) else {}
    entrada = marcador.get("currentInning")
    return f"IN{entrada}" if isinstance(entrada, int) and entrada > 0 else "LIVE"


def _equipo_de_beisbol(datos: dict[str, Any], liga: str) -> dict[str, str] | None:
    identificador, nombre = datos.get("id"), _texto(datos.get("name"))
    if not identificador or not nombre:
        return None
    return {
        "idTeam": f"mlb-{identificador}",
        "strTeam": _con_acentos(nombre, liga),
        "strTeamShort": _texto(datos.get("abbreviation")),
        "logo": LOGO_BEISBOL.format(identificador),
    }


def _lado(lado: str, equipo: dict[str, str], puntos: Any) -> dict[str, Any]:
    return {
        f"id{lado}Team": equipo["idTeam"],
        f"str{lado}Team": equipo["strTeam"],
        f"logo{lado}": equipo["logo"],
        f"int{lado}Score": puntos,
    }


def _juego_de_beisbol(juego: dict[str, Any], liga: str) -> dict[str, Any] | None:
    lados = juego.get("teams") if isinstance(juego.get("teams"), dict) else {}
    casa, visita = lados.get("home") or {}, lados.get("away") or {}
    local = _equipo_de_beisbol(casa.get("team") or {}, liga)
    visitante = _equipo_de_beisbol(visita.get("team") or {}, liga)
    if not juego.get("gamePk") or not juego.get("gameDate") or not local or not visitante:
        return None
    torneo = (casa.get("team") or {}).get("league")
    torneo = torneo if isinstance(torneo, dict) else {}
    numero = torneo.get("id")
    if liga == "beisbol.resto" and numero in _BEISBOL_DEL_CATALOGO:
        return None
    return {
        "idEvent": f"mlb-{juego['gamePk']}",
        "strTimestamp": str(juego["gameDate"]),
        "strStatus": _estado_de_beisbol(juego),
        "strLeague": _LIGAS_DE_INVIERNO.get(numero) or _texto(torneo.get("name")),
        **_lado("Home", local, casa.get("score")),
        **_lado("Away", visitante, visita.get("score")),
    }


async def _beisbol_del_dia(
    cliente: httpx.AsyncClient, liga: str, dia: date
) -> list[dict[str, Any]]:
    datos = await _pedir(
        cliente,
        SERVICIOS[liga],
        f"{URL_BEISBOL}/schedule",
        date=f"{dia:%Y-%m-%d}",
        hydrate="team,linescore",
        **_LIGAS_DE_BEISBOL[liga],
    )
    fechas = _lista(datos.get("dates")) if isinstance(datos, dict) else []
    juegos = [_juego_de_beisbol(j, liga) for fecha in fechas for j in _lista(fecha.get("games"))]
    return [j for j in juegos if j is not None]


async def _equipos_de_beisbol(cliente: httpx.AsyncClient, liga: str) -> list[dict[str, Any]]:
    parametros = dict(_LIGAS_DE_BEISBOL[liga])
    if "leagueId" in parametros:
        parametros["leagueIds"] = parametros.pop("leagueId")
    datos = await _pedir(
        cliente, f"{SERVICIOS[liga]} (equipos)", f"{URL_BEISBOL}/teams", **parametros
    )
    equipos = [_equipo_de_beisbol(e, liga) for e in _lista(datos.get("teams"))]
    return [e for e in equipos if e is not None]


def _estado_de_hockey(juego: dict[str, Any]) -> str:
    programa = str(juego.get("gameScheduleState") or "")
    if programa == "PPD":
        return "POST"
    if programa == "CNCL":
        return "CANC"
    estado = str(juego.get("gameState") or "")
    if estado in ("FINAL", "OFF"):
        return "FT"
    if estado not in ("LIVE", "CRIT"):
        return "NS"
    periodo = (
        juego.get("periodDescriptor") if isinstance(juego.get("periodDescriptor"), dict) else {}
    )
    tipo, numero = str(periodo.get("periodType") or "REG"), periodo.get("number")
    if tipo == "SO":
        return "PT"
    if tipo == "OT":
        return "OT"
    return f"P{numero}" if isinstance(numero, int) and numero > 0 else "LIVE"


def _equipo_de_hockey(datos: dict[str, Any]) -> dict[str, str] | None:
    corto = _texto(datos.get("abbrev"))
    mote = _texto(datos.get("commonName")) or _texto(datos.get("name"))
    lugar = _texto(datos.get("placeName"))
    if not corto or not mote:
        return None
    return {
        "idTeam": f"nhl-{corto}",
        "strTeam": mote if not lugar or mote.startswith(lugar) else f"{lugar} {mote}",
        "strTeamShort": corto,
        "logo": _texto(datos.get("logo")),
    }


def _juego_de_hockey(juego: dict[str, Any]) -> dict[str, Any] | None:
    casa, visita = juego.get("homeTeam") or {}, juego.get("awayTeam") or {}
    local, visitante = _equipo_de_hockey(casa), _equipo_de_hockey(visita)
    if not juego.get("id") or not juego.get("startTimeUTC") or not local or not visitante:
        return None
    return {
        "idEvent": f"nhl-{juego['id']}",
        "strTimestamp": str(juego["startTimeUTC"]),
        "strStatus": _estado_de_hockey(juego),
        **_lado("Home", local, casa.get("score")),
        **_lado("Away", visitante, visita.get("score")),
    }


async def _semana_de_hockey(cliente: httpx.AsyncClient, dia: date) -> list[dict[str, Any]]:
    datos = await _pedir(cliente, SERVICIOS["nhl"], f"{URL_HOCKEY}/schedule/{dia:%Y-%m-%d}")
    return _lista(datos.get("gameWeek")) if isinstance(datos, dict) else []


async def _hockey_del_dia(cliente: httpx.AsyncClient, dia: date) -> list[dict[str, Any]]:
    juegos = [
        _juego_de_hockey(j)
        for jornada in await _semana_de_hockey(cliente, dia)
        if jornada.get("date") == f"{dia:%Y-%m-%d}"
        for j in _lista(jornada.get("games"))
    ]
    return [j for j in juegos if j is not None]


async def _equipos_de_hockey(cliente: httpx.AsyncClient) -> list[dict[str, Any]]:
    datos = await _pedir(cliente, f"{SERVICIOS['nhl']} (equipos)", f"{URL_HOCKEY}/standings/now")
    equipos = []
    for fila in _lista(datos.get("standings")) if isinstance(datos, dict) else []:
        nombre, corto = _texto(fila.get("teamName")), _texto(fila.get("teamAbbrev"))
        if not nombre or not corto:
            continue
        equipos.append(
            {
                "idTeam": f"nhl-{corto}",
                "strTeam": nombre,
                "strTeamShort": corto,
                "logo": _texto(fila.get("teamLogo")),
            }
        )
    return equipos


def _sesiones_de_formula(carrera: dict[str, Any]) -> list[dict[str, Any]]:
    nombre = _texto(carrera.get("raceName"))
    ronda = f"f1-{_texto(carrera.get('season'))}-{_texto(carrera.get('round'))}"
    if not nombre or not carrera.get("date"):
        return []
    sesiones = [("carrera", nombre, carrera)]
    for campo, titulo in _SESIONES_DE_FORMULA:
        if isinstance(carrera.get(campo), dict):
            sesiones.append((campo.lower(), f"{nombre} {titulo}", carrera[campo]))
    eventos = []
    for clave, titulo, datos in sesiones:
        fecha, hora = _texto(datos.get("date")), _texto(datos.get("time")).rstrip("Z")
        if fecha:
            eventos.append(
                {
                    "idEvent": f"{ronda}-{clave}",
                    "strEvent": titulo,
                    "dateEvent": fecha,
                    "strTime": hora,
                    "strTimestamp": f"{fecha}T{hora}" if hora else "",
                    "strStatus": "NS",
                }
            )
    return eventos


async def _formula_del_dia(cliente: httpx.AsyncClient, dia: date) -> list[dict[str, Any]]:
    datos = await _pedir(
        cliente, SERVICIOS["f1"], f"{URL_FORMULA}/{dia.year}.json", SEGUNDOS_TEMPORADA, limit="100"
    )
    tabla = datos.get("MRData", {}).get("RaceTable", {}) if isinstance(datos, dict) else {}
    cercanos = {f"{dia:%Y-%m-%d}", f"{date.fromordinal(dia.toordinal() + 1):%Y-%m-%d}"}
    return [
        sesion
        for carrera in _lista(tabla.get("Races"))
        for sesion in _sesiones_de_formula(carrera)
        if sesion["dateEvent"] in cercanos
    ]


async def eventos_del_dia(cliente: httpx.AsyncClient, liga: str, dia: date) -> list[dict[str, Any]]:
    if liga in _LIGAS_DE_BEISBOL:
        return await _beisbol_del_dia(cliente, liga, dia)
    if liga == "nhl":
        return await _hockey_del_dia(cliente, dia)
    if liga == "f1":
        return await _formula_del_dia(cliente, dia)
    return []


async def equipos_de_liga(cliente: httpx.AsyncClient, liga: str) -> list[dict[str, Any]]:
    if liga in _LIGAS_DE_BEISBOL:
        return await _equipos_de_beisbol(cliente, liga)
    if liga == "nhl":
        return await _equipos_de_hockey(cliente)
    return []
