import asyncio
import base64
import hashlib
import json
import mimetypes
import os
import re
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

from fastapi import HTTPException
from playwright.async_api import Error as BrowserError
from playwright.async_api import async_playwright

from imagenes import Imagenes

RAIZ = Path(__file__).parent
ORIGEN = os.environ.get("FLOWCAST_ORIGEN", "http://127.0.0.1:8000").rstrip("/")
PLATAFORMA = os.environ.get("FLOWCAST_PLATAFORMA", "webos")
PUERTO_DEPURACION = os.environ.get("FLOWCAST_DEPURACION", "")
CALIDAD = min(100, max(50, int(os.environ.get("FLOWCAST_CALIDAD", "92"))))
WEBOS = Path(os.environ.get("FLOWCAST_WEBOS", RAIZ / "webos")).resolve()
ESTADO = Path(os.environ.get("FLOWCAST_ESTADO", "/var/lib/flowcast-roku"))
TECLAS = {"up": "ArrowUp", "down": "ArrowDown", "left": "ArrowLeft", "right": "ArrowRight",
          "ok": "Enter", "back": "Escape", "play": "Space", "fastforward": "MediaTrackNext",
          "rewind": "MediaTrackPrevious", "replay": "MediaTrackPrevious"}
API = re.compile(r"^/(?:auth|perfiles|conexiones|eventos|deportes|plataformas|personas|control-parental|musica)(?:/|$)")
VERSION = re.compile(r"^[a-f0-9]{12}$")
AJUSTES = {"sinAmbiente": True}
AGENTE = "Mozilla/5.0 (WebOS; FlowCast Roku) AppleWebKit/537.36 Chrome/137.0 Safari/537.36"
SIN_TRAILER = ('<body style="background:#141414;color:white;font:32px Arial;text-align:center;padding:15%">'
               "El tráiler de YouTube no está disponible en este reproductor.</body>")


class Navegador:
    def __init__(self):
        self.pw = None
        self.browser = None
        self.contextos = 0
        self.cerrojo = asyncio.Lock()

    async def contexto(self, estado):
        async with self.cerrojo:
            if self.browser is None or not self.browser.is_connected():
                await self._apagar()
                self.pw = await async_playwright().start()
                self.browser = await self.pw.chromium.launch(
                    executable_path=os.environ["FLOWCAST_CHROMIUM"], chromium_sandbox=True,
                    args=["--disable-dev-shm-usage", "--autoplay-policy=no-user-gesture-required",
                          "--disable-background-networking", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                          *([f"--remote-debugging-port={int(PUERTO_DEPURACION)}"] if PUERTO_DEPURACION else [])],
                )
            contexto = await self.browser.new_context(
                viewport={"width": 1920, "height": 1080}, device_scale_factor=2 / 3, user_agent=AGENTE,
                locale="es-MX", timezone_id="America/Mexico_City", storage_state=estado,
                accept_downloads=False, service_workers="block",
            )
            self.contextos += 1
            return contexto

    async def soltar(self, contexto):
        async with self.cerrojo:
            try:
                await contexto.close()
            except BrowserError:
                pass
            self.contextos = max(0, self.contextos - 1)
            if self.contextos == 0:
                await self._apagar()

    async def _apagar(self):
        if self.browser:
            try:
                await self.browser.close()
            except BrowserError:
                pass
        if self.pw:
            await self.pw.stop()
        self.browser = self.pw = None
        self.contextos = 0


NAVEGADOR = Navegador()


class Renderizador:
    def __init__(self, dispositivo):
        self.archivo = ESTADO / ("navegador-" + dispositivo + ".json")
        self.contexto = self.pagina = self.imagenes = None
        self.cliente = None
        self.ultimo = 0
        self.secuencia = 0
        self.revision = self.huella = ""
        self.imagen = b""
        self.formato = "jpeg"
        self.almacenado = None
        self.modelo = ""

    def manifiesto(self):
        datos = json.loads((WEBOS / "manifest.json").read_bytes())
        if not VERSION.fullmatch(datos["version"]) or datos["cargadorMinimo"] > 1:
            raise HTTPException(426, "La interfaz necesita otra versión del cascarón")
        return datos

    async def abrir(self, cliente, modelo):
        if self.cliente == cliente and self.pagina and not self.pagina.is_closed():
            self.ultimo = time.monotonic()
            return
        await self.cerrar()
        self.manifiesto()
        try:
            self.modelo = modelo
            estado = json.loads(self.archivo.read_bytes()) if self.archivo.exists() else None
            self.contexto = await NAVEGADOR.contexto(estado)
            self.imagenes = Imagenes()
            await self.contexto.route("**/*", self.ruta)
            await self.contexto.route_web_socket("**/*", lambda ws: ws.close())
            self.pagina = await self.contexto.new_page()
            self.pagina.on("popup", lambda p: asyncio.create_task(p.close()))
            await self.pagina.add_init_script(path=RAIZ / "puente.js")
            await self.pagina.goto(ORIGEN + "/roku/interfaz/", wait_until="domcontentloaded", timeout=10000)
            await self.pagina.wait_for_function("typeof app !== 'undefined' && !!window.CARGADOR?.versionApp", timeout=16000)
            await self.pagina.evaluate("document.fonts.ready.then(() => true)")
            self.cliente = cliente
            self.ultimo = time.monotonic()
            self.secuencia = 0
        except BaseException:
            await self.cerrar()
            raise

    def _cascaron(self):
        seguro = json.dumps(self.manifiesto()).replace("<", "\\u003c")
        return ('<!doctype html><html lang="es"><head><meta charset="utf-8">'
                '<meta name="viewport" content="width=1920,user-scalable=no">'
                '<style>html,body{margin:0;background:#141414}</style></head><body>'
                '<script>window.CARGADOR={servidor:location.origin,plataforma:' + json.dumps(PLATAFORMA) + ',version:1,ajustes:'
                + json.dumps(AJUSTES) + "};window.MANIFIESTO_LOCAL=" + seguro + ";</script>"
                '<script src="/roku/interfaz/cargador.js"></script></body></html>')

    async def _archivo_de_interfaz(self, route, ruta):
        nombre = ruta.removeprefix(f"/tv/{PLATAFORMA}/")
        if ruta.startswith("/roku/interfaz/"):
            nombre = self.manifiesto()["version"] + "/" + ruta.removeprefix("/roku/interfaz/")
        archivo = (WEBOS / nombre).resolve()
        if not archivo.is_relative_to(WEBOS) or not archivo.is_file():
            await route.fulfill(status=404)
        elif nombre.endswith("/js/reproductor-webos.js"):
            await route.fulfill(content_type="text/javascript", body="const reproductor = window.flowcastRoku.reproductor;")
        elif nombre.endswith("/js/entorno.js"):
            marca = json.dumps(self.modelo)
            await route.fulfill(content_type="text/javascript", body=archivo.read_text() +
                '\nentorno.nombre="roku";entorno.infoDispositivo=()=>({tipo:"Televisión",sistema:"Roku OS",modelo:'
                + marca + ",version_app:window.CARGADOR.versionApp});")
        else:
            await route.fulfill(path=archivo, content_type=mimetypes.guess_type(archivo.name)[0] or "application/octet-stream")

    async def ruta(self, route):
        req = route.request
        url = urlsplit(req.url)
        ruta = unquote(url.path)
        propio = f"{url.scheme}://{url.netloc}" == ORIGEN
        try:
            if propio and ruta == "/roku/interfaz/" and req.is_navigation_request():
                await route.fulfill(content_type="text/html; charset=utf-8", body=self._cascaron())
            elif propio and ruta == "/roku/interfaz/cargador.js":
                await route.fulfill(path=RAIZ / "cargador.js", content_type="text/javascript")
            elif propio and (ruta.startswith(f"/tv/{PLATAFORMA}/") or ruta.startswith("/roku/interfaz/")):
                await self._archivo_de_interfaz(route, ruta)
            elif propio and API.match(ruta) and req.resource_type in ("xhr", "fetch", "image"):
                res = await route.fetch(max_redirects=0, timeout=35000)
                try:
                    if 300 <= res.status < 400:
                        await route.fulfill(status=502)
                    else:
                        await route.fulfill(response=res)
                finally:
                    await res.dispose()
            elif req.resource_type == "image" and url.scheme in ("http", "https"):
                tipo, datos = await self.imagenes.obtener(req.url)
                await route.fulfill(content_type=tipo, body=datos)
            elif propio and ruta == "/trailer" and req.resource_type == "document":
                await route.fulfill(content_type="text/html; charset=utf-8", body=SIN_TRAILER)
            else:
                await route.abort()
        except Exception:
            try:
                await route.abort()
            except BrowserError:
                pass

    async def guardar(self):
        if not self.contexto or not self.cliente:
            return
        estado = await self.contexto.storage_state()
        datos = json.dumps(estado, ensure_ascii=False)
        if datos != self.almacenado:
            temporal = self.archivo.with_suffix(".tmp")
            with open(temporal, "w", opener=lambda p, f: os.open(p, f, 0o600)) as f:
                f.write(datos)
            os.replace(temporal, self.archivo)
            self.almacenado = datos

    async def cerrar(self):
        try:
            if self.pagina and not self.pagina.is_closed():
                await self.guardar()
        except BrowserError:
            pass
        finally:
            if self.contexto:
                await NAVEGADOR.soltar(self.contexto)
            if self.imagenes:
                await self.imagenes.cerrar()
            self.contexto = self.pagina = self.imagenes = None
            self.cliente = None
            self.revision = self.huella = ""
            self.imagen = b""

    async def intercambiar(self, evento):
        if self.cliente != evento.sesion or not self.pagina or self.pagina.is_closed():
            raise HTTPException(409, "Abre la sesión de nuevo")
        self.ultimo = time.monotonic()
        if evento.secuencia > self.secuencia:
            self.secuencia = evento.secuencia
            if evento.video:
                await self.pagina.evaluate("d => flowcastRoku.recibir(d)", evento.video.model_dump())
            if evento.entrada:
                aplicada = await self.pagina.evaluate("e => flowcastRoku.escribir(e)", evento.entrada.model_dump())
                if aplicada:
                    await self.pagina.keyboard.press("Escape" if evento.entrada.cancelar else "Enter")
            for tecla in evento.teclas:
                if tecla in ("fastforward", "rewind", "replay"):
                    await self.pagina.evaluate("""code => document.dispatchEvent(new KeyboardEvent('keydown',
                        {keyCode:code,which:code,bubbles:true,cancelable:true}))""", 417 if tecla == "fastforward" else 412)
                else:
                    await self.pagina.keyboard.press(TECLAS[tecla])
            if evento.teclas or evento.entrada:
                await self.pagina.wait_for_timeout(40)
        return await self.pantalla(evento.imagen)

    async def pantalla(self, anterior):
        datos = await self.pagina.evaluate("window.flowcastRoku?.estado()")
        if not datos:
            return {"espera": True}
        revision = datos.pop("revision")
        if revision != self.revision or not self.imagen:
            video = datos["video"] is not None
            self.formato = "png" if video else "jpeg"
            opciones = {} if video else {"quality": CALIDAD}
            self.imagen = await self.pagina.screenshot(type=self.formato, omit_background=video, timeout=8000, **opciones)
            self.huella = hashlib.sha256(self.imagen).hexdigest()[:24]
            self.revision = revision
        if anterior != self.huella:
            datos["imagen"] = base64.b64encode(self.imagen).decode("ascii")
            datos["formato"] = self.formato
        datos["huella"] = self.huella
        await self.guardar()
        return datos
