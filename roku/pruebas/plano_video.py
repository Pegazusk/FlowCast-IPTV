import argparse
import asyncio
import base64
import json
import os
from pathlib import Path

from playwright.async_api import async_playwright

ROKU = Path(__file__).resolve().parents[1]
opciones = argparse.ArgumentParser()
opciones.add_argument("--puente", type=Path, default=ROKU / "servidor/puente.js")
args = opciones.parse_args()
tv = Path(os.environ.get("FLOWCAST_WEBOS", ROKU.parent / "app/static/tv/webos"))
publicacion = json.loads((tv / "manifest.json").read_bytes())
css = (tv / publicacion["version"] / publicacion["css"][0]).read_text()
html = '<html><head><style>' + css + '</style></head><body class="viendo">' + publicacion["html"] + '</body></html>'


async def probar():
    async with async_playwright() as pw:
        navegador = await pw.chromium.launch(executable_path=os.environ["FLOWCAST_CHROMIUM"], chromium_sandbox=True)
        page = await navegador.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=2/3)
        async def recursos(route):
            if route.request.is_navigation_request() and route.request.frame == page.main_frame:
                await route.fulfill(content_type="text/html; charset=utf-8", body=html)
            else:
                await route.abort()
        await page.route("**/*", recursos)
        await page.add_init_script(path=args.puente)
        await page.goto("https://flowcast.invalid/roku/interfaz/")
        await page.evaluate("""() => {
            const video = document.getElementById('video-tele');
            for (const hijo of document.body.children) {
                if (hijo !== video) hijo.classList.add('oculta');
            }
            flowcastRoku.reproductor.abrir('https://prueba.invalid/live/partido.m3u8', {}, 0);
            const control = document.createElement('div');
            control.style.cssText = 'position:fixed;top:36px;left:36px;width:60px;height:60px;background:#d9f64b;z-index:50';
            document.body.appendChild(control);
        }""")
        for modo in ("completo", "ventana"):
            if modo == "ventana":
                await page.evaluate("flowcastRoku.reproductor.ventana(480,270,960,540)")
            rect = await page.evaluate("flowcastRoku.estado().video.rect")
            esperado = [0, 0, 1280, 720] if modo == "completo" else [320, 180, 640, 360]
            assert rect == esperado, (modo, rect)
            png = await page.screenshot(type="png", omit_background=True)
            centro, control = await page.evaluate("""async datos => {
                const img = new Image();
                img.src = 'data:image/png;base64,' + datos;
                await img.decode();
                const canvas = document.createElement('canvas');
                canvas.width = img.width; canvas.height = img.height;
                const ctx = canvas.getContext('2d'); ctx.drawImage(img, 0, 0);
                const rgba = (x,y) => Array.from(ctx.getImageData(x,y,1,1).data);
                return [rgba(640,360), rgba(45,45)];
            }""", base64.b64encode(png).decode())
            print(f"{modo}: centro={centro}, control={control}", flush=True)
            assert centro[3] <= 1, "El PNG oculta la señal de video"
            assert all(abs(a-b) <= 2 for a,b in zip(control, (217,246,75,255))), "El control debe conservar su color y opacidad"
        await page.evaluate("flowcastRoku.reproductor.detener()")
        assert await page.evaluate("flowcastRoku.estado().video === null")
        await navegador.close()


asyncio.run(probar())
