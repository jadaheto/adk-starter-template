"""Etapa 3 — Cierre: único punto que escribe en el ticket.

NO lleva ``guard_flujo_detenido``: se ejecuta siempre.

Para todo ticket válido hace SIEMPRE, en este orden:

    1. Envía al estudiante la plantilla HTML (``responder_ticket_y_correo``).
       Mensaje y plantilla salen de ``state[resultado_flujo]``; si el flujo no
       dejó uno válido se usa ``RESPUESTA_POR_DEFECTO``.
    2. Deja un comentario interno con la interpretación del router
       (``state[interpretacion_solicitud]``).
    3. Solo si el envío del paso 1 falló -> ``marcar_para_revision``: nota
       interna con el error para que una persona lo atienda.
    4. Cierra el ticket si el flujo lo pidió y el envío fue exitoso.

No hace nada cuando la ingesta cortó sin pedir revisión (ticket duplicado,
payload inválido): no hay un ticket nuevo que atender.

La plantilla base NUNCA reasigna el ticket. Si el proceso de un agente lo
exige, cambia ``marcar_para_revision`` para usar
``zoho_actions.comentar_y_reasignar``.

Todas las escrituras van por ``tools/zoho_actions.py`` y respetan
``ZOHO_WRITE_ENABLED``: con la bandera apagada se registran como ``skipped``.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from typing import Any, ClassVar

from google.adk.agents import BaseAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event, EventActions
from google.genai import types as genai_types
from pydantic import ValidationError

from ..core import idempotency
from ..core import state as st
from ..core.callbacks import log_after_agent, log_before_agent
from ..core.templates import render_template
from ..schemas.flujo import ResultadoFlujo
from ..tools import zoho_actions

logger = logging.getLogger("adk.pipeline")

_FALLIDOS = {"error", "failed"}
PROGRESO_COMENTARIO = "comentario_interpretacion"

# Respuesta cuando el flujo no dejó un ResultadoFlujo válido.
RESPUESTA_POR_DEFECTO = ResultadoFlujo(
    plantilla="respuesta_estudiante",
    mensaje=(
        "Tu solicitud fue recibida y será atendida por el área correspondiente. "
        "Te contactaremos por este mismo medio."
    ),
    cerrar_ticket=False,
)


def resolver_respuesta(state: Any) -> tuple[ResultadoFlujo, str, str]:
    """(resultado, html, origen). ``origen`` = ``"flujo"`` o ``"por_defecto"``."""
    ticket = state.get(st.TICKET) or {}
    try:
        resultado = ResultadoFlujo.model_validate(state.get(st.RESULTADO_FLUJO) or {})
        return resultado, render_respuesta(resultado, ticket), "flujo"
    except (ValidationError, FileNotFoundError) as exc:
        logger.info("CIERRE_RESPUESTA_POR_DEFECTO ticket=%s: %s", ticket.get("ticket_id"), exc)
        return RESPUESTA_POR_DEFECTO, render_respuesta(RESPUESTA_POR_DEFECTO, ticket), "por_defecto"


def render_respuesta(resultado: ResultadoFlujo, ticket: dict) -> str:
    """Renderiza la plantilla con firma institucional y encuesta."""
    return render_template(
        resultado.plantilla,
        {
            "mensaje": resultado.mensaje,
            "numero_ticket": ticket.get("ticket_number") or ticket.get("ticket_id"),
            "watermark_html": zoho_actions.build_watermark_html(),
            "survey_html": zoho_actions._build_survey_template(),
        },
    )


def texto_comentario(state: Any, plantilla: str) -> str:
    """Comentario interno: interpretación del router + qué se respondió."""
    interpretacion = str(state.get(st.INTERPRETACION) or "").strip() or (
        "El router no generó una interpretación de la solicitud."
    )
    lineas = [
        "[Agente] Interpretación de la solicitud:",
        interpretacion,
        "",
        f"Respuesta enviada al estudiante con la plantilla '{plantilla}'.",
    ]
    if state.get(st.FLUJO_DETENIDO):
        motivo = state.get(st.NOTA_REVISION) or state.get(st.MOTIVO_DETENCION)
        lineas.append(f"Observación del flujo: {motivo}")
    return "\n".join(lineas)


async def comentar(ticket: dict, texto: str) -> dict:
    """Comentario interno (no lo ve el estudiante, no mueve el ticket)."""
    return await zoho_actions.comentar_ticket(
        ticket_id=ticket.get("ticket_id", ""),
        org_id=ticket.get("org_id", ""),
        comentario=texto,
        is_public=False,
    )


async def comentar_una_vez(ticket: dict, texto: str) -> dict:
    """Igual que ``comentar`` pero no lo repite si un intento anterior ya lo dejó."""
    ticket_id = ticket.get("ticket_id", "")
    if (await idempotency.progreso(ticket_id)).get(PROGRESO_COMENTARIO):
        return {"status": "skipped", "detail": "comentario ya publicado (idempotencia)"}
    resultado = await comentar(ticket, texto)
    if resultado.get("status") == "ok":
        await idempotency.marcar_hecho(ticket_id, PROGRESO_COMENTARIO)
    return resultado


async def marcar_para_revision(ticket: dict, motivo: str) -> dict:
    """La respuesta no se pudo enviar: nota interna para que una persona la atienda."""
    nota = await comentar(ticket, f"[Agente] Requiere revisión: {motivo}")
    logger.warning(
        "CIERRE_MARCADO_PARA_REVISION ticket=%s nota=%s",
        ticket.get("ticket_id"),
        nota.get("status"),
    )
    return nota


async def decidir_y_ejecutar(state: Any) -> dict:
    """Lógica del cierre separada del agente para testearla sin runner."""
    ticket = state.get(st.TICKET)
    if not isinstance(ticket, dict):
        return {"accion": "ninguna", "detail": "sin ticket normalizado"}
    if state.get(st.FLUJO_DETENIDO) and not state.get(st.REQUIERE_REVISION):
        return {"accion": "ninguna", "detail": state.get(st.MOTIVO_DETENCION)}

    resultado, contenido, origen = resolver_respuesta(state)

    # 1. Plantilla HTML al estudiante
    respuesta = await zoho_actions.responder_ticket_y_correo(
        ticket_id=ticket.get("ticket_id", ""),
        org_id=ticket.get("org_id", ""),
        department_id_actual=ticket.get("department_id", ""),
        contenido_html=contenido,
        to_email=ticket.get("email", ""),
    )
    # 2. Comentario interno con la interpretación del router
    comentario = await comentar_una_vez(ticket, texto_comentario(state, resultado.plantilla))

    salida: dict[str, Any] = {
        "accion": "responder",
        "plantilla": resultado.plantilla,
        "origen_mensaje": origen,
        "respuesta": respuesta.get("status"),
        "comentario": comentario.get("status"),
    }

    # 3. Solo si el envío falló
    if respuesta.get("status") in _FALLIDOS:
        detalle = respuesta.get("detail") or "sin detalle"
        salida["detail"] = detalle
        salida["revision"] = (
            await marcar_para_revision(ticket, f"no se pudo enviar la respuesta: {detalle}")
        ).get("status")
        return salida

    # 4. Cierre opcional
    if resultado.cerrar_ticket and respuesta.get("status") == "ok":
        cierre = await zoho_actions.cerrar_ticket(
            ticket_id=ticket.get("ticket_id", ""), org_id=ticket.get("org_id", "")
        )
        salida["cierre"] = cierre.get("status")
    return salida


class Cierre(BaseAgent):
    model_config: ClassVar[dict] = {"arbitrary_types_allowed": True}

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        resultado = await decidir_y_ejecutar(ctx.session.state)
        logger.info("PIPELINE_CIERRE %s", resultado)
        yield Event(
            author=self.name,
            actions=EventActions(state_delta={st.CIERRE: resultado}),
            content=genai_types.Content(parts=[genai_types.Part(text=f"CIERRE: {resultado}")]),
        )


def build_cierre() -> BaseAgent:
    return Cierre(
        name="cierre",
        description=(
            "Envía la plantilla HTML al estudiante y deja un comentario interno con la "
            "interpretación; marca para revisión solo si el envío falla."
        ),
        before_agent_callback=[log_before_agent],
        after_agent_callback=[log_after_agent],
    )
