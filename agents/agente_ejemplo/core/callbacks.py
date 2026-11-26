"""Callbacks de logging para agentes y tools.

Se conectan en cada agente con:

    before_agent_callback=[guard_flujo_detenido, log_before_agent],
    after_agent_callback=[log_after_agent],
    before_tool_callback=[log_before_tool],
    after_tool_callback=[log_after_tool],

Todo lo que se escribe en el log pasa por ``pii.enmascarar_texto``.
"""

from __future__ import annotations

import logging
from typing import Any

from .pii import enmascarar_texto

logger = logging.getLogger("adk.pipeline")


def _texto_usuario(user_content: Any, limite: int = 220) -> str:
    parts = getattr(user_content, "parts", None) or []
    textos = [p.text.strip() for p in parts if isinstance(getattr(p, "text", None), str)]
    preview = " ".join(t for t in textos if t)
    return preview if len(preview) <= limite else f"{preview[:limite]}..."


def _num_claves(state: Any) -> int:
    if state is None:
        return 0
    contenido = state.to_dict() if hasattr(state, "to_dict") else state
    try:
        return len(contenido)
    except TypeError:
        return 0


def log_before_agent(callback_context: Any = None, **_: Any):
    ctx = callback_context
    if ctx is None:
        return None
    logger.info(
        "PIPELINE_STEP_START agent=%s session_id=%s invocation_id=%s message_preview=%s",
        getattr(ctx, "agent_name", ""),
        getattr(getattr(ctx, "session", None), "id", ""),
        getattr(ctx, "invocation_id", ""),
        enmascarar_texto(_texto_usuario(getattr(ctx, "user_content", None))),
    )
    return None


def log_after_agent(callback_context: Any = None, **_: Any):
    ctx = callback_context
    if ctx is None:
        return None
    logger.info(
        "PIPELINE_STEP_END agent=%s session_id=%s invocation_id=%s state_keys=%s",
        getattr(ctx, "agent_name", ""),
        getattr(getattr(ctx, "session", None), "id", ""),
        getattr(ctx, "invocation_id", ""),
        _num_claves(getattr(ctx, "state", None)),
    )
    return None


def _args_tool(args: tuple, kwargs: dict) -> tuple[Any, Any, Any]:
    tool = kwargs.get("tool") or (args[0] if len(args) > 0 else None)
    tool_args = kwargs.get("args") or (args[1] if len(args) > 1 else {})
    context = (
        kwargs.get("tool_context") or kwargs.get("context") or (args[2] if len(args) > 2 else None)
    )
    return tool, tool_args, context


def log_before_tool(*args: Any, **kwargs: Any):
    tool, tool_args, context = _args_tool(args, kwargs)
    logger.info(
        "PIPELINE_TOOL_START agent=%s tool=%s args=%s",
        getattr(context, "agent_name", ""),
        getattr(tool, "name", ""),
        enmascarar_texto(str(tool_args)[:500]),
    )
    return None


def log_after_tool(*args: Any, **kwargs: Any):
    tool, _tool_args, context = _args_tool(args, kwargs)
    respuesta = kwargs.get("tool_response") or (args[3] if len(args) > 3 else {})
    logger.info(
        "PIPELINE_TOOL_END agent=%s tool=%s response=%s",
        getattr(context, "agent_name", ""),
        getattr(tool, "name", ""),
        enmascarar_texto(str(respuesta)[:800]),
    )
    return None


# Atajo para no repetir las cuatro listas en cada LlmAgent.
LLM_CALLBACKS: dict[str, list] = {
    "after_agent_callback": [log_after_agent],
    "before_tool_callback": [log_before_tool],
    "after_tool_callback": [log_after_tool],
}
