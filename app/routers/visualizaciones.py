import csv
import io
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import Select, func, select, text

from app.deps import AdministradorActual, SesionBD, obtener_administrador
from app.models import Perfil, Usuario, Visualizacion
from app.schemas.eventos import TipoContenidoEvento
from app.schemas.visualizaciones import AparatoConActividad, VisualizacionRegistrada
from app.services.visualizaciones import DIAS_GUARDADOS

router = APIRouter(
    prefix="/admin/api/visualizaciones",
    tags=["visualizaciones"],
    dependencies=[Depends(obtener_administrador)],
)

ZONA_HORARIA = ZoneInfo("America/Mexico_City")
MAXIMO_EXPORTADO = 20000
NOMBRES_DE_TIPO = {"en_vivo": "Canal", "pelicula": "Película", "episodio": "Serie"}
COLUMNAS = (
    "inicio",
    "fin",
    "minutos_vistos",
    "usuario",
    "perfil",
    "dispositivo",
    "plataforma",
    "modelo",
    "version_app",
    "ip",
    "tipo",
    "titulo",
    "detalle",
    "desde_minuto",
    "hasta_minuto",
    "duracion_minutos",
    "aparato_id",
    "contenido_id",
)

Dias = Annotated[int, Query(ge=1, le=DIAS_GUARDADOS)]
FiltroUsuario = Annotated[uuid.UUID | None, Query()]
FiltroAparato = Annotated[uuid.UUID | None, Query()]
FiltroTipo = Annotated[TipoContenidoEvento | None, Query()]
FiltroTexto = Annotated[str | None, Query(max_length=100)]


def _consulta(
    dias: int,
    usuario_id: uuid.UUID | None,
    aparato_id: uuid.UUID | None,
    tipo_contenido: str | None,
    buscar: str | None,
) -> Select:
    consulta = (
        select(Visualizacion, func.coalesce(Usuario.nombre_usuario, Usuario.nombre), Perfil.nombre)
        .join(Usuario, Usuario.id == Visualizacion.usuario_id)
        .outerjoin(Perfil, Perfil.id == Visualizacion.perfil_id)
        .where(Visualizacion.iniciado_en >= datetime.now(UTC) - timedelta(days=dias))
    )
    if usuario_id is not None:
        consulta = consulta.where(Visualizacion.usuario_id == usuario_id)
    if aparato_id is not None:
        consulta = consulta.where(Visualizacion.aparato_id == aparato_id)
    if tipo_contenido is not None:
        consulta = consulta.where(Visualizacion.tipo_contenido == tipo_contenido)
    if buscar and buscar.strip():
        patron = buscar.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        consulta = consulta.where(Visualizacion.titulo.ilike(f"%{patron}%", escape="\\"))
    return consulta.order_by(Visualizacion.iniciado_en.desc(), Visualizacion.id.desc())


def _registrada(
    visualizacion: Visualizacion, usuario: str | None, perfil: str | None
) -> VisualizacionRegistrada:
    return VisualizacionRegistrada(
        id=visualizacion.id,
        iniciado_en=visualizacion.iniciado_en,
        ultima_senal_en=visualizacion.ultima_senal_en,
        segundos_vistos=visualizacion.segundos_vistos,
        usuario_id=visualizacion.usuario_id,
        usuario=usuario,
        perfil=perfil,
        aparato_id=visualizacion.aparato_id,
        nombre_dispositivo=visualizacion.nombre_dispositivo,
        dispositivo=visualizacion.dispositivo,
        modelo=visualizacion.modelo,
        version_app=visualizacion.version_app,
        ip=visualizacion.ip,
        tipo_contenido=visualizacion.tipo_contenido,
        contenido_id=visualizacion.contenido_id,
        serie_id=visualizacion.serie_id,
        titulo=visualizacion.titulo,
        detalle=visualizacion.detalle,
        posicion_inicial=visualizacion.posicion_inicial,
        posicion_final=visualizacion.posicion_final,
        duracion_segundos=visualizacion.duracion_segundos,
    )


@router.get("", response_model=list[VisualizacionRegistrada])
async def listar_visualizaciones(
    _administrador: AdministradorActual,
    sesion_bd: SesionBD,
    dias: Dias = 7,
    usuario_id: FiltroUsuario = None,
    aparato_id: FiltroAparato = None,
    tipo_contenido: FiltroTipo = None,
    buscar: FiltroTexto = None,
    limite: Annotated[int, Query(ge=1, le=1000)] = 200,
    desde: Annotated[int, Query(ge=0)] = 0,
) -> list[VisualizacionRegistrada]:
    consulta = _consulta(dias, usuario_id, aparato_id, tipo_contenido, buscar)
    filas = (await sesion_bd.execute(consulta.limit(limite).offset(desde))).all()
    return [_registrada(*fila) for fila in filas]


@router.get("/aparatos", response_model=list[AparatoConActividad])
async def aparatos_con_actividad(
    _administrador: AdministradorActual, sesion_bd: SesionBD, dias: Dias = 7
) -> list[AparatoConActividad]:
    def ultimo(columna: str) -> str:
        return (
            f"(array_agg(v.{columna} ORDER BY v.ultima_senal_en DESC)"
            f" FILTER (WHERE v.{columna} IS NOT NULL))[1]"
        )

    consulta = text(
        f"""SELECT v.aparato_id, v.usuario_id, coalesce(u.nombre_usuario, u.nombre),
                   {ultimo("nombre_dispositivo")}, {ultimo("dispositivo")}, {ultimo("modelo")},
                   {ultimo("version_app")}, {ultimo("ip")},
                   count(*), coalesce(sum(v.segundos_vistos), 0), max(v.ultima_senal_en)
            FROM visualizacion v JOIN usuario u ON u.id = v.usuario_id
            WHERE v.iniciado_en >= now() - make_interval(days => :dias)
            GROUP BY v.aparato_id, v.usuario_id, 3
            ORDER BY 10 DESC, 11 DESC"""
    )
    filas = (await sesion_bd.execute(consulta, {"dias": dias})).all()
    campos = list(AparatoConActividad.model_fields)
    return [AparatoConActividad(**dict(zip(campos, fila, strict=True))) for fila in filas]


def _hora_local(momento: datetime) -> str:
    return momento.astimezone(ZONA_HORARIA).strftime("%Y-%m-%d %H:%M:%S")


def _minutos(segundos: float | None) -> str:
    return "" if segundos is None else f"{segundos / 60:.1f}"


def _celda(valor: object) -> str:
    escrito = "" if valor is None else str(valor)
    return f"'{escrito}" if escrito[:1] in ("=", "+", "-", "@") else escrito


@router.get("/exportar")
async def exportar_visualizaciones(
    _administrador: AdministradorActual,
    sesion_bd: SesionBD,
    dias: Dias = 30,
    usuario_id: FiltroUsuario = None,
    aparato_id: FiltroAparato = None,
    tipo_contenido: FiltroTipo = None,
    buscar: FiltroTexto = None,
) -> Response:
    consulta = _consulta(dias, usuario_id, aparato_id, tipo_contenido, buscar)
    filas = (await sesion_bd.execute(consulta.limit(MAXIMO_EXPORTADO))).all()
    salida = io.StringIO()
    escritor = csv.writer(salida)
    escritor.writerow(COLUMNAS)
    for visualizacion, usuario, perfil in filas:
        medido = visualizacion.segundos_vistos is not None
        escritor.writerow(
            _celda(valor)
            for valor in (
                _hora_local(visualizacion.iniciado_en),
                _hora_local(visualizacion.ultima_senal_en) if medido else "",
                _minutos(visualizacion.segundos_vistos),
                usuario,
                perfil,
                visualizacion.nombre_dispositivo,
                visualizacion.dispositivo,
                visualizacion.modelo,
                visualizacion.version_app,
                visualizacion.ip,
                NOMBRES_DE_TIPO.get(visualizacion.tipo_contenido, visualizacion.tipo_contenido),
                visualizacion.titulo,
                visualizacion.detalle,
                _minutos(visualizacion.posicion_inicial),
                _minutos(visualizacion.posicion_final),
                _minutos(visualizacion.duracion_segundos),
                visualizacion.aparato_id,
                visualizacion.contenido_id,
            )
        )
    return Response(
        content="﻿" + salida.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="flowcast-actividad.csv"'},
    )
