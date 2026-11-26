from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from agente_ejemplo.core import settings
from agente_ejemplo.core import state as st
from agente_ejemplo.core.guards import guard_flujo_detenido
from agente_ejemplo.core.integrations.mcp.config import load_mcp_servers
from agente_ejemplo.core.pii import enmascarar_texto, mascara_cedula
from agente_ejemplo.core.prompts import cargar_prompt
from agente_ejemplo.core.templates import render_template
from agente_ejemplo.core.ticket_payload import (
    desenvolver_sobre_pubsub,
    html_a_texto,
    parsear_json,
    ticket_desde_mensaje,
)


def test_pii_enmascara_cedula_y_correo():
    assert mascara_cedula("1.234.567.890") == "***7890"
    assert enmascarar_texto("doc 1234567890 mail a@b.co") == "doc ***7890 mail ***@***"


def test_html_a_texto():
    assert html_a_texto("<div>Hola&nbsp;<b>mundo</b></div><p>chao</p>") == "Hola mundo\nchao"


def test_parsear_json_sanea_saltos_crudos():
    assert parsear_json('{"id": "1", "d": "a\nb"}') == {"id": "1", "d": "a b"}
    assert parsear_json("no es json") is None


def test_desenvolver_sobre_pubsub():
    sobre = {"data": json.dumps({"id": "9"}), "attributes": {}}
    assert desenvolver_sobre_pubsub(sobre) == {"id": "9"}
    assert desenvolver_sobre_pubsub({"id": "9"}) == {"id": "9"}


def test_ticket_desde_mensaje():
    contenido = SimpleNamespace(parts=[SimpleNamespace(text='{"id": "7"}')])
    assert ticket_desde_mensaje(contenido) == {"id": "7"}


def test_guard_flujo_detenido():
    ctx = SimpleNamespace(state={st.FLUJO_DETENIDO: True, st.MOTIVO_DETENCION: "X"}, agent_name="a")
    assert "OMITIDO (X)" in guard_flujo_detenido(ctx).parts[0].text
    assert guard_flujo_detenido(SimpleNamespace(state={}, agent_name="a")) is None


def test_render_template_escapa_valores_salvo_html():
    salida = render_template(
        "respuesta_estudiante", {"mensaje": "<b>x</b>", "watermark_html": "<i>f</i>"}
    )
    assert "&lt;b&gt;x&lt;/b&gt;" in salida
    assert "<i>f</i>" in salida
    assert "{{" not in salida  # marcadores sin valor quedan vacíos


def test_render_template_inexistente():
    with pytest.raises(FileNotFoundError):
        render_template("no_existe", {})


def test_cargar_prompt_busca_hacia_arriba():
    ruta = settings.AGENT_ROOT / "flows" / "consulta_estudiante" / "steps" / "x.py"
    assert "plantilla" in cargar_prompt(str(ruta), "redactar_respuesta")
    with pytest.raises(FileNotFoundError):
        cargar_prompt(str(ruta), "no_existe")


def test_mcp_config_expande_variables(tmp_path, monkeypatch):
    monkeypatch.setenv("MI_URL", "https://mcp.test")
    archivo = tmp_path / "servers.yaml"
    archivo.write_text("servers:\n  s1:\n    transport: streamable_http\n    url: ${MI_URL}\n")
    (servidor,) = load_mcp_servers(str(archivo))
    assert servidor.url == "https://mcp.test"


def test_flags(monkeypatch):
    monkeypatch.setenv("X_FLAG", "")
    assert settings.flag_opt_in("X_FLAG") is False
    assert settings.flag_opt_out("X_FLAG") is True
    monkeypatch.setenv("AGENT_MODEL", "gemini/gemini-2.5-flash")
    assert settings.agent_model() == "gemini-2.5-flash"
