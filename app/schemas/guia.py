from datetime import datetime

from pydantic import BaseModel, ConfigDict


class _Esquema(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ProgramaGuia(_Esquema):
    titulo: str
    descripcion: str | None
    inicio: datetime
    fin: datetime


class CanalEnGuia(_Esquema):
    canal_id: str
    programas: list[ProgramaGuia]


class RespuestaGuia(_Esquema):
    desde: datetime
    hasta: datetime
    canales: list[CanalEnGuia]


class AhoraDeCanal(_Esquema):
    canal_id: str
    ahora: ProgramaGuia | None
    despues: ProgramaGuia | None


class EstadoGuia(_Esquema):
    canales_con_guia: int
    programas: int
    descargada_en: datetime
