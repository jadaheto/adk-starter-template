"""Paso 1 — Gate determinista: el ticket trae lo mínimo para poder responder.

EJEMPLO de gate sin servicios externos. En un agente real aquí se valida
contra las APIs (estudiante activo, periodo, deuda...) usando ``services/``.
"""

from __future__ import annotations

from typing import Any

from ....core import state as st
from ....core.gates import PasoGate, Veredicto
from ....core.pii import mascara_cedula
from .. import keys


class ValidarTicket(PasoGate):
    async def validar(self, state: Any) -> Veredicto:
        ticket = state.get(st.TICKET) or {}
        email = str(ticket.get("email") or "").strip()
        if not email:
            return Veredicto.detiene(
                "SIN_EMAIL",
                "el ticket no trae el correo del estudiante",
                comentario="El ticket no tiene correo del solicitante; no se puede responder automáticamente.",
            )
        documento = str(ticket.get("numero_documento") or "").strip()
        return Veredicto.pasa(
            state_ok={
                keys.SOLICITANTE: {
                    "email": email,
                    "documento": mascara_cedula(documento) or "no informado",
                }
            },
            resumen="Ticket con datos suficientes para responder.",
        )


def build_validar_ticket() -> ValidarTicket:
    return ValidarTicket(
        name="validar_ticket",
        description="Valida que el ticket tenga los datos mínimos para responder.",
    )
