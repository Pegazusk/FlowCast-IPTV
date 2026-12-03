import asyncio
import ipaddress
import socket

import aiohttp
from aiohttp.resolver import ThreadedResolver
from yarl import URL


def publica(host):
    ip = ipaddress.ip_address(host)
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


class DireccionesPublicas(ThreadedResolver):
    async def resolve(self, host, port=0, family=socket.AF_UNSPEC):
        candidatas = await super().resolve(host, port, family)
        publicas = [r for r in candidatas if publica(r["host"])]
        if not publicas:
            raise OSError("Imagen fuera de la red pública")
        return publicas


class Imagenes:
    def __init__(self):
        self.dns = DireccionesPublicas()
        self.http = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(resolver=self.dns, limit=12, limit_per_host=4),
            cookie_jar=aiohttp.DummyCookieJar(), timeout=aiohttp.ClientTimeout(total=4),
        )
        self.cupos = asyncio.Semaphore(8)

    async def cerrar(self):
        await self.http.close()
        await self.dns.close()

    async def obtener(self, direccion):
        url = URL(direccion)
        async with self.cupos, asyncio.timeout(8):
            for _ in range(4):
                if url.scheme not in ("https", "http") or not url.host or url.user is not None:
                    raise ValueError("Dirección de imagen no permitida")
                try:
                    literal = ipaddress.ip_address(url.host)
                except ValueError:
                    literal = None
                if literal is not None and not publica(str(literal)):
                    raise ValueError("Imagen fuera de la red pública")
                async with self.http.get(url, allow_redirects=False) as r:
                    if r.status in (301, 302, 303, 307, 308):
                        url = url.join(URL(r.headers["Location"]))
                        continue
                    if r.status != 200 or not r.content_type.startswith("image/"):
                        raise ValueError("Respuesta de imagen inválida")
                    datos = bytearray()
                    async for parte in r.content.iter_chunked(65536):
                        datos.extend(parte)
                        if len(datos) > 5_000_000:
                            raise ValueError("Imagen demasiado grande")
                    return r.content_type, bytes(datos)
        raise ValueError("Demasiadas redirecciones")
