"""Parseo del payload de entrada (ticket de Zoho Desk).

Vive en ``core`` porque lo usan dos piezas: ``pipeline/ingesta.py`` (para
normalizar el ticket) y ``core/pipeline_guard.py`` (para liberar el lock de
idempotencia cuando la excepción ocurre antes de la ingesta).
"""

from __future__ import annotations

import html
import json
import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# Un salto de línea real dentro de un string JSON lo invalida; la
# ``description`` de Zoho llega con HTML y saltos crudos.
_SALTO_NO_ESCAPADO = re.compile(r"(?<!\\)[\r\n]+")

_BLOQUES_DESCARTABLES = re.compile(r"<(script|style)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_ETIQUETAS_DE_CORTE = re.compile(r"</?(br|p|div|tr|li|h[1-6]|table)\b[^>]*>", re.IGNORECASE)
_CUALQUIER_ETIQUETA = re.compile(r"<[^>]+>")
_ESPACIOS_HORIZONTALES = re.compile("[ \t ]+")
_SALTOS_SOBRANTES = re.compile(r"\n\s*\n+")


def html_a_texto(crudo: Any) -> str:
    """Convierte el HTML del editor de correo de Zoho a texto plano."""
    texto = str(crudo or "")
    if not texto:
        return ""
    texto = _BLOQUES_DESCARTABLES.sub(" ", texto)
    texto = _ETIQUETAS_DE_CORTE.sub("\n", texto)
    texto = _CUALQUIER_ETIQUETA.sub(" ", texto)
    texto = html.unescape(texto)
    texto = _ESPACIOS_HORIZONTALES.sub(" ", texto)
    texto = "\n".join(linea.strip() for linea in texto.split("\n"))
    return _SALTOS_SOBRANTES.sub("\n", texto).strip()


def parsear_json(raw: str) -> dict | None:
    """Parsea el JSON del ticket; reintenta saneando saltos de línea crudos."""
    texto = (raw or "").strip()
    if not texto:
        return None
    for candidato in (texto, _SALTO_NO_ESCAPADO.sub(" ", texto)):
        try:
            parsed = json.loads(candidato)
        except json.JSONDecodeError:
            continue
        return parsed if isinstance(parsed, dict) else None
    logger.error("No se pudo parsear el JSON del ticket (len=%s)", len(texto))
    return None


def desenvolver_sobre_pubsub(payload: dict) -> dict:
    """``/trigger/pubsub`` entrega ``{"data": <ticket>, "attributes": {...}}``.

    Si el payload ya es un ticket plano (prueba manual desde ``adk web``) se
    devuelve tal cual.
    """
    if "data" in payload and "attributes" in payload and not payload.get("id"):
        data = payload["data"]
        if isinstance(data, str):
            data = parsear_json(data) or {}
        if isinstance(data, dict):
            return data
    return payload


def texto_del_mensaje(user_content: Any) -> str:
    parts = getattr(user_content, "parts", None) or []
    return "".join(p.text for p in parts if isinstance(getattr(p, "text", None), str))


def ticket_desde_mensaje(user_content: Any) -> dict | None:
    """Ticket (dict) contenido en el mensaje de entrada, o None."""
    payload = parsear_json(texto_del_mensaje(user_content))
    return desenvolver_sobre_pubsub(payload) if payload is not None else None


def ticket_id(ticket: dict | None) -> str:
    if not ticket:
        return ""
    return str(ticket.get("id") or ticket.get("ticketId") or "").strip()
