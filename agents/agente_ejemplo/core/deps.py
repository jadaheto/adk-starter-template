"""Dependencias compartidas que se inyectan a cada paso del pipeline.

Se construyen una sola vez en ``orchestrator.build_root_agent`` y se pasan a
cada ``build_*``: todos los LlmAgent comparten la misma instancia del modelo.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from google.adk.models import Gemini

from . import settings
from .integrations.mcp.toolset_factory import build_mcp_toolsets


@dataclass(frozen=True)
class AgentDependencies:
    """Recursos compartidos del agente.

    - ``model``: instancia única del modelo Gemini.

    Los toolsets MCP NO se crean aquí: cada LlmAgent que los necesite llama a
    ``mcp_toolsets`` con su propio ``tool_filter`` mínimo, para no exponerle al
    modelo más herramientas de las que usa.
    """

    model: Any

    @staticmethod
    def mcp_toolsets(tool_filter: Sequence[str] | None = None) -> list[Any]:
        """Toolsets de ``config/mcp/servers.yaml`` filtrados por nombre de tool."""
        return build_mcp_toolsets(tool_filter=tool_filter)


def build_dependencies() -> AgentDependencies:
    return AgentDependencies(model=Gemini(model=settings.agent_model()))
