"""Etapa 1 — Ingesta del ticket (Python puro, sin LLM).

Parsea el ticket que llega como mensaje (por Pub/Sub o pegado en ``adk web``),
reclama el lock de idempotencia y deja ``TicketContext`` en
``state[ticket_context]``.

Por qué sin LLM: extraer campos de un JSON es determinista; un modelo solo
añadiría el riesgo de alucinar un ticket_id o un documento. Además,
``AgentTool`` copia el ``state`` a los flujos pero NO el historial: todo dato
que un flujo necesite tiene que estar en el state.

Bloqueos (cortan el pipeline sin dejar nota en el ticket):
    BLOCKER_PAYLOAD_FORMAT   payload no es JSON o no trae id
    BLOCKER_ORG_ID           ZOHO_ORG_ID no configurado
    IDEMPOTENCIA_DUPLICADO   el ticket ya está en proceso o procesado
"""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncGenerator
from typing import Any, ClassVar

from google.adk.agents import BaseAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event, EventActions
from google.genai import types as genai_types

from ..core import idempotency
from ..core import state as st
from ..core.callbacks import log_after_agent, log_before_agent
from ..core.guards import evento_detener
from ..core.pii import mascara_cedula
from ..core.ticket_payload import html_a_texto, ticket_desde_mensaje, ticket_id
from ..schemas.ticket import TicketContext

logger = logging.getLogger("adk.pipeline")


def _campo(ticket: dict, *nombres: str) -> str:
    """Primer valor no vacío entre los custom fields (``cf``) y la raíz del ticket."""
    cf = ticket.get("cf") if isinstance(ticket.get("cf"), dict) else {}
    for nombre in nombres:
        for origen in (cf, ticket):
            valor = origen.get(nombre)
            if valor not in (None, ""):
                return str(valor).strip()
    return ""


def normalizar_ticket(ticket: dict[str, Any], org_id: str) -> TicketContext:
    """Mapea el JSON de Zoho al ``TicketContext``. Ajustar los ``cf_*`` por proyecto."""
    return TicketContext(
        ticket_id=ticket_id(ticket),
        org_id=org_id,
        department_id=str(ticket.get("departmentId") or "").strip(),
        ticket_number=str(ticket.get("ticketNumber") or "").strip(),
        status=str(ticket.get("status") or "").strip(),
        subject=html_a_texto(ticket.get("subject")),
        description=html_a_texto(ticket.get("description")),
        email=str(ticket.get("email") or "").strip(),
        numero_documento=_campo(ticket, "cf_numero_de_documento"),
        categoria=_campo(ticket, "cf_categoria"),
        sub_categoria=_campo(ticket, "cf_sub_categorias"),
    )


class Ingesta(BaseAgent):
    model_config: ClassVar[dict] = {"arbitrary_types_allowed": True}

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        ticket = ticket_desde_mensaje(ctx.user_content)
        if ticket is None or not ticket_id(ticket):
            yield evento_detener(
                self.name, "BLOCKER_PAYLOAD_FORMAT", "payload no parseable o sin id", revisar=False
            )
            return

        org_id = os.getenv("ZOHO_ORG_ID", "").strip()
        if not org_id:
            yield evento_detener(
                self.name, "BLOCKER_ORG_ID", "ZOHO_ORG_ID no configurado", revisar=False
            )
            return

        tid = ticket_id(ticket)
        claim, motivo, _progreso = await idempotency.claim_detallado(tid)
        if claim == idempotency.DUPLICATE:
            yield evento_detener(
                self.name,
                "IDEMPOTENCIA_DUPLICADO",
                f"ticket {tid} ya en proceso o procesado (motivo={motivo})",
                revisar=False,
            )
            return

        contexto = normalizar_ticket(ticket, org_id)
        logger.info(
            "PIPELINE_INGESTA ticket_id=%s ticket_number=%s documento=%s",
            contexto.ticket_id,
            contexto.ticket_number or "n/d",
            mascara_cedula(contexto.numero_documento) or "no encontrado",
        )
        yield Event(
            author=self.name,
            actions=EventActions(state_delta={st.TICKET: contexto.model_dump()}),
            content=genai_types.Content(
                parts=[
                    genai_types.Part(text=f"Ticket {contexto.ticket_number or tid} normalizado.")
                ]
            ),
        )


def build_ingesta() -> BaseAgent:
    return Ingesta(
        name="ingesta",
        description="Parsea el ticket de Zoho Desk y lo deja normalizado en el state.",
        before_agent_callback=[log_before_agent],
        after_agent_callback=[log_after_agent],
    )
