from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, Integer, Numeric, SmallInteger, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class CalificacionOmdb(Base):
    __tablename__ = "calificacion_omdb"

    tipo_contenido: Mapped[str] = mapped_column(String(10), primary_key=True)
    referencia: Mapped[str] = mapped_column(primary_key=True)
    imdb_id: Mapped[str | None]
    imdb: Mapped[Decimal | None] = mapped_column(Numeric(3, 1))
    imdb_votos: Mapped[int | None] = mapped_column(Integer)
    rotten_tomatoes: Mapped[int | None] = mapped_column(SmallInteger)
    metacritic: Mapped[int | None] = mapped_column(SmallInteger)
    consultado_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
