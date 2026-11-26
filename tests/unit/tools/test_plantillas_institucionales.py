"""Firma (``build_watermark_html``) y encuesta (``_build_survey_template``)."""

from __future__ import annotations

import pytest

from agente_ejemplo.tools.zoho_actions import _build_survey_template, build_watermark_html

SURVEY_URL = "https://forms.office.com/r/encuesta"


class TestEncuesta:
    def test_con_url_valida_genera_boton(self, monkeypatch):
        monkeypatch.setenv("SURVEY_URL", SURVEY_URL)
        bloque = _build_survey_template()
        assert f'href="{SURVEY_URL}"' in bloque
        assert 'target="_blank"' in bloque

    def test_tolera_comillas(self, monkeypatch):
        monkeypatch.setenv("SURVEY_URL", f'"{SURVEY_URL}"')
        assert SURVEY_URL in _build_survey_template()

    @pytest.mark.parametrize("valor", ["", "   ", "tu_url_encuesta_aqui", "javascript:alert(1)"])
    def test_url_vacia_o_invalida_no_genera_bloque(self, monkeypatch, valor):
        monkeypatch.setenv("SURVEY_URL", valor)
        assert _build_survey_template() == ""

    def test_escapa_la_url(self, monkeypatch):
        monkeypatch.setenv("SURVEY_URL", 'https://x.test/?a=1&b="><script>')
        bloque = _build_survey_template()
        assert "<script>" not in bloque
        assert "&amp;" in bloque


class TestWatermark:
    def test_usa_las_variables(self, monkeypatch):
        monkeypatch.setenv("ASSETS_FAB", "https://assets.test")
        monkeypatch.setenv("WATERMARK_PRYMARY_MAME", "Agente de ejemplo")
        monkeypatch.setenv("WATERMARK_PRYMARY_AREA", "Área")
        monkeypatch.setenv("WATERMARK_PRYMARY_VICE", "Vicerrectoría")
        monkeypatch.setenv("WATERMARK_WEB", "www.cun.edu.co")
        bloque = build_watermark_html()
        for texto in (
            "https://assets.test",
            "Agente de ejemplo",
            "Área",
            "Vicerrectoría",
            "www.cun.edu.co",
        ):
            assert texto in bloque

    def test_escapa_html(self, monkeypatch):
        monkeypatch.setenv("WATERMARK_PRYMARY_MAME", "<b>x</b>")
        assert "&lt;b&gt;x&lt;/b&gt;" in build_watermark_html()

    def test_sin_variables_mantiene_la_maquetacion(self, monkeypatch):
        for nombre in (
            "ASSETS_FAB",
            "WATERMARK_PRYMARY_MAME",
            "WATERMARK_PRYMARY_AREA",
            "WATERMARK_PRYMARY_VICE",
            "WATERMARK_WEB",
        ):
            monkeypatch.delenv(nombre, raising=False)
        assert "<table" in build_watermark_html()
