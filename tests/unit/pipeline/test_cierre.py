from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from agente_ejemplo.core import idempotency
from agente_ejemplo.core import state as st
from agente_ejemplo.pipeline import cierre
from agente_ejemplo.tools import zoho_actions

RESULTADO_OK = {
    "plantilla": "respuesta_estudiante",
    "mensaje": "Recibimos tu solicitud de apoyo",
    "cerrar_ticket": True,
}
INTERPRETACION = (
    "INTERPRETACIÓN: El estudiante solicita aplicar un apoyo económico.\n"
    "TIPO DE SOLICITUD: Apoyo económico"
)


@pytest.fixture
def zoho(monkeypatch):
    """Sustituye las acciones de Zoho; ``respuestas`` fuerza el status de cada una."""
    llamadas: list[tuple[str, dict]] = []
    respuestas: dict[str, dict] = {}

    def doble(nombre):
        async def accion(**kwargs):
            llamadas.append((nombre, kwargs))
            return respuestas.get(nombre, {"status": "ok"})

        return accion

    for nombre in (
        "comentar_y_reasignar",
        "comentar_ticket",
        "responder_ticket_y_correo",
        "cerrar_ticket",
    ):
        monkeypatch.setattr(zoho_actions, nombre, doble(nombre))
    return llamadas, respuestas


def _acciones(llamadas):
    return [nombre for nombre, _ in llamadas]


def _state(ticket_context, **extra):
    return {st.TICKET: ticket_context, st.INTERPRETACION: INTERPRETACION, **extra}


async def test_sin_ticket_no_hace_nada(zoho):
    assert (await cierre.decidir_y_ejecutar({}))["accion"] == "ninguna"
    assert zoho[0] == []


async def test_ingesta_cortada_sin_revision_no_escribe(zoho, ticket_context):
    state = _state(ticket_context, **{st.FLUJO_DETENIDO: True, st.REQUIERE_REVISION: False})
    assert (await cierre.decidir_y_ejecutar(state))["accion"] == "ninguna"
    assert zoho[0] == []


async def test_siempre_envia_plantilla_y_comenta_interpretacion(zoho, ticket_context, monkeypatch):
    monkeypatch.setenv("ASSETS_FAB", "https://assets.test")
    monkeypatch.setenv("SURVEY_URL", "https://encuesta.test/form")

    salida = await cierre.decidir_y_ejecutar(
        _state(ticket_context, **{st.RESULTADO_FLUJO: RESULTADO_OK})
    )

    llamadas, _ = zoho
    assert _acciones(llamadas) == ["responder_ticket_y_correo", "comentar_ticket", "cerrar_ticket"]
    envio = llamadas[0][1]
    assert "Recibimos tu solicitud de apoyo" in envio["contenido_html"]
    assert "#555" in envio["contenido_html"]
    assert "https://assets.test" in envio["contenido_html"]  # watermark
    assert "https://encuesta.test/form" in envio["contenido_html"]  # encuesta
    assert envio["to_email"] == "estudiante@example.com"
    assert envio["department_id_actual"] == "42"

    nota = llamadas[1][1]
    assert nota["is_public"] is False
    assert INTERPRETACION in nota["comentario"]
    assert "respuesta_estudiante" in nota["comentario"]

    assert salida["respuesta"] == "ok"
    assert salida["comentario"] == "ok"
    assert salida["origen_mensaje"] == "flujo"
    assert salida["cierre"] == "ok"


@pytest.mark.parametrize(
    "resultado",
    [None, {"mensaje": "sin plantilla"}, {"plantilla": "no_existe", "mensaje": "x"}],
)
async def test_sin_resultado_del_flujo_envia_respuesta_por_defecto(zoho, ticket_context, resultado):
    salida = await cierre.decidir_y_ejecutar(
        _state(ticket_context, **{st.RESULTADO_FLUJO: resultado})
    )
    llamadas, _ = zoho
    assert _acciones(llamadas) == ["responder_ticket_y_correo", "comentar_ticket"]
    assert cierre.RESPUESTA_POR_DEFECTO.mensaje in llamadas[0][1]["contenido_html"]
    assert salida["origen_mensaje"] == "por_defecto"
    assert "cierre" not in salida  # la respuesta por defecto no cierra el ticket


async def test_flujo_detenido_igual_envia_y_anota_la_observacion(zoho, ticket_context):
    state = _state(
        ticket_context,
        **{
            st.FLUJO_DETENIDO: True,
            st.REQUIERE_REVISION: True,
            st.NOTA_REVISION: "falta el certificado",
        },
    )
    await cierre.decidir_y_ejecutar(state)
    llamadas, _ = zoho
    assert _acciones(llamadas) == ["responder_ticket_y_correo", "comentar_ticket"]
    assert "falta el certificado" in llamadas[1][1]["comentario"]


async def test_sin_interpretacion_lo_dice_en_el_comentario(zoho, ticket_context):
    await cierre.decidir_y_ejecutar({st.TICKET: ticket_context})
    assert "no generó una interpretación" in zoho[0][1][1]["comentario"]


async def test_envio_fallido_marca_para_revision(zoho, ticket_context):
    llamadas, respuestas = zoho
    respuestas["responder_ticket_y_correo"] = {"status": "failed", "detail": "sin buzón"}

    salida = await cierre.decidir_y_ejecutar(
        _state(ticket_context, **{st.RESULTADO_FLUJO: RESULTADO_OK})
    )

    assert _acciones(llamadas) == [
        "responder_ticket_y_correo",
        "comentar_ticket",  # interpretación
        "comentar_ticket",  # marcar_para_revision
    ]
    assert "Requiere revisión" in llamadas[-1][1]["comentario"]
    assert "sin buzón" in llamadas[-1][1]["comentario"]
    assert salida["revision"] == "ok"
    assert "cierre" not in salida


async def test_escrituras_apagadas_no_marcan_revision(zoho, ticket_context):
    """``skipped`` (ZOHO_WRITE_ENABLED=false) no es un fallo de envío."""
    llamadas, respuestas = zoho
    for nombre in ("comentar_ticket", "responder_ticket_y_correo"):
        respuestas[nombre] = {"status": "skipped"}

    salida = await cierre.decidir_y_ejecutar(
        _state(ticket_context, **{st.RESULTADO_FLUJO: RESULTADO_OK})
    )

    assert _acciones(llamadas) == ["responder_ticket_y_correo", "comentar_ticket"]
    assert "revision" not in salida


async def test_comentario_no_se_repite_en_un_reintento(zoho, ticket_context, monkeypatch):
    monkeypatch.setattr(
        idempotency, "progreso", AsyncMock(return_value={cierre.PROGRESO_COMENTARIO: True})
    )
    salida = await cierre.decidir_y_ejecutar(_state(ticket_context))
    assert "comentar_ticket" not in _acciones(zoho[0])
    assert salida["comentario"] == "skipped"


async def test_comentario_exitoso_queda_marcado(zoho, ticket_context, monkeypatch):
    marcar = AsyncMock()
    monkeypatch.setattr(idempotency, "progreso", AsyncMock(return_value={}))
    monkeypatch.setattr(idempotency, "marcar_hecho", marcar)
    await cierre.decidir_y_ejecutar(_state(ticket_context))
    marcar.assert_awaited_once_with("1000001", cierre.PROGRESO_COMENTARIO)


async def test_la_plantilla_base_nunca_reasigna(zoho, ticket_context):
    llamadas, respuestas = zoho
    respuestas["responder_ticket_y_correo"] = {"status": "error", "detail": "x"}
    for state in (
        _state(ticket_context, **{st.FLUJO_DETENIDO: True, st.REQUIERE_REVISION: True}),
        _state(ticket_context),
        _state(ticket_context, **{st.RESULTADO_FLUJO: RESULTADO_OK}),
    ):
        await cierre.decidir_y_ejecutar(state)
    assert "comentar_y_reasignar" not in _acciones(llamadas)
