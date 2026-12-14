import time

MAXIMO_POR_CUENTA = 5
MAXIMO_POR_IP = 20
SEGUNDOS_VENTANA = 900

MAXIMO_REPORTES_POR_IP = 20
MAXIMO_CLAVES = 10_000

_fallos_por_cuenta: dict[str, list[float]] = {}
_fallos_por_ip: dict[str, list[float]] = {}
_reportes_por_ip: dict[str, list[float]] = {}


def _recientes(registro: dict[str, list[float]], clave: str, ahora: float) -> list[float]:
    vigentes = [t for t in registro.get(clave, []) if ahora - t < SEGUNDOS_VENTANA]
    if vigentes:
        registro[clave] = vigentes
    else:
        registro.pop(clave, None)
    return vigentes


def _espera(fallos: list[float], maximo: int, ahora: float) -> int:
    if len(fallos) < maximo:
        return 0
    return int(SEGUNDOS_VENTANA - (ahora - fallos[-maximo])) + 1


def segundos_de_espera(cuenta: str, ip: str | None) -> int:
    ahora = time.monotonic()
    por_cuenta = _espera(_recientes(_fallos_por_cuenta, cuenta, ahora), MAXIMO_POR_CUENTA, ahora)
    por_ip = _espera(_recientes(_fallos_por_ip, ip, ahora), MAXIMO_POR_IP, ahora) if ip else 0
    return max(por_cuenta, por_ip)


def registrar_fallo(cuenta: str, ip: str | None) -> None:
    ahora = time.monotonic()
    _fallos_por_cuenta.setdefault(cuenta, []).append(ahora)
    _podar(_fallos_por_cuenta, ahora)
    if ip:
        _fallos_por_ip.setdefault(ip, []).append(ahora)
        _podar(_fallos_por_ip, ahora)


def registrar_exito(cuenta: str) -> None:
    _fallos_por_cuenta.pop(cuenta, None)


def reservar_intento(cuenta: str, ip: str | None) -> int:
    espera = segundos_de_espera(cuenta, ip)
    if not espera:
        registrar_fallo(cuenta, ip)
    return espera


def confirmar_exito(cuenta: str, ip: str | None) -> None:
    registrar_exito(cuenta)
    fallos_de_la_ip = _fallos_por_ip.get(ip or "")
    if fallos_de_la_ip:
        fallos_de_la_ip.pop()
        if not fallos_de_la_ip:
            _fallos_por_ip.pop(ip or "", None)


def admitir_reporte(ip: str | None) -> bool:
    clave = ip or ""
    ahora = time.monotonic()
    if len(_recientes(_reportes_por_ip, clave, ahora)) >= MAXIMO_REPORTES_POR_IP:
        return False
    _reportes_por_ip.setdefault(clave, []).append(ahora)
    _podar(_reportes_por_ip, ahora)
    return True


def _podar(registro: dict[str, list[float]], ahora: float) -> None:
    if len(registro) <= MAXIMO_CLAVES:
        return
    for clave in [c for c, marcas in registro.items() if ahora - marcas[-1] >= SEGUNDOS_VENTANA]:
        del registro[clave]
    sobrantes = len(registro) - MAXIMO_CLAVES
    if sobrantes > 0:
        for clave in sorted(registro, key=lambda c: registro[c][-1])[:sobrantes]:
            del registro[clave]


def olvidar() -> None:
    _fallos_por_cuenta.clear()
    _fallos_por_ip.clear()
    _reportes_por_ip.clear()
