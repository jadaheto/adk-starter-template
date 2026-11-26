"""Base para pasos deterministas tipo *gate* (validar -> pasar o detener).

Un gate es un ``BaseAgent`` (sin LLM) que valida algo contra el state o un
servicio externo. Si pasa, escribe datos en el state; si no, detiene el flujo
con ``evento_detener``; el cierre lo anota en el comentario interno.

Uso:

    class PasoValidarX(PasoGate):
        async def validar(self, state) -> Veredicto:
            ...
            return Veredicto.pasa(state_ok={"x": 1}, resumen="X válido")
            # o
            return Veredicto.detiene("SIN_X", "detalle técnico", comentario="...")

Regla: la decisión va en Python, no en el prompt. Usa un LlmAgent solo para
lo que de verdad requiere lenguaje (clasificar, redactar, extraer de texto).
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Any, ClassVar

from google.adk.agents import BaseAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event, EventActions
from google.genai import types as genai_types

from .callbacks import log_after_agent, log_before_agent
from .guards import evento_detener, guard_flujo_detenido

logger = logging.getLogger("adk.pipeline")


@dataclass(frozen=True)
class Veredicto:
    ok: bool
    motivo: str = ""
    detalle: str = ""
    comentario: str = ""
    state_ok: dict = field(default_factory=dict)
    resumen: str = ""

    @classmethod
    def pasa(cls, *, state_ok: dict | None = None, resumen: str = "OK") -> Veredicto:
        return cls(ok=True, state_ok=dict(state_ok or {}), resumen=resumen)

    @classmethod
    def detiene(cls, motivo: str, detalle: str, *, comentario: str = "") -> Veredicto:
        return cls(ok=False, motivo=motivo, detalle=detalle, comentario=comentario)


class PasoGate(BaseAgent):
    """Esqueleto común de los gates. Las subclases implementan ``validar``."""

    model_config: ClassVar[dict] = {"arbitrary_types_allowed": True}

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("before_agent_callback", [guard_flujo_detenido, log_before_agent])
        kwargs.setdefault("after_agent_callback", [log_after_agent])
        super().__init__(**kwargs)

    async def validar(self, state: Any) -> Veredicto:
        raise NotImplementedError

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        veredicto = await self.validar(ctx.session.state)
        logger.info(
            "PIPELINE_GATE agent=%s ok=%s motivo=%s detalle=%s",
            self.name,
            veredicto.ok,
            veredicto.motivo or "-",
            veredicto.detalle or "-",
        )
        if not veredicto.ok:
            yield evento_detener(
                self.name,
                veredicto.motivo,
                veredicto.detalle,
                comentario=veredicto.comentario,
            )
            return
        yield Event(
            author=self.name,
            actions=EventActions(state_delta=dict(veredicto.state_ok)),
            content=genai_types.Content(parts=[genai_types.Part(text=veredicto.resumen)]),
        )
