import asyncio
import hashlib
import secrets
import uuid
import weakref
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from app.config import configuracion

_hasheador = PasswordHasher()
HILOS_ARGON2 = 2


def generar_hash_contrasena(contrasena: str) -> str:
    return _hasheador.hash(contrasena)


def verificar_contrasena(contrasena: str, hash_contrasena: str) -> bool:
    try:
        return _hasheador.verify(hash_contrasena, contrasena)
    except (VerifyMismatchError, InvalidHashError):
        return False


_cupos_argon2: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    weakref.WeakKeyDictionary()
)


def _cupo_argon2() -> asyncio.Semaphore:
    bucle = asyncio.get_running_loop()
    cupo = _cupos_argon2.get(bucle)
    if cupo is None:
        cupo = asyncio.Semaphore(HILOS_ARGON2)
        _cupos_argon2[bucle] = cupo
    return cupo


async def verificar_contrasena_en_hilo(contrasena: str, hash_contrasena: str) -> bool:
    async with _cupo_argon2():
        return await asyncio.to_thread(verificar_contrasena, contrasena, hash_contrasena)


async def generar_hash_contrasena_en_hilo(contrasena: str) -> str:
    async with _cupo_argon2():
        return await asyncio.to_thread(generar_hash_contrasena, contrasena)


ALGORITMO = "HS256"


def crear_token_acceso(usuario_id: uuid.UUID, aparato_id: uuid.UUID | None = None) -> str:
    ahora = datetime.now(UTC)
    contenido = {
        "sub": str(usuario_id),
        "iat": ahora,
        "exp": ahora + timedelta(minutes=configuracion.minutos_token_acceso),
        "type": "access",
    }
    if aparato_id is not None:
        contenido["aparato"] = str(aparato_id)
    return jwt.encode(contenido, configuracion.clave_secreta, algorithm=ALGORITMO)


def _contenido_del_token(token: str) -> dict[str, Any]:
    contenido = jwt.decode(
        token,
        configuracion.clave_secreta,
        algorithms=[ALGORITMO],
        options={"require": ["sub", "exp"]},
    )
    if contenido.get("type") != "access":
        raise jwt.InvalidTokenError("no es un token de acceso")
    return contenido


def decodificar_token_acceso(token: str) -> uuid.UUID:
    contenido = _contenido_del_token(token)
    try:
        return uuid.UUID(contenido["sub"])
    except ValueError as error:
        raise jwt.InvalidTokenError("sub no es un uuid") from error


def aparato_del_token(token: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(_contenido_del_token(token).get("aparato")))
    except (jwt.InvalidTokenError, ValueError):
        return None


def generar_token_refresco() -> str:
    return secrets.token_hex(32)


def calcular_hash_token_refresco(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def caducidad_token_refresco() -> datetime:
    return datetime.now(UTC) + timedelta(days=configuracion.dias_token_refresco)
