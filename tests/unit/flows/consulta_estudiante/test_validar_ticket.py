from __future__ import annotations

from agente_ejemplo.core import state as st
from agente_ejemplo.flows.consulta_estudiante import keys
from agente_ejemplo.flows.consulta_estudiante.steps.validar_ticket import build_validar_ticket
from tests.conftest import run_agent


async def test_ticket_con_email_pasa_y_enmascara_documento(ticket_context):
    veredicto = await build_validar_ticket().validar({st.TICKET: ticket_context})
    assert veredicto.ok
    assert veredicto.state_ok[keys.SOLICITANTE] == {
        "email": "estudiante@example.com",
        "documento": "***7890",
    }


async def test_ticket_sin_email_detiene(ticket_context):
    ticket_context["email"] = ""
    veredicto = await build_validar_ticket().validar({st.TICKET: ticket_context})
    assert not veredicto.ok
    assert veredicto.motivo == "SIN_EMAIL"


async def test_gate_como_agente_escribe_state(ticket_context):
    ticket_context["email"] = ""
    _, state = await run_agent(build_validar_ticket(), state={st.TICKET: ticket_context})
    assert state[st.FLUJO_DETENIDO] is True
    assert state[st.REQUIERE_REVISION] is True
    assert state[st.MOTIVO_DETENCION] == "SIN_EMAIL"


async def test_gate_se_omite_si_el_flujo_ya_estaba_detenido(ticket_context):
    _, state = await run_agent(
        build_validar_ticket(),
        state={st.TICKET: ticket_context, st.FLUJO_DETENIDO: True, st.MOTIVO_DETENCION: "X"},
    )
    assert keys.SOLICITANTE not in state
