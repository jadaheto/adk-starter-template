from __future__ import annotations

from agente_ejemplo.core import idempotency
from agente_ejemplo.core import state as st
from agente_ejemplo.pipeline.ingesta import build_ingesta
from tests.conftest import run_agent


async def test_normaliza_ticket(monkeypatch, ticket_json):
    monkeypatch.setenv("ZOHO_ORG_ID", "999")
    _, state = await run_agent(build_ingesta(), message=ticket_json)
    ticket = state[st.TICKET]
    assert ticket["ticket_id"] == "1000001"
    assert ticket["org_id"] == "999"
    assert ticket["numero_documento"] == "1234567890"
    assert ticket["description"] == "Hola, quiero saber mi programa"
    assert not state.get(st.FLUJO_DETENIDO)


async def test_payload_invalido_detiene_sin_revision():
    _, state = await run_agent(build_ingesta(), message="hola")
    assert state[st.FLUJO_DETENIDO] is True
    assert state[st.MOTIVO_DETENCION] == "BLOCKER_PAYLOAD_FORMAT"
    assert state[st.REQUIERE_REVISION] is False


async def test_sin_org_id(monkeypatch, ticket_json):
    monkeypatch.delenv("ZOHO_ORG_ID", raising=False)
    _, state = await run_agent(build_ingesta(), message=ticket_json)
    assert state[st.MOTIVO_DETENCION] == "BLOCKER_ORG_ID"


async def test_duplicado(monkeypatch, ticket_json):
    monkeypatch.setenv("ZOHO_ORG_ID", "999")

    async def claim(_tid):
        return idempotency.DUPLICATE, idempotency.MOTIVO_HECHO, {}

    monkeypatch.setattr(idempotency, "claim_detallado", claim)
    _, state = await run_agent(build_ingesta(), message=ticket_json)
    assert state[st.MOTIVO_DETENCION] == "IDEMPOTENCIA_DUPLICADO"
    assert st.TICKET not in state
