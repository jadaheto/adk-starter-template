"""Corte del flujo: cómo un paso detiene el resto del pipeline.

``SequentialAgent`` no se detiene con ``escalate``. El patrón de la Fábrica es:

1. El paso que decide parar emite ``evento_detener``: escribe
   ``flujo_detenido=True``, el motivo y si el ticket requiere revisión humana.
2. Todos los pasos posteriores llevan ``guard_flujo_detenido`` como
   ``before_agent_callback``. Si el callback devuelve contenido, ADK omite
   la ejecución de ese agente.
3. ``pipeline/cierre.py`` NO lleva el guard: igual envía la plantilla al
   estudiante y agrega el motivo de la detención al comentario interno.
   Solo un corte con ``revisar=False`` (duplicado, payload inválido) hace
   que el cierre no escriba nada en el ticket.
"""

from __future__ import annotations

import logging
from typing import Any

from google.adk.events import Event, EventActions
from google.genai import types as genai_types

from . import state as st

logger = logging.getLogger("adk.pipeline")


def guard_flujo_detenido(callback_context: Any = None, **_: Any):
    """``before_agent_callback``: omite el agente si el flujo ya se detuvo."""
    if callback_context is None:
        return None
    state = getattr(callback_context, "state", None)
    if state is None or not state.get(st.FLUJO_DETENIDO):
        return None

    motivo = state.get(st.MOTIVO_DETENCION) or "flujo detenido"
    logger.info(
        "PIPELINE_STEP_SKIPPED agent=%s motivo=%s",
        getattr(callback_context, "agent_name", ""),
        motivo,
    )
    return genai_types.Content(parts=[genai_types.Part(text=f"OMITIDO ({motivo}): sin acciones.")])


def delta_detener(motivo: str, *, revisar: bool = True, comentario: str = "") -> dict:
    """``state_delta`` que detiene el flujo. Útil también desde una tool
    (``tool_context.state.update(delta_detener(...))``)."""
    return {
        st.FLUJO_DETENIDO: True,
        st.MOTIVO_DETENCION: motivo,
        st.REQUIERE_REVISION: revisar,
        st.NOTA_REVISION: comentario,
    }


def evento_detener(
    autor: str,
    motivo: str,
    detalle: str,
    *,
    revisar: bool = True,
    comentario: str = "",
    state_extra: dict | None = None,
) -> Event:
    """Evento que marca el flujo como detenido.

    Args:
        autor: nombre del agente que corta.
        motivo: código corto en MAYÚSCULAS (p. ej. ``SIN_EMAIL``).
        detalle: explicación técnica para el log / evento.
        revisar: ``True`` = el cierre deja una nota interna con ``comentario``
            para que una persona lo revise. ``False`` = no hay nada que hacer
            con el ticket (duplicado, payload inválido).
        comentario: texto de la nota interna.
    """
    delta = delta_detener(motivo, revisar=revisar, comentario=comentario)
    delta.update(state_extra or {})
    return Event(
        author=autor,
        actions=EventActions(state_delta=delta),
        content=genai_types.Content(parts=[genai_types.Part(text=f"{motivo}: {detalle}")]),
    )
