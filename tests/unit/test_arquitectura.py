"""Hace cumplir la regla de dependencias entre capas del agente.

    pipeline / flows  ->  tools  ->  services  ->  schemas / core

- core no importa services, tools, flows ni pipeline.
- schemas no importa nada del agente salvo otros schemas.
- services no importa tools, flows ni pipeline.
- tools no importa flows ni pipeline.
- un flujo no importa otro flujo.

Si este test falla, mueve el código compartido a la capa correcta en vez de
relajar la regla.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

AGENTS_DIR = Path(__file__).resolve().parents[2] / "agents"
AGENTES = [p for p in AGENTS_DIR.iterdir() if (p / "agent.py").is_file()]

PROHIBIDO = {
    "core": {"services", "tools", "flows", "pipeline", "schemas"},
    "schemas": {"core", "services", "tools", "flows", "pipeline"},
    "services": {"tools", "flows", "pipeline"},
    "tools": {"flows", "pipeline"},
}


def _capa_importada(modulo: Path, agente: Path, nodo: ast.ImportFrom) -> tuple[str, ...]:
    """Ruta (dentro del agente) del módulo que importa ``nodo``."""
    if nodo.level == 0:
        partes = (nodo.module or "").split(".")
        return tuple(partes[1:]) if partes and partes[0] == agente.name else ()
    base = modulo.parent
    for _ in range(nodo.level - 1):
        base = base.parent
    relativo = base.relative_to(agente).parts
    return (*relativo, *((nodo.module or "").split(".") if nodo.module else ()))


def _imports(agente: Path):
    for modulo in agente.rglob("*.py"):
        arbol = ast.parse(modulo.read_text(encoding="utf-8"))
        origen = modulo.relative_to(agente).parts
        for nodo in ast.walk(arbol):
            if isinstance(nodo, ast.ImportFrom):
                destino = _capa_importada(modulo, agente, nodo)
                if destino:
                    yield origen, destino, modulo


@pytest.mark.parametrize("agente", AGENTES, ids=lambda p: p.name)
def test_regla_de_dependencias(agente: Path):
    violaciones = []
    for origen, destino, modulo in _imports(agente):
        capa_origen, capa_destino = origen[0], destino[0]
        if capa_destino in PROHIBIDO.get(capa_origen, set()):
            violaciones.append(f"{modulo.relative_to(agente)} -> {'.'.join(destino)}")
        if (
            capa_origen == "flows"
            and capa_destino == "flows"
            and len(origen) > 2
            and len(destino) > 1
            and origen[1] != destino[1]
        ):
            violaciones.append(
                f"{modulo.relative_to(agente)} importa otro flujo: {'.'.join(destino)}"
            )
    assert not violaciones, "Violaciones de la regla de dependencias:\n" + "\n".join(violaciones)


@pytest.mark.parametrize("agente", AGENTES, ids=lambda p: p.name)
def test_cada_flujo_tiene_flow_py(agente: Path):
    flujos = [p for p in (agente / "flows").iterdir() if p.is_dir() and not p.name.startswith("_")]
    assert flujos, "el agente no tiene flujos"
    for flujo in flujos:
        assert (flujo / "flow.py").is_file(), f"{flujo.name} no tiene flow.py"
