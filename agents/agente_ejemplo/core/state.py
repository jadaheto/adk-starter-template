"""Claves de ``session.state`` compartidas por todo el pipeline.

Usar siempre estas constantes en lugar de strings sueltos: un typo en una
clave del state no falla, simplemente lee ``None`` y el flujo sigue mal.

Para usarlas dentro de un prompt (.md) se escribe la clave literal entre
llaves con ``?`` para que sea opcional, p. ej. ``{ticket_context?}``.
"""

from __future__ import annotations

# ── Escritas por pipeline/ingesta.py ─────────────────────────
TICKET = "ticket_context"

# ── Corte del flujo (core/guards.py) ─────────────────────────
FLUJO_DETENIDO = "flujo_detenido"
MOTIVO_DETENCION = "motivo_detencion"
REQUIERE_REVISION = "requiere_revision"  # True -> cierre deja una nota interna
NOTA_REVISION = "nota_revision"

# ── Escritas por pipeline/router.py ──────────────────────────
# Interpretación de la solicitud en texto (qué pide el estudiante). El cierre
# la deja SIEMPRE como comentario interno en el ticket.
INTERPRETACION = "interpretacion_solicitud"

# ── Resultado del flujo que se ejecutó ───────────────────────
# Cada flujo deja aquí un dict compatible con schemas.flujo.ResultadoFlujo
# para que pipeline/cierre.py sepa qué responder.
RESULTADO_FLUJO = "resultado_flujo"

# ── Escritas por pipeline/cierre.py ──────────────────────────
CIERRE = "cierre"
