"""
Acciones de escritura sobre tickets de Zoho Desk via MCP directo.

A diferencia de ``integrations/mcp/toolset_factory.py`` (que expone el toolset
MCP completo al LLM), aqui se abre una sesion MCP puntual y se encadenan las
llamadas en Python. Ventajas:

  - Los identificadores (ticketId, orgId, departmentId) se leen del estado de
    sesion, nunca se le piden al LLM: no hay ids alucinados.
  - La secuencia comentario -> movimiento es atomica y auditable.
  - El error de transporte se reporta con la causa real, no como
    "unhandled errors in a TaskGroup".

Variables de entorno:
    ZOHO_MCP_URL                    - endpoint del servidor MCP de Zoho Desk
    ZOHO_ORG_ID                     - organizacion (fallback del ticket_context)
    ZOHO_ESCALATION_DEPARTMENT_ID   - departamento destino por defecto
    ZOHO_REPLY_FROM_EMAIL           - remitente de respaldo de las respuestas
                                       cuando el departamento del ticket no
                                       tiene un buzon de salida activo
    ZOHO_WRITE_ENABLED              - opt-in (default false): sin "true" NINGUNA
                                       accion escribe en Zoho (responder,
                                       comentar, reasignar, cerrar); solo se
                                       registra en el log y se devuelve
                                       status="skipped". Encenderla en cada
                                       ambiente cuando el pipeline este validado.

Plantillas: ``build_watermark_html()`` (firma institucional) y
``_build_survey_template()`` (encuesta de satisfaccion) construyen los bloques
que se inyectan en ``templates/*.html`` como ``{{ watermark_html }}`` y
``{{ survey_html }}``.
"""

from __future__ import annotations

import html
import json
import logging
import os
import re
from typing import Any

from google.adk.tools import ToolContext
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from ..core import idempotency, settings
from ..core.pii import enmascarar_texto

logger = logging.getLogger("adk.pipeline")


def escrituras_habilitadas() -> bool:
    """``ZOHO_WRITE_ENABLED`` -- unico interruptor de escrituras en Zoho (opt-in)."""
    return settings.zoho_write_enabled()


def _skipped(accion: str, ticket_id: str) -> dict[str, Any]:
    logger.info("PIPELINE_%s_SKIPPED ticket_id=%s motivo=ZOHO_WRITE_ENABLED", accion, ticket_id)
    return {
        "status": "skipped",
        "detail": "ZOHO_WRITE_ENABLED no habilitado",
        "ticket_id": ticket_id,
    }


# ──────────────────────────────────────────────
# Helpers MCP
# ──────────────────────────────────────────────
def _extract_text(result: Any) -> str:
    content = getattr(result, "content", None) or []
    chunks: list[str] = []
    for item in content:
        text = getattr(item, "text", None)
        if isinstance(text, str) and text.strip():
            chunks.append(text.strip())
    return "\n".join(chunks)


def _parse_json_text(text: str) -> dict[str, Any]:
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _describir_excepcion(exc: BaseException, _nivel: int = 0) -> str:
    """Aplana una cadena de excepciones a un texto diagnosticable.

    ``streamable_http_client`` corre sobre un task group de anyio: cualquier
    fallo llega envuelto en un ``ExceptionGroup`` cuyo ``str()`` solo dice
    "unhandled errors in a TaskGroup (N sub-exceptions)". La causa real esta en
    las sub-excepciones, y en el caso de HTTP en el cuerpo de la respuesta, asi
    que hay que desarmar el grupo y leer el ``response``.
    """
    if _nivel > 5:
        return type(exc).__name__

    subs = list(getattr(exc, "exceptions", None) or ())
    if subs:
        internas = " | ".join(_describir_excepcion(s, _nivel + 1) for s in subs)
        return f"{type(exc).__name__}[{internas}]"

    nombre = type(exc).__name__

    respuesta = getattr(exc, "response", None)
    if respuesta is not None:
        codigo = getattr(respuesta, "status_code", "?")
        partes = [f"{nombre}: HTTP {codigo}"]

        host = ""
        try:
            host = str(getattr(getattr(respuesta, "request", None), "url", "") or "")
            host = host.split("/")[2] if "//" in host else ""
        except Exception:  # noqa: BLE001 — diagnostico best-effort, no puede fallar
            host = ""
        if host:
            partes.append(f"host={host}")

        try:
            cuerpo = " ".join((respuesta.text or "").split())[:200]
        except Exception:  # noqa: BLE001 — diagnostico best-effort, no puede fallar
            cuerpo = ""
        partes.append(f"- {cuerpo}" if cuerpo else "(cuerpo no leible)")
        return " ".join(partes)

    detalle = " ".join(str(exc).split())[:200]
    base = f"{nombre}: {detalle}" if detalle else nombre

    causa = exc.__cause__ or exc.__context__
    if causa is not None and causa is not exc:
        return f"{base} <- {_describir_excepcion(causa, _nivel + 1)}"
    return base


def resolver_identificadores_ticket(state: Any) -> tuple[str, str, str]:
    """Resuelve (ticket_id, org_id, department_id_actual) desde el estado.

    Fuente de verdad: el dict ``ticket_context`` que escribe
    ``agente_ingesta_ticket``. No se piden al LLM para evitar identificadores
    alucinados.
    """
    ctx: dict[str, Any] = {}
    if state is not None:
        raw = state.get("ticket_context")
        if isinstance(raw, dict):
            ctx = raw

    ticket_id = str(ctx.get("ticket_id") or "").strip()
    org_id = str(ctx.get("org_id") or os.getenv("ZOHO_ORG_ID", "")).strip()
    department_id = str(ctx.get("department_id") or "").strip()
    return ticket_id, org_id, department_id


# ──────────────────────────────────────────────
# Nucleo reutilizable (llamable desde Python puro)
# ──────────────────────────────────────────────
async def comentar_y_reasignar(
    *,
    ticket_id: str,
    org_id: str,
    department_id_actual: str,
    comentario: str,
    target_department_id: str = "",
    assignee_id: str = "",
    is_public: bool = True,
) -> dict[str, Any]:
    """Publica un comentario en el ticket y lo mueve a otro departamento.

    Es la implementacion; se invoca tanto desde la tool expuesta al LLM como
    desde subagentes en Python puro (p. ej. el gate de periodo activo).
    """
    comentario = (comentario or "").strip()
    target_department_id = (target_department_id or "").strip()
    assignee_id = (assignee_id or "").strip()

    if not target_department_id:
        target_department_id = os.getenv("ZOHO_ESCALATION_DEPARTMENT_ID", "").strip()

    if not comentario:
        return {"status": "error", "detail": "comentario vacio"}
    if not ticket_id:
        return {
            "status": "error",
            "detail": "ticket_id no disponible en el ticket_context del estado",
        }
    if not org_id:
        return {"status": "error", "detail": "org_id/ZOHO_ORG_ID no configurado"}
    if not target_department_id:
        return {
            "status": "error",
            "detail": ("target_department_id vacio y ZOHO_ESCALATION_DEPARTMENT_ID no configurado"),
        }

    if not escrituras_habilitadas():
        return _skipped("ESCALAMIENTO", ticket_id)

    url = os.getenv("ZOHO_MCP_URL", "").strip()
    if not url:
        return {"status": "error", "detail": "ZOHO_MCP_URL no configurado"}

    mismo_departamento = target_department_id == department_id_actual

    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }

    body: dict[str, Any] = {"departmentId": target_department_id}
    if assignee_id:
        body["assigneeId"] = assignee_id

    logger.info(
        "PIPELINE_ESCALAMIENTO_START ticket_id=%s dept_actual=%s dept_destino=%s "
        "assignee=%s mismo_departamento=%s",
        ticket_id,
        department_id_actual or "none",
        target_department_id,
        assignee_id or "none",
        mismo_departamento,
    )

    comentario_result: str = ""
    try:
        # mcp >= 2.0: ``streamable_http_client`` ya no recibe ``headers`` y
        # devuelve solo (read_stream, write_stream). Las cabeceras viajan en el
        # cliente httpx que se le inyecta, cuyo ciclo de vida gestionamos aqui.
        async with (
            create_mcp_http_client(headers=headers) as http_client,
            streamable_http_client(url=url, http_client=http_client) as streams,
        ):
            read_stream, write_stream = streams
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()

                comment_result = await session.call_tool(
                    "ZohoDesk_createTicketComment",
                    {
                        "query_params": {"orgId": org_id},
                        "path_variables": {"ticketId": ticket_id},
                        "body": {
                            "content": comentario,
                            "isPublic": is_public,
                            "attachmentIds": [],
                        },
                    },
                )
                comentario_result = _extract_text(comment_result)
                if getattr(comment_result, "isError", False):
                    logger.warning(
                        "PIPELINE_ESCALAMIENTO_COMENTARIO_FAILED ticket_id=%s detail=%s",
                        ticket_id,
                        comentario_result[:300],
                    )
                    return {
                        "status": "failed",
                        "detail": "no se pudo publicar el comentario",
                        "ticket_id": ticket_id,
                        "result": _parse_json_text(comentario_result) or comentario_result,
                    }

                logger.info("PIPELINE_ESCALAMIENTO_COMENTARIO_OK ticket_id=%s", ticket_id)

                # Mover un ticket al departamento en el que ya esta hace fallar
                # la llamada en Zoho: en ese caso el comentario es suficiente.
                if mismo_departamento and not assignee_id:
                    logger.info(
                        "PIPELINE_ESCALAMIENTO_END ticket_id=%s status=ok move=skipped",
                        ticket_id,
                    )
                    return {
                        "status": "ok",
                        "ticket_id": ticket_id,
                        "org_id": org_id,
                        "department_id": target_department_id,
                        "moved": False,
                        "detail": (
                            "comentario publicado; el ticket ya estaba en el departamento destino"
                        ),
                        "comentario_result": _parse_json_text(comentario_result)
                        or comentario_result,
                    }

                move_result = await session.call_tool(
                    "ZohoDesk_moveTicket",
                    {
                        "query_params": {"orgId": org_id},
                        "path_variables": {"ticketId": ticket_id},
                        "body": body,
                    },
                )
                move_text = _extract_text(move_result)
                is_error = bool(getattr(move_result, "isError", False))

                logger.info(
                    "PIPELINE_ESCALAMIENTO_END ticket_id=%s status=%s dept=%s",
                    ticket_id,
                    "failed" if is_error else "ok",
                    target_department_id,
                )

                resultado: dict[str, Any] = {
                    "status": "failed" if is_error else "ok",
                    "ticket_id": ticket_id,
                    "org_id": org_id,
                    "department_id": target_department_id,
                    "assignee_id": assignee_id,
                    "moved": not is_error,
                    "comentario_result": _parse_json_text(comentario_result) or comentario_result,
                    "result": _parse_json_text(move_text) or move_text,
                }
                if is_error:
                    resultado["detail"] = "comentario publicado pero fallo la reasignacion"
                return resultado

    except Exception as exc:
        descripcion = _describir_excepcion(exc)
        # exc_info deja el traceback completo del ExceptionGroup en el log,
        # que es lo unico que permite diagnosticar fallas de transporte.
        logger.error(
            "PIPELINE_ESCALAMIENTO_ERROR ticket_id=%s error=%s",
            ticket_id,
            descripcion,
            exc_info=True,
        )
        return {
            "status": "error",
            "detail": f"error de transporte MCP: {descripcion}",
            "ticket_id": ticket_id,
            "comentario_publicado": bool(comentario_result),
            "comentario_result": comentario_result,
        }


# ──────────────────────────────────────────────
# Tool PUBLICA — esta SI la ve el agente (Gemini)
# ──────────────────────────────────────────────
async def reasignar_ticket_a_departamento(
    comentario: str,
    target_department_id: str = "",
    assignee_id: str = "",
    is_public: bool = True,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Publica un comentario del agente en el ticket y lo reasigna a otro departamento.

    Usar cuando la solicitud no se puede resolver en el flujo automatico y debe
    pasar a gestion humana. El ticket y la organizacion se toman del estado de
    sesion, no se deben inferir ni pedir al usuario.

    Args:
        comentario: Texto del comentario que queda en el ticket explicando el
            motivo de la reasignacion. Obligatorio.
        target_department_id: Id del departamento destino en Zoho Desk. Si se
            deja vacio se usa la variable de entorno
            ZOHO_ESCALATION_DEPARTMENT_ID.
        assignee_id: Id opcional del agente humano al que asignar el ticket.
        is_public: Si el comentario es visible para el estudiante. Por defecto
            verdadero.

    Returns:
        dict con la clave status ("ok", "failed" o "error"), el detalle del
        error cuando aplica y el resultado devuelto por Zoho Desk.
    """
    state = tool_context.state if tool_context is not None else None
    ticket_id, org_id, department_id_actual = resolver_identificadores_ticket(state)

    return await comentar_y_reasignar(
        ticket_id=ticket_id,
        org_id=org_id,
        department_id_actual=department_id_actual,
        comentario=comentario,
        target_department_id=target_department_id,
        assignee_id=assignee_id,
        is_public=is_public,
    )


# ──────────────────────────────────────────────
# Respuesta al estudiante (hilo del ticket + correo)
# ──────────────────────────────────────────────
_RE_CORREO = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_CLAVES_CORREO = ("email", "address", "replyAddress", "fromAddress", "emailAddress")


def _entradas_buzon(payload: Any, _nivel: int = 0) -> list[dict]:
    """Dicts candidatos a buzon, tolerando respuestas anidadas del MCP.

    Segun la version del servidor MCP la lista llega como ``{"data": [...]}``,
    ``{"data": {"data": [...]}}``, ``{"result": ...}`` o una lista directa.
    """
    if _nivel > 4:
        return []
    if isinstance(payload, list):
        return [d for d in payload if isinstance(d, dict)]
    if isinstance(payload, dict):
        for clave in ("data", "result", "replyAddresses", "mailReplyAddresses"):
            if clave in payload:
                anidadas = _entradas_buzon(payload[clave], _nivel + 1)
                if anidadas:
                    return anidadas
        if any(payload.get(c) for c in _CLAVES_CORREO):
            return [payload]
    return []


def _pick_reply_from_email(payload: Any) -> str:
    """Extrae un buzon de salida valido de ZohoDesk_getReplyMailAddresses.

    Preferencia: un buzon con clave conocida (``address``/``email``...) que no
    este marcado como no verificado ni inactivo. Si la estructura no es la
    esperada, como ultimo recurso toma el primer correo que aparezca en el
    texto de la respuesta.
    """
    for entrada in _entradas_buzon(payload):
        # Un buzon no verificado o inactivo hace fallar el envio en Zoho.
        if entrada.get("isVerified") is False or entrada.get("isActive") is False:
            continue
        for clave in _CLAVES_CORREO:
            correo = str(entrada.get(clave) or "").strip()
            if _RE_CORREO.fullmatch(correo):
                return correo

    if isinstance(payload, (dict, list)):
        coincidencia = _RE_CORREO.search(json.dumps(payload, ensure_ascii=False))
        return coincidencia.group(0) if coincidencia else ""
    return ""


async def responder_ticket_y_correo(
    *,
    ticket_id: str,
    org_id: str,
    department_id_actual: str,
    contenido_html: str,
    to_email: str,
) -> dict[str, Any]:
    """Responde al estudiante por ZohoDesk_sendReply con canal EMAIL.

    Un unico ``sendReply`` con ``channel="EMAIL"`` deja la respuesta en el hilo
    del ticket Y la envia al correo del estudiante: no hacen falta dos llamadas.

    Deliberadamente NO publica comentario interno: el flujo que la usa solo debe
    enviar la plantilla.

    Remitente (``fromEmailAddress``, obligatorio en Zoho):
      1. buzon activo y verificado del departamento del ticket
         (``ZohoDesk_getReplyMailAddresses``);
      2. si no hay, ``ZOHO_REPLY_FROM_EMAIL`` (respaldo, igual que el resto de
         agentes de la Fabrica).
    Sin ninguno de los dos se reporta el fallo en vez de intentar el envio.
    Cuando el departamento no aporta buzon, el log ``PIPELINE_RESPUESTA_BUZON``
    deja la causa (respuesta de Zoho enmascarada) para diagnosticarlo.
    """
    ticket_id = (ticket_id or "").strip()
    org_id = (org_id or os.getenv("ZOHO_ORG_ID", "")).strip()
    contenido_html = (contenido_html or "").strip()
    to_email = (to_email or "").strip()

    if not ticket_id:
        return {"status": "error", "detail": "ticket_id no disponible"}
    if not org_id:
        return {"status": "error", "detail": "org_id/ZOHO_ORG_ID no configurado"}
    if not contenido_html:
        return {"status": "error", "detail": "contenido de la respuesta vacio"}
    if not to_email:
        return {
            "status": "error",
            "detail": "el ticket no trae email del estudiante; no se puede responder",
        }

    if not escrituras_habilitadas():
        return _skipped("RESPUESTA", ticket_id)

    # Idempotencia: si un intento anterior de ESTA misma invocacion (crash
    # entre el envio y idempotency.mark_done) ya mando este correo y Pub/Sub
    # reintento tras vencerse el lock, no se reenvia -- el estudiante no debe
    # recibir la misma respuesta dos veces.
    if (await idempotency.progreso(ticket_id)).get("respuesta_enviada"):
        logger.info(
            "PIPELINE_RESPUESTA_SKIPPED ticket_id=%s motivo=ya_enviada_idempotencia",
            ticket_id,
        )
        return {
            "status": "skipped",
            "detail": "ya se envio la respuesta a este ticket (idempotencia)",
            "ticket_id": ticket_id,
        }

    url = os.getenv("ZOHO_MCP_URL", "").strip()
    if not url:
        return {"status": "error", "detail": "ZOHO_MCP_URL no configurado"}

    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }

    body: dict[str, Any] = {
        "channel": "EMAIL",
        "to": to_email,
        "contentType": "html",
        "content": contenido_html,
        "isForward": False,
    }

    logger.info(
        "PIPELINE_RESPUESTA_START ticket_id=%s to=%s dept=%s",
        ticket_id,
        to_email,
        department_id_actual or "none",
    )

    try:
        async with (
            create_mcp_http_client(headers=headers) as http_client,
            streamable_http_client(url=url, http_client=http_client) as streams,
        ):
            read_stream, write_stream = streams
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()

                dept_id = (department_id_actual or "").strip()
                from_email = ""
                origen_remitente = "departamento"

                if dept_id:
                    mail_result = await session.call_tool(
                        "ZohoDesk_getReplyMailAddresses",
                        {
                            "query_params": {
                                "orgId": org_id,
                                "departmentId": dept_id,
                                "isActive": True,
                            }
                        },
                    )
                    mail_text = _extract_text(mail_result)
                    if not getattr(mail_result, "isError", False):
                        from_email = _pick_reply_from_email(_parse_json_text(mail_text))
                    if not from_email:
                        # "no hay buzon" y "no se pudo leer la respuesta" se ven
                        # igual en el resultado; el log deja la causa real.
                        logger.warning(
                            "PIPELINE_RESPUESTA_BUZON ticket_id=%s dept=%s is_error=%s respuesta=%s",
                            ticket_id,
                            dept_id,
                            bool(getattr(mail_result, "isError", False)),
                            enmascarar_texto(mail_text[:400]) or "(vacia)",
                        )

                if not from_email:
                    from_email = (
                        os.getenv("ZOHO_REPLY_FROM_EMAIL", "").strip().strip('"').strip("'")
                    )
                    origen_remitente = "ZOHO_REPLY_FROM_EMAIL"

                if not from_email:
                    logger.warning(
                        "PIPELINE_RESPUESTA_SIN_REMITENTE ticket_id=%s dept=%s",
                        ticket_id,
                        dept_id or "none",
                    )
                    return {
                        "status": "failed",
                        "detail": (
                            "no se encontro un buzon de salida activo para el "
                            "departamento y ZOHO_REPLY_FROM_EMAIL no esta configurado"
                        ),
                        "ticket_id": ticket_id,
                    }

                logger.info(
                    "PIPELINE_RESPUESTA_REMITENTE ticket_id=%s from=%s origen=%s",
                    ticket_id,
                    from_email,
                    origen_remitente,
                )
                body["fromEmailAddress"] = from_email

                reply_result = await session.call_tool(
                    "ZohoDesk_sendReply",
                    {
                        "query_params": {"orgId": org_id},
                        "path_variables": {"ticketId": ticket_id},
                        "body": body,
                    },
                )
                reply_text = _extract_text(reply_result)
                is_error = bool(getattr(reply_result, "isError", False))

                logger.info(
                    "PIPELINE_RESPUESTA_END ticket_id=%s status=%s from=%s to=%s",
                    ticket_id,
                    "failed" if is_error else "ok",
                    from_email,
                    to_email,
                )

                if not is_error:
                    await idempotency.marcar_hecho(ticket_id, "respuesta_enviada")

                return {
                    "status": "failed" if is_error else "ok",
                    "ticket_id": ticket_id,
                    "from_email": from_email,
                    "origen_remitente": origen_remitente,
                    "to_email": to_email,
                    "result": _parse_json_text(reply_text) or reply_text,
                }

    except Exception as exc:
        descripcion = _describir_excepcion(exc)
        logger.error(
            "PIPELINE_RESPUESTA_ERROR ticket_id=%s error=%s",
            ticket_id,
            descripcion,
            exc_info=True,
        )
        return {
            "status": "error",
            "detail": f"error de transporte MCP: {descripcion}",
            "ticket_id": ticket_id,
        }


# ──────────────────────────────────────────────
# Comentario suelto (sin mover el ticket)
# ──────────────────────────────────────────────
async def comentar_ticket(
    *,
    ticket_id: str,
    org_id: str,
    comentario: str,
    is_public: bool = False,
) -> dict[str, Any]:
    """Publica un comentario en el ticket y no toca nada mas.

    A diferencia de ``comentar_y_reasignar``, aqui el ticket se queda donde
    esta: es para dejar trazabilidad interna cuando el flujo no resuelve ni
    escala (p. ej. una rama todavia en desarrollo).

    ``is_public`` va en False por defecto, al reves que en
    ``comentar_y_reasignar``: un comentario que no viene acompanado de una
    accion normalmente es una nota interna, no un mensaje para el estudiante.
    """
    comentario = (comentario or "").strip()
    ticket_id = (ticket_id or "").strip()
    org_id = (org_id or os.getenv("ZOHO_ORG_ID", "")).strip()

    if not comentario:
        return {"status": "error", "detail": "comentario vacio"}
    if not ticket_id:
        return {"status": "error", "detail": "ticket_id no disponible"}
    if not org_id:
        return {"status": "error", "detail": "org_id/ZOHO_ORG_ID no configurado"}

    if not escrituras_habilitadas():
        return _skipped("COMENTARIO", ticket_id)

    url = os.getenv("ZOHO_MCP_URL", "").strip()
    if not url:
        return {"status": "error", "detail": "ZOHO_MCP_URL no configurado"}

    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }

    logger.info("PIPELINE_COMENTARIO_START ticket_id=%s publico=%s", ticket_id, is_public)

    try:
        async with (
            create_mcp_http_client(headers=headers) as http_client,
            streamable_http_client(url=url, http_client=http_client) as streams,
        ):
            read_stream, write_stream = streams
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()

                comment_result = await session.call_tool(
                    "ZohoDesk_createTicketComment",
                    {
                        "query_params": {"orgId": org_id},
                        "path_variables": {"ticketId": ticket_id},
                        "body": {
                            "content": comentario,
                            "isPublic": is_public,
                            "attachmentIds": [],
                        },
                    },
                )
                texto = _extract_text(comment_result)
                is_error = bool(getattr(comment_result, "isError", False))

                logger.info(
                    "PIPELINE_COMENTARIO_END ticket_id=%s status=%s",
                    ticket_id,
                    "failed" if is_error else "ok",
                )

                resultado: dict[str, Any] = {
                    "status": "failed" if is_error else "ok",
                    "ticket_id": ticket_id,
                    "result": _parse_json_text(texto) or texto,
                }
                if is_error:
                    resultado["detail"] = f"no se pudo publicar el comentario: {texto[:300]}"
                return resultado

    except Exception as exc:
        descripcion = _describir_excepcion(exc)
        logger.error(
            "PIPELINE_COMENTARIO_ERROR ticket_id=%s error=%s",
            ticket_id,
            descripcion,
            exc_info=True,
        )
        return {
            "status": "error",
            "detail": f"error de transporte MCP: {descripcion}",
            "ticket_id": ticket_id,
        }


# ──────────────────────────────────────────────
# Cierre del ticket
# ──────────────────────────────────────────────
async def cerrar_ticket(
    *,
    ticket_id: str,
    org_id: str,
    status: str = "Closed",
) -> dict[str, Any]:
    """Cierra el ticket con ``ZohoDesk_updateTicket``.

    Se usa cuando el flujo automatico ya resolvio el caso y le envio la
    respuesta al estudiante: no queda nada por gestionar.

    El fallo al cerrar NO invalida la respuesta ya enviada; el llamador debe
    dejar constancia del ``status`` y seguir considerando el caso resuelto.
    """
    ticket_id = (ticket_id or "").strip()
    org_id = (org_id or os.getenv("ZOHO_ORG_ID", "")).strip()
    status = (status or "Closed").strip() or "Closed"

    if not ticket_id:
        return {"status": "error", "detail": "ticket_id no disponible"}
    if not org_id:
        return {"status": "error", "detail": "org_id/ZOHO_ORG_ID no configurado"}

    if not escrituras_habilitadas():
        return _skipped("CIERRE", ticket_id)

    # Idempotencia: mismo criterio que responder_ticket_y_correo -- un
    # reintento tras un crash previo no debe repetir el cierre.
    if (await idempotency.progreso(ticket_id)).get("ticket_cerrado"):
        logger.info(
            "PIPELINE_CIERRE_SKIPPED ticket_id=%s motivo=ya_cerrado_idempotencia",
            ticket_id,
        )
        return {
            "status": "skipped",
            "detail": "ya se cerro este ticket (idempotencia)",
            "ticket_id": ticket_id,
        }

    url = os.getenv("ZOHO_MCP_URL", "").strip()
    if not url:
        return {"status": "error", "detail": "ZOHO_MCP_URL no configurado"}

    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }

    logger.info("PIPELINE_CIERRE_START ticket_id=%s status_destino=%s", ticket_id, status)

    try:
        async with (
            create_mcp_http_client(headers=headers) as http_client,
            streamable_http_client(url=url, http_client=http_client) as streams,
        ):
            read_stream, write_stream = streams
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()

                update_result = await session.call_tool(
                    "ZohoDesk_updateTicket",
                    {
                        "query_params": {"orgId": org_id},
                        "path_variables": {"ticketId": ticket_id},
                        "body": {"status": status},
                    },
                )
                update_text = _extract_text(update_result)
                is_error = bool(getattr(update_result, "isError", False))

                logger.info(
                    "PIPELINE_CIERRE_END ticket_id=%s status=%s",
                    ticket_id,
                    "failed" if is_error else "ok",
                )

                resultado: dict[str, Any] = {
                    "status": "failed" if is_error else "ok",
                    "ticket_id": ticket_id,
                    "ticket_status": status,
                    "result": _parse_json_text(update_text) or update_text,
                }
                if is_error:
                    resultado["detail"] = f"Zoho Desk rechazo el cierre: {update_text[:300]}"
                else:
                    await idempotency.marcar_hecho(ticket_id, "ticket_cerrado")
                return resultado

    except Exception as exc:
        descripcion = _describir_excepcion(exc)
        logger.error(
            "PIPELINE_CIERRE_ERROR ticket_id=%s error=%s",
            ticket_id,
            descripcion,
            exc_info=True,
        )
        return {
            "status": "error",
            "detail": f"error de transporte MCP: {descripcion}",
            "ticket_id": ticket_id,
        }


# ──────────────────────────────────────────────
# Firma institucional (watermark) de los correos
# ──────────────────────────────────────────────
def build_watermark_html() -> str:
    """Construye el pie institucional (logo, datos, banner de firma).

    Mismos nombres de variable en todos los agentes de la Fabrica, para que la
    firma sea identica y la configuracion se pueda copiar entre proyectos.

    Se inyecta en las plantillas a traves del placeholder ``{{ watermark_html }}``
    justo antes del cierre de ``<body>``.

    Variables de entorno:
        ASSETS_FAB              - URL base del CDN de assets
        WATERMARK_PRYMARY_MAME  - nombre del proceso/agente (sic: el typo se
                                  conserva para no romper la paridad con el
                                  resto de proyectos que ya lo usan)
        WATERMARK_PRYMARY_AREA  - area responsable
        WATERMARK_PRYMARY_VICE  - vicerrectoria
        WATERMARK_WEB           - sitio web institucional

    Si faltan las variables el bloque se renderiza con textos vacios: se pierde
    el dato, no la maquetacion.
    """

    def _env(nombre: str) -> str:
        return os.getenv(nombre, "").strip().strip('"').strip("'")

    assets = _env("ASSETS_FAB")
    primary_name = _env("WATERMARK_PRYMARY_MAME")
    area = _env("WATERMARK_PRYMARY_AREA")
    vice = _env("WATERMARK_PRYMARY_VICE")
    web = _env("WATERMARK_WEB")

    if not (primary_name or area or vice or web):
        logger.warning("PIPELINE_WATERMARK_EMPTY_CONFIG")

    safe_assets = html.escape(assets)
    safe_primary = html.escape(primary_name)
    safe_area = html.escape(area)
    safe_vice = html.escape(vice)
    safe_web = html.escape(web)
    safe_address = html.escape("Calle 12B #4-79 Sede A")

    return f"""
    <div style="width:100%;font-family:Arial,Helvetica,sans-serif;">
      <table role="presentation" cellpadding="0" cellspacing="0" border="0"
             style="border-collapse:collapse;">
        <tr>
          <td width="220" valign="middle" style="padding:1rem 0.75rem;">
            <img src="{safe_assets}/Logos/CUN/Normal/Logo%20Color/CUN_40a&#241;os.png"
                 alt="Logo CUN 40 anos" width="187"
                 style="display:block;width:100%;max-width:11.688rem;height:auto;border:0;" />
          </td>
          <td valign="middle" style="padding:1rem 0.5rem;">
            <p style="margin:0;padding:0 0 0.5rem 0;font-size:13px;font-weight:600;line-height:1.4;color:#505050;">
              {safe_primary}
            </p>
            <p style="margin:0;padding:0 0 0.5rem 0;font-size:10px;font-weight:600;line-height:1.4;color:#91dc00;">
              {safe_area}
            </p>
            <p style="margin:0;padding:0;font-size:10px;font-weight:400;line-height:1.4;color:#505050;">
              {safe_vice}
            </p>
          </td>
          <td width="2" valign="middle"
              style="background-color:#91dc00;padding:0;line-height:0;font-size:0;"></td>
          <td valign="middle" style="padding:1rem 0.75rem;">
            <p style="margin:0;padding:0 0 0.5rem 0;font-size:13px;font-weight:400;line-height:1.4;color:#505050;">
              {safe_web}
            </p>
            <p style="margin:0;padding:0;font-size:13px;font-weight:400;line-height:1.4;color:#505050;">
              {safe_address}
            </p>
          </td>
        </tr>
      </table>
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
             style="border-collapse:collapse;">
        <tr>
          <td align="left" style="padding:1rem 0 0;">
            <img src="{safe_assets}/Firma%20correos/pie_de_correo.png"
                 alt="Firma institucional CUN"
                 style="display:block;max-width:37.5rem;width:100%;height:auto;border:0;" />
          </td>
        </tr>
      </table>
    </div>
    """


def _build_survey_template() -> str:
    """Construye el bloque de invitación a la encuesta de satisfacción.

    Se inyecta en todas las plantillas de respuesta al estudiante
    (``templates/*.html``) mediante el placeholder ``{{ survey_html }}``,
    justo antes del párrafo de cierre. La URL se lee de la variable
    ``SURVEY_URL`` y el botón la abre en otra pestaña.

    Si ``SURVEY_URL`` está vacía o no es una URL http(s), devuelve un
    string vacío: el correo se envía igual, sin el bloque de encuesta.
    """
    survey_url = os.getenv("SURVEY_URL", "").strip().strip('"').strip("'")

    if not survey_url.lower().startswith(("https://", "http://")):
        logger.warning("PIPELINE_SURVEY_URL_INVALID_OR_EMPTY")
        return ""

    safe_url = html.escape(survey_url, quote=True)

    return f"""
                            <table width="100%" cellpadding="0" cellspacing="0" style="margin:20px 0;">
                                <tr>
                                    <td style="padding:16px;background-color:#f1f8e9;border-left:4px solid #1B5E20;border-radius:4px;">
                                        <p style="margin:0 0 12px 0;color:#333;font-size:14px;line-height:1.6;">
                                            Queremos conocer tu experiencia y recibir tus comentarios para
                                            continuar mejorando nuestros servicios. Por eso, te invitamos a
                                            participar en nuestra encuesta a través del siguiente enlace:
                                        </p>
                                        <p style="margin:0;text-align:center;">
                                            <a href="{safe_url}" target="_blank" rel="noopener noreferrer" style="display:inline-block;padding:12px 24px;background-color:#1B5E20;color:#ffffff;text-decoration:none;border-radius:4px;font-size:14px;font-weight:bold;">
                                                Diligenciar Encuesta ✅
                                            </a>
                                        </p>
                                    </td>
                                </tr>
                            </table>
        """
