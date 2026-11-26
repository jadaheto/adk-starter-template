"""Orquestador: arma el agente raíz.

    <agente>                PipelineGuard (lock de idempotencia)
    └── pipeline            SequentialAgent
        1. ingesta          Python: normaliza el ticket y reclama el lock
        2. router           LLM: ejecuta el flujo que aplica (AgentTool) y deja la
                            interpretación de la solicitud en el state
        3. cierre           Python: SIEMPRE envía la plantilla HTML y un comentario
                            interno con la interpretación; marca para revisión
                            solo si el envío falla

Lo específico de cada tipo de solicitud vive en ``flows/<flujo>/``; este
archivo casi nunca cambia entre proyectos.
"""

from __future__ import annotations

from google.adk.agents import SequentialAgent

from .core.callbacks import log_after_agent, log_before_agent
from .core.deps import build_dependencies
from .core.pipeline_guard import PipelineGuard
from .flows import build_flows
from .pipeline.cierre import build_cierre
from .pipeline.ingesta import build_ingesta
from .pipeline.router import build_router

# Nombre del agente raíz: es el `rootAgentName` que valida el deploy.
# Mantenerlo igual al nombre de la carpeta en agents/.
ROOT_AGENT_NAME = "agente_ejemplo"


def build_root_agent() -> PipelineGuard:
    deps = build_dependencies()
    pipeline = SequentialAgent(
        name="pipeline",
        description="Ingesta del ticket -> router por tipo de solicitud -> cierre.",
        before_agent_callback=[log_before_agent],
        after_agent_callback=[log_after_agent],
        sub_agents=[
            build_ingesta(),
            build_router(deps, build_flows(deps)),
            build_cierre(),
        ],
    )
    return PipelineGuard(
        name=ROOT_AGENT_NAME,
        description=(
            "Agente de ejemplo de la plantilla ADK: procesa tickets de Zoho Desk "
            "con idempotencia, enrutamiento por flujo y cierre centralizado."
        ),
        sub_agents=[pipeline],
    )
