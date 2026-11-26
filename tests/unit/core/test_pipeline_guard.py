from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import ClassVar

import pytest
from google.adk.agents import BaseAgent
from google.adk.events import Event, EventActions

from agente_ejemplo.core import idempotency
from agente_ejemplo.core import state as st
from agente_ejemplo.core.pipeline_guard import PipelineGuard
from tests.conftest import run_agent


class _Explota(BaseAgent):
    model_config: ClassVar[dict] = {"arbitrary_types_allowed": True}

    async def _run_async_impl(self, ctx) -> AsyncGenerator[Event, None]:
        raise RuntimeError("fallo con cedula 1234567890")
        yield  # pragma: no cover


class _Ok(BaseAgent):
    model_config: ClassVar[dict] = {"arbitrary_types_allowed": True}

    async def _run_async_impl(self, ctx) -> AsyncGenerator[Event, None]:
        yield Event(
            author=self.name,
            actions=EventActions(state_delta={st.TICKET: {"ticket_id": "T1"}}),
        )


@pytest.fixture
def llamadas(monkeypatch):
    registro: list[tuple[str, str]] = []

    async def done(tid):
        registro.append(("done", tid))

    async def failed(tid):
        registro.append(("failed", tid))

    monkeypatch.setattr(idempotency, "mark_done", done)
    monkeypatch.setattr(idempotency, "mark_failed", failed)
    return registro


async def test_excepcion_libera_lock_y_relanza(llamadas, ticket_json):
    guard = PipelineGuard(name="g", sub_agents=[_Explota(name="explota")])
    with pytest.raises(RuntimeError):
        await run_agent(guard, message=ticket_json)
    assert llamadas == [("failed", "1000001")]


async def test_exito_marca_done(llamadas):
    guard = PipelineGuard(name="g", sub_agents=[_Ok(name="ok")])
    await run_agent(guard)
    assert llamadas == [("done", "T1")]
