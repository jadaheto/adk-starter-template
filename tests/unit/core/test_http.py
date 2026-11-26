"""core/http.py — base de los clientes de ``services/``."""

from __future__ import annotations

import httpx
import pytest
import respx

from agente_ejemplo.core.http import (
    ServiceConfigError,
    ServiceError,
    ServiceNotFound,
    requerir_env,
    request_json,
    timeout_por_defecto,
)

URL = "https://api.test/recurso"


@respx.mock
async def test_devuelve_json():
    respx.get(URL).mock(return_value=httpx.Response(200, json={"ok": True}))
    assert await request_json("GET", URL) == {"ok": True}


@respx.mock
async def test_respuesta_vacia_es_dict_vacio():
    respx.post(URL).mock(return_value=httpx.Response(204))
    assert await request_json("POST", URL) == {}


@respx.mock
async def test_404_es_not_found():
    respx.get(URL).mock(return_value=httpx.Response(404))
    with pytest.raises(ServiceNotFound):
        await request_json("GET", URL)


@respx.mock
async def test_error_http_enmascara_pii_del_cuerpo():
    respx.get(URL).mock(return_value=httpx.Response(500, text="cedula 1234567890"))
    with pytest.raises(ServiceError) as exc:
        await request_json("GET", URL)
    assert "1234567890" not in str(exc.value)
    assert "***7890" in str(exc.value)


@respx.mock
async def test_error_de_red():
    respx.get(URL).mock(side_effect=httpx.ConnectError("caido"))
    with pytest.raises(ServiceError, match="ConnectError"):
        await request_json("GET", URL)


@respx.mock
async def test_json_invalido():
    respx.get(URL).mock(return_value=httpx.Response(200, text="<html>"))
    with pytest.raises(ServiceError, match="no es JSON"):
        await request_json("GET", URL)


def test_requerir_env(monkeypatch):
    monkeypatch.setenv("X_URL", " https://x ")
    assert requerir_env("X_URL") == "https://x"
    monkeypatch.delenv("X_URL")
    with pytest.raises(ServiceConfigError):
        requerir_env("X_URL")


def test_timeout_por_defecto(monkeypatch):
    monkeypatch.setenv("HTTP_TIMEOUT_SECONDS", "12")
    assert timeout_por_defecto() == 12.0
    monkeypatch.setenv("HTTP_TIMEOUT_SECONDS", "abc")
    assert timeout_por_defecto() == 30.0
