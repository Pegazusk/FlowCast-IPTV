from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, status

from app.routers.catalogo import ConexionPropia, _lista_completa
from app.routers.conexiones import ClienteHTTP
from app.schemas import guia as esquemas
from app.services import guia, xtream

router = APIRouter(prefix="/conexiones/{conexion_id}", tags=["guia"])

MAXIMO_CANALES = 80
HORAS_MAXIMAS = 36
Canales = Annotated[str, Query(min_length=1, description="Ids de canal separados por comas")]
Momento = Annotated[datetime | None, Query(description="Fecha y hora ISO; sin ella, ahora")]


def _ahora() -> datetime:
    return datetime.now(UTC)


def _ids(canales: str) -> list[str]:
    ids = []
    for parte in canales.split(","):
        parte = parte.strip()
        if parte and parte not in ids:
            ids.append(parte)
    if not ids or len(ids) > MAXIMO_CANALES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Pide entre 1 y {MAXIMO_CANALES} canales",
        )
    return ids


def _en_utc(momento: datetime | None, predeterminado: datetime) -> datetime:
    if momento is None:
        return predeterminado
    if momento.tzinfo is None:
        momento = momento.replace(tzinfo=UTC)
    return momento.astimezone(UTC)


async def _con_errores(llamada: Callable[[], Awaitable[Any]]) -> Any:
    try:
        return await llamada()
    except xtream.CredencialesXtreamInvalidas:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail="El proveedor rechazó las credenciales de esta conexión; revalídala o corrígela",
        ) from None
    except xtream.ProveedorNoDisponible as error:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=str(error)) from None


async def _epg_por_canal(contexto: Any, cliente: Any, ids: list[str]) -> dict[str, str | None]:
    canales = await _lista_completa(contexto, cliente, "en_vivo")
    conocidos = {str(c.id): c.epg_id for c in canales}
    return {canal_id: conocidos.get(canal_id) for canal_id in ids}


def _programa(programa: guia.Programa) -> esquemas.ProgramaGuia:
    return esquemas.ProgramaGuia.model_validate(programa)


@router.get("/guia", response_model=esquemas.RespuestaGuia)
async def guia_de_canales(
    contexto: ConexionPropia,
    cliente: ClienteHTTP,
    canales: Canales,
    desde: Momento = None,
    hasta: Momento = None,
) -> esquemas.RespuestaGuia:
    ids = _ids(canales)
    ahora = _ahora()
    inicio = _en_utc(desde, ahora - timedelta(hours=1))
    fin = _en_utc(hasta, inicio + timedelta(hours=3))
    if fin <= inicio or fin - inicio > timedelta(hours=HORAS_MAXIMAS):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"El tramo debe ser positivo y de máximo {HORAS_MAXIMAS} horas",
        )
    epg_por_canal = await _epg_por_canal(contexto, cliente, ids)
    completa = await _con_errores(lambda: guia.obtener(contexto.credenciales, cliente))
    return esquemas.RespuestaGuia(
        desde=inicio,
        hasta=fin,
        canales=[
            esquemas.CanalEnGuia(
                canal_id=canal_id,
                programas=[
                    _programa(p)
                    for p in guia.programas_entre(completa, epg_por_canal[canal_id], inicio, fin)
                ],
            )
            for canal_id in ids
        ],
    )


@router.get("/guia/ahora", response_model=list[esquemas.AhoraDeCanal])
async def guia_ahora(
    contexto: ConexionPropia, cliente: ClienteHTTP, canales: Canales
) -> list[esquemas.AhoraDeCanal]:
    ids = _ids(canales)
    ahora = _ahora()
    epg_por_canal = await _epg_por_canal(contexto, cliente, ids)
    completa = await _con_errores(lambda: guia.obtener(contexto.credenciales, cliente))
    resultado = []
    for canal_id in ids:
        actual, siguiente = guia.ahora_y_despues(completa, epg_por_canal[canal_id], ahora)
        resultado.append(
            esquemas.AhoraDeCanal(
                canal_id=canal_id,
                ahora=_programa(actual) if actual else None,
                despues=_programa(siguiente) if siguiente else None,
            )
        )
    return resultado


@router.get("/guia/estado", response_model=esquemas.EstadoGuia)
async def estado_guia(contexto: ConexionPropia, cliente: ClienteHTTP) -> esquemas.EstadoGuia:
    completa = await _con_errores(lambda: guia.obtener(contexto.credenciales, cliente))
    return esquemas.EstadoGuia(
        canales_con_guia=completa.canales,
        programas=completa.total,
        descargada_en=completa.descargada_en,
    )
