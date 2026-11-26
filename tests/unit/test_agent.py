"""El agente raíz se construye con la estructura esperada (sin llamar al LLM)."""

from __future__ import annotations

from agente_ejemplo.agent import root_agent
from agente_ejemplo.orchestrator import ROOT_AGENT_NAME


def test_estructura_del_agente_raiz():
    assert root_agent.name == ROOT_AGENT_NAME
    (pipeline,) = root_agent.sub_agents
    assert [a.name for a in pipeline.sub_agents] == ["ingesta", "router", "cierre"]


def test_router_expone_los_flujos():
    router = root_agent.sub_agents[0].sub_agents[1]
    assert {t.name for t in router.tools} == {"flujo_consulta_estudiante"}
