import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.eventos import TipoContenidoEvento


class SolicitudLatido(BaseModel):
    tipo_contenido: TipoContenidoEvento
    contenido_id: str = Field(min_length=1, max_length=100)
    serie_id: str | None = Field(default=None, max_length=100)
    perfil_id: uuid.UUID | None = None
    titulo: str | None = Field(default=None, max_length=300)
    detalle: str | None = Field(default=None, max_length=300)
    dispositivo: str | None = Field(default=None, max_length=20)
    modelo: str | None = Field(default=None, max_length=120)
    version_app: str | None = Field(default=None, max_length=40)
    posicion_segundos: float | None = Field(default=None, ge=0)
    duracion_segundos: float | None = Field(default=None, gt=0)


class VisualizacionRegistrada(BaseModel):
    id: int
    iniciado_en: datetime
    ultima_senal_en: datetime
    segundos_vistos: float | None
    usuario_id: uuid.UUID
    usuario: str | None
    perfil: str | None
    aparato_id: uuid.UUID | None
    nombre_dispositivo: str | None
    dispositivo: str | None
    modelo: str | None
    version_app: str | None
    ip: str | None
    tipo_contenido: str
    contenido_id: str
    serie_id: str | None
    titulo: str | None
    detalle: str | None
    posicion_inicial: float | None
    posicion_final: float | None
    duracion_segundos: float | None


class AparatoConActividad(BaseModel):
    aparato_id: uuid.UUID | None
    usuario_id: uuid.UUID
    usuario: str | None
    nombre_dispositivo: str | None
    dispositivo: str | None
    modelo: str | None
    version_app: str | None
    ip: str | None
    reproducciones: int
    segundos_vistos: float
    ultima_senal_en: datetime
