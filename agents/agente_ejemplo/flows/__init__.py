"""Registro de flujos: un paquete por tipo de solicitud.

Para agregar un flujo:
    1. Copia ``flows/consulta_estudiante/`` como ``flows/<nuevo_flujo>/``.
    2. Ajusta ``flow.py`` (nombre, description, orden de pasos) y sus ``steps/``.
    3. Regístralo en ``FLOW_BUILDERS`` abajo.

Reglas:
- Un flujo no importa de otro flujo. Lo compartido sube a ``tools/`` o ``core/``.
- Todo flujo termina dejando ``state[resultado_flujo]`` (``schemas.flujo.ResultadoFlujo``)
  o deteniendo el flujo con ``core.guards.evento_detener``.
"""

from __future__ import annotations

from collections.abc import Callable

from google.adk.agents import BaseAgent

from ..core.deps import AgentDependencies
from .consulta_estudiante.flow import build_flow as build_consulta_estudiante

FLOW_BUILDERS: list[Callable[[AgentDependencies], BaseAgent]] = [
    build_consulta_estudiante,
]


def build_flows(deps: AgentDependencies) -> list[BaseAgent]:
    return [build(deps) for build in FLOW_BUILDERS]
