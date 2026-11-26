"""Verifica que el bloque env: del job deploy y la cadena --set-env-vars
de deploy.yml esten sincronizados.

Por que existe: la cadena de Cloud Run reemplaza TODO el conjunto de
variables del servicio, y cada variable nueva hay que declararla dos veces
(como EV_X en env: y como X=${EV_X} en la cadena). Cuando alguien olvida una
de las dos, el deploy no falla: la variable llega vacia al servicio y el
error aparece dias despues en produccion. Este script convierte ese drift
silencioso en un fallo del CI con el nombre de la variable.

Se parsea el YAML como texto (stdlib pura, sin PyYAML) porque el workflow
mezcla expresiones ${{ }} y bloques run: multilinea que no vale la pena
interpretar: basta con localizar el paso "Deploy to Cloud Run".

Portado de los agentes de la flota (identico en todos:
no tiene nada especifico de ese repo).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

# EV_ALGO: ${{ vars.ALGO }} dentro del bloque env: del paso de deploy.
_RE_CLAVE_EV = re.compile(r"^\s*(EV_[A-Z0-9_]+)\s*:")
# NOMBRE=${EV_NOMBRE} dentro de la cadena --set-env-vars.
_RE_USO_EV = re.compile(r"\$\{(EV_[A-Z0-9_]+)\}")

_MARCA_CADENA = "--set-env-vars"


def _bloque_deploy(texto: str) -> list[str]:
    """Lineas del paso que ejecuta el deploy: desde su "- name:" hasta el siguiente paso."""
    lineas = texto.splitlines()
    idx_cadena = next(
        (i for i, ln in enumerate(lineas) if ln.strip().startswith(_MARCA_CADENA)), None
    )
    if idx_cadena is None:
        raise ValueError(f"no se encontro la cadena '{_MARCA_CADENA}' en el workflow")
    inicio = next(
        (i for i in range(idx_cadena, -1, -1) if re.match(r"^\s*-\s+name:", lineas[i])),
        None,
    )
    if inicio is None:
        raise ValueError(f"no se encontro el paso ('- name:') que contiene '{_MARCA_CADENA}'")
    bloque: list[str] = []
    for ln in lineas[inicio + 1 :]:
        if re.match(r"^\s*-\s+name:", ln):
            break
        bloque.append(ln)
    return bloque


def analizar(texto: str) -> tuple[set[str], set[str]]:
    """Devuelve (claves declaradas en env:, claves usadas en la cadena)."""
    bloque = _bloque_deploy(texto)
    declaradas: set[str] = set()
    usadas: set[str] = set()
    en_env = False
    for ln in bloque:
        despojada = ln.strip()
        if despojada.startswith("env:"):
            en_env = True
            continue
        if despojada.startswith("run:"):
            en_env = False
        if en_env:
            m = _RE_CLAVE_EV.match(ln)
            if m:
                declaradas.add(m.group(1))
        if despojada.startswith(_MARCA_CADENA):
            usadas.update(_RE_USO_EV.findall(ln))
    if not usadas:
        raise ValueError(
            f"no se encontro la cadena '{_MARCA_CADENA}' con EV_* en el paso de deploy"
        )
    return declaradas, usadas


def verificar(ruta: Path) -> list[str]:
    """Lista de mensajes de error; vacia si no hay drift."""
    declaradas, usadas = analizar(ruta.read_text(encoding="utf-8"))
    errores: list[str] = []
    for clave in sorted(declaradas - usadas):
        errores.append(f"{clave} esta en el bloque env: pero no se pasa en --set-env-vars")
    for clave in sorted(usadas - declaradas):
        errores.append(f"${{{clave}}} se usa en --set-env-vars pero no esta declarada en env:")
    return errores


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("uso: check_env_vars.py <ruta a deploy.yml>", file=sys.stderr)
        return 2
    ruta = Path(argv[1])
    try:
        errores = verificar(ruta)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if errores:
        print(f"ERROR: drift entre env: y --set-env-vars en {ruta}:")
        for e in errores:
            print(f"  - {e}")
        return 1
    print(f"OK: env: y --set-env-vars sincronizados en {ruta}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
