"""
test_zoho_actions.py — Tests para tools/zoho_actions.py (acciones de escritura
sobre Zoho Desk vía MCP directo).

Cubre:
- El interruptor unico de escrituras: escrituras_habilitadas()/ZOHO_WRITE_ENABLED
  (opt-in, default deshabilitado). Los tests de las acciones lo encienden con
  la fixture autouse ``_escrituras_on``.
- resolver_identificadores_ticket(): lectura del ticket_context del estado.
- comentar_y_reasignar(): comentario + reasignación de departamento.
- reasignar_ticket_a_departamento(): tool expuesta al LLM, delega en
  comentar_y_reasignar() con los ids resueltos del estado de sesión.
- responder_ticket_y_correo(): respuesta por correo con resolución de
  from-address y chequeo de idempotencia previo a tocar la sesión MCP.
- comentar_ticket(): comentario suelto sin mover el ticket.
- cerrar_ticket(): cierre del ticket con chequeo de idempotencia previo.
- build_watermark_html(): firma institucional (escapado y config ausente).
- Helpers internos: _extract_text, _parse_json_text, _pick_reply_from_email,
  _describir_excepcion.

Patrón de mocking del transporte MCP: se sustituyen create_mcp_http_client,
streamable_http_client y ClientSession por dobles en memoria (fixture
mcp_falso) que registran cada session.call_tool() y devuelven la respuesta
configurada en el dict `respuestas`. La idempotencia se mockea aparte
(fixture local idem_mock) porque zoho_actions la consulta ANTES de abrir la
sesión MCP.
"""

from __future__ import annotations

import types
from unittest.mock import AsyncMock

import pytest

from agente_ejemplo.tools import zoho_actions


# ──────────────────────────────────────────────
# Dobles del transporte MCP
# ──────────────────────────────────────────────
class _BloqueTexto:
    def __init__(self, text):
        self.text = text


class _ResultadoMcp:
    def __init__(self, text: str = "", is_error: bool = False):
        self.content = [_BloqueTexto(text)] if text else []
        self.isError = is_error


@pytest.fixture
def mcp_falso(monkeypatch):
    """Sustituye el transporte MCP real por dobles en memoria.

    Devuelve (llamadas, respuestas): `llamadas` acumula cada
    session.call_tool() invocado (en orden), `respuestas` mapea nombre de
    tool -> _ResultadoMcp (o una excepción, para simular un fallo de
    transporte a mitad de la sesión).
    """
    llamadas: list[dict] = []
    respuestas: dict[str, object] = {}

    class _SesionFalsa:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def initialize(self):
            return None

        async def call_tool(self, name, arguments=None):
            llamadas.append({"tool": name, "args": arguments})
            respuesta = respuestas.get(name, _ResultadoMcp("{}"))
            if isinstance(respuesta, BaseException):
                raise respuesta
            return respuesta

    class _HttpClientFalso:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *exc):
            return False

    class _StreamsFalso:
        async def __aenter__(self):
            return (object(), object())

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(zoho_actions, "create_mcp_http_client", lambda **k: _HttpClientFalso())
    monkeypatch.setattr(zoho_actions, "streamable_http_client", lambda **k: _StreamsFalso())
    monkeypatch.setattr(zoho_actions, "ClientSession", _SesionFalsa)
    return llamadas, respuestas


@pytest.fixture
def idem_mock(monkeypatch):
    """Mockea tools.idempotency.progreso()/marcar_hecho() (ambas async).

    Por defecto progreso() no reporta nada hecho ({}); cada test ajusta el
    return_value cuando necesita simular que ya se envió/cerró antes.
    """
    progreso_mock = AsyncMock(return_value={})
    marcar_mock = AsyncMock(return_value=None)
    monkeypatch.setattr(zoho_actions.idempotency, "progreso", progreso_mock)
    monkeypatch.setattr(zoho_actions.idempotency, "marcar_hecho", marcar_mock)
    return progreso_mock, marcar_mock


# ──────────────────────────────────────────────
# Interruptores de seguridad
# ──────────────────────────────────────────────
@pytest.fixture(autouse=True)
def _escrituras_on(monkeypatch):
    """Las acciones se prueban con escrituras habilitadas salvo que el test diga otra cosa."""
    monkeypatch.setenv("ZOHO_WRITE_ENABLED", "true")


class TestEscriturasHabilitadas:
    """ZOHO_WRITE_ENABLED — opt-in (default: deshabilitado)."""

    def test_deshabilitado_sin_variable(self, monkeypatch):
        monkeypatch.delenv("ZOHO_WRITE_ENABLED", raising=False)
        assert zoho_actions.escrituras_habilitadas() is False

    @pytest.mark.parametrize("valor", ["", "false", "0", "no", "banana"])
    def test_deshabilitado_con_valores_no_activos(self, monkeypatch, valor):
        monkeypatch.setenv("ZOHO_WRITE_ENABLED", valor)
        assert zoho_actions.escrituras_habilitadas() is False

    @pytest.mark.parametrize("valor", ["true", "True", "1", "yes", "si", "on"])
    def test_habilitado_con_valores_activos(self, monkeypatch, valor):
        monkeypatch.setenv("ZOHO_WRITE_ENABLED", valor)
        assert zoho_actions.escrituras_habilitadas() is True

    def test_tolera_comillas_y_espacios(self, monkeypatch):
        monkeypatch.setenv("ZOHO_WRITE_ENABLED", "  'true'  ")
        assert zoho_actions.escrituras_habilitadas() is True

    async def test_deshabilitado_ninguna_accion_abre_sesion_mcp(self, mcp_falso, monkeypatch):
        monkeypatch.setenv("ZOHO_WRITE_ENABLED", "false")
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        llamadas, _ = mcp_falso
        base = {"ticket_id": "t1", "org_id": "org-1"}
        resultados = [
            await zoho_actions.comentar_y_reasignar(
                **base, department_id_actual="d", comentario="c", target_department_id="x"
            ),
            await zoho_actions.responder_ticket_y_correo(
                **base, department_id_actual="d", contenido_html="<p>x</p>", to_email="a@b.co"
            ),
            await zoho_actions.comentar_ticket(**base, comentario="c"),
            await zoho_actions.cerrar_ticket(**base),
        ]
        assert [r["status"] for r in resultados] == ["skipped"] * 4
        assert llamadas == []


# ──────────────────────────────────────────────
# resolver_identificadores_ticket()
# ──────────────────────────────────────────────
class TestResolverIdentificadoresTicket:
    def test_state_none_sin_env_devuelve_vacios(self, monkeypatch):
        monkeypatch.delenv("ZOHO_ORG_ID", raising=False)
        assert zoho_actions.resolver_identificadores_ticket(None) == ("", "", "")

    def test_state_sin_ticket_context_devuelve_vacios(self, monkeypatch):
        monkeypatch.delenv("ZOHO_ORG_ID", raising=False)
        assert zoho_actions.resolver_identificadores_ticket({}) == ("", "", "")

    def test_lee_ids_del_ticket_context(self):
        state = {
            "ticket_context": {
                "ticket_id": "t-1",
                "org_id": "org-1",
                "department_id": "dep-1",
            }
        }
        assert zoho_actions.resolver_identificadores_ticket(state) == ("t-1", "org-1", "dep-1")

    def test_org_id_cae_a_variable_de_entorno(self, monkeypatch):
        monkeypatch.setenv("ZOHO_ORG_ID", "org-env")
        state = {"ticket_context": {"ticket_id": "t-1"}}
        ticket_id, org_id, department_id = zoho_actions.resolver_identificadores_ticket(state)
        assert ticket_id == "t-1"
        assert org_id == "org-env"
        assert department_id == ""

    def test_ticket_context_no_dict_se_ignora(self, monkeypatch):
        monkeypatch.delenv("ZOHO_ORG_ID", raising=False)
        state = {"ticket_context": "no-es-un-dict"}
        assert zoho_actions.resolver_identificadores_ticket(state) == ("", "", "")


# ──────────────────────────────────────────────
# comentar_y_reasignar()
# ──────────────────────────────────────────────
class TestComentarYReasignar:
    async def _ok(self, **overrides):
        base = {
            "ticket_id": "t1",
            "org_id": "org-1",
            "department_id_actual": "dep-actual",
            "comentario": "hola",
            "target_department_id": "dep-destino",
        }
        base.update(overrides)
        return await zoho_actions.comentar_y_reasignar(**base)

    async def test_comentario_vacio_es_error(self):
        out = await self._ok(comentario="   ")
        assert out["status"] == "error"
        assert "comentario" in out["detail"]

    async def test_ticket_id_vacio_es_error(self):
        out = await self._ok(ticket_id="")
        assert out["status"] == "error"
        assert "ticket_id" in out["detail"]

    async def test_org_id_vacio_es_error(self):
        out = await self._ok(org_id="")
        assert out["status"] == "error"
        assert "org_id" in out["detail"]

    async def test_target_department_id_vacio_sin_fallback_es_error(self, monkeypatch):
        monkeypatch.delenv("ZOHO_ESCALATION_DEPARTMENT_ID", raising=False)
        out = await self._ok(target_department_id="")
        assert out["status"] == "error"
        assert "target_department_id" in out["detail"]

    async def test_target_department_id_vacio_usa_fallback_de_entorno(self, mcp_falso, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        monkeypatch.setenv("ZOHO_ESCALATION_DEPARTMENT_ID", "dep-fallback")
        llamadas, _ = mcp_falso
        out = await self._ok(target_department_id="")
        assert out["status"] == "ok"
        assert out["department_id"] == "dep-fallback"
        assert llamadas[-1]["args"]["body"]["departmentId"] == "dep-fallback"

    async def test_zoho_mcp_url_vacio_es_error(self, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "")
        out = await self._ok()
        assert out["status"] == "error"
        assert "ZOHO_MCP_URL" in out["detail"]

    async def test_feliz_comenta_y_mueve(self, mcp_falso, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        llamadas, respuestas = mcp_falso
        respuestas["ZohoDesk_createTicketComment"] = _ResultadoMcp('{"id":"c1"}')
        respuestas["ZohoDesk_moveTicket"] = _ResultadoMcp('{"departmentId":"dep-destino"}')

        out = await self._ok()

        assert out["status"] == "ok"
        assert out["moved"] is True
        herramientas = [c["tool"] for c in llamadas]
        assert herramientas == ["ZohoDesk_createTicketComment", "ZohoDesk_moveTicket"]
        comentario_args = llamadas[0]["args"]
        assert comentario_args["path_variables"] == {"ticketId": "t1"}
        assert comentario_args["query_params"] == {"orgId": "org-1"}
        assert comentario_args["body"]["content"] == "hola"
        assert comentario_args["body"]["isPublic"] is True
        move_args = llamadas[1]["args"]
        assert move_args["body"] == {"departmentId": "dep-destino"}

    async def test_mismo_departamento_sin_assignee_no_mueve(self, mcp_falso, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        llamadas, _ = mcp_falso
        out = await self._ok(department_id_actual="dep-destino", target_department_id="dep-destino")
        assert out["status"] == "ok"
        assert out["moved"] is False
        herramientas = [c["tool"] for c in llamadas]
        assert herramientas == ["ZohoDesk_createTicketComment"]

    async def test_mismo_departamento_con_assignee_si_mueve(self, mcp_falso, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        llamadas, _ = mcp_falso
        out = await self._ok(
            department_id_actual="dep-destino",
            target_department_id="dep-destino",
            assignee_id="agente-1",
        )
        assert out["status"] == "ok"
        herramientas = [c["tool"] for c in llamadas]
        assert herramientas == ["ZohoDesk_createTicketComment", "ZohoDesk_moveTicket"]
        assert llamadas[1]["args"]["body"]["assigneeId"] == "agente-1"

    async def test_comentario_falla_no_llega_a_mover(self, mcp_falso, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        llamadas, respuestas = mcp_falso
        respuestas["ZohoDesk_createTicketComment"] = _ResultadoMcp("denegado", is_error=True)

        out = await self._ok()

        assert out["status"] == "failed"
        herramientas = [c["tool"] for c in llamadas]
        assert herramientas == ["ZohoDesk_createTicketComment"]

    async def test_mover_falla_pero_comentario_ya_quedo(self, mcp_falso, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        _, respuestas = mcp_falso
        respuestas["ZohoDesk_moveTicket"] = _ResultadoMcp("no autorizado", is_error=True)

        out = await self._ok()

        assert out["status"] == "failed"
        assert out["moved"] is False
        assert "reasignacion" in out["detail"]

    async def test_excepcion_de_transporte_durante_call_tool(self, mcp_falso, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        _, respuestas = mcp_falso
        respuestas["ZohoDesk_moveTicket"] = RuntimeError("conexion perdida")

        out = await self._ok()

        assert out["status"] == "error"
        assert "error de transporte MCP" in out["detail"]
        assert out["comentario_publicado"] is True

    async def test_excepcion_de_transporte_al_abrir_cliente_http(self, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")

        def _falla(**_kwargs):
            raise RuntimeError("no se pudo conectar")

        monkeypatch.setattr(zoho_actions, "create_mcp_http_client", _falla)

        out = await self._ok()

        assert out["status"] == "error"
        assert "error de transporte MCP" in out["detail"]
        assert out["comentario_publicado"] is False


# ──────────────────────────────────────────────
# reasignar_ticket_a_departamento() — tool expuesta al LLM
# ──────────────────────────────────────────────
class TestReasignarTicketADepartamento:
    async def test_delega_con_los_ids_resueltos_del_estado(self, monkeypatch):
        tool_context = types.SimpleNamespace(
            state={
                "ticket_context": {
                    "ticket_id": "t-9",
                    "org_id": "org-9",
                    "department_id": "dep-9",
                }
            }
        )
        delegado = AsyncMock(return_value={"status": "ok"})
        monkeypatch.setattr(zoho_actions, "comentar_y_reasignar", delegado)

        out = await zoho_actions.reasignar_ticket_a_departamento(
            comentario="hola",
            target_department_id="dep-destino",
            assignee_id="agente-1",
            is_public=False,
            tool_context=tool_context,
        )

        assert out == {"status": "ok"}
        delegado.assert_awaited_once_with(
            ticket_id="t-9",
            org_id="org-9",
            department_id_actual="dep-9",
            comentario="hola",
            target_department_id="dep-destino",
            assignee_id="agente-1",
            is_public=False,
        )

    async def test_sin_tool_context_resuelve_ids_vacios(self, monkeypatch):
        monkeypatch.delenv("ZOHO_ORG_ID", raising=False)
        delegado = AsyncMock(return_value={"status": "error"})
        monkeypatch.setattr(zoho_actions, "comentar_y_reasignar", delegado)

        await zoho_actions.reasignar_ticket_a_departamento(comentario="hola", tool_context=None)

        delegado.assert_awaited_once_with(
            ticket_id="",
            org_id="",
            department_id_actual="",
            comentario="hola",
            target_department_id="",
            assignee_id="",
            is_public=True,
        )

    async def test_integracion_feliz_con_mcp_falso(self, mcp_falso, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        llamadas, respuestas = mcp_falso
        respuestas["ZohoDesk_createTicketComment"] = _ResultadoMcp('{"id":"c1"}')
        respuestas["ZohoDesk_moveTicket"] = _ResultadoMcp('{"ok":true}')
        tool_context = types.SimpleNamespace(
            state={
                "ticket_context": {
                    "ticket_id": "t-22",
                    "org_id": "org-22",
                    "department_id": "dep-actual",
                }
            }
        )

        out = await zoho_actions.reasignar_ticket_a_departamento(
            comentario="Escalado a soporte",
            target_department_id="dep-destino",
            tool_context=tool_context,
        )

        assert out["status"] == "ok"
        assert llamadas[0]["args"]["path_variables"] == {"ticketId": "t-22"}
        assert llamadas[0]["args"]["query_params"] == {"orgId": "org-22"}


# ──────────────────────────────────────────────
# responder_ticket_y_correo()
# ──────────────────────────────────────────────
class TestResponderTicketYCorreo:
    async def _ok(self, idem_mock, **overrides):
        base = {
            "ticket_id": "t1",
            "org_id": "org-1",
            "department_id_actual": "dep-1",
            "contenido_html": "<p>hola</p>",
            "to_email": "est@cun.edu.co",
        }
        base.update(overrides)
        return await zoho_actions.responder_ticket_y_correo(**base)

    async def test_ticket_id_vacio_es_error(self, idem_mock):
        out = await self._ok(idem_mock, ticket_id="")
        assert out["status"] == "error"
        assert "ticket_id" in out["detail"]

    async def test_org_id_vacio_es_error(self, idem_mock, monkeypatch):
        monkeypatch.delenv("ZOHO_ORG_ID", raising=False)
        out = await self._ok(idem_mock, org_id="")
        assert out["status"] == "error"
        assert "org_id" in out["detail"]

    async def test_contenido_vacio_es_error(self, idem_mock):
        out = await self._ok(idem_mock, contenido_html="   ")
        assert out["status"] == "error"
        assert "contenido" in out["detail"]

    async def test_to_email_vacio_es_error(self, idem_mock):
        out = await self._ok(idem_mock, to_email="")
        assert out["status"] == "error"
        assert "email" in out["detail"]

    async def test_reply_deshabilitado_no_consulta_idempotencia(self, idem_mock, monkeypatch):
        monkeypatch.setenv("ZOHO_WRITE_ENABLED", "false")
        progreso_mock, _ = idem_mock

        out = await self._ok(idem_mock)

        assert out["status"] == "skipped"
        assert "ZOHO_WRITE_ENABLED" in out["detail"]
        progreso_mock.assert_not_awaited()

    async def test_ya_enviada_por_idempotencia_no_toca_mcp(self, idem_mock, monkeypatch):
        """No debe importar que ZOHO_MCP_URL este vacio: no llega a mirarlo."""
        monkeypatch.setenv("ZOHO_MCP_URL", "")
        progreso_mock, marcar_mock = idem_mock
        progreso_mock.return_value = {"respuesta_enviada": True}

        out = await self._ok(idem_mock)

        assert out["status"] == "skipped"
        assert "idempotencia" in out["detail"]
        progreso_mock.assert_awaited_once_with("t1")
        marcar_mock.assert_not_awaited()

    async def test_zoho_mcp_url_vacio_es_error(self, idem_mock, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "")
        out = await self._ok(idem_mock)
        assert out["status"] == "error"
        assert "ZOHO_MCP_URL" in out["detail"]

    async def test_feliz_con_department_dado_resuelve_from_address(
        self, mcp_falso, idem_mock, monkeypatch
    ):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        llamadas, respuestas = mcp_falso
        progreso_mock, marcar_mock = idem_mock
        respuestas["ZohoDesk_getReplyMailAddresses"] = _ResultadoMcp(
            '{"data": [{"email": "soporte@cun.edu.co", "isVerified": true}]}'
        )
        respuestas["ZohoDesk_sendReply"] = _ResultadoMcp('{"id": "reply-1"}')

        out = await self._ok(idem_mock)

        assert out["status"] == "ok"
        assert out["from_email"] == "soporte@cun.edu.co"
        herramientas = [c["tool"] for c in llamadas]
        assert herramientas == ["ZohoDesk_getReplyMailAddresses", "ZohoDesk_sendReply"]
        body = llamadas[1]["args"]["body"]
        assert body["channel"] == "EMAIL"
        assert body["fromEmailAddress"] == "soporte@cun.edu.co"
        progreso_mock.assert_awaited_once_with("t1")
        marcar_mock.assert_awaited_once_with("t1", "respuesta_enviada")

    async def test_department_vacio_usa_respaldo_de_entorno(
        self, mcp_falso, idem_mock, monkeypatch
    ):
        """Sin departamento no se consultan buzones: se usa ZOHO_REPLY_FROM_EMAIL."""
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        monkeypatch.setenv("ZOHO_REPLY_FROM_EMAIL", "fallback@cun.edu.co")
        llamadas, respuestas = mcp_falso
        respuestas["ZohoDesk_sendReply"] = _ResultadoMcp('{"id": "reply-2"}')

        out = await self._ok(idem_mock, department_id_actual="")

        assert out["status"] == "ok"
        assert [c["tool"] for c in llamadas] == ["ZohoDesk_sendReply"]
        assert out["from_email"] == "fallback@cun.edu.co"
        assert out["origen_remitente"] == "ZOHO_REPLY_FROM_EMAIL"

    async def test_getReplyMailAddresses_falla_cae_a_variable_de_entorno(
        self, mcp_falso, idem_mock, monkeypatch, caplog
    ):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        monkeypatch.setenv("ZOHO_REPLY_FROM_EMAIL", '"fallback@cun.edu.co"')
        _, respuestas = mcp_falso
        respuestas["ZohoDesk_getReplyMailAddresses"] = _ResultadoMcp("boom", is_error=True)
        respuestas["ZohoDesk_sendReply"] = _ResultadoMcp('{"id": "reply-3"}')

        out = await self._ok(idem_mock)

        assert out["status"] == "ok"
        assert out["from_email"] == "fallback@cun.edu.co"
        assert "PIPELINE_RESPUESTA_BUZON" in caplog.text
        assert "is_error=True" in caplog.text

    async def test_departamento_sin_buzones_cae_a_variable_y_registra_la_causa(
        self, mcp_falso, idem_mock, monkeypatch, caplog
    ):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        monkeypatch.setenv("ZOHO_REPLY_FROM_EMAIL", "fallback@cun.edu.co")
        llamadas, respuestas = mcp_falso
        respuestas["ZohoDesk_getReplyMailAddresses"] = _ResultadoMcp('{"data": []}')
        respuestas["ZohoDesk_sendReply"] = _ResultadoMcp('{"id": "reply-4"}')

        out = await self._ok(idem_mock)

        assert out["status"] == "ok"
        assert llamadas[-1]["args"]["body"]["fromEmailAddress"] == "fallback@cun.edu.co"
        assert 'respuesta={"data": []}' in caplog.text

    async def test_log_de_la_causa_enmascara_correos(
        self, mcp_falso, idem_mock, monkeypatch, caplog
    ):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        monkeypatch.setenv("ZOHO_REPLY_FROM_EMAIL", "fallback@cun.edu.co")
        _, respuestas = mcp_falso
        respuestas["ZohoDesk_getReplyMailAddresses"] = _ResultadoMcp(
            "error para persona@cun.edu.co", is_error=True
        )

        await self._ok(idem_mock)

        assert "persona@cun.edu.co" not in caplog.text

    async def test_sin_from_email_disponible_falla_sin_enviar(
        self, mcp_falso, idem_mock, monkeypatch
    ):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        monkeypatch.delenv("ZOHO_REPLY_FROM_EMAIL", raising=False)
        llamadas, respuestas = mcp_falso
        respuestas["ZohoDesk_getReplyMailAddresses"] = _ResultadoMcp('{"data": []}')

        out = await self._ok(idem_mock)

        assert out["status"] == "failed"
        assert "ZOHO_REPLY_FROM_EMAIL" in out["detail"]
        assert all(c["tool"] != "ZohoDesk_sendReply" for c in llamadas)

    async def test_buzon_del_departamento_tiene_prioridad(self, mcp_falso, idem_mock, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        monkeypatch.setenv("ZOHO_REPLY_FROM_EMAIL", "fallback@cun.edu.co")
        _, respuestas = mcp_falso
        respuestas["ZohoDesk_getReplyMailAddresses"] = _ResultadoMcp(
            '{"data": [{"address": "depto@cun.edu.co", "isVerified": true}]}'
        )

        out = await self._ok(idem_mock)

        assert out["from_email"] == "depto@cun.edu.co"
        assert out["origen_remitente"] == "departamento"

    async def test_sendReply_falla_no_marca_hecho(self, mcp_falso, idem_mock, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        _, respuestas = mcp_falso
        _, marcar_mock = idem_mock
        respuestas["ZohoDesk_getReplyMailAddresses"] = _ResultadoMcp(
            '{"data": [{"address": "soporte@cun.edu.co"}]}'
        )
        respuestas["ZohoDesk_sendReply"] = _ResultadoMcp('{"errorCode": "X"}', is_error=True)

        out = await self._ok(idem_mock)

        assert out["status"] == "failed"
        marcar_mock.assert_not_awaited()

    async def test_excepcion_de_transporte(self, mcp_falso, idem_mock, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        _, respuestas = mcp_falso
        respuestas["ZohoDesk_getReplyMailAddresses"] = RuntimeError("timeout")

        out = await self._ok(idem_mock)

        assert out["status"] == "error"
        assert "error de transporte MCP" in out["detail"]


# ──────────────────────────────────────────────
# comentar_ticket()
# ──────────────────────────────────────────────
class TestComentarTicket:
    async def _ok(self, **overrides):
        base = {"ticket_id": "t1", "org_id": "org-1", "comentario": "nota interna"}
        base.update(overrides)
        return await zoho_actions.comentar_ticket(**base)

    async def test_comentario_vacio_es_error(self):
        out = await self._ok(comentario="  ")
        assert out["status"] == "error"

    async def test_ticket_id_vacio_es_error(self):
        out = await self._ok(ticket_id="")
        assert out["status"] == "error"

    async def test_org_id_vacio_es_error(self, monkeypatch):
        monkeypatch.delenv("ZOHO_ORG_ID", raising=False)
        out = await self._ok(org_id="")
        assert out["status"] == "error"

    async def test_flag_deshabilitado_no_llama_mcp(self, mcp_falso, monkeypatch):
        """El skip ocurre ANTES de mirar ZOHO_MCP_URL."""
        monkeypatch.setenv("ZOHO_WRITE_ENABLED", "false")
        monkeypatch.setenv("ZOHO_MCP_URL", "")
        llamadas, _ = mcp_falso

        out = await self._ok(is_public=True)

        assert out["status"] == "skipped"
        assert llamadas == []

    async def test_privado_tambien_respeta_el_interruptor(self, mcp_falso, monkeypatch):
        monkeypatch.setenv("ZOHO_WRITE_ENABLED", "false")
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        out = await self._ok(is_public=False)
        assert out["status"] == "skipped"

    async def test_zoho_mcp_url_vacio_es_error(self, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "")
        out = await self._ok()
        assert out["status"] == "error"

    async def test_feliz(self, mcp_falso, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        llamadas, respuestas = mcp_falso
        respuestas["ZohoDesk_createTicketComment"] = _ResultadoMcp('{"id":"c1"}')

        out = await self._ok()

        assert out["status"] == "ok"
        assert llamadas[0]["tool"] == "ZohoDesk_createTicketComment"
        assert llamadas[0]["args"]["body"]["isPublic"] is False

    async def test_error_mcp(self, mcp_falso, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        _, respuestas = mcp_falso
        respuestas["ZohoDesk_createTicketComment"] = _ResultadoMcp("denegado", is_error=True)

        out = await self._ok()

        assert out["status"] == "failed"
        assert "denegado" in out["detail"]

    async def test_excepcion_de_transporte(self, mcp_falso, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        _, respuestas = mcp_falso
        respuestas["ZohoDesk_createTicketComment"] = RuntimeError("caido")

        out = await self._ok()

        assert out["status"] == "error"
        assert "error de transporte MCP" in out["detail"]


# ──────────────────────────────────────────────
# cerrar_ticket()
# ──────────────────────────────────────────────
class TestCerrarTicket:
    async def _ok(self, idem_mock, **overrides):
        base = {"ticket_id": "t1", "org_id": "org-1"}
        base.update(overrides)
        return await zoho_actions.cerrar_ticket(**base)

    async def test_ticket_id_vacio_es_error(self, idem_mock):
        out = await self._ok(idem_mock, ticket_id="")
        assert out["status"] == "error"

    async def test_org_id_vacio_es_error(self, idem_mock, monkeypatch):
        monkeypatch.delenv("ZOHO_ORG_ID", raising=False)
        out = await self._ok(idem_mock, org_id="")
        assert out["status"] == "error"

    async def test_escrituras_deshabilitadas_no_consulta_idempotencia(self, idem_mock, monkeypatch):
        monkeypatch.setenv("ZOHO_WRITE_ENABLED", "false")
        progreso_mock, _ = idem_mock

        out = await self._ok(idem_mock)

        assert out["status"] == "skipped"
        assert "ZOHO_WRITE_ENABLED" in out["detail"]
        progreso_mock.assert_not_awaited()

    async def test_ya_cerrado_por_idempotencia_no_toca_mcp(self, idem_mock, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "")
        progreso_mock, marcar_mock = idem_mock
        progreso_mock.return_value = {"ticket_cerrado": True}

        out = await self._ok(idem_mock)

        assert out["status"] == "skipped"
        assert "idempotencia" in out["detail"]
        progreso_mock.assert_awaited_once_with("t1")
        marcar_mock.assert_not_awaited()

    async def test_zoho_mcp_url_vacio_es_error(self, idem_mock, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "")
        out = await self._ok(idem_mock)
        assert out["status"] == "error"
        assert "ZOHO_MCP_URL" in out["detail"]

    async def test_feliz_marca_hecho_una_vez(self, mcp_falso, idem_mock, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        llamadas, respuestas = mcp_falso
        progreso_mock, marcar_mock = idem_mock
        respuestas["ZohoDesk_updateTicket"] = _ResultadoMcp('{"status":"Closed"}')

        out = await self._ok(idem_mock)

        assert out["status"] == "ok"
        assert llamadas[0]["args"]["body"] == {"status": "Closed"}
        progreso_mock.assert_awaited_once_with("t1")
        marcar_mock.assert_awaited_once_with("t1", "ticket_cerrado")

    async def test_status_vacio_usa_closed_por_defecto(self, mcp_falso, idem_mock, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        llamadas, _ = mcp_falso

        out = await self._ok(idem_mock, status="")

        assert out["ticket_status"] == "Closed"
        assert llamadas[0]["args"]["body"] == {"status": "Closed"}

    async def test_error_mcp_no_marca_hecho(self, mcp_falso, idem_mock, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        _, respuestas = mcp_falso
        _, marcar_mock = idem_mock
        respuestas["ZohoDesk_updateTicket"] = _ResultadoMcp("no autorizado", is_error=True)

        out = await self._ok(idem_mock)

        assert out["status"] == "failed"
        marcar_mock.assert_not_awaited()

    async def test_excepcion_de_transporte(self, mcp_falso, idem_mock, monkeypatch):
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mcp.test/mcp")
        _, respuestas = mcp_falso
        respuestas["ZohoDesk_updateTicket"] = RuntimeError("caido")

        out = await self._ok(idem_mock)

        assert out["status"] == "error"
        assert "error de transporte MCP" in out["detail"]


# ──────────────────────────────────────────────
# build_watermark_html()
# ──────────────────────────────────────────────
class TestBuildWatermarkHtml:
    def test_incluye_los_valores_configurados(self, monkeypatch):
        monkeypatch.setenv("ASSETS_FAB", "https://cdn.test")
        monkeypatch.setenv("WATERMARK_PRYMARY_MAME", "Registro y Control")
        monkeypatch.setenv("WATERMARK_PRYMARY_AREA", "Grados")
        monkeypatch.setenv("WATERMARK_PRYMARY_VICE", "Vicerrectoria Academica")
        monkeypatch.setenv("WATERMARK_WEB", "www.cun.edu.co")

        html_out = zoho_actions.build_watermark_html()

        assert "Registro y Control" in html_out
        assert "Grados" in html_out
        assert "Vicerrectoria Academica" in html_out
        assert "www.cun.edu.co" in html_out
        assert "https://cdn.test" in html_out

    def test_sin_configuracion_no_lanza_y_deja_textos_vacios(self, monkeypatch):
        for var in (
            "ASSETS_FAB",
            "WATERMARK_PRYMARY_MAME",
            "WATERMARK_PRYMARY_AREA",
            "WATERMARK_PRYMARY_VICE",
            "WATERMARK_WEB",
        ):
            monkeypatch.delenv(var, raising=False)

        html_out = zoho_actions.build_watermark_html()

        assert "<div" in html_out
        assert "Calle 12B #4-79 Sede A" in html_out

    def test_escapa_html_en_los_valores(self, monkeypatch):
        monkeypatch.setenv("WATERMARK_PRYMARY_MAME", "<script>alert(1)</script>")
        monkeypatch.delenv("ASSETS_FAB", raising=False)
        monkeypatch.delenv("WATERMARK_PRYMARY_AREA", raising=False)
        monkeypatch.delenv("WATERMARK_PRYMARY_VICE", raising=False)
        monkeypatch.delenv("WATERMARK_WEB", raising=False)

        html_out = zoho_actions.build_watermark_html()

        assert "<script>" not in html_out
        assert "&lt;script&gt;" in html_out


# ──────────────────────────────────────────────
# Helpers internos
# ──────────────────────────────────────────────
class TestExtractText:
    def test_une_bloques_y_omite_vacios(self):
        resultado = _ResultadoMcp()
        resultado.content = [
            _BloqueTexto("uno"),
            _BloqueTexto("   "),
            _BloqueTexto("dos"),
            object(),
        ]
        assert zoho_actions._extract_text(resultado) == "uno\ndos"

    def test_sin_content_devuelve_vacio(self):
        assert zoho_actions._extract_text(object()) == ""


class TestParseJsonText:
    def test_dict_valido(self):
        assert zoho_actions._parse_json_text('{"a": 1}') == {"a": 1}

    def test_invalido_o_no_dict_devuelve_vacio(self):
        assert zoho_actions._parse_json_text("no-json") == {}
        assert zoho_actions._parse_json_text("[1, 2]") == {}
        assert zoho_actions._parse_json_text("") == {}


class TestPickReplyFromEmail:
    def test_prefiere_email_sobre_address(self):
        payload = {"data": [{"email": "a@cun.edu.co", "address": "b@cun.edu.co"}]}
        assert zoho_actions._pick_reply_from_email(payload) == "a@cun.edu.co"

    def test_usa_address_si_no_hay_email(self):
        payload = {"data": [{"address": "b@cun.edu.co"}]}
        assert zoho_actions._pick_reply_from_email(payload) == "b@cun.edu.co"

    def test_omite_buzones_no_verificados(self):
        payload = {
            "data": [
                {"email": "no-verificado@cun.edu.co", "isVerified": False},
                {"email": "si@cun.edu.co", "isVerified": True},
            ]
        }
        assert zoho_actions._pick_reply_from_email(payload) == "si@cun.edu.co"

    def test_acepta_payload_como_lista_directa(self):
        payload = [{"email": "primero@cun.edu.co"}]
        assert zoho_actions._pick_reply_from_email(payload) == "primero@cun.edu.co"

    def test_sin_candidatos_devuelve_vacio(self):
        assert zoho_actions._pick_reply_from_email({"data": []}) == ""
        assert zoho_actions._pick_reply_from_email("no-es-dict-ni-lista") == ""

    def test_respuesta_anidada_del_mcp(self):
        payload = {"data": {"data": [{"address": "anidado@cun.edu.co"}]}}
        assert zoho_actions._pick_reply_from_email(payload) == "anidado@cun.edu.co"

    def test_omite_buzones_inactivos(self):
        payload = {
            "data": [
                {"address": "inactivo@cun.edu.co", "isActive": False},
                {"address": "activo@cun.edu.co", "isActive": True},
            ]
        }
        assert zoho_actions._pick_reply_from_email(payload) == "activo@cun.edu.co"

    def test_claves_alternativas(self):
        payload = {"data": [{"replyAddress": "alt@cun.edu.co"}]}
        assert zoho_actions._pick_reply_from_email(payload) == "alt@cun.edu.co"

    def test_estructura_desconocida_toma_el_primer_correo(self):
        payload = {"resultado": {"buzones": ["x", {"mail": "raro@cun.edu.co"}]}}
        assert zoho_actions._pick_reply_from_email(payload) == "raro@cun.edu.co"

    def test_ignora_valores_que_no_son_correo(self):
        payload = {"data": [{"address": "no-es-correo"}]}
        assert zoho_actions._pick_reply_from_email(payload) == ""


class TestDescribirExcepcion:
    def test_excepcion_simple(self):
        desc = zoho_actions._describir_excepcion(RuntimeError("boom"))
        assert "RuntimeError" in desc
        assert "boom" in desc

    def test_desarma_grupo_de_subexcepciones(self):
        class _GrupoFalso(Exception):
            def __init__(self, subs):
                super().__init__("grupo")
                self.exceptions = subs

        grupo = _GrupoFalso([RuntimeError("uno"), ValueError("dos")])
        desc = zoho_actions._describir_excepcion(grupo)
        assert "RuntimeError" in desc and "uno" in desc
        assert "ValueError" in desc and "dos" in desc

    def test_incluye_status_code_y_host_de_una_respuesta_http(self):
        class _RequestFalso:
            url = "https://mcp.zoho.test/mcp/token"

        class _RespuestaFalsa:
            status_code = 500
            text = "Internal Server Error"
            request = _RequestFalso()

        class _ErrorHttpFalso(Exception):
            def __init__(self, response):
                super().__init__("http error")
                self.response = response

        desc = zoho_actions._describir_excepcion(_ErrorHttpFalso(_RespuestaFalsa()))
        assert "HTTP 500" in desc
        assert "mcp.zoho.test" in desc
        assert "Internal Server Error" in desc

    def test_sigue_la_cadena_de_causa(self):
        try:
            try:
                raise ValueError("interna")
            except ValueError as e:
                raise RuntimeError("externa") from e
        except RuntimeError as exc:
            desc = zoho_actions._describir_excepcion(exc)

        assert "externa" in desc
        assert "interna" in desc
        assert "<-" in desc

    def test_nivel_maximo_de_recursion_devuelve_solo_el_nombre_del_tipo(self):
        """A partir de _nivel > 5 corta la recursion y no intenta desarmar mas."""
        desc = zoho_actions._describir_excepcion(RuntimeError("profundo"), _nivel=6)
        assert desc == "RuntimeError"

    def test_respuesta_con_request_illegible_no_agrega_host(self):
        """Si leer respuesta.request/.url lanza, el host se omite sin propagar el error."""

        class _RequestRoto:
            @property
            def url(self):
                raise RuntimeError("sin url")

        class _RespuestaSinHostLegible:
            status_code = 503
            text = "Service Unavailable"
            request = _RequestRoto()

        class _ErrorHttpFalso(Exception):
            def __init__(self, response):
                super().__init__("http error")
                self.response = response

        desc = zoho_actions._describir_excepcion(_ErrorHttpFalso(_RespuestaSinHostLegible()))
        assert "HTTP 503" in desc
        assert "host=" not in desc
        assert "Service Unavailable" in desc

    def test_respuesta_con_texto_illegible_marca_cuerpo_no_legible(self):
        """Si leer respuesta.text lanza, el cuerpo se reporta como no legible sin propagar el error."""

        class _RespuestaSinTextoLegible:
            status_code = 502

            @property
            def text(self):
                raise RuntimeError("sin texto")

        class _ErrorHttpFalso(Exception):
            def __init__(self, response):
                super().__init__("http error")
                self.response = response

        desc = zoho_actions._describir_excepcion(_ErrorHttpFalso(_RespuestaSinTextoLegible()))
        assert "HTTP 502" in desc
        assert "(cuerpo no leible)" in desc
