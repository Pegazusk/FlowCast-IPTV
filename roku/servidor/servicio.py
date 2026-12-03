import asyncio
import hashlib
import os
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from playwright.async_api import Error as BrowserError
from pydantic import BaseModel, Field, StringConstraints

from renderizador import ESTADO, Renderizador

CORTA = Annotated[str, StringConstraints(max_length=180)]
SESION = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{16,80}$")]


class Dispositivo:
    __slots__ = ("huella", "render", "cerrojo")

    def __init__(self, huella: str):
        self.huella = huella
        self.render = Renderizador(huella)
        self.cerrojo = asyncio.Lock()


class Apertura(BaseModel):
    sesion: SESION
    modelo: CORTA = "Roku TV"
    protocolo: int


class Entrada(BaseModel):
    id: CORTA
    texto: str = Field(default="", max_length=512)
    cancelar: bool = False


class Pista(BaseModel):
    id: CORTA
    idioma: CORTA = ""


class Video(BaseModel):
    id: CORTA
    estado: CORTA
    segundo: float = Field(ge=0, allow_inf_nan=False)
    duracion: float = Field(ge=0, allow_inf_nan=False)
    audios: list[Pista] = Field(default_factory=list,max_length=128)
    textos: list[Pista] = Field(default_factory=list,max_length=128)
    audio: CORTA = ""
    texto: CORTA = ""
    error: CORTA = ""


class Intercambio(BaseModel):
    sesion: SESION
    secuencia: int = Field(ge=1)
    imagen: CORTA = ""
    teclas: list[Literal["up","down","left","right","ok","back","play","rewind","fastforward","replay"]] = Field(default_factory=list,max_length=24)
    entrada: Entrada | None = None
    video: Video | None = None


def _cargar_dispositivos() -> dict[str, Dispositivo]:
    ruta = Path(os.environ["FLOWCAST_DISPOSITIVO"])
    archivos = sorted(ruta.iterdir()) if ruta.is_dir() else [ruta]
    dispositivos: dict[str, Dispositivo] = {}
    for archivo in archivos:
        if not archivo.is_file():
            continue
        for linea in archivo.read_text().splitlines():
            huella = linea.strip()
            if len(huella) == 64 and all(c in "0123456789abcdef" for c in huella):
                dispositivos[huella] = Dispositivo(huella)
    if not dispositivos:
        raise ValueError("Falta la vinculación del cascarón")
    return dispositivos


async def caducar(app):
    while True:
        await asyncio.sleep(15)
        for disp in app.state.dispositivos.values():
            async with disp.cerrojo:
                if disp.render.cliente and time.monotonic() - disp.render.ultimo > 90:
                    await disp.render.cerrar()


@asynccontextmanager
async def vida(app):
    ESTADO.mkdir(exist_ok=True, parents=True, mode=0o700)
    app.state.dispositivos = _cargar_dispositivos()
    tarea = asyncio.create_task(caducar(app))
    try:
        yield
    finally:
        tarea.cancel()
        with suppress(asyncio.CancelledError):
            await tarea
        for disp in app.state.dispositivos.values():
            await disp.render.cerrar()


app = FastAPI(lifespan=vida, docs_url=None, redoc_url=None, openapi_url=None)


def _identificar(req: Request) -> Dispositivo | None:
    auth = req.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return None
    huella = hashlib.sha256(auth[7:].encode()).hexdigest()
    return req.app.state.dispositivos.get(huella)


@app.middleware("http")
async def privado(req: Request, siguiente):
    dispositivo = _identificar(req)
    if dispositivo is None:
        return JSONResponse({"detalle":"Dispositivo no vinculado"}, status_code=401, headers={"Cache-Control":"no-store"})
    if req.method == "POST":
        tam = req.headers.get("content-length","")
        if not tam.isdigit() or int(tam) > 65536:
            return JSONResponse({"detalle":"Petición demasiado grande"}, status_code=413)
    req.state.dispositivo = dispositivo
    try:
        resp = await siguiente(req)
    except BrowserError:
        async with dispositivo.cerrojo:
            await dispositivo.render.cerrar()
        return JSONResponse({"detalle":"Reinicia la sesión del cascarón"}, status_code=409)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/roku/abrir")
async def abrir(datos: Apertura, req: Request):
    if datos.protocolo != 1:
        raise HTTPException(426, "Actualiza el cascarón Roku")
    disp = req.state.dispositivo
    async with disp.cerrojo:
        await disp.render.abrir(datos.sesion,datos.modelo)
        return await disp.render.pantalla("")


@app.post("/roku/intercambio")
async def intercambio(datos: Intercambio, req: Request):
    disp = req.state.dispositivo
    async with disp.cerrojo:
        return await disp.render.intercambiar(datos)
