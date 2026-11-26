"""PipelineGuard: envuelve el pipeline y gestiona el lock de idempotencia.

El handoff llega por Pub/Sub (entrega *al menos una vez*). La ingesta reclama
un lock por ticket en Firestore; el guard lo cierra:

    termina sin excepción  -> mark_done  (una reentrega será duplicado)
    excepción              -> mark_failed y la relanza

Relanzar es deliberado: el trigger de ADK convierte la excepción en 5xx y
Pub/Sub reintenta (agotados los intentos, va a la dead-letter). Lo que NO
puede pasar es que ese reintento choque contra un lock "processing" fresco y
se descarte como duplicado: por eso el ``mark_failed`` antes de relanzar.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from typing import ClassVar

from google.adk.agents import BaseAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event

from . import idempotency
from . import state as st
from .pii import enmascarar_texto
from .ticket_payload import ticket_desde_mensaje, ticket_id

logger = logging.getLogger("adk.pipeline")


def _ticket_id_desde_contexto(ctx: InvocationContext) -> str:
    """Id del ticket: primero el state (lo escribe la ingesta), luego el mensaje."""
    ticket = ctx.session.state.get(st.TICKET)
    if isinstance(ticket, dict) and ticket.get("ticket_id"):
        return str(ticket["ticket_id"]).strip()
    try:
        return ticket_id(ticket_desde_mensaje(ctx.user_content))
    except Exception as exc:  # noqa: BLE001 — el guard no puede fallar al fallar
        logger.warning("PIPELINE_GUARD_SIN_ID no se pudo leer el id del mensaje: %s", exc)
        return ""


class PipelineGuard(BaseAgent):
    """BaseAgent con un único sub_agent (el pipeline secuencial)."""

    model_config: ClassVar[dict] = {"arbitrary_types_allowed": True}

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        try:
            async for event in self.sub_agents[0].run_async(ctx):
                yield event
        except Exception as exc:
            tid = _ticket_id_desde_contexto(ctx)
            logger.error(
                "PIPELINE_GUARD_EXCEPCION ticket=%s err=%s: %s",
                tid or "?",
                type(exc).__name__,
                enmascarar_texto(str(exc))[:300],
            )
            if tid:
                await idempotency.mark_failed(tid)
            raise
        else:
            # ``ticket_context`` solo existe si la ingesta reclamó el lock.
            # Un BLOCKER temprano o un DUPLICADO nunca lo reclamaron: marcarlos
            # "done" los dejaría atascados en un reintento legítimo.
            ticket = ctx.session.state.get(st.TICKET)
            if isinstance(ticket, dict) and ticket.get("ticket_id"):
                await idempotency.mark_done(str(ticket["ticket_id"]))
