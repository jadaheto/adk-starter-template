"""Etapa 2 — Router: interpreta la solicitud y ejecuta el flujo que corresponde.

Hace dos cosas:

1. Ejecuta el flujo cuya ``description`` encaja con el ticket. Cada flujo se
   expone como herramienta (``AgentTool``), no como ``sub_agents`` con
   ``transfer_to_agent``: el router conserva el control, y ``AgentTool`` copia
   el ``state`` al flujo y devuelve sus ``state_delta`` (``resultado_flujo``).
2. Termina con una **interpretación de la solicitud** en texto, que ADK guarda
   en ``state[interpretacion_solicitud]`` (``output_key``). El cierre la deja
   siempre como comentario interno en el ticket.

El prompt vive en ``pipeline/prompts/router.md``.
"""

from __future__ import annotations

from google.adk.agents import BaseAgent, LlmAgent
from google.adk.tools.agent_tool import AgentTool

from ..core import state as st
from ..core.callbacks import LLM_CALLBACKS, log_before_agent
from ..core.deps import AgentDependencies
from ..core.guards import guard_flujo_detenido
from ..core.prompts import cargar_prompt


def build_router(deps: AgentDependencies, flows: list[BaseAgent]) -> LlmAgent:
    return LlmAgent(
        name="router",
        model=deps.model,
        description="Interpreta la solicitud del ticket y ejecuta el flujo correspondiente.",
        instruction=cargar_prompt(__file__, "router"),
        tools=[AgentTool(agent=flow) for flow in flows],
        output_key=st.INTERPRETACION,
        before_agent_callback=[guard_flujo_detenido, log_before_agent],
        **LLM_CALLBACKS,
    )
