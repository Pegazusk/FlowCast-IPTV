from datetime import datetime

from sqlalchemy import DateTime, SmallInteger, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class IdentidadContenido(Base):
    __tablename__ = "identidad_contenido"

    servidor_huella: Mapped[str] = mapped_column(primary_key=True)
    tipo_contenido: Mapped[str] = mapped_column(String(10), primary_key=True)
    contenido_id: Mapped[str] = mapped_column(primary_key=True)
    serie_id: Mapped[str | None]
    nombre: Mapped[str]
    clave_nombre: Mapped[str]
    anio: Mapped[int | None] = mapped_column(SmallInteger)
    idioma: Mapped[str | None]
    tmdb_id: Mapped[str | None]
    temporada: Mapped[int | None] = mapped_column(SmallInteger)
    episodio: Mapped[int | None] = mapped_column(SmallInteger)
    duracion_segundos: Mapped[int | None]
    epg_id: Mapped[str | None]
    portada: Mapped[str | None]
    actualizado_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    revisado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
