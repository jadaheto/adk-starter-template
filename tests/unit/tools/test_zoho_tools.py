"""
test_zoho_tools.py — Tests para las tools síncronas de Zoho.

Cubre:
- estado_integracion_zoho(): válido, inválido, deshabilitado, ausente
- resolver_contexto_zoho(): con y sin ZOHO_ORG_ID
- guia_flujo_tickets_zoho(): estructura del resultado
"""


# ── Tests de estado_integracion_zoho() ───────────────────────────────────────


class TestEstadoIntegracionZoho:
    def test_status_ok_con_url_valida(self, zoho_env):
        """Retorna 'ok' cuando la URL es una URL HTTP válida."""
        from agente_ejemplo.tools.zoho_tools import estado_integracion_zoho

        result = estado_integracion_zoho()

        assert result["status"] == "ok"
        assert "detail" in result

    def test_status_invalid_con_url_vacia(self, monkeypatch):
        """Retorna 'invalid' cuando ZOHO_MCP_URL no es una URL válida."""
        monkeypatch.setenv("ZOHO_MCP_URL", "no-es-una-url")

        from agente_ejemplo.tools.zoho_tools import estado_integracion_zoho

        result = estado_integracion_zoho()

        assert result["status"] == "invalid"

    def test_status_invalid_cuando_url_ausente(self, monkeypatch):
        """Retorna 'invalid' cuando ZOHO_MCP_URL está vacío."""
        monkeypatch.setenv("ZOHO_MCP_URL", "")

        from agente_ejemplo.tools.zoho_tools import estado_integracion_zoho

        result = estado_integracion_zoho()

        assert result["status"] == "invalid"

    def test_acepta_cualquier_url_http(self, monkeypatch):
        """Acepta URLs que no sean zohomcp.com (instancias custom/proxy)."""
        monkeypatch.setenv("ZOHO_MCP_URL", "https://mi-proxy.empresa.com/mcp/token")

        from agente_ejemplo.tools.zoho_tools import estado_integracion_zoho

        result = estado_integracion_zoho()

        # FIX 5: ya no requiere "zohomcp.com" en la URL
        assert result["status"] == "ok", "Debería aceptar URLs HTTP custom, no solo zohomcp.com"

    def test_resultado_tiene_campo_detail(self, zoho_env):
        """El resultado siempre incluye el campo 'detail'."""
        from agente_ejemplo.tools.zoho_tools import estado_integracion_zoho

        result = estado_integracion_zoho()

        assert "detail" in result
        assert isinstance(result["detail"], str)


# ── Tests de resolver_contexto_zoho() ────────────────────────────────────────


class TestResolverContextoZoho:
    def test_retorna_ok_con_org_id(self, zoho_env):
        """Retorna status 'ok' y el org_id cuando ZOHO_ORG_ID está configurado."""
        from agente_ejemplo.tools.zoho_tools import resolver_contexto_zoho

        result = resolver_contexto_zoho()

        assert result["status"] == "ok"
        assert result["org_id"] == "123456789"

    def test_retorna_missing_org_sin_variable(self, monkeypatch):
        """Retorna status 'missing_org' cuando ZOHO_ORG_ID no está definido."""
        monkeypatch.delenv("ZOHO_ORG_ID", raising=False)

        from agente_ejemplo.tools.zoho_tools import resolver_contexto_zoho

        result = resolver_contexto_zoho()

        assert result["status"] == "missing_org"

    def test_acepta_parametro_departamento(self, zoho_env):
        """Acepta parámetro departamento sin fallar."""
        from agente_ejemplo.tools.zoho_tools import resolver_contexto_zoho

        result = resolver_contexto_zoho(departamento="soporte")

        assert result["status"] == "ok"


# ── Tests de guia_flujo_tickets_zoho() ───────────────────────────────────────


class TestGuiaFlujoTicketsZoho:
    def test_retorna_dict_con_clave_flujo(self):
        """Retorna un diccionario con la clave 'flujo'."""
        from agente_ejemplo.tools.zoho_tools import guia_flujo_tickets_zoho

        result = guia_flujo_tickets_zoho()

        assert isinstance(result, dict)
        assert "flujo" in result

    def test_flujo_es_lista_no_vacia(self):
        """El flujo contiene al menos un paso."""
        from agente_ejemplo.tools.zoho_tools import guia_flujo_tickets_zoho

        result = guia_flujo_tickets_zoho()

        assert isinstance(result["flujo"], list)
        assert len(result["flujo"]) > 0

    def test_pasos_son_strings(self):
        """Cada paso del flujo es un string legible."""
        from agente_ejemplo.tools.zoho_tools import guia_flujo_tickets_zoho

        result = guia_flujo_tickets_zoho()

        assert all(isinstance(paso, str) for paso in result["flujo"])


# ── Ramas que dependen de config/mcp/servers.yaml ───────────────────────────


class TestEstadoIntegracionZohoSegunElYaml:
    """``estado_integracion_zoho`` recorre los servidores declarados en
    config/mcp/servers.yaml. Estas dos ramas no se pueden provocar con env
    vars, asi que se sustituye ``load_mcp_servers`` en el modulo.
    """

    @staticmethod
    def _servidor(nombre: str, *, enabled: bool = True, url: str | None = None):
        from agente_ejemplo.core.integrations.mcp.config import McpServerConfig

        return McpServerConfig(
            name=nombre,
            enabled=enabled,
            transport="http",
            command=None,
            args=[],
            url=url,
            headers={},
            env={},
            timeout_seconds=20.0,
            max_tools=100,
            include_name_patterns=[],
            required_tool_names=[],
            tool_name_prefix=None,
        )

    def test_status_disabled_cuando_el_servidor_esta_apagado(self, monkeypatch):
        """enabled: false gana sobre la URL, aunque este bien configurada."""
        import agente_ejemplo.tools.zoho_tools as zoho_tools_mod

        monkeypatch.setattr(
            zoho_tools_mod,
            "load_mcp_servers",
            lambda: [self._servidor("zoho", enabled=False, url="https://zohomcp.com/x")],
        )

        result = zoho_tools_mod.estado_integracion_zoho()

        assert result["status"] == "disabled"
        assert "deshabilitado" in result["detail"]

    def test_status_missing_cuando_no_hay_servidor_zoho(self, monkeypatch):
        """Sin entrada 'zoho' en el YAML el agente no tiene con que operar."""
        import agente_ejemplo.tools.zoho_tools as zoho_tools_mod

        monkeypatch.setattr(
            zoho_tools_mod,
            "load_mcp_servers",
            lambda: [self._servidor("otro", url="https://otro.com")],
        )

        result = zoho_tools_mod.estado_integracion_zoho()

        assert result["status"] == "missing"
        assert "servers.yaml" in result["detail"]

    def test_status_missing_con_el_yaml_vacio(self, monkeypatch):
        import agente_ejemplo.tools.zoho_tools as zoho_tools_mod

        monkeypatch.setattr(zoho_tools_mod, "load_mcp_servers", list)

        result = zoho_tools_mod.estado_integracion_zoho()

        assert result["status"] == "missing"
