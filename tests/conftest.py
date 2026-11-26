"""Fixtures compartidos.

Los tests nunca pegan a servicios reales: idempotencia y escrituras en Zoho
están apagadas por defecto y el transporte MCP / HTTP se simula.
"""

from __future__ import annotations

import json
import os

import pytest

os.environ.setdefault("GOOGLE_API_KEY", "test-key")
os.environ["IDEMPOTENCY_ENABLED"] = "false"
os.environ["ZOHO_WRITE_ENABLED"] = "false"

from google.adk.runners import InMemoryRunner
from google.genai import types as genai_types

TICKET_BASE = {
    "id": "1000001",
    "ticketNumber": "555",
    "departmentId": "42",
    "status": "Open",
    "subject": "Consulta de mi programa",
    "description": "<div>Hola,&nbsp;quiero saber mi programa</div>",
    "email": "estudiante@example.com",
    "cf": {"cf_numero_de_documento": "1234567890", "cf_categoria": "ACADEMICO"},
}


async def run_agent(agent, *, message: str = "run", state: dict | None = None):
    """Ejecuta ``agent`` con InMemoryRunner y devuelve (eventos, state_final)."""
    runner = InMemoryRunner(agent=agent, app_name="test_app")
    await runner.session_service.create_session(
        app_name="test_app", user_id="u", session_id="s", state=state or {}
    )
    events = [
        ev
        async for ev in runner.run_async(
            user_id="u",
            session_id="s",
            new_message=genai_types.Content(role="user", parts=[genai_types.Part(text=message)]),
        )
    ]
    session = await runner.session_service.get_session(
        app_name="test_app", user_id="u", session_id="s"
    )
    return events, session.state


@pytest.fixture
def ticket_json() -> str:
    return json.dumps(TICKET_BASE)


@pytest.fixture
def ticket_context() -> dict:
    return {
        "ticket_id": "1000001",
        "org_id": "999",
        "department_id": "42",
        "ticket_number": "555",
        "email": "estudiante@example.com",
        "numero_documento": "1234567890",
    }


@pytest.fixture()
def zoho_env(monkeypatch):
    """Variables mínimas para las tools MCP de Zoho (tools/zoho_actions.py, zoho_tools.py)."""
    monkeypatch.setenv("ZOHO_MCP_URL", "https://test.zohomcp.com/mcp/TOKEN/message")
    monkeypatch.setenv("ZOHO_ORG_ID", "123456789")
    monkeypatch.setenv("ZOHO_DESK_BASE_URL", "https://desk.zoho.com/api/v1")


@pytest.fixture()
def webhook_env(monkeypatch):
    """Variables para el token REST de Zoho (tools/zoho_attachments.py)."""
    monkeypatch.setenv("ZOHO_TOKEN_WEBHOOK_URL", "https://webhook.ejemplo.com/token")
    monkeypatch.setenv("ZOHO_TOKEN_WEBHOOK_USER", "webhook_user")
    monkeypatch.setenv("ZOHO_TOKEN_WEBHOOK_PASS", "webhook_pass")
    monkeypatch.setenv("ZOHO_ORG_ID", "123456789")


@pytest.fixture(autouse=True)
def _limpiar_cache_token_zoho():
    from agente_ejemplo.tools import zoho_attachments

    zoho_attachments._invalidate_zoho_token()
    yield
    zoho_attachments._invalidate_zoho_token()
