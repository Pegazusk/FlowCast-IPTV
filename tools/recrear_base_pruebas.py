import os
import sys
from pathlib import Path

import psycopg
from dotenv import dotenv_values
from sqlalchemy.engine import make_url

RAIZ = Path(__file__).resolve().parent.parent
VARIABLE = "URL_BASE_DATOS_PRUEBAS"


def main() -> None:
    url = os.environ.get(VARIABLE) or dotenv_values(RAIZ / ".env").get(VARIABLE)
    if not url:
        sys.exit(f"Falta {VARIABLE} en el entorno o en .env")
    destino = make_url(url)
    if "prueba" not in (destino.database or ""):
        sys.exit(f"{VARIABLE} debe apuntar a una base cuyo nombre contenga «prueba»")
    esquema = (RAIZ / "db" / "01_esquema.sql").read_text()
    with psycopg.connect(
        host=destino.host,
        port=destino.port,
        user=destino.username,
        password=destino.password,
        dbname=destino.database,
        autocommit=True,
    ) as conexion:
        conexion.execute("DROP SCHEMA public CASCADE")
        conexion.execute("CREATE SCHEMA public")
        conexion.execute(esquema)
    print(f"Base {destino.database} recreada con db/01_esquema.sql")


if __name__ == "__main__":
    main()
