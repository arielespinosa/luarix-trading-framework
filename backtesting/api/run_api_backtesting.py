import uvicorn
import sys
from pathlib import Path

# Necesario únicamente para que `config` (raíz del repo, fuera de cualquier
# paquete instalable) sea importable -- `app`/`pandas_luarix` ya no lo
# necesitan porque están pip-installed (-e) en este entorno. Antes tenía una
# ruta absoluta hardcodeada y rota (D:\Trabajo\... en vez de la ruta real del
# repo) -- se calcula en runtime en vez de hardcodearla, para que funcione
# sin importar dónde esté clonado el repo.
project_root = str(Path(__file__).resolve().parents[2])
if project_root not in sys.path:
    sys.path.append(project_root)


if __name__ == "__main__":
    uvicorn.run("backtesting.api.main:app", host="0.0.0.0", port=8000, reload=True)
