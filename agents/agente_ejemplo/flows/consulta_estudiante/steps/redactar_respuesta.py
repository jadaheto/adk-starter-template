"""Paso 2 — LLM: redacta el mensaje para el estudiante.

``output_schema`` obliga al modelo a devolver un ``ResultadoFlujo``, que ADK
valida y guarda como dict en ``state[resultado_flujo]`` (``output_key``).
"""

from __future__ import annotations

from google.adk.agents import LlmAgent

from ....core import state as st
from ....core.callbacks import LLM_CALLBACKS, log_before_agent
from ....core.deps import AgentDependencies
from ....core.guards import guard_flujo_detenido
from ....core.prompts import cargar_prompt
from ....schemas.flujo import ResultadoFlujo


def build_redactar_respuesta(deps: AgentDependencies) -> LlmAgent:
    return LlmAgent(
        name="redactar_respuesta",
        model=deps.model,
        description="Redacta la respuesta al estudiante con los datos validados.",
        instruction=cargar_prompt(__file__, "redactar_respuesta"),
        # Con AgentTool el flujo no recibe el historial; todo llega por el state.
        include_contents="none",
        output_schema=ResultadoFlujo,
        output_key=st.RESULTADO_FLUJO,
        before_agent_callback=[guard_flujo_detenido, log_before_agent],
        **LLM_CALLBACKS,
    )
