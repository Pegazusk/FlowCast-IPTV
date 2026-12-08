import asyncio
import hashlib
import logging
import math
import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from difflib import SequenceMatcher
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo

import httpx2 as httpx

from app.services import apisports, cache, fuentes_abiertas, sportsdb

ZONA = ZoneInfo("America/Mexico_City")
SEGUNDOS_CALENDARIO = 30 * 60
SEGUNDOS_CALENDARIO_VACIO = 3 * 3600
SEGUNDOS_EN_JUEGO = 120
SEGUNDOS_EN_JUEGO_ABIERTA = 60
SEGUNDOS_AL_DIA = 300
SEGUNDOS_REINTENTO = 60
SEGUNDOS_INTERES = 600
SEGUNDOS_MIRANDO = 90
SEGUNDOS_VIGILANCIA = 300
SEGUNDOS_FRESCO = 5 * 3600
SEGUNDOS_EQUIPOS = 24 * 3600
SEGUNDOS_EQUIPOS_INCOMPLETOS = 3600
SEGUNDOS_ENTRE_AVISOS = 3600
HORAS_TERMINADOS = 6
ESPERA_PRIMERA_VEZ = 5.0
TOPE_SIN_PAGO = 3
TRABAJOS_PARA_AVISAR = 10
MINIMO_EQUIPOS = 12

registro = logging.getLogger("flowcast.deportes")


@dataclass(frozen=True)
class Liga:
    clave: str
    nombre: str
    deporte: str
    fuente: str
    nombre_fuente: str
    tipo: str = "partido"
    dias: int = 1
    palabras: tuple[str, ...] = ()
    jornadas: bool = False
    solo_rivales: bool = False
    canales_propios: bool = False
    selecciones: bool = False
    resto: bool = False


DEPORTES = {
    "futbol": "Fútbol",
    "beisbol": "Béisbol",
    "americano": "Fútbol americano",
    "basquet": "Básquetbol",
    "hockey": "Hockey",
    "tenis": "Tenis",
    "golf": "Golf",
    "combate": "Box y MMA",
    "lucha": "Lucha libre",
    "motor": "Automovilismo",
    "otros": "Otros",
}

PALABRAS_GUIA = {
    "combate": re.compile(r"(?i)\bbox\b|boxeo|boxing|\bufc\b|\bmma\b"),
    "lucha": re.compile(r"(?i)lucha libre|\baaa\b|\bcmll\b|\bwwe\b|\baew\b|\bwrestling\b"),
}
_PALABRAS_SUELTAS = {
    "airways",
    "grand",
    "prix",
    "presented",
    "fight",
    "night",
    "championship",
    "world",
    "tour",
    "open",
    "series",
    "event",
    "card",
    "main",
    "round",
    "finals",
    "by",
    "the",
}

LIGAS = [
    Liga("mex.1", "Liga MX", "futbol", "4350", "Mexican Liga MX", jornadas=True),
    Liga("mex.w.1", "Liga MX Femenil", "futbol", "5206", "Mexican Liga Femenil", jornadas=True),
    Liga(
        "mex.2",
        "Liga de Expansión MX",
        "futbol",
        "4654",
        "Mexican Liga de Expansión MX",
        jornadas=True,
    ),
    Liga(
        "concacaf.champions",
        "Concacaf Champions Cup",
        "futbol",
        "4721",
        "CONCACAF Champions Cup",
        jornadas=True,
    ),
    Liga(
        "uefa.champions",
        "Champions League",
        "futbol",
        "4480",
        "UEFA Champions League",
        jornadas=True,
    ),
    Liga("uefa.europa", "Europa League", "futbol", "4481", "UEFA Europa League", jornadas=True),
    Liga(
        "uefa.europa.conf",
        "Conference League",
        "futbol",
        "5071",
        "UEFA Conference League",
        jornadas=True,
    ),
    Liga("eng.1", "Premier League", "futbol", "4328", "English Premier League", jornadas=True),
    Liga("esp.1", "LaLiga", "futbol", "4335", "Spanish La Liga", jornadas=True),
    Liga("ita.1", "Serie A", "futbol", "4332", "Italian Serie A", jornadas=True),
    Liga("ger.1", "Bundesliga", "futbol", "4331", "German Bundesliga", jornadas=True),
    Liga("fra.1", "Ligue 1", "futbol", "4334", "French Ligue 1", jornadas=True),
    Liga("usa.1", "MLS", "futbol", "4346", "American Major League Soccer", jornadas=True),
    Liga(
        "conmebol.libertadores",
        "Copa Libertadores",
        "futbol",
        "4501",
        "Copa Libertadores",
        jornadas=True,
    ),
    Liga(
        "arg.1",
        "Liga Profesional Argentina",
        "futbol",
        "4406",
        "Argentinian Primera Division",
        jornadas=True,
    ),
    Liga(
        "fifa.friendly",
        "Amistosos internacionales",
        "futbol",
        "4562",
        "International Friendlies",
        selecciones=True,
    ),
    Liga(
        "fifa.world", "Mundial", "futbol", "4429", "FIFA World Cup", jornadas=True, selecciones=True
    ),
    Liga(
        "fifa.u17",
        "Mundial Sub-17",
        "futbol",
        "5416",
        "FIFA U-17 World Cup",
        jornadas=True,
        selecciones=True,
    ),
    Liga(
        "concacaf.nations",
        "Concacaf Nations League",
        "futbol",
        "5280",
        "CONCACAF Nations League",
        jornadas=True,
        selecciones=True,
    ),
    Liga(
        "concacaf.gold",
        "Copa Oro",
        "futbol",
        "4873",
        "CONCACAF Gold Cup",
        jornadas=True,
        selecciones=True,
    ),
    Liga(
        "conmebol.america",
        "Copa América",
        "futbol",
        "4499",
        "Copa America",
        jornadas=True,
        selecciones=True,
    ),
    Liga(
        "uefa.nations",
        "UEFA Nations League",
        "futbol",
        "4490",
        "UEFA Nations League",
        jornadas=True,
        selecciones=True,
    ),
    Liga("mlb", "MLB", "beisbol", "4424", "MLB"),
    Liga("lmp", "Liga Mexicana del Pacífico", "beisbol", "5109", "Mexican Pacific League"),
    Liga("lmb", "Liga Mexicana de Béisbol", "beisbol", "5064", "Liga Mexicana de Béisbol"),
    Liga("nfl", "NFL", "americano", "4391", "NFL", jornadas=True),
    Liga("nba", "NBA", "basquet", "4387", "NBA"),
    Liga("lnbp", "LNBP", "basquet", "5119", "Mexican LNBP"),
    Liga("nhl", "NHL", "hockey", "4380", "NHL"),
    Liga(
        "f1",
        "Fórmula 1",
        "motor",
        "4370",
        "Formula 1",
        "evento",
        1,
        ("f1", "formula 1", "gran premio", "grand prix"),
    ),
    Liga(
        "motogp",
        "MotoGP",
        "motor",
        "4407",
        "MotoGP",
        "evento",
        1,
        ("motogp", "moto gp"),
        canales_propios=True,
    ),
    Liga(
        "nascar",
        "NASCAR",
        "motor",
        "4393",
        "NASCAR Cup Series",
        "evento",
        1,
        ("nascar",),
        canales_propios=True,
    ),
    Liga(
        "indycar",
        "IndyCar",
        "motor",
        "4373",
        "IndyCar Series",
        "evento",
        1,
        ("indycar", "indy car", "indy"),
        canales_propios=True,
    ),
    Liga(
        "fe",
        "Fórmula E",
        "motor",
        "4371",
        "Formula E",
        "evento",
        1,
        ("formula e", "eprix", "e prix"),
        canales_propios=True,
    ),
    Liga("ufc", "UFC", "combate", "4443", "UFC", "evento", 1, ("ufc",)),
    Liga(
        "box",
        "Box",
        "combate",
        "4445",
        "Boxing",
        "evento",
        1,
        ("box", "boxeo", "boxing"),
        solo_rivales=True,
    ),
    Liga("wwe", "WWE", "lucha", "4444", "WWE", "evento", 1, ("wwe",), canales_propios=True),
    Liga(
        "aaa",
        "Lucha Libre AAA",
        "lucha",
        "4593",
        "AAA",
        "evento",
        1,
        ("aaa",),
        canales_propios=True,
    ),
    Liga("atp", "ATP", "tenis", "4464", "ATP World Tour", "evento", 1, ("atp", "tenis", "tennis")),
    Liga("wta", "WTA", "tenis", "4517", "WTA Tour", "evento", 1, ("wta", "tenis", "tennis")),
    Liga("pga", "PGA Tour", "golf", "4425", "PGA Tour", "evento", 4, ("pga", "golf")),
]

LIGAS_POR_CLAVE = {liga.clave: liga for liga in LIGAS}
RESTO = [
    Liga(f"{deporte}.resto", DEPORTES[deporte], deporte, f"resto-{deporte}", "", resto=True)
    for deporte in ("futbol", "basquet", "americano", "beisbol")
]

_DEPORTE_DE_CATEGORIA = [
    (re.compile(r"(?i)mlb|\blmp\b|\blmb\b|lidom|beisbol|béisbol|baseball"), "beisbol"),
    (re.compile(r"(?i)nba|\blnbp\b|ncaab|basket|b[aá]?squet"), "basquet"),
    (re.compile(r"(?i)nfl|ncaa|americano"), "americano"),
    (re.compile(r"(?i)hockey|nhl"), "hockey"),
    (re.compile(r"(?i)tenis|tennis"), "tenis"),
    (re.compile(r"(?i)golf|pga"), "golf"),
    (re.compile(r"(?i)mma|ufc|box"), "combate"),
    (re.compile(r"(?i)lucha|wwe|cmll|\baaa\b|\baew\b|wrestling"), "lucha"),
    (re.compile(r"(?i)racing|f1|motor|nascar|indycar|moto ?gp"), "motor"),
    (
        re.compile(
            r"(?i)futbol|fútbol|soccer|liga|uefa|concacaf|champions|premier|bundesliga|ligue|copa"
        ),
        "futbol",
    ),
]
_CATEGORIA_DEPORTIVA = re.compile(r"(?i)\bppv\b|deport|sport")
_COLEGIAL = re.compile(r"(?i)\bncaa")
_ESCUELAS = re.compile(r"(?i)\b(?:university|college|conference)\b")
_SEPARADOR_VS = re.compile(r"\s+(?:vs\.?|v\.|@)\s+", re.IGNORECASE)
_CORTES = re.compile(r"\s*(?:\|+|=|\[|\s-\s|\s/\s|\s{2,})\s*")
_HORA = re.compile(r"(?i)\b\d{1,2}:\d{2}\s*(?:am|pm)?\b")
_FECHA = re.compile(r"\b(\d{1,2})/(\d{1,2})\b")
_ETIQUETA = re.compile(r"(?i)^.*\bcdmx\.\s+(?:[^.]{2,40}\.\s+)?")
_VISITA = re.compile(r"(?i)/\s*(.+?)\s+en\s+(.+?)\s+-\s+\d{1,2}:\d{2}")
_ROTULO = re.compile(r"(?i):\s+|\ben espa[nñ]?ol\s*-\s*")
_HORARIO = re.compile(r"(?i)\b(\d{1,2}):(\d{2})\s+cdmx\.\s+(?:([^.]{2,40})\.\s+)?")
_TEMPORADA = re.compile(r"\s+(?:19|20)\d{2}(?:[/-]\d{2,4})?$")
_SIGLAS = {
    "fifa",
    "uefa",
    "afc",
    "caf",
    "mx",
    "nfl",
    "nba",
    "wnba",
    "nhl",
    "mlb",
    "lmp",
    "lmb",
    "lnbp",
    "mls",
    "ncaa",
    "fa",
    "efl",
    "usa",
    "ufc",
    "wwe",
    "aaa",
    "cmll",
    "aew",
    "atp",
    "wta",
    "pga",
    "g",
}
_RUIDO = re.compile(r"(?i)\(.*?\)|\ben espa[nñ]ol\b|\*|\bhd\b|\bfhd\b|ᵁᴴᴰ")
_FEMENIL = re.compile(r"(?i)\bfem(?:enil|enin[oa])?\b|\bwomen'?s?\b")
_FEMENINA = re.compile(r"(?i)\bwom[ae]n|femen|f[eé]minin|frauen|damen|\bw\b")
_SUFIJO_FEMENIL = re.compile(r"(?i)\s+(?:w|women|fem|femenil|femenino|femenina)$")
_CATEGORIA = re.compile(r"(?i)\s+(?:(?:u|sub)[- ]?(\d{2})|(b|ii|iii|reserves?|youth))$")
_TOLERANCIA = timedelta(hours=2)
_PALABRAS_VACIAS = {"fc", "cf", "sc", "ac", "club", "de", "the", "cd", "ca", "afc", "sk"}
_PREFERIDOS = re.compile(r"(?i)espa|mexico|\bmx\b|deportes|tudn|vix|claro|azteca|televisa|aym")
_LETRAS = str.maketrans(
    {"ł": "l", "Ł": "L", "ø": "o", "Ø": "O", "đ": "d", "Đ": "D", "ı": "i", "ß": "ss", "æ": "ae"}
)


@dataclass
class Equipo:
    id: str
    nombre: str
    corto: str
    abreviatura: str
    apodo: str
    logo: str | None
    marcador: str | None = None
    alias: tuple[str, ...] = ()


@dataclass
class Evento:
    id: str
    liga: Liga
    inicio: datetime
    estado: str
    detalle: str
    local: Equipo | None
    visitante: Equipo | None
    nombre: str | None = None
    logo: str | None = None
    competidores: tuple[str, ...] = ()
    fase: str = ""
    consultado: float | None = None
    competencia: str = ""


@dataclass
class CanalPartido:
    canal: Any
    deporte: str
    local: str
    visitante: str
    femenil: bool
    de_hoy: bool = True
    inicio: datetime | None = None
    liga: str = ""
    liga_clave: str | None = None


@dataclass
class Partido:
    id: str
    deporte: str
    liga: str
    estado: str
    detalle: str
    inicio: datetime | None
    local: Equipo | None
    visitante: Equipo | None
    canales: list[Any] = field(default_factory=list)
    favorito: bool = False
    liga_clave: str | None = None
    nombre: str | None = None
    logo: str | None = None
    competidores: tuple[str, ...] = ()
    fin: datetime | None = None

    @property
    def tipo(self) -> str:
        return "partido" if self.local is not None and self.visitante is not None else "evento"


@lru_cache(maxsize=16384)
def normalizar(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", (texto or "").translate(_LETRAS))
    texto = "".join(c for c in texto if not unicodedata.combining(c)).lower()
    texto = re.sub(r"[^a-z0-9 ]+", " ", texto)
    return " ".join(p for p in texto.split() if p not in _PALABRAS_VACIAS)


def es_categoria_deportiva(nombre: str) -> bool:
    return bool(_CATEGORIA_DEPORTIVA.search(nombre or ""))


def deporte_de_categoria(nombre: str) -> str:
    for patron, deporte in _DEPORTE_DE_CATEGORIA:
        if patron.search(nombre or ""):
            return deporte
    return "otros"


def _limpiar_equipo(texto: str) -> str:
    texto = _RUIDO.sub(" ", texto)
    texto = re.sub(r"[^\w\s.&'-]", " ", texto)
    texto = re.sub(r"\s+\d+$", "", texto.strip())
    return re.sub(r"\s+", " ", texto).strip(" .-:")


def fecha_del_canal(nombre: str, hoy: date) -> date | None:
    for a, b in _FECHA.findall(nombre):
        for mes, dia in ((int(a), int(b)), (int(b), int(a))):
            try:
                fecha = date(hoy.year, mes, dia)
            except ValueError:
                continue
            if fecha in (hoy, hoy - timedelta(days=1)):
                return fecha
    return None


def _fecha_valida(nombre: str, hoy: date) -> bool:
    fechas = _FECHA.findall(nombre)
    if not fechas:
        return True
    aceptables = {hoy, hoy - timedelta(days=1)}
    for a, b in fechas:
        for mes, dia in ((int(a), int(b)), (int(b), int(a))):
            try:
                if date(hoy.year, mes, dia) in aceptables:
                    return True
            except ValueError:
                continue
    return False


def leer_canal(nombre: str, hoy: date) -> tuple[str, str] | None:
    if not _fecha_valida(nombre, hoy):
        return None
    partes = _SEPARADOR_VS.split(nombre, maxsplit=1)
    if len(partes) == 2:
        izquierda = _CORTES.split(partes[0].strip())[-1]
        horas = list(_HORA.finditer(izquierda))
        if horas:
            izquierda = izquierda[horas[-1].end() :]
        izquierda = _ROTULO.split(_ETIQUETA.sub("", izquierda))[-1]
        derecha = _CORTES.split(partes[1].strip())[0]
        derecha = _HORA.split(derecha)[0]
    else:
        visita = _VISITA.search(nombre)
        if visita is None:
            return None
        izquierda, derecha = visita.group(1), visita.group(2)
    local, visitante = _limpiar_equipo(izquierda), _limpiar_equipo(derecha)
    if len(normalizar(local)) < 2 or len(normalizar(visitante)) < 2:
        return None
    return local, visitante


def _compacto(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", (texto or "").translate(_LETRAS))
    return re.sub(
        r"[^a-z0-9]+", "", "".join(c for c in texto if not unicodedata.combining(c)).lower()
    )


_LIGAS_POR_NOMBRE = {
    _compacto(nombre): liga
    for liga in reversed(LIGAS)
    for nombre in (liga.clave, liga.nombre_fuente, liga.nombre)
}


def horario_del_canal(nombre: str, hoy: date) -> tuple[datetime | None, str]:
    hallado = _HORARIO.search(nombre)
    dia = fecha_del_canal(nombre, hoy)
    if hallado is None or dia is None:
        return None, ""
    hora, minuto = int(hallado.group(1)), int(hallado.group(2))
    if hora > 23 or minuto > 59:
        return None, ""
    inicio = datetime(dia.year, dia.month, dia.day, hora, minuto, tzinfo=ZONA)
    return inicio.astimezone(UTC), (hallado.group(3) or "").strip()


def _liga_de_etiqueta(etiqueta: str, femenil: bool) -> Liga | None:
    liga = _LIGAS_POR_NOMBRE.get(_compacto(_TEMPORADA.sub("", etiqueta)))
    if liga is not None and liga.clave == "mex.1" and femenil:
        return LIGAS_POR_CLAVE["mex.w.1"]
    return liga


def _titulo_de_etiqueta(etiqueta: str) -> str:
    return " ".join(
        parte if parte.lower() in _SIGLAS or any(c.isdigit() for c in parte) else parte.capitalize()
        for parte in etiqueta.split()
    )


def _alias(equipo: Equipo) -> set[str]:
    nombres = {equipo.nombre, equipo.corto, equipo.apodo, *equipo.alias}
    return {n for n in (normalizar(x) for x in nombres) if n}


def _perdio_letras(corto: str, completo: str) -> bool:
    faltan = len(completo) - len(corto)
    if len(corto) < 4 or not 0 < faltan <= max(1, len(completo) // 4):
        return False
    resto = iter(completo)
    return all(letra in resto for letra in corto)


def _por_siglas(lado: str, alias: str) -> bool:
    cortas, largas = lado.split(), alias.split()
    sobran = len(largas) - len(cortas)
    for lugar, sigla in enumerate(cortas):
        if sobran < 1 or len(sigla) != sobran + 1:
            continue
        fin = len(largas) - (len(cortas) - lugar - 1)
        if cortas[:lugar] != largas[:lugar] or cortas[lugar + 1 :] != largas[fin:]:
            continue
        if "".join(palabra[0] for palabra in largas[lugar:fin]) == sigla:
            return True
    return False


def parecido(texto: str, equipo: Equipo) -> float:
    lado = normalizar(texto)
    if not lado:
        return 0.0
    if lado == normalizar(equipo.abreviatura):
        return 1.0
    mejor = 0.0
    compacto = lado.replace(" ", "")
    for alias in _alias(equipo):
        if lado == alias:
            return 1.0
        if len(alias) >= 4 and (alias in lado or lado in alias):
            mejor = max(mejor, 0.9)
            continue
        if _perdio_letras(compacto, alias.replace(" ", "")) or _por_siglas(lado, alias):
            mejor = max(mejor, 0.85)
        if alias[:2] != lado[:2] and alias.split()[-1][:3] != lado.split()[-1][:3]:
            continue
        mejor = max(mejor, SequenceMatcher(None, compacto, alias.replace(" ", "")).ratio())
    return mejor


def _parecido_de_rivales(canal: CanalPartido, evento: Evento) -> float:
    if evento.local is None or evento.visitante is None:
        return 0.0
    directo = min(parecido(canal.local, evento.local), parecido(canal.visitante, evento.visitante))
    cruzado = min(parecido(canal.local, evento.visitante), parecido(canal.visitante, evento.local))
    return max(directo, cruzado)


def corresponde(canal: CanalPartido, evento: Evento) -> bool:
    if evento.liga.deporte == "futbol" and canal.femenil != (evento.liga.clave == "mex.w.1"):
        return False
    return _parecido_de_rivales(canal, evento) >= 0.8


def _categoria(nombre: str) -> str:
    hallada = _CATEGORIA.search(_SUFIJO_FEMENIL.sub("", nombre.strip()))
    if hallada is None:
        return ""
    return hallada.group(1) or hallada.group(2).lower()


class _IndiceDelResto:
    def __init__(self, resto: list[Evento]) -> None:
        self.eventos: dict[str, list[Evento]] = {}
        for evento in resto:
            if evento.local is None or evento.visitante is None:
                continue
            palabras = {
                palabra
                for equipo in (evento.local, evento.visitante)
                for alias in _alias(equipo)
                for palabra in alias.split()
            }
            for palabra in palabras:
                self.eventos.setdefault(palabra, []).append(evento)
        self.largos: dict[int, list[str]] = {}
        for palabra in self.eventos:
            self.largos.setdefault(len(palabra), []).append(palabra)
        self.completas: dict[str, list[str]] = {}

    def _sin_perder(self, palabra: str) -> list[str]:
        if palabra not in self.completas:
            self.completas[palabra] = [
                completa
                for largo in range(len(palabra) + 1, len(palabra) + 4)
                for completa in self.largos.get(largo, ())
                if (completa[0] == palabra[0] or completa[-1] == palabra[-1])
                and _perdio_letras(palabra, completa)
            ]
        return self.completas[palabra]

    def candidatos(self, canal: CanalPartido, con_perdidas: bool) -> list[Evento]:
        hallados: dict[str, Evento] = {}
        for lado in (canal.local, canal.visitante):
            for palabra in normalizar(lado).split():
                for completa in self._sin_perder(palabra) if con_perdidas else (palabra,):
                    for evento in self.eventos.get(completa, ()):
                        hallados[evento.id] = evento
        return list(hallados.values())


def _parecido_al_resto(canal: CanalPartido, evento: Evento) -> float:
    if evento.local is None or evento.visitante is None:
        return 0.0
    if canal.deporte not in ("otros", evento.liga.deporte):
        return 0.0
    femenil = bool(_FEMENINA.search(f"{evento.competencia} {evento.local.nombre}"))
    if canal.femenil and not femenil:
        return 0.0
    if canal.inicio is not None and abs(evento.inicio - canal.inicio) > _TOLERANCIA:
        return 0.0
    del_canal = {_categoria(canal.local), _categoria(canal.visitante)}
    if del_canal != {_categoria(evento.local.nombre), _categoria(evento.visitante.nombre)}:
        return 0.0
    return _parecido_de_rivales(canal, evento) * (1.0 if canal.femenil == femenil else 0.97)


def _del_resto(canal: CanalPartido, indice: _IndiceDelResto) -> Evento | None:
    if not canal.de_hoy or not indice.eventos:
        return None
    for con_perdidas in (False, True):
        puntuados = [
            (_parecido_al_resto(canal, e), e) for e in indice.candidatos(canal, con_perdidas)
        ]
        mejor = max(puntuados, key=lambda par: par[0], default=(0.0, None))
        if mejor[0] >= 0.8:
            return mejor[1]
    return None


_SIN_EMPEZAR = {"", "NS", "TBD", "NOT STARTED", "TIME TO BE DEFINED"}
_FINALES = {
    "FT",
    "AET",
    "PEN",
    "AOT",
    "AP",
    "AWD",
    "AW",
    "WO",
    "MATCH FINISHED",
    "FINISHED",
    "FINAL",
}
_POSPUESTOS = {"PST", "POST", "POSTPONED"}
_CANCELADOS = {"CANC", "CANCELLED", "CANCELED", "ABD", "ABANDONED"}
_FASES = {
    "1H": "Primer tiempo",
    "HT": "Medio tiempo",
    "2H": "Segundo tiempo",
    "ET": "Tiempo extra",
    "OT": "Tiempo extra",
    "BT": "Descanso",
    "P": "Penales",
    "PT": "Penales",
    "SUSP": "Suspendido",
    "INT": "Interrumpido",
    "INTR": "Interrumpido",
}
_FASE_NUMERADA = re.compile(r"^(Q|P|IN|S)(\d{1,2})$")
_UNIDADES = {"Q": "º cuarto", "P": "º periodo", "IN": "ª entrada", "S": "º set"}
_RANGOS = {"programado": 0, "en_vivo": 1, "terminado": 2}
_DURACIONES = {
    "futbol": timedelta(hours=2),
    "americano": timedelta(hours=3, minutes=30),
    "beisbol": timedelta(hours=3, minutes=30),
    "basquet": timedelta(hours=2, minutes=45),
    "hockey": timedelta(hours=2, minutes=45),
    "combate": timedelta(hours=6),
    "lucha": timedelta(hours=4),
}
_DURACION_GENERAL = timedelta(hours=3)
_MARGEN = timedelta(minutes=90)
_ANTICIPO = timedelta(minutes=15)
_SESIONES_DE_MOTOR = (
    (re.compile(r"(?i)\s+sprint\s+(?:qualifying|shootout)$"), "Clasificación sprint"),
    (re.compile(r"(?i)\s+sprint(?:\s+race)?$"), "Sprint"),
    (re.compile(r"(?i)\s+qualifying$"), "Clasificación"),
    (re.compile(r"(?i)\s+(?:free\s+)?practice\s+(\d)$"), "Práctica"),
    (re.compile(r"(?i)\s+warm[ -]?up$"), "Calentamiento"),
    (re.compile(r"(?i)\s+race\s+(\d)$"), "Carrera"),
)
_APODOS = {
    "guadalajara": ("Chivas",),
    "monterrey": ("Rayados",),
    "america": ("Águilas",),
    "tijuana": ("Xolos",),
    "queretaro": ("Gallos Blancos", "Gallos"),
    "necaxa": ("Rayos",),
    "pachuca": ("Tuzos",),
    "juarez": ("Bravos",),
    "toluca": ("Diablos Rojos", "Diablos"),
    "cruz azul": ("La Máquina",),
}
_PAISES = {
    "algeria": ("Argelia",),
    "belgium": ("Bélgica",),
    "bosnia and herzegovina": ("Bosnia",),
    "bosnia herzegovina": ("Bosnia",),
    "brazil": ("Brasil",),
    "cameroon": ("Camerún",),
    "cape verde": ("Cabo Verde",),
    "croatia": ("Croacia",),
    "curacao": ("Curazao",),
    "czech republic": ("República Checa", "Chequia"),
    "czechia": ("República Checa", "Chequia"),
    "denmark": ("Dinamarca",),
    "dominican republic": ("República Dominicana",),
    "egypt": ("Egipto",),
    "england": ("Inglaterra",),
    "finland": ("Finlandia",),
    "france": ("Francia",),
    "germany": ("Alemania",),
    "greece": ("Grecia",),
    "hungary": ("Hungría",),
    "iceland": ("Islandia",),
    "iraq": ("Irak",),
    "ireland": ("Irlanda",),
    "italy": ("Italia",),
    "ivory coast": ("Costa de Marfil",),
    "japan": ("Japón",),
    "jordan": ("Jordania",),
    "korea republic": ("Corea del Sur", "Corea"),
    "morocco": ("Marruecos",),
    "netherlands": ("Países Bajos", "Holanda"),
    "new zealand": ("Nueva Zelanda",),
    "northern ireland": ("Irlanda del Norte",),
    "norway": ("Noruega",),
    "poland": ("Polonia",),
    "qatar": ("Catar",),
    "romania": ("Rumania",),
    "russia": ("Rusia",),
    "saudi arabia": ("Arabia Saudita",),
    "scotland": ("Escocia",),
    "slovakia": ("Eslovaquia",),
    "slovenia": ("Eslovenia",),
    "south africa": ("Sudáfrica",),
    "south korea": ("Corea del Sur", "Corea"),
    "spain": ("España",),
    "sweden": ("Suecia",),
    "switzerland": ("Suiza",),
    "trinidad and tobago": ("Trinidad y Tobago",),
    "tunisia": ("Túnez",),
    "turkey": ("Turquía",),
    "turkiye": ("Turquía",),
    "ukraine": ("Ucrania",),
    "united states": ("Estados Unidos", "EEUU"),
    "usa": ("Estados Unidos", "EEUU"),
    "wales": ("Gales",),
}
_PAISES_DE_LIGA = {
    "canada": "Canadá",
    "mexico": "México",
    "panama": "Panamá",
    "peru": "Perú",
    "usa": "Estados Unidos",
}
_CATEGORIA_DE_EDAD = re.compile(r"(?i)\s+(?:u|sub)[- ]?\d{2}$")
_MOTE = re.compile(r"(?i)^(.{4,}?)\s+del?\s+\S")
_SUFIJOS_DE_NOMBRE = {"jr", "sr", "ii", "iii", "iv"}
_LIMITES_DE_FASE = {
    "futbol": {"1H": 65, "HT": 85, "2H": 150, "ET": 190, "P": 210},
    "basquet": {"Q1": 50, "Q2": 90, "HT": 105, "Q3": 135, "Q4": 180},
    "americano": {"Q1": 70, "Q2": 125, "HT": 145, "Q3": 195, "Q4": 255},
    "hockey": {"P1": 60, "P2": 115, "P3": 175},
}
_PRIMERAS = (
    "mex.1",
    "nfl",
    "nba",
    "uefa.champions",
    "mlb",
    "mex.w.1",
    "eng.1",
    "esp.1",
    "nhl",
    "concacaf.champions",
    "lmp",
    "ufc",
    "box",
    "f1",
    "wwe",
)
_ORDEN_DE_CONSULTA = sorted(
    LIGAS,
    key=lambda liga: _PRIMERAS.index(liga.clave) if liga.clave in _PRIMERAS else len(_PRIMERAS),
)


@dataclass(frozen=True)
class _Trabajo:
    liga: Liga
    tipo: str
    dia: date | None = None
    ronda: tuple[str, str] | None = None
    evento: str | None = None

    @property
    def clave(self) -> tuple[Any, ...]:
        return (self.tipo, self.dia, self.ronda, self.evento)


@dataclass
class _Calendario:
    eventos: list[Evento] = field(default_factory=list)
    crudos: dict[str, dict[str, Any]] = field(default_factory=dict)
    dias: dict[date, tuple[float, list[dict[str, Any]]]] = field(default_factory=dict)
    extremos: tuple[float, list[dict[str, Any]]] | None = None
    rondas: dict[tuple[str, str], float] = field(default_factory=dict)
    frescos: dict[str, tuple[float, dict[str, Any]]] = field(default_factory=dict)
    reintentos: dict[tuple[Any, ...], float] = field(default_factory=dict)
    temporada: str | None = None


_calendarios: dict[str, _Calendario] = {}
_conocidos: dict[str, Equipo] = {}
_vistos: dict[str, dict[str, Equipo]] = {}
_seguidos: dict[str, float] = {}
_equipos_pedidos: set[str] = set()
_trabajador: asyncio.Task | None = None
_ultimo_interes = 0.0
_ultimo_aviso = 0.0
_arrancado = False


def olvidar() -> None:
    global _trabajador, _ultimo_interes, _ultimo_aviso, _arrancado
    fuentes_abiertas.reiniciar()
    apisports.reiniciar()
    _calendarios.clear()
    _conocidos.clear()
    _vistos.clear()
    _seguidos.clear()
    _equipos_pedidos.clear()
    _trabajador = None
    _ultimo_interes = 0.0
    _ultimo_aviso = 0.0
    _arrancado = False


def _estado_de(datos: dict[str, Any]) -> tuple[str, str]:
    if str(datos.get("strPostponed") or "").strip().lower() == "yes":
        return "terminado", "Pospuesto"
    codigo = str(datos.get("strStatus") or "").strip().upper()
    if codigo in _SIN_EMPEZAR:
        return "programado", ""
    if codigo in _FINALES:
        return "terminado", "Final"
    if codigo in _POSPUESTOS:
        return "terminado", "Pospuesto"
    if codigo in _CANCELADOS:
        return "terminado", "Cancelado"
    numerada = _FASE_NUMERADA.match(codigo)
    if numerada:
        return "en_vivo", f"{int(numerada.group(2))}{_UNIDADES[numerada.group(1)]}"
    return "en_vivo", _FASES.get(codigo, "En juego")


def _imagen(valor: Any) -> str | None:
    texto = str(valor or "").strip()
    return f"{texto}/small" if texto.startswith("http") else None


def _sin_hora(datos: dict[str, Any]) -> bool:
    fecha = str(datos.get("dateEvent") or "").strip()
    hora = str(datos.get("strTime") or "").strip()
    del_lugar = str(datos.get("dateEventLocal") or "").strip()
    return bool(fecha) and hora in ("", "00:00:00") and del_lugar in ("", fecha)


def _momento(datos: dict[str, Any], general: bool) -> datetime | None:
    fecha = str(datos.get("dateEvent") or "").strip()
    hora = str(datos.get("strTime") or "").strip()
    marca = str(datos.get("strTimestamp") or "").strip()
    try:
        if general and _sin_hora(datos):
            dia = date.fromisoformat(fecha)
            return datetime(dia.year, dia.month, dia.day, 12, tzinfo=ZONA).astimezone(UTC)
        texto = marca or (f"{fecha}T{hora or '00:00:00'}" if fecha else "")
        momento = datetime.fromisoformat(texto.replace(" ", "T"))
    except ValueError:
        return None
    return momento if momento.tzinfo else momento.replace(tzinfo=UTC)


def _apodos(nombre: str, liga: Liga) -> tuple[str, ...]:
    if liga.selecciones:
        return _PAISES.get(normalizar(_CATEGORIA_DE_EDAD.sub("", nombre)), ())
    if liga.deporte in ("beisbol", "basquet"):
        mote = _MOTE.match(nombre)
        return (mote.group(1),) if mote else ()
    if not liga.clave.startswith("mex."):
        return ()
    normal = f" {normalizar(nombre)} "
    for clave, apodos in _APODOS.items():
        if f" {clave} " in normal:
            return apodos
    return ()


def _recordar(liga: Liga, equipo: Equipo) -> None:
    if equipo.id:
        _vistos.setdefault(liga.clave, {})[equipo.id] = equipo


def _equipo_de_evento(datos: dict[str, Any], lado: str, liga: Liga, con_marcador: bool) -> Equipo:
    identificador = str(datos.get(f"id{lado}Team") or "")
    nombre = str(datos.get(f"str{lado}Team") or "").strip()
    conocido = _conocidos.get(identificador)
    if conocido is not None:
        equipo = replace(conocido, nombre=nombre or conocido.nombre)
    else:
        alias = _apodos(nombre, liga) + tuple(datos.get(f"alias{lado}") or ())
        equipo = Equipo(identificador, nombre, "", "", "", None, alias=alias)
    logo = datos.get(f"logo{lado}") or _imagen(datos.get(f"str{lado}TeamBadge"))
    equipo = replace(equipo, logo=logo or equipo.logo)
    if not liga.resto:
        _recordar(liga, equipo)
    puntos = datos.get(f"int{lado}Score")
    if con_marcador and puntos not in (None, ""):
        return replace(equipo, marcador=str(puntos))
    return equipo


def _sesion_de_motor(nombre: str) -> tuple[str, str]:
    for patron, sesion in _SESIONES_DE_MOTOR:
        hallado = patron.search(nombre)
        if hallado:
            numero = f" {hallado.group(1)}" if hallado.groups() else ""
            return nombre[: hallado.start()].strip(), f"{sesion}{numero}"
    return nombre, "Carrera"


def _titulo_y_competidores(texto: str, deporte: str) -> tuple[str, tuple[str, ...]]:
    partes = re.split(r"(?i)\s+vs\.?\s+", texto, maxsplit=1)
    if len(partes) != 2:
        return texto, ()
    izquierda, derecha = partes[0].strip(), partes[1].strip()
    corte = re.match(r"^(.*\d)[:\s]+(\D+)$", izquierda) if deporte == "combate" else None
    if corte:
        titulo, primero = corte.group(1), corte.group(2)
    else:
        titulo, _, primero = izquierda.rpartition(" ")
    titulo, primero = titulo.strip(" :-"), primero.strip()
    if not titulo or not primero or not derecha:
        return texto, ()
    return titulo, (primero, derecha)


def _rivales(texto: str) -> tuple[str, ...]:
    partes = [parte.strip() for parte in re.split(r"(?i)\s+vs\.?\s+", texto, maxsplit=1)]
    return tuple(partes) if len(partes) == 2 and all(partes) else ()


def _evento_general(
    datos: dict[str, Any],
    liga: Liga,
    identificador: str,
    inicio: datetime,
    estado: str,
    detalle: str,
) -> Evento | None:
    nombre = str(datos.get("strEvent") or "").strip()
    if not nombre:
        return None
    if nombre[0].islower():
        nombre = f"{liga.nombre_fuente} {nombre}"
    competidores: tuple[str, ...] = ()
    if liga.deporte == "motor":
        nombre, sesion = _sesion_de_motor(nombre)
        detalle = f"{sesion} · {detalle}" if estado == "terminado" else sesion
    elif liga.solo_rivales:
        competidores = _rivales(nombre)
    else:
        nombre, competidores = _titulo_y_competidores(nombre, liga.deporte)
    return Evento(
        id=identificador,
        liga=liga,
        inicio=inicio,
        estado=estado,
        detalle=detalle,
        local=None,
        visitante=None,
        nombre=nombre,
        logo=_imagen(datos.get("strLeagueBadge")),
        competidores=competidores,
    )


def _competencia(datos: dict[str, Any]) -> str:
    nombre = str(datos.get("strLeague") or "").strip()
    pais = str(datos.get("strCountry") or "").replace("-", " ").strip()
    if not nombre or not pais or pais == "World":
        return nombre
    clave = normalizar(pais)
    return f"{nombre} ({_PAISES_DE_LIGA.get(clave) or _PAISES.get(clave, (pais,))[0]})"


def _evento_de(datos: dict[str, Any], liga: Liga) -> Evento | None:
    identificador = str(datos.get("idEvent") or "")
    if not identificador or str(datos.get("idLeague") or "") != liga.fuente:
        return None
    general = liga.tipo != "partido"
    inicio = _momento(datos, general)
    if inicio is None:
        return None
    estado, detalle = _estado_de(datos)
    if general:
        if estado == "programado" and liga.dias == 1 and _sin_hora(datos):
            estado = "sin_datos"
        return _evento_general(datos, liga, identificador, inicio, estado, detalle)
    if not datos.get("strHomeTeam") or not datos.get("strAwayTeam"):
        return None
    con_marcador = estado != "programado"
    return Evento(
        id=identificador,
        liga=liga,
        inicio=inicio,
        estado=estado,
        detalle=detalle,
        local=_equipo_de_evento(datos, "Home", liga, con_marcador),
        visitante=_equipo_de_evento(datos, "Away", liga, con_marcador),
        fase=str(datos.get("strStatus") or "").strip().upper(),
        consultado=datos.get("consultado"),
        competencia=_competencia(datos) if liga.resto else "",
    )


def _duracion(evento: Evento) -> timedelta:
    if evento.local is None and evento.liga.dias > 1:
        return timedelta(days=evento.liga.dias - 1, hours=10)
    return _DURACIONES.get(evento.liga.deporte, _DURACION_GENERAL)


def _sin_marcador(equipo: Equipo | None) -> Equipo | None:
    return replace(equipo, marcador=None) if equipo is not None else None


def _al_dia(evento: Evento) -> bool:
    consultado = evento.consultado
    return consultado is not None and time.monotonic() - consultado <= SEGUNDOS_AL_DIA


def _al_momento(evento: Evento, ahora: datetime) -> Evento:
    if evento.estado in ("terminado", "sin_datos"):
        return evento
    transcurrido = ahora - evento.inicio
    duracion = _duracion(evento)
    if evento.estado == "en_vivo":
        if transcurrido < -_ANTICIPO:
            detalle = evento.detalle if evento.liga.deporte == "motor" else ""
            return replace(evento, estado="programado", detalle=detalle)
        if transcurrido <= duracion + _MARGEN:
            limite = _LIMITES_DE_FASE.get(evento.liga.deporte, {}).get(evento.fase)
            if limite is None or _al_dia(evento) or transcurrido <= timedelta(minutes=limite):
                return evento
            return replace(
                evento,
                detalle="En juego",
                local=_sin_marcador(evento.local),
                visitante=_sin_marcador(evento.visitante),
            )
    elif transcurrido < timedelta(0):
        return evento
    elif transcurrido <= duracion:
        supuesto = "En juego" if evento.local is not None else "En curso"
        return replace(evento, estado="en_vivo", detalle=evento.detalle or supuesto)
    return replace(
        evento,
        estado="terminado",
        detalle="Final",
        local=_sin_marcador(evento.local),
        visitante=_sin_marcador(evento.visitante),
    )


def _en_juego(evento: Evento, ahora: datetime) -> bool:
    if evento.estado in ("terminado", "sin_datos"):
        return False
    if evento.local is None and evento.liga.dias > 1:
        return False
    return timedelta(0) <= ahora - evento.inicio <= _duracion(evento) + _MARGEN


def _dias_a_consultar(ahora: datetime) -> list[date]:
    hoy = ahora.astimezone(ZONA).date()
    return [hoy, hoy + timedelta(days=1)]


def _mas_avanzado(anterior: dict[str, Any] | None, fresco: dict[str, Any]) -> dict[str, Any]:
    if anterior is None:
        return fresco
    if _RANGOS[_estado_de(anterior)[0]] > _RANGOS[_estado_de(fresco)[0]]:
        return anterior
    return fresco


def _convertir(crudos: dict[str, dict[str, Any]], liga: Liga) -> dict[str, Evento]:
    eventos = {}
    for identificador, datos in crudos.items():
        evento = _evento_de(datos, liga)
        if evento is not None:
            eventos[identificador] = evento
    return eventos


def _es_de_hoy(evento: Evento, ahora: datetime) -> bool:
    if evento.estado == "en_vivo":
        return True
    if evento.local is None and evento.liga.dias > 1:
        hoy = ahora.astimezone(ZONA).date()
        primero = evento.inicio.astimezone(ZONA).date()
        return primero <= hoy <= primero + timedelta(days=evento.liga.dias - 1)
    if evento.estado == "terminado":
        return _reciente(evento.inicio, ahora)
    return evento.inicio.astimezone(ZONA).date() == ahora.astimezone(ZONA).date()


def _reciente(inicio: datetime, ahora: datetime) -> bool:
    return inicio >= ahora - timedelta(hours=HORAS_TERMINADOS + 4) and (
        inicio.astimezone(ZONA).date() == ahora.astimezone(ZONA).date()
        or inicio >= ahora - timedelta(hours=HORAS_TERMINADOS)
    )


def _abierta(liga: Liga) -> bool:
    return fuentes_abiertas.tiene(liga.clave)


def _por_cuota(liga: Liga) -> bool:
    return not _abierta(liga) and apisports.tiene(liga.clave)


def _por_dia(liga: Liga) -> bool:
    return _abierta(liga) or _por_cuota(liga)


def con_fuente(liga: Liga) -> bool:
    return _por_dia(liga) or sportsdb.configurada()


def es_propio(liga: str, identificador: str) -> bool:
    if fuentes_abiertas.tiene(liga):
        return fuentes_abiertas.es_propio(liga, identificador)
    if apisports.tiene(liga):
        return identificador.startswith(apisports.prefijo(liga))
    de_otra = identificador.startswith(apisports.prefijos())
    return not de_otra and fuentes_abiertas.es_propio(liga, identificador)


def _disponible(liga: Liga) -> bool:
    if _abierta(liga):
        return not fuentes_abiertas.en_pausa(liga.clave)
    if _por_cuota(liga):
        return not apisports.en_pausa(liga.clave)
    return not liga.resto and sportsdb.configurada() and not sportsdb.en_pausa()


def _avisar_sin_fuente() -> None:
    global _ultimo_aviso
    momento = time.monotonic()
    sin_fuente = [liga.nombre for liga in LIGAS if not con_fuente(liga)]
    if not sin_fuente or (_ultimo_aviso and momento - _ultimo_aviso < SEGUNDOS_ENTRE_AVISOS):
        return
    _ultimo_aviso = momento
    con_datos = [liga.nombre for liga in LIGAS if con_fuente(liga)]
    faltan = "Falta SPORTSDB_CLAVE_API"
    if not apisports.configurada():
        faltan = "Faltan APISPORTS_CLAVE_API y SPORTSDB_CLAVE_API"
    if len(sin_fuente) <= len(con_datos):
        registro.warning(
            "%s en el archivo .env: no hay horarios ni marcadores de %s",
            faltan,
            ", ".join(sin_fuente),
        )
    else:
        registro.warning(
            "%s en el archivo .env: solo hay horarios y marcadores de %s",
            faltan,
            ", ".join(con_datos),
        )


def _ronda_de(datos: dict[str, Any]) -> tuple[str, str] | None:
    temporada = str(datos.get("strSeason") or "").strip()
    ronda = str(datos.get("intRound") or "").strip()
    return (temporada, ronda) if temporada and ronda not in ("", "0") else None


def _armar(liga: Liga, calendario: _Calendario, ahora: datetime) -> None:
    dias = _dias_a_consultar(ahora)
    for dia in [d for d in calendario.dias if d not in dias]:
        del calendario.dias[dia]
    vigente = time.monotonic() - SEGUNDOS_FRESCO
    calendario.frescos = {i: par for i, par in calendario.frescos.items() if par[0] >= vigente}
    calendario.rondas = {r: m for r, m in calendario.rondas.items() if m >= vigente}
    listas = [lista for _, lista in calendario.dias.values()]
    if calendario.extremos is not None:
        listas.append(calendario.extremos[1])
    crudos = {str(d["idEvent"]): d for lista in listas for d in lista if d.get("idEvent")}
    for identificador, (_, datos) in calendario.frescos.items():
        crudos[identificador] = _mas_avanzado(crudos.get(identificador), datos)
    calendario.crudos = crudos
    calendario.eventos = list(_convertir(crudos, liga).values())
    for datos in crudos.values():
        if datos.get("strSeason"):
            calendario.temporada = str(datos["strSeason"])
            break


def _seguimientos(
    liga: Liga, calendario: _Calendario, ahora: datetime
) -> dict[_Trabajo, float | None]:
    momento = time.monotonic()
    unidades: dict[_Trabajo, float | None] = {}
    if _por_dia(liga):
        en_juego = {e.id for e in calendario.eventos if _en_juego(e, ahora)}
        if liga.resto:
            en_juego &= {i for i, m in _seguidos.items() if momento - m <= SEGUNDOS_INTERES}
        for dia, (consultado, lista) in calendario.dias.items():
            if liga.tipo == "partido" and any(str(d.get("idEvent")) in en_juego for d in lista):
                unidades[_Trabajo(liga, "dia", dia=dia)] = momento - consultado
        return unidades
    for evento in calendario.eventos:
        if not _en_juego(evento, ahora):
            continue
        ronda = _ronda_de(calendario.crudos.get(evento.id, {})) if liga.jornadas else None
        if ronda is not None:
            consultada = calendario.rondas.get(ronda)
            edad = None if consultada is None else momento - consultada
            unidades[_Trabajo(liga, "ronda", ronda=ronda)] = edad
        else:
            fresco = calendario.frescos.get(evento.id)
            edad = None if fresco is None else momento - fresco[0]
            unidades[_Trabajo(liga, "evento", evento=evento.id)] = edad
    return unidades


def _rondas_por_completar(liga: Liga, calendario: _Calendario) -> list[_Trabajo]:
    if not liga.jornadas:
        return []
    rondas: list[tuple[str, str]] = []
    for _, lista in calendario.dias.values():
        if len(lista) < TOPE_SIN_PAGO:
            continue
        for datos in lista:
            ronda = _ronda_de(datos)
            if ronda is not None and ronda not in rondas:
                rondas.append(ronda)
    return [_Trabajo(liga, "ronda", ronda=ronda) for ronda in rondas]


def _libre(trabajo: _Trabajo, momento: float) -> bool:
    calendario = _calendarios.get(trabajo.liga.clave)
    return calendario is None or calendario.reintentos.get(trabajo.clave, 0.0) <= momento


def _paso_en_juego(liga: Liga, momento: float) -> float:
    if not _por_cuota(liga):
        return SEGUNDOS_EN_JUEGO_ABIERTA
    if momento - _ultimo_interes > SEGUNDOS_MIRANDO:
        return math.inf
    return apisports.paso(liga.clave)


def _elegir(ahora: datetime) -> _Trabajo | None:
    momento = time.monotonic()
    con_interes = momento - _ultimo_interes <= SEGUNDOS_INTERES
    hoy = ahora.astimezone(UTC).date()
    de_aqui = _dias_a_consultar(ahora)[0]
    dias = sorted(_dias_a_consultar(ahora), key=lambda dia: dia != hoy)
    nuevos: list[_Trabajo] = []
    al_momento: dict[_Trabajo, float] = {}
    en_juego: dict[_Trabajo, float] = {}
    vencidos: dict[_Trabajo, float] = {}
    sin_equipos: list[_Trabajo] = []
    ligas = sorted(
        [*_ORDEN_DE_CONSULTA, *RESTO], key=lambda liga: (not _abierta(liga), not _por_cuota(liga))
    )
    for liga in ligas:
        if not _disponible(liga):
            continue
        calendario = _calendarios.setdefault(liga.clave, _Calendario())
        if liga.dias > 1:
            trabajo = _Trabajo(liga, "extremos")
            if calendario.extremos is None:
                nuevos.append(trabajo)
            elif momento - calendario.extremos[0] >= SEGUNDOS_CALENDARIO:
                vencidos[trabajo] = momento - calendario.extremos[0]
            continue
        vida = SEGUNDOS_CALENDARIO if calendario.eventos else SEGUNDOS_CALENDARIO_VACIO
        for dia in dias:
            trabajo = _Trabajo(liga, "dia", dia=dia)
            guardado = calendario.dias.get(dia)
            limite = apisports.vida(dia == de_aqui) if _por_cuota(liga) else vida
            if guardado is None:
                nuevos.append(trabajo)
            elif momento - guardado[0] >= limite:
                vencidos[trabajo] = momento - guardado[0]
        for trabajo in _rondas_por_completar(liga, calendario):
            consultada = calendario.rondas.get(trabajo.ronda)
            if consultada is None:
                nuevos.append(trabajo)
            elif momento - consultada >= SEGUNDOS_CALENDARIO:
                vencidos[trabajo] = momento - consultada
        if not con_interes:
            continue
        for trabajo, edad in _seguimientos(liga, calendario, ahora).items():
            if edad is None:
                nuevos.append(trabajo)
            elif not _por_dia(liga):
                en_juego[trabajo] = edad
            elif edad >= _paso_en_juego(liga, momento):
                al_momento[trabajo] = edad
        pedidos = _por_cuota(liga) or liga.resto or liga.clave in _equipos_pedidos
        if calendario.eventos and liga.tipo == "partido" and not pedidos:
            sin_equipos.append(_Trabajo(liga, "equipos"))
    grupos: list[list[_Trabajo]] = [nuevos]
    if con_interes:
        intervalo = max(SEGUNDOS_EN_JUEGO, len(en_juego) * 2 * sportsdb.paso())
        atrasados = [trabajo for trabajo, edad in en_juego.items() if edad >= intervalo]
        grupos = [
            sorted(al_momento, key=lambda trabajo: al_momento[trabajo], reverse=True),
            sorted(atrasados, key=lambda trabajo: en_juego[trabajo], reverse=True),
            nuevos,
            sorted(vencidos, key=lambda trabajo: vencidos[trabajo], reverse=True),
            sin_equipos,
        ]
    for grupo in grupos:
        for trabajo in grupo:
            if _libre(trabajo, momento):
                return trabajo
    return None


async def _ejecutar(trabajo: _Trabajo, cliente: httpx.AsyncClient, calendario: _Calendario) -> None:
    liga = trabajo.liga
    if trabajo.tipo == "dia" and trabajo.dia is not None:
        if _por_cuota(liga):
            guardado = calendario.dias.get(trabajo.dia)
            momento, lista = await apisports.eventos_del_dia(
                cliente, liga.clave, trabajo.dia, guardado[0] if guardado else -math.inf
            )
        elif _abierta(liga):
            lista = await fuentes_abiertas.eventos_del_dia(cliente, liga.clave, trabajo.dia)
            momento = time.monotonic()
        else:
            lista = await sportsdb.eventos_del_dia(cliente, liga.fuente, trabajo.dia)
            momento = time.monotonic()
        if _por_dia(liga):
            for datos in lista:
                datos.update(idLeague=liga.fuente, consultado=momento)
        calendario.dias[trabajo.dia] = (momento, lista)
    elif trabajo.tipo == "extremos":
        ultimos = await sportsdb.ultimos_de_liga(cliente, liga.fuente)
        proximos = await sportsdb.proximos_de_liga(cliente, liga.fuente)
        calendario.extremos = (time.monotonic(), ultimos + proximos)
    elif trabajo.tipo == "ronda" and trabajo.ronda is not None:
        temporada, ronda = trabajo.ronda
        lista = await sportsdb.eventos_de_ronda(cliente, liga.fuente, ronda, temporada)
        momento = time.monotonic()
        calendario.rondas[trabajo.ronda] = momento
        for datos in lista:
            if datos.get("idEvent"):
                calendario.frescos[str(datos["idEvent"])] = (momento, datos)
    elif trabajo.tipo == "evento" and trabajo.evento is not None:
        datos = await sportsdb.evento(cliente, trabajo.evento)
        if not datos or str(datos.get("idEvent")) != trabajo.evento:
            datos = calendario.crudos.get(trabajo.evento, {})
        calendario.frescos[trabajo.evento] = (time.monotonic(), datos)
    elif trabajo.tipo == "equipos":
        _equipos_pedidos.add(liga.clave)
        await equipos_de_liga(liga, cliente)


def _aplazar(trabajo: _Trabajo, calendario: _Calendario, segundos: float) -> None:
    if trabajo.tipo == "equipos":
        _equipos_pedidos.discard(trabajo.liga.clave)
        segundos = max(segundos, SEGUNDOS_EQUIPOS_INCOMPLETOS)
    calendario.reintentos[trabajo.clave] = time.monotonic() + segundos


def _avisar_al_dia(hechos: int) -> None:
    if hechos < TRABAJOS_PARA_AVISAR:
        return
    con_eventos = [calendario for calendario in _calendarios.values() if calendario.eventos]
    registro.warning(
        "Calendario de deportes al día: %d eventos de %d ligas tras %d consultas",
        sum(len(calendario.eventos) for calendario in con_eventos),
        len(con_eventos),
        hechos,
    )


async def _trabajar(cliente: httpx.AsyncClient, inicio: datetime) -> None:
    base = time.monotonic()
    hechos = 0
    while True:
        ahora = inicio + timedelta(seconds=time.monotonic() - base)
        trabajo = _elegir(ahora)
        if trabajo is None:
            _avisar_al_dia(hechos)
            return
        calendario = _calendarios.setdefault(trabajo.liga.clave, _Calendario())
        try:
            await _ejecutar(trabajo, cliente, calendario)
        except sportsdb.FuenteNoDisponible:
            _aplazar(trabajo, calendario, SEGUNDOS_REINTENTO)
            continue
        except Exception:
            registro.exception("No se pudo actualizar %s (%s)", trabajo.liga.nombre, trabajo.tipo)
            _aplazar(trabajo, calendario, SEGUNDOS_CALENDARIO)
            continue
        _armar(trabajo.liga, calendario, ahora)
        hechos += 1


def _despertar(cliente: httpx.AsyncClient, ahora: datetime) -> asyncio.Task | None:
    global _trabajador
    bucle = asyncio.get_running_loop()
    tarea = _trabajador
    if tarea is not None and (tarea.done() or tarea.get_loop() is not bucle):
        tarea = _trabajador = None
    if tarea is None and _elegir(ahora) is not None:
        tarea = _trabajador = bucle.create_task(_trabajar(cliente, ahora))
    return tarea


async def vigilar(cliente: Callable[[], httpx.AsyncClient]) -> None:
    while True:
        try:
            _despertar(cliente(), datetime.now(UTC))
        except Exception:
            registro.exception("No se pudo revisar el calendario de deportes")
        await asyncio.sleep(SEGUNDOS_VIGILANCIA)


def detener() -> None:
    global _trabajador
    if _trabajador is not None and not _trabajador.done():
        _trabajador.cancel()
    _trabajador = None


def _hay_datos() -> bool:
    return any(c.dias or c.extremos is not None for c in _calendarios.values())


def _de_hoy(ligas: list[Liga], ahora: datetime) -> list[Evento]:
    resultado = []
    for liga in ligas:
        calendario = _calendarios.get(liga.clave)
        for evento in calendario.eventos if calendario is not None else []:
            actual = _al_momento(evento, ahora)
            if _es_de_hoy(actual, ahora):
                resultado.append(actual)
    return resultado


async def eventos_de_hoy(cliente: httpx.AsyncClient, ahora: datetime) -> list[Evento]:
    global _ultimo_interes, _arrancado
    if not sportsdb.configurada():
        _avisar_sin_fuente()
    _ultimo_interes = time.monotonic()
    tarea = _despertar(cliente, ahora)
    if tarea is not None and not _arrancado and not _hay_datos():
        await asyncio.wait([tarea], timeout=ESPERA_PRIMERA_VEZ)
    _arrancado = True
    return _de_hoy(LIGAS, ahora)


def resto_de_hoy(ahora: datetime) -> list[Evento]:
    return _de_hoy(RESTO, ahora)


def seguir(partidos: list["Partido"]) -> None:
    momento = time.monotonic()
    for partido in partidos:
        if partido.liga_clave is None and partido.id.startswith("evento:"):
            _seguidos[partido.id.removeprefix("evento:")] = momento
    for viejo in [i for i, m in _seguidos.items() if momento - m > SEGUNDOS_INTERES]:
        del _seguidos[viejo]


def huella(eventos: list[Evento]) -> str:
    return hashlib.sha1(",".join(sorted(e.id for e in eventos)).encode()).hexdigest()[:12]


def _ligas_de(datos: dict[str, Any]) -> set[str]:
    campos = ("idLeague", *(f"idLeague{numero}" for numero in range(2, 8)))
    return {str(datos[campo]) for campo in campos if datos.get(campo)}


def _equipo_de_lista(datos: dict[str, Any], liga: Liga) -> Equipo | None:
    identificador = str(datos.get("idTeam") or "")
    nombre = str(datos.get("strTeam") or "").strip()
    if not identificador or not nombre:
        return None
    alternos = tuple(
        a.strip() for a in str(datos.get("strTeamAlternate") or "").split(",") if a.strip()
    )
    return Equipo(
        id=identificador,
        nombre=nombre,
        corto="",
        abreviatura=str(datos.get("strTeamShort") or "").strip(),
        apodo="",
        logo=datos.get("logo") or _imagen(datos.get("strBadge")),
        alias=alternos + _apodos(nombre, liga),
    )


async def _temporada_de(liga: Liga, cliente: httpx.AsyncClient, urgente: bool) -> str | None:
    calendario = _calendarios.get(liga.clave)
    if calendario is not None and calendario.temporada:
        return calendario.temporada
    datos = await sportsdb.liga(cliente, liga.fuente, urgente)
    return str(datos.get("strCurrentSeason") or "") or None if datos else None


async def _equipos_de_la_temporada(
    liga: Liga, cliente: httpx.AsyncClient, urgente: bool
) -> list[Equipo]:
    temporada = await _temporada_de(liga, cliente, urgente)
    if not temporada:
        return []
    for ronda in ("1", "0"):
        equipos: dict[str, Equipo] = {}
        jornada = await sportsdb.eventos_de_ronda(cliente, liga.fuente, ronda, temporada, urgente)
        for datos in jornada:
            if str(datos.get("idLeague") or "") != liga.fuente:
                continue
            for lado in ("Home", "Away"):
                if datos.get(f"id{lado}Team") and datos.get(f"str{lado}Team"):
                    equipo = _equipo_de_evento(datos, lado, liga, False)
                    equipos[equipo.id] = equipo
        if equipos:
            return list(equipos.values())
    return []


async def equipos_de_liga(
    liga: Liga, cliente: httpx.AsyncClient, urgente: bool = False
) -> list[Equipo]:
    clave = f"deportes:equipos:{liga.clave}"
    minimo = 1 if _por_dia(liga) else MINIMO_EQUIPOS
    recien_consultada = incompleta = False

    async def consultar() -> list[Equipo]:
        nonlocal recien_consultada, incompleta
        recien_consultada = True
        encontrados: dict[str, Equipo] = {}
        if _abierta(liga):
            lista = await fuentes_abiertas.equipos_de_liga(cliente, liga.clave)
        elif _por_cuota(liga):
            try:
                lista = await apisports.equipos_de_liga(cliente, liga.clave)
            except sportsdb.FuenteNoDisponible:
                if not _vistos.get(liga.clave):
                    raise
                lista, incompleta = [], True
        else:
            lista = await sportsdb.equipos_de_liga(cliente, liga.nombre_fuente, urgente)
            lista = [datos for datos in lista if liga.fuente in _ligas_de(datos)]
        for datos in lista:
            equipo = _equipo_de_lista(datos, liga)
            if equipo is not None:
                encontrados[equipo.id] = _conocidos[equipo.id] = equipo
                _recordar(liga, equipo)
        if liga.tipo == "partido" and len(encontrados) < minimo and not _por_dia(liga):
            try:
                for equipo in await _equipos_de_la_temporada(liga, cliente, urgente):
                    encontrados.setdefault(equipo.id, equipo)
            except sportsdb.FuenteNoDisponible:
                pass
        for equipo in _vistos.get(liga.clave, {}).values():
            encontrados.setdefault(equipo.id, equipo)
        return sorted(encontrados.values(), key=lambda e: normalizar(e.nombre))

    equipos = await cache.obtener_o_calcular(clave, consultar, SEGUNDOS_EQUIPOS)
    if recien_consultada and liga.tipo == "partido" and (incompleta or len(equipos) < minimo):
        cache.guardar(clave, equipos, SEGUNDOS_EQUIPOS_INCOMPLETOS)
    return equipos


def canales_con_partido(
    canales: list[Any], categorias: dict[str, str], hoy: date
) -> list[CanalPartido]:
    resultado = []
    for canal in canales:
        categoria = categorias.get(canal.categoria_id or "", "")
        if not es_categoria_deportiva(categoria):
            continue
        leido = leer_canal(canal.nombre, hoy)
        if leido is None:
            continue
        femenil = bool(_FEMENIL.search(canal.nombre))
        inicio, etiqueta = horario_del_canal(canal.nombre, hoy)
        liga = _liga_de_etiqueta(etiqueta, femenil) if etiqueta else None
        deporte = _deporte_del_canal(categoria, canal.nombre)
        if liga is not None:
            deporte = liga.deporte
        elif deporte_de_categoria(etiqueta) != "otros":
            deporte = deporte_de_categoria(etiqueta)
        if liga is None and _es_colegial(deporte, categoria, canal.nombre):
            continue
        resultado.append(
            CanalPartido(
                canal=canal,
                deporte=deporte,
                local=leido[0],
                visitante=leido[1],
                femenil=femenil,
                de_hoy=fecha_del_canal(canal.nombre, hoy) == hoy,
                inicio=inicio,
                liga=liga.nombre if liga is not None else _titulo_de_etiqueta(etiqueta),
                liga_clave=liga.clave if liga is not None else None,
            )
        )
    return resultado


def _es_colegial(deporte: str, categoria: str, nombre: str) -> bool:
    if deporte == "basquet" and _COLEGIAL.search(f"{categoria} {nombre}"):
        return True
    return deporte in ("basquet", "otros") and bool(_ESCUELAS.search(nombre))


def _deporte_del_canal(categoria: str, nombre: str) -> str:
    hallados = [d for patron, d in _DEPORTE_DE_CATEGORIA if patron.search(categoria or "")]
    del_nombre = deporte_de_categoria(nombre)
    if hallados == ["americano"] and del_nombre == "basquet":
        return del_nombre
    if len(hallados) == 1:
        return hallados[0]
    return hallados[0] if hallados and del_nombre == "otros" else del_nombre


def _orden_canal(canal: Any) -> tuple[int, str]:
    puntos = 0
    if _PREFERIDOS.search(canal.nombre):
        puntos -= 2
    if re.search(r"(?i)\b(?:f?hd|uhd)\b|ᵁᴴᴰ", canal.nombre):
        puntos -= 1
    return puntos, canal.nombre


def _apellido(nombre: str) -> str:
    partes = [p for p in normalizar(nombre).split() if p not in _SUFIJOS_DE_NOMBRE]
    return partes[-1] if partes else ""


def _palabras(nombre: str | None, competidores: tuple[str, ...], liga: Liga) -> set[str]:
    palabras = set()
    if not liga.solo_rivales:
        for palabra in normalizar(nombre or "").split():
            if len(palabra) >= 4 and not palabra.isdigit() and palabra not in _PALABRAS_SUELTAS:
                palabras.add(palabra)
    for competidor in competidores:
        apellido = _apellido(competidor)
        if len(apellido) >= 4:
            palabras.add(apellido)
    return palabras


def palabras_de_evento(evento: Evento) -> set[str]:
    return _palabras(evento.nombre, evento.competidores, evento.liga)


def _claves_de_canal(evento: Evento) -> set[str]:
    palabras = palabras_de_evento(evento)
    if palabras or not evento.liga.canales_propios:
        return palabras
    propias = {normalizar(p) for p in evento.liga.palabras}
    return {
        p
        for p in normalizar(evento.nombre or "").split()
        if len(p) == 3 and p.isalpha() and p not in propias and p not in _PALABRAS_SUELTAS
    }


def _menciona(normal: str, liga: Liga) -> bool:
    return any(f" {normalizar(p)} " in normal for p in liga.palabras)


def _coincide(normal: str, liga: Liga, claves: set[str]) -> bool:
    return _menciona(normal, liga) and any(f" {clave} " in normal for clave in claves)


def canal_corresponde_a_evento(nombre_canal: str, evento: Evento) -> bool:
    return _coincide(f" {normalizar(nombre_canal)} ", evento.liga, _claves_de_canal(evento))


def es_canal_propio(nombre_canal: str, liga: Liga) -> bool:
    if not liga.canales_propios or _FECHA.search(nombre_canal) or _HORA.search(nombre_canal):
        return False
    return _menciona(f" {normalizar(nombre_canal)} ", liga)


def rivales_corresponden(canal: CanalPartido, evento: Evento) -> bool:
    if evento.local is not None or len(evento.competidores) != 2:
        return False
    primero, segundo = (_apellido(nombre) for nombre in evento.competidores)
    if len(primero) < 3 or len(segundo) < 3:
        return False
    local, visitante = normalizar(canal.local).split(), normalizar(canal.visitante).split()
    return (primero in local and segundo in visitante) or (
        primero in visitante and segundo in local
    )


def canales_deportivos(canales: list[Any], categorias: dict[str, str], hoy: date) -> list[Any]:
    return [
        canal
        for canal in canales
        if es_categoria_deportiva(categorias.get(canal.categoria_id or "", ""))
        and _fecha_valida(canal.nombre, hoy)
    ]


def _partido_de(evento: Evento) -> Partido:
    return Partido(
        id=f"evento:{evento.id}",
        deporte=evento.liga.deporte,
        liga=evento.competencia if evento.liga.resto else evento.liga.nombre,
        liga_clave=None if evento.liga.resto else evento.liga.clave,
        estado=evento.estado,
        detalle=evento.detalle,
        inicio=evento.inicio,
        local=evento.local,
        visitante=evento.visitante,
        nombre=evento.nombre,
        logo=evento.logo,
        competidores=evento.competidores,
    )


def armar_partidos(
    eventos: list[Evento],
    canales: list[CanalPartido],
    canales_evento: list[Any] | None = None,
    maximo_canales: int = 8,
    resto: list[Evento] | None = None,
) -> list[Partido]:
    partidos: dict[str, Partido] = {}
    sueltos: dict[str, Partido] = {}
    for evento in eventos:
        partidos[evento.id] = _partido_de(evento)
    del_resto = _IndiceDelResto(resto or [])
    generales = [(e, _claves_de_canal(e)) for e in eventos if e.local is None]
    asignados: set[Any] = set()
    for canal in (canales_evento or []) if generales else []:
        normal = f" {normalizar(canal.nombre)} "
        for evento, claves in generales:
            if _coincide(normal, evento.liga, claves):
                partidos[evento.id].canales.append(canal)
                asignados.add(canal.id)
    for canal in canales:
        evento = next(
            (e for e in eventos if corresponde(canal, e) or rivales_corresponden(canal, e)), None
        )
        if evento is None and canal.canal.id not in asignados:
            evento = _del_resto(canal, del_resto)
            if (
                evento is not None
                and evento.liga.deporte == "basquet"
                and _COLEGIAL.search(evento.competencia)
            ):
                continue
            if evento is not None and evento.id not in partidos:
                partidos[evento.id] = _partido_de(evento)
            if evento is not None and canal.liga and partidos[evento.id].liga_clave is None:
                partidos[evento.id].liga = canal.liga
        if evento is not None:
            partidos[evento.id].canales.append(canal.canal)
            continue
        if not canal.de_hoy or canal.canal.id in asignados:
            continue
        clave = " vs ".join(sorted([normalizar(canal.local), normalizar(canal.visitante)]))
        suelto = sueltos.get(clave)
        if suelto is None:
            suelto = sueltos[clave] = Partido(
                id=f"canal:{clave}",
                deporte=canal.deporte,
                liga="",
                estado="sin_datos",
                detalle="",
                inicio=None,
                local=Equipo("", canal.local, "", "", "", None),
                visitante=Equipo("", canal.visitante, "", "", "", None),
            )
        if suelto.inicio is None and canal.inicio is not None:
            suelto.inicio, suelto.estado = canal.inicio, "programado"
            suelto.liga, suelto.liga_clave = canal.liga, canal.liga_clave
            if canal.deporte != "otros":
                suelto.deporte = canal.deporte
        suelto.canales.append(canal.canal)
    for evento, _ in generales:
        if evento.liga.canales_propios and not partidos[evento.id].canales:
            partidos[evento.id].canales.extend(
                c for c in canales_evento or [] if es_canal_propio(c.nombre, evento.liga)
            )
    resultado = list(partidos.values()) + list(sueltos.values())
    for partido in resultado:
        unicos = {c.id: c for c in partido.canales}
        partido.canales = sorted(unicos.values(), key=_orden_canal)[:maximo_canales]
    return resultado


def con_marcadores(partidos: list[Partido], eventos: list[Evento]) -> list[Partido]:
    frescos = {f"evento:{e.id}": e for e in eventos}
    resultado = []
    for partido in partidos:
        evento = frescos.get(partido.id)
        if evento is None:
            resultado.append(partido)
            continue
        if evento.local is None or partido.local is None or evento.visitante is None:
            resultado.append(
                replace(
                    partido,
                    estado=evento.estado,
                    detalle=evento.detalle,
                    inicio=evento.inicio,
                    competidores=evento.competidores or partido.competidores,
                )
            )
            continue
        resultado.append(
            replace(
                partido,
                estado=evento.estado,
                detalle=evento.detalle,
                inicio=evento.inicio,
                local=replace(evento.local, logo=evento.local.logo or partido.local.logo),
                visitante=replace(
                    evento.visitante,
                    logo=evento.visitante.logo
                    or (partido.visitante.logo if partido.visitante else None),
                ),
            )
        )
    return resultado


def sueltos_al_momento(partidos: list[Partido], ahora: datetime) -> list[Partido]:
    resultado = []
    for partido in partidos:
        suelto = partido.id.startswith("canal:") and partido.estado != "sin_datos"
        if not suelto or partido.inicio is None or ahora < partido.inicio:
            resultado.append(partido)
        elif ahora - partido.inicio <= _DURACIONES.get(partido.deporte, _DURACION_GENERAL):
            resultado.append(replace(partido, estado="en_vivo", detalle="En juego"))
        elif _reciente(partido.inicio, ahora):
            resultado.append(replace(partido, estado="terminado", detalle="Final"))
    return resultado


def _claves_de_nombre(texto: str) -> list[str]:
    normal = re.sub(r"^\d{1,2} ", "", normalizar(_RUIDO.sub(" ", texto or "")))
    if not normal:
        return []
    esqueleto = re.sub(r"[aeiou ]", "", normal)
    return [normal, f"~{esqueleto}"] if len(esqueleto) >= 4 else [normal]


def indice_de_logos() -> dict[str, dict[str, str]]:
    indice: dict[str, dict[str, str]] = {}
    for liga in LIGAS:
        del_deporte = indice.setdefault(liga.deporte, {})
        for equipo in _vistos.get(liga.clave, {}).values():
            if not equipo.logo:
                continue
            for nombre in (equipo.nombre, *equipo.alias):
                for clave in _claves_de_nombre(nombre):
                    del_deporte.setdefault(clave, equipo.logo)
    return indice


def _logo_por_nombre(nombre: str, deporte: str, indice: dict[str, dict[str, str]]) -> str | None:
    claves = _claves_de_nombre(nombre)
    tablas = sorted(indice.values(), key=lambda tabla: tabla is not indice.get(deporte))
    for clave in claves:
        for tabla in tablas:
            if clave in tabla:
                return tabla[clave]
    return None


def completar_logos(partidos: list[Partido], indice: dict[str, dict[str, str]]) -> None:
    for partido in partidos:
        for lado in ("local", "visitante"):
            equipo = getattr(partido, lado)
            if equipo is None or equipo.logo:
                continue
            logo = _logo_por_nombre(equipo.nombre, partido.deporte, indice)
            if logo:
                setattr(partido, lado, replace(equipo, logo=logo))


_ORDEN_ESTADO = {"en_vivo": 0, "programado": 1, "terminado": 2, "sin_datos": 3}
_LEJANO = datetime.max.replace(tzinfo=UTC)


def _orden_partido(partido: Partido) -> tuple:
    terminado = partido.estado == "terminado" and partido.inicio is not None
    return (
        not partido.favorito,
        _ORDEN_ESTADO.get(partido.estado, 4),
        -partido.inicio.timestamp() if terminado else 0,
        partido.inicio or _LEJANO,
        partido.local.nombre if partido.local else partido.nombre or "",
    )


def para_perfil(
    partidos: list[Partido],
    favoritos: set[tuple[str, str]],
    canal_visible: Callable[[Any], bool],
) -> list[Partido]:
    resultado = []
    for partido in partidos:
        favorito = (
            partido.local is not None
            and partido.visitante is not None
            and (
                (partido.liga_clave, partido.local.id) in favoritos
                or (partido.liga_clave, partido.visitante.id) in favoritos
            )
        )
        canales = [c for c in partido.canales if canal_visible(c)]
        if canales or favorito:
            resultado.append(replace(partido, favorito=favorito, canales=canales))
    return sorted(resultado, key=_orden_partido)


def _ventana_de(partido: Partido) -> tuple[datetime, datetime] | None:
    if partido.inicio is None:
        return None
    if partido.estado == "sin_datos":
        dia = partido.inicio.astimezone(ZONA).replace(hour=0, minute=0, second=0, microsecond=0)
        return dia.astimezone(UTC), (dia + timedelta(days=1)).astimezone(UTC)
    duracion = max(_DURACIONES.get(partido.deporte, _DURACION_GENERAL), _DURACION_GENERAL)
    return partido.inicio - timedelta(minutes=30), partido.inicio + duracion


def _de_la_fuente(
    partidos: list[Partido],
) -> list[tuple[Partido, Liga, set[str], tuple[datetime, datetime]]]:
    resultado = []
    for partido in partidos:
        liga = LIGAS_POR_CLAVE.get(partido.liga_clave or "")
        ventana = _ventana_de(partido)
        if partido.tipo == "evento" and liga is not None and ventana is not None:
            palabras = _palabras(partido.nombre, partido.competidores, liga)
            resultado.append((partido, liga, palabras, ventana))
    return resultado


def _programa_corresponde(titulo: str, liga: Liga, palabras: set[str]) -> bool:
    normal = f" {normalizar(titulo)} "
    if any(f" {palabra} " in normal for palabra in palabras):
        return True
    return not liga.solo_rivales and _menciona(normal, liga)


def cruzar_con_guia(
    partidos: list[Partido], guia: Any, canales: list[Any], maximo_canales: int = 8
) -> None:
    con_guia = [c for c in canales if getattr(c, "epg_id", None)]
    for partido, liga, palabras, ventana in _de_la_fuente(partidos):
        ya = {c.id for c in partido.canales}
        for canal in con_guia:
            if canal.id in ya or len(partido.canales) >= maximo_canales:
                continue
            for programa in guia.programas.get(canal.epg_id, []):
                if programa.fin <= ventana[0] or programa.inicio >= ventana[1]:
                    continue
                if _programa_corresponde(programa.titulo, liga, palabras):
                    partido.canales.append(canal)
                    ya.add(canal.id)
                    break


def eventos_de_guia(
    guia: Any,
    canales: list[Any],
    ahora: datetime,
    partidos: list[Partido] | None = None,
    horas: int = 18,
) -> list[Partido]:
    desde = ahora - timedelta(hours=4)
    hasta = ahora + timedelta(hours=horas)
    de_la_fuente = _de_la_fuente(partidos or [])
    agrupados: dict[str, Partido] = {}
    for canal in canales:
        epg_id = getattr(canal, "epg_id", None)
        if not epg_id:
            continue
        for programa in guia.programas.get(epg_id, []):
            if programa.fin <= desde or programa.inicio >= hasta:
                continue
            deporte = next(
                (d for d in ("lucha", "combate") if PALABRAS_GUIA[d].search(programa.titulo)), None
            )
            if deporte is None or any(
                liga.deporte == deporte
                and programa.fin > ventana[0]
                and programa.inicio < ventana[1]
                and _programa_corresponde(programa.titulo, liga, palabras)
                for _, liga, palabras, ventana in de_la_fuente
            ):
                continue
            clave = f"{deporte}:{normalizar(programa.titulo)}:{programa.inicio:%Y%m%d%H}"
            partido = agrupados.get(clave)
            if partido is None:
                if programa.inicio <= ahora < programa.fin:
                    estado, detalle = "en_vivo", "En curso"
                elif programa.inicio > ahora:
                    estado, detalle = "programado", ""
                else:
                    estado, detalle = "terminado", "Final"
                partido = agrupados[clave] = Partido(
                    id=f"guia:{deporte}:{programa.inicio:%Y%m%d%H%M}:{normalizar(programa.titulo)[:40]}",
                    deporte=deporte,
                    liga=DEPORTES[deporte],
                    estado=estado,
                    detalle=detalle,
                    inicio=programa.inicio,
                    local=None,
                    visitante=None,
                    nombre=programa.titulo,
                    fin=programa.fin,
                )
            if canal.id not in {c.id for c in partido.canales}:
                partido.canales.append(canal)
    return list(agrupados.values())
