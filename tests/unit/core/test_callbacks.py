from __future__ import annotations

import logging
from types import SimpleNamespace

from agente_ejemplo.core import callbacks


def _ctx():
    return SimpleNamespace(
        agent_name="paso",
        session=SimpleNamespace(id="s1"),
        invocation_id="i1",
        user_content=SimpleNamespace(parts=[SimpleNamespace(text="doc 1234567890 de a@b.co")]),
        state={"a": 1, "b": 2},
    )


def test_log_agente_enmascara_pii(caplog):
    with caplog.at_level(logging.INFO, logger="adk.pipeline"):
        assert callbacks.log_before_agent(_ctx()) is None
        assert callbacks.log_after_agent(_ctx()) is None
    texto = caplog.text
    assert "1234567890" not in texto and "a@b.co" not in texto
    assert "***7890" in texto
    assert "state_keys=2" in texto


def test_log_tools_enmascara_pii(caplog):
    tool = SimpleNamespace(name="mi_tool")
    with caplog.at_level(logging.INFO, logger="adk.pipeline"):
        callbacks.log_before_tool(tool=tool, args={"doc": "1234567890"}, tool_context=_ctx())
        callbacks.log_after_tool(
            tool=tool, args={}, tool_context=_ctx(), tool_response={"mail": "a@b.co"}
        )
    assert "mi_tool" in caplog.text
    assert "1234567890" not in caplog.text and "a@b.co" not in caplog.text


def test_callbacks_toleran_contexto_vacio():
    assert callbacks.log_before_agent(None) is None
    assert callbacks.log_after_agent(None) is None
