import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import zipfile

RAIZ = Path(__file__).resolve().parent
parser = argparse.ArgumentParser()
parser.add_argument("--servidor", required=True, help="Origen público del servidor, por ejemplo https://flowcast.ejemplo.com")
parser.add_argument("--dispositivo", default="hyundai", help="Nombre del dispositivo (hyundai, daewoo, etc.)")
parser.add_argument("--salida", type=Path, default=None)
op = parser.parse_args()
if op.salida is None:
    op.salida = RAIZ / "dist" / f"FlowCast-{op.dispositivo.capitalize()}.zip"
privada = RAIZ.parent / "tmp" / f"roku-{op.dispositivo.lower()}"
privada.mkdir(mode=0o700, parents=True, exist_ok=True)
archivo = privada / "dispositivo"
try:
    fd = os.open(archivo,os.O_WRONLY | os.O_CREAT | os.O_EXCL,0o600)
except FileExistsError:
    pass
else:
    with os.fdopen(fd,"w") as f:
        f.write(secrets.token_urlsafe(36))
clave = archivo.read_text().strip()
if len(clave) < 40:
    raise SystemExit("Vinculación privada incompleta")
(privada / "dispositivo.sha256").write_text(hashlib.sha256(clave.encode()).hexdigest()+"\n")
op.salida.parent.mkdir(parents=True,exist_ok=True)
temporal = op.salida.with_suffix(".nuevo")
with open(temporal, "wb", opener=lambda p,f:os.open(p,f,0o600)) as out:
    with zipfile.ZipFile(out,"w",zipfile.ZIP_DEFLATED) as z:
        for ruta in ["manifest","source/main.brs","components/FlowScene.xml","components/FlowScene.brs",
                     "components/FlowApi.xml","components/FlowApi.brs","images/icon.png","images/splash.png"]:
            z.write(RAIZ/ruta,ruta)
        z.writestr("dispositivo.json",json.dumps({"origen":op.servidor.rstrip("/"),"clave":clave}))
os.replace(temporal,op.salida)
print("Cascarón listo:",op.salida)
