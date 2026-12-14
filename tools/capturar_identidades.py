import argparse
import asyncio
import sys

from app.db import motor
from app.services import identidad


async def principal(simular: bool) -> int:
    try:
        resumen = await identidad.capturar_biblioteca(simular=simular)
    except identidad.ERRORES_DE_CAPTURA as error:
        print(f"La captura se interrumpió ({identidad.motivo(error)})")
        return 1
    finally:
        await motor.dispose()
    for linea in resumen.lineas():
        print(linea)
    return 1 if resumen.errores else 0


if __name__ == "__main__":
    analizador = argparse.ArgumentParser(
        description="Guarda la identidad estable del contenido que la biblioteca referencia"
    )
    analizador.add_argument(
        "--simular",
        action="store_true",
        help="Informa de lo que haría sin escribir en la base ni pedir fichas de series",
    )
    sys.exit(asyncio.run(principal(analizador.parse_args().simular)))
