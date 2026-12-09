import logging
import random
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, or_, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import SesionAutenticacion, Visualizacion

registro = logging.getLogger("flowcast.visualizaciones")

TOPE_ENTRE_SENALES = 150.0
PAUSA_MAXIMA = timedelta(minutes=30)
MARGEN_DE_INICIO = 15.0
DIAS_GUARDADOS = 365
DATOS_QUE_SE_COMPLETAN = (
    "perfil_id",
    "conexion_id",
    "serie_id",
    "titulo",
    "detalle",
    "dispositivo",
    "modelo",
    "version_app",
    "ip",
)


@dataclass(frozen=True)
class Senal:
    usuario_id: uuid.UUID
    tipo_contenido: str
    contenido_id: str
    perfil_id: uuid.UUID | None = None
    conexion_id: uuid.UUID | None = None
    aparato_id: uuid.UUID | None = None
    serie_id: str | None = None
    titulo: str | None = None
    detalle: str | None = None
    dispositivo: str | None = None
    modelo: str | None = None
    version_app: str | None = None
    ip: str | None = None
    posicion: float | None = None
    duracion: float | None = None
    inicio: bool = False


def segundos_que_suma(transcurridos: float, avance: float | None) -> float:
    if transcurridos <= 0 or transcurridos > TOPE_ENTRE_SENALES:
        return 0.0
    if avance is None or avance < 0:
        return transcurridos
    return min(transcurridos, avance)


async def _ultima_del_aparato(sesion_bd: AsyncSession, senal: Senal) -> Visualizacion | None:
    consulta = select(Visualizacion).where(Visualizacion.usuario_id == senal.usuario_id)
    if senal.aparato_id is not None:
        consulta = consulta.where(Visualizacion.aparato_id == senal.aparato_id)
    else:
        consulta = consulta.where(Visualizacion.aparato_id.is_(None))
        if senal.perfil_id is not None:
            consulta = consulta.where(
                or_(
                    Visualizacion.perfil_id == senal.perfil_id,
                    Visualizacion.perfil_id.is_(None),
                )
            )
    consulta = consulta.order_by(
        Visualizacion.ultima_senal_en.desc(), Visualizacion.id.desc()
    ).limit(1)
    return (await sesion_bd.execute(consulta)).scalar_one_or_none()


def _continua(anterior: Visualizacion, senal: Senal, ahora: datetime) -> bool:
    if anterior.tipo_contenido != senal.tipo_contenido:
        return False
    if anterior.contenido_id != senal.contenido_id:
        return False
    if (
        anterior.conexion_id is not None
        and senal.conexion_id is not None
        and anterior.conexion_id != senal.conexion_id
    ):
        return False
    if ahora - anterior.ultima_senal_en > PAUSA_MAXIMA:
        return False
    if senal.inicio:
        return (ahora - anterior.iniciado_en).total_seconds() <= MARGEN_DE_INICIO
    return True


async def _abrir(sesion_bd: AsyncSession, senal: Senal, ahora: datetime) -> Visualizacion:
    nombre = None
    modelo = senal.modelo
    if senal.aparato_id is not None:
        consulta = (
            select(SesionAutenticacion)
            .where(SesionAutenticacion.aparato_id == senal.aparato_id)
            .order_by(SesionAutenticacion.creado_en.desc())
            .limit(1)
        )
        sesion = (await sesion_bd.execute(consulta)).scalar_one_or_none()
        if sesion is not None:
            nombre = sesion.nombre_dispositivo
            modelo = modelo or (sesion.dispositivo or {}).get("modelo")
    visualizacion = Visualizacion(
        usuario_id=senal.usuario_id,
        perfil_id=senal.perfil_id,
        conexion_id=senal.conexion_id,
        aparato_id=senal.aparato_id,
        nombre_dispositivo=nombre,
        dispositivo=senal.dispositivo,
        modelo=str(modelo)[:200] if modelo else None,
        version_app=senal.version_app,
        ip=senal.ip,
        tipo_contenido=senal.tipo_contenido,
        contenido_id=senal.contenido_id,
        serie_id=senal.serie_id,
        titulo=senal.titulo,
        detalle=senal.detalle,
        iniciado_en=ahora,
        ultima_senal_en=ahora,
        segundos_vistos=None if senal.inicio else 0.0,
        posicion_inicial=senal.posicion,
        posicion_final=senal.posicion,
        duracion_segundos=senal.duracion,
    )
    sesion_bd.add(visualizacion)
    if random.random() < 0.01:
        await sesion_bd.execute(
            delete(Visualizacion).where(
                Visualizacion.iniciado_en < ahora - timedelta(days=DIAS_GUARDADOS)
            )
        )
    return visualizacion


def _continuar(visualizacion: Visualizacion, senal: Senal, ahora: datetime) -> None:
    for campo in DATOS_QUE_SE_COMPLETAN:
        if getattr(visualizacion, campo) is None and getattr(senal, campo) is not None:
            setattr(visualizacion, campo, getattr(senal, campo))
    if senal.duracion is not None:
        visualizacion.duracion_segundos = senal.duracion
    if senal.inicio:
        return
    transcurridos = (ahora - visualizacion.ultima_senal_en).total_seconds()
    avance = None
    if senal.posicion is not None and visualizacion.posicion_final is not None:
        avance = senal.posicion - visualizacion.posicion_final
    visualizacion.segundos_vistos = (visualizacion.segundos_vistos or 0.0) + segundos_que_suma(
        transcurridos, avance
    )
    visualizacion.ultima_senal_en = ahora
    if senal.posicion is not None:
        if visualizacion.posicion_inicial is None:
            visualizacion.posicion_inicial = senal.posicion
        visualizacion.posicion_final = senal.posicion


async def _anotar(sesion_bd: AsyncSession, senal: Senal) -> None:
    await sesion_bd.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:usuario, 0))"),
        {"usuario": str(senal.usuario_id)},
    )
    ahora = datetime.now(UTC)
    anterior = await _ultima_del_aparato(sesion_bd, senal)
    if anterior is not None and _continua(anterior, senal, ahora):
        _continuar(anterior, senal, ahora)
    else:
        await _abrir(sesion_bd, senal, ahora)
    await sesion_bd.flush()


async def anotar(sesion_bd: AsyncSession, senal: Senal) -> None:
    try:
        async with sesion_bd.begin_nested():
            await _anotar(sesion_bd, senal)
    except SQLAlchemyError:
        registro.exception("No se pudo anotar la visualización")
