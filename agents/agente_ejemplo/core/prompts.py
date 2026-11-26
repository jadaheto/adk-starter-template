"""Carga de instrucciones de LlmAgent desde archivos ``.md``.

Cada flujo guarda sus prompts en ``flows/<flujo>/prompts/<nombre>.md`` y los
pasos de ``pipeline/`` en ``pipeline/prompts/``. Así el prompt se revisa y se
versiona como texto, separado del código que arma el agente.

Las llaves ``{clave?}`` del archivo las resuelve ADK con el ``session.state``.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=64)
def _leer(ruta: Path) -> str:
    return ruta.read_text(encoding="utf-8").strip()


def cargar_prompt(modulo_file: str, nombre: str) -> str:
    """Lee ``prompts/<nombre>.md`` buscando desde la carpeta del módulo llamador.

    Ejemplo, desde ``flows/mi_flujo/steps/redactar.py``:
        cargar_prompt(__file__, "redactar")  # -> flows/mi_flujo/prompts/redactar.md
    """
    carpeta = Path(modulo_file).resolve().parent
    for candidata in (carpeta, *carpeta.parents):
        ruta = candidata / "prompts" / f"{nombre}.md"
        if ruta.is_file():
            return _leer(ruta)
        if (candidata / "agent.py").is_file():  # no salir del paquete del agente
            break
    raise FileNotFoundError(f"No existe prompts/{nombre}.md cerca de {modulo_file}")
