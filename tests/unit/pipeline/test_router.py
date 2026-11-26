from __future__ import annotations

from agente_ejemplo.core import state as st
from agente_ejemplo.core.deps import build_dependencies
from agente_ejemplo.core.guards import guard_flujo_detenido
from agente_ejemplo.flows import build_flows
from agente_ejemplo.pipeline.router import build_router


def _router():
    deps = build_dependencies()
    return build_router(deps, build_flows(deps))


def test_guarda_la_interpretacion_en_el_state():
    assert _router().output_key == st.INTERPRETACION


def test_expone_solo_los_flujos_como_herramientas():
    nombres = {t.name for t in _router().tools}
    assert nombres == {"flujo_consulta_estudiante"}


def test_se_omite_si_la_ingesta_corto_el_pipeline():
    assert guard_flujo_detenido in _router().before_agent_callback


def test_el_prompt_pide_la_interpretacion_con_formato():
    instruccion = _router().instruction
    for campo in ("INTERPRETACIÓN:", "TIPO DE SOLICITUD:", "DATOS CLAVE:"):
        assert campo in instruccion
