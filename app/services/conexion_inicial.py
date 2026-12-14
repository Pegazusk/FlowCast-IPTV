import uuid
from urllib.parse import urlsplit

import httpx2 as httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import cifrado
from app.config import configuracion
from app.models import ConexionXtream, CuentaProveedor, Usuario
from app.services import cache, xtream


def esta_configurada() -> bool:
    return bool(
        configuracion.conexion_inicial_url
        and configuracion.conexion_inicial_usuario
        and configuracion.conexion_inicial_contrasena
    )


async def cuenta_predeterminada(sesion_bd: AsyncSession) -> CuentaProveedor | None:
    consulta = select(CuentaProveedor).where(CuentaProveedor.predeterminada.is_(True)).limit(1)
    return (await sesion_bd.execute(consulta)).scalar_one_or_none()


def del_mismo_servidor(conexiones: list[ConexionXtream], url_base: str) -> ConexionXtream | None:
    servidor = cifrado.calcular_huella_servidor(url_base)
    for conexion in conexiones:
        try:
            if cifrado.calcular_huella_servidor(conexion.url_base) == servidor:
                return conexion
        except ValueError:
            continue
    return None


def guardada_para(
    conexiones: list[ConexionXtream],
    url_base: str,
    nombre_usuario: str,
    cuenta_id: uuid.UUID | None = None,
) -> ConexionXtream | None:
    guardadas = sorted(
        (conexion for conexion in conexiones if conexion.archivada_en is not None),
        key=lambda conexion: conexion.archivada_en,
        reverse=True,
    )
    huella = cifrado.calcular_huella(url_base, nombre_usuario)
    for conexion in guardadas:
        if conexion.huella == huella:
            return conexion
    if cuenta_id is not None:
        for conexion in guardadas:
            if conexion.cuenta_proveedor_id == cuenta_id:
                return conexion
    return del_mismo_servidor(guardadas, url_base)


async def asegurar_conexion_inicial(
    sesion_bd: AsyncSession, usuario: Usuario, cliente: httpx.AsyncClient
) -> ConexionXtream | None:
    cuenta = await cuenta_predeterminada(sesion_bd)
    if cuenta is None and not esta_configurada():
        return None
    if cuenta is not None:
        url_base, nombre_usuario, contrasena = (
            cuenta.url_base,
            cuenta.nombre_usuario,
            cuenta.contrasena,
        )
    else:
        url_base = xtream.normalizar_url_base(configuracion.conexion_inicial_url)
        nombre_usuario = configuracion.conexion_inicial_usuario
        contrasena = configuracion.conexion_inicial_contrasena

    activa = select(ConexionXtream.id).where(
        ConexionXtream.usuario_id == usuario.id, ConexionXtream.archivada_en.is_(None)
    )
    if (await sesion_bd.execute(activa.limit(1))).first() is not None:
        return None

    etiqueta = (
        (cuenta.etiqueta if cuenta else configuracion.conexion_inicial_etiqueta)
        or urlsplit(url_base).hostname
        or url_base
    )
    propias = select(ConexionXtream).where(ConexionXtream.usuario_id == usuario.id)
    conexion = guardada_para(
        list((await sesion_bd.execute(propias)).scalars()),
        url_base,
        nombre_usuario,
        cuenta.id if cuenta is not None else None,
    )
    if conexion is None:
        conexion = ConexionXtream.nueva(
            usuario_id=usuario.id,
            etiqueta=etiqueta,
            url_base=url_base,
            nombre_usuario=nombre_usuario,
            contrasena=contrasena,
        )
        sesion_bd.add(conexion)
    else:
        if conexion.huella != cifrado.calcular_huella(url_base, nombre_usuario):
            conexion.cuenta_proveedor_id = None
        conexion.etiqueta = etiqueta
        conexion.poner_credenciales(url_base, nombre_usuario, contrasena)
        conexion.archivada_en = None
        cache.invalidar(f"conexion:{conexion.id}:")
    if cuenta is not None:
        conexion.cuenta_proveedor_id = cuenta.id
    try:
        info = await xtream.validar_credenciales(
            url_base, nombre_usuario, contrasena, cliente=cliente
        )
        conexion.actualizar_desde_info(info)
    except xtream.ErrorXtream:
        pass
    await sesion_bd.flush()
    return conexion
