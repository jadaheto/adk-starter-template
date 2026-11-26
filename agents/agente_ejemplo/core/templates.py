"""Render de plantillas HTML de respuesta (``templates/*.html``).

Sintaxis mínima: ``{{ clave }}``. Los valores se escapan como HTML, salvo las
claves que terminan en ``_html`` (bloques ya construidos, p. ej. la firma).
Una clave sin valor se reemplaza por "".
"""

from __future__ import annotations

import html
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import settings

_MARCADOR = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")


@lru_cache(maxsize=32)
def _leer(ruta: Path) -> str:
    return ruta.read_text(encoding="utf-8")


def render_template(nombre: str, valores: dict[str, Any], carpeta: Path | None = None) -> str:
    ruta = (carpeta or settings.TEMPLATES_DIR) / f"{nombre}.html"
    if not ruta.is_file():
        raise FileNotFoundError(f"Plantilla no encontrada: {ruta.name}")

    def reemplazar(m: re.Match[str]) -> str:
        clave = m.group(1)
        valor = valores.get(clave)
        if valor is None:
            return ""
        return str(valor) if clave.endswith("_html") else html.escape(str(valor))

    return _MARCADOR.sub(reemplazar, _leer(ruta))
