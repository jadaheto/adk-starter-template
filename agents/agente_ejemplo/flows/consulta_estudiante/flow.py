"""Flujo consulta_estudiante — el orden de los pasos se lee aquí.

    1. validar_ticket       gate determinista: el ticket trae lo mínimo para responder
    2. redactar_respuesta   LLM: redacta el mensaje y elige la plantilla

Si un paso detiene el flujo, los siguientes se omiten (``guard_flujo_detenido``)
y ``pipeline/cierre.py`` envía la respuesta por defecto y anota el motivo.
"""

from __future__ import annotations

from google.adk.agents import SequentialAgent

from ...core.callbacks import log_after_agent, log_before_agent
from ...core.deps import AgentDependencies
from ...core.guards import guard_flujo_detenido
from .steps.redactar_respuesta import build_redactar_respuesta
from .steps.validar_ticket import build_validar_ticket


def build_flow(deps: AgentDependencies) -> SequentialAgent:
    return SequentialAgent(
        name="flujo_consulta_estudiante",
        # El router elige el flujo leyendo esta descripción.
        description=(
            "Flujo por defecto de la plantilla: atiende CUALQUIER ticket de un "
            "estudiante (académico, financiero, apoyos, certificados, etc.) "
            "acusando recibo de la solicitud. Al crear el agente real, "
            "reemplazar por la descripción del tipo de solicitud que atiende."
        ),
        before_agent_callback=[guard_flujo_detenido, log_before_agent],
        after_agent_callback=[log_after_agent],
        sub_agents=[
            build_validar_ticket(),
            build_redactar_respuesta(deps),
        ],
    )
