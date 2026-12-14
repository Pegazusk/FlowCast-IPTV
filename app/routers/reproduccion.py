from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, status

from app.routers.catalogo import (
    SEGUNDOS_FICHAS,
    SEGUNDOS_LISTAS,
    ConexionPropia,
    Control,
    _categorias_bloqueadas,
    _consultar,
    _esta_bloqueado,
    _lista_completa,
)
from app.routers.conexiones import ClienteHTTP
from app.schemas.reproduccion import RespuestaReproduccion
from app.services import cache, identidad, xtream

router = APIRouter(prefix="/conexiones/{conexion_id}/reproducir", tags=["reproduccion"])

EXTENSION_POR_DEFECTO = "mp4"


async def _ficha_o_none(clave: str, llamada, tolerar_ausencia: bool):
    try:
        return await _consultar(clave, SEGUNDOS_FICHAS, llamada)
    except HTTPException as error:
        if tolerar_ausencia and error.status_code == status.HTTP_404_NOT_FOUND:
            return None
        raise


async def _de_la_lista(contexto, cliente, tipo: str, contenido_id: str):
    elementos = await _lista_completa(contexto, cliente, tipo)
    return next((e for e in elementos if e.id == contenido_id), None)


def _o_422(construir):
    try:
        return construir()
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)) from None


Detectar = Annotated[
    bool,
    Query(description="Leer los primeros bytes del video para usar su extensión real"),
]


async def _extension_real(
    contexto, cliente, tipo: str, contenido_id: str, extension: str, construir
):
    url = _o_422(lambda: construir(contexto.credenciales, contenido_id, extension))
    real = await cache.obtener_o_calcular(
        contexto.clave("extension", tipo, contenido_id),
        lambda: xtream.detectar_extension(url, cliente=cliente),
        SEGUNDOS_FICHAS,
    )
    return real or extension


@router.get("/en-vivo/{canal_id}", response_model=RespuestaReproduccion)
async def reproducir_en_vivo(
    contexto: ConexionPropia,
    cliente: ClienteHTTP,
    control: Control,
    tareas: BackgroundTasks,
    canal_id: str,
    formato: Annotated[
        xtream.FormatoEnVivo | None,
        Query(description="m3u8 (HLS) o ts. Sin él se elige el mejor que permita el proveedor"),
    ] = None,
) -> RespuestaReproduccion:
    canales = await _consultar(
        contexto.clave("canales", "todas"),
        SEGUNDOS_LISTAS,
        lambda: xtream.obtener_canales(contexto.credenciales, None, cliente=cliente),
    )
    canal = next((c for c in canales if c.id == canal_id), None)
    if canal is not None:
        bloqueadas = await _categorias_bloqueadas(contexto, cliente, control.bloqueos, "en_vivo")
        control.exigir(_esta_bloqueado(canal, bloqueadas))
    elegido = xtream.elegir_formato_en_vivo(contexto.conexion.formatos_salida_permitidos, formato)
    url = _o_422(lambda: xtream.url_en_vivo(contexto.credenciales, canal_id, elegido))
    if canal is not None:
        tareas.add_task(
            identidad.capturar, contexto.credenciales.url_base, lambda: [identidad.de_canal(canal)]
        )
    return RespuestaReproduccion(
        url=url, formato=elegido, tipo_contenido="en_vivo", contenido_id=canal_id
    )


@router.get("/peliculas/{pelicula_id}", response_model=RespuestaReproduccion)
async def reproducir_pelicula(
    contexto: ConexionPropia,
    cliente: ClienteHTTP,
    control: Control,
    tareas: BackgroundTasks,
    pelicula_id: str,
    extension: Annotated[
        str | None, Query(description="mp4, mkv... Si falta se consulta la ficha")
    ] = None,
    detectar: Detectar = False,
) -> RespuestaReproduccion:
    ficha = await _ficha_o_none(
        contexto.clave("pelicula", pelicula_id),
        lambda: xtream.obtener_ficha_pelicula(contexto.credenciales, pelicula_id, cliente=cliente),
        tolerar_ausencia=extension is not None,
    )
    if ficha is not None:
        pelicula = ficha.pelicula
    else:
        pelicula = await _de_la_lista(contexto, cliente, "pelicula", pelicula_id)
    if pelicula is not None:
        bloqueadas = await _categorias_bloqueadas(contexto, cliente, control.bloqueos, "pelicula")
        control.exigir(_esta_bloqueado(pelicula, bloqueadas))
    if extension is None:
        extension = ficha.pelicula.extension or EXTENSION_POR_DEFECTO
    if detectar:
        extension = await _extension_real(
            contexto, cliente, "pelicula", pelicula_id, extension, xtream.url_pelicula
        )
    url = _o_422(lambda: xtream.url_pelicula(contexto.credenciales, pelicula_id, extension))
    if ficha is not None:
        tareas.add_task(
            identidad.capturar,
            contexto.credenciales.url_base,
            lambda: [identidad.de_ficha_pelicula(ficha, pelicula_id)],
        )
    elif pelicula is not None:
        tareas.add_task(
            identidad.capturar,
            contexto.credenciales.url_base,
            lambda: [identidad.de_pelicula(pelicula)],
        )
    return RespuestaReproduccion(
        url=url, formato=extension, tipo_contenido="pelicula", contenido_id=pelicula_id
    )


@router.get("/series/{serie_id}/episodios/{episodio_id}", response_model=RespuestaReproduccion)
async def reproducir_episodio(
    contexto: ConexionPropia,
    cliente: ClienteHTTP,
    control: Control,
    tareas: BackgroundTasks,
    serie_id: str,
    episodio_id: str,
    extension: Annotated[
        str | None, Query(description="mp4, mkv... Si falta se busca en la ficha de la serie")
    ] = None,
    detectar: Detectar = False,
) -> RespuestaReproduccion:
    ficha = await _consultar(
        contexto.clave("serie", serie_id),
        SEGUNDOS_FICHAS,
        lambda: xtream.obtener_ficha_serie(contexto.credenciales, serie_id, cliente=cliente),
    )
    bloqueadas = await _categorias_bloqueadas(contexto, cliente, control.bloqueos, "serie")
    control.exigir(_esta_bloqueado(ficha.serie, bloqueadas))
    episodio = next(
        (
            e
            for temporada in ficha.temporadas
            for e in temporada.episodios
            if episodio_id in (e.id, *e.alternos)
        ),
        None,
    )
    if episodio is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, detail="Ese episodio no pertenece a la serie"
        )
    if extension is None:
        extension = episodio.extension_de(episodio_id) or EXTENSION_POR_DEFECTO
    if detectar:
        extension = await _extension_real(
            contexto, cliente, "episodio", episodio_id, extension, xtream.url_episodio
        )
    url = _o_422(lambda: xtream.url_episodio(contexto.credenciales, episodio_id, extension))
    tareas.add_task(
        identidad.capturar,
        contexto.credenciales.url_base,
        lambda: [
            identidad.de_serie(ficha.serie, de_ficha=True),
            identidad.de_episodio(serie_id, episodio, episodio_id),
        ],
    )
    return RespuestaReproduccion(
        url=url, formato=extension, tipo_contenido="episodio", contenido_id=episodio_id
    )
