"""
test_toolset_factory.py — Tests para la construcción de toolsets MCP.

Cubre:
- CappedMcpToolset: guardado de atributos, ImportError sin ADK, y el
  filtrado/priorización/límite de tools en get_tools()
- _build_stdio_toolset(): validaciones de command/args, merge de env,
  y el CappedMcpToolset resultante
- _build_streamable_http_toolset(): validación de url, headers por
  defecto vs. headers del servidor, y el CappedMcpToolset resultante
- build_mcp_toolsets(): dispatch por transporte, servidores deshabilitados,
  transportes no soportados y builders que retornan None

Patrón de mocking: en vez de mockear el transporte MCP real (stdio/http),
se reemplaza el get_tools() de la clase base real de ADK (CappedMcpToolset
hereda de ella en tiempo de import, así que el monkeypatch debe hacerse
sobre esa clase, no sobre el módulo) -- así CappedMcpToolset.get_tools()
se ejercita de verdad sin abrir ninguna conexión MCP.
"""

import logging
import sys

import pytest
from google.adk.tools.mcp_tool import StreamableHTTPConnectionParams

import agente_ejemplo.core.integrations.mcp.toolset_factory as tf
from agente_ejemplo.core.integrations.mcp.config import McpServerConfig


class FakeTool:
    """Tool mínimo con el único atributo que usa el filtrado: 'name'."""

    def __init__(self, name: str):
        self.name = name

    def __repr__(self) -> str:  # pragma: no cover - solo ayuda a depurar
        return f"FakeTool({self.name!r})"


def _server_config(**overrides) -> McpServerConfig:
    """Construye un McpServerConfig de prueba con defaults razonables."""
    defaults: dict = {
        "name": "test-server",
        "enabled": True,
        "transport": "stdio",
        "command": "python3",
        "args": ["-m", "servidor"],
        "url": None,
        "headers": {},
        "env": {},
        "timeout_seconds": 20.0,
        "max_tools": 100,
        "include_name_patterns": [],
        "required_tool_names": [],
        "tool_name_prefix": None,
    }
    defaults.update(overrides)
    return McpServerConfig(**defaults)


@pytest.fixture()
def make_toolset(monkeypatch):
    """Factory que crea un CappedMcpToolset real cuyo get_tools() heredado
    retorna una lista fija de FakeTool, sin conectarse a ningún servidor MCP.
    """

    def _make(tools, **overrides):
        async def fake_get_tools(self, readonly_context=None):
            return list(tools)

        monkeypatch.setattr(tf._BaseMcpToolset, "get_tools", fake_get_tools)

        kwargs: dict = {
            "max_tools": 0,
            "include_name_patterns": [],
            "required_tool_names": [],
            "connection_params": StreamableHTTPConnectionParams(
                url="https://mcp.ejemplo.com", headers={}, timeout=5
            ),
        }
        kwargs.update(overrides)
        return tf.CappedMcpToolset(**kwargs)

    return _make


# ── Tests de CappedMcpToolset (init) ─────────────────────────────────────────


class TestCappedMcpToolsetInit:
    def test_raises_import_error_sin_base_toolset_disponible(self, monkeypatch):
        """Si la clase base de ADK no está disponible, la creación falla con
        un ImportError explícito en vez de fallar silenciosamente."""
        monkeypatch.setattr(tf, "_BaseMcpToolset", None)

        with pytest.raises(ImportError, match="MCP tools not available"):
            tf.CappedMcpToolset(
                max_tools=10,
                include_name_patterns=[],
                required_tool_names=[],
            )

    def test_guarda_los_atributos_de_filtrado(self):
        """max_tools, include_name_patterns y required_tool_names (como set)
        quedan guardados en la instancia."""
        toolset = tf.CappedMcpToolset(
            max_tools=10,
            include_name_patterns=["foo"],
            required_tool_names=["bar"],
            connection_params=StreamableHTTPConnectionParams(
                url="https://mcp.ejemplo.com", headers={}, timeout=5
            ),
        )

        assert toolset.max_tools == 10
        assert toolset.include_name_patterns == ["foo"]
        assert toolset.required_tool_names == {"bar"}


# ── Tests de CappedMcpToolset.get_tools() ────────────────────────────────────


class TestCappedMcpToolsetGetTools:
    async def test_sin_filtros_retorna_todas_las_tools_en_orden(self, make_toolset):
        """Sin patterns, sin required y sin límite, retorna la lista tal cual."""
        tools = [FakeTool("a"), FakeTool("b")]
        toolset = make_toolset(tools)

        result = await toolset.get_tools()

        assert [t.name for t in result] == ["a", "b"]

    async def test_include_name_patterns_filtra_por_regex(self, make_toolset):
        """Solo sobreviven las tools cuyo nombre matchea alguno de los patterns
        (búsqueda por substring/regex, no match exacto)."""
        tools = [FakeTool("ZohoDesk_getTicket"), FakeTool("ZohoDesk_getAgent")]
        toolset = make_toolset(tools, include_name_patterns=["Ticket"])

        result = await toolset.get_tools()

        assert [t.name for t in result] == ["ZohoDesk_getTicket"]

    async def test_include_name_patterns_vacios_no_filtran_nada(self, make_toolset):
        """Una lista de patterns vacía no descarta ninguna tool."""
        tools = [FakeTool("a"), FakeTool("b")]
        toolset = make_toolset(tools, include_name_patterns=[])

        result = await toolset.get_tools()

        assert len(result) == 2

    async def test_required_tool_names_van_primero(self, make_toolset):
        """Las tools requeridas quedan al frente de la lista, preservando el
        orden relativo del resto."""
        tools = [FakeTool("a"), FakeTool("b"), FakeTool("c")]
        toolset = make_toolset(tools, required_tool_names=["c"])

        result = await toolset.get_tools()

        assert [t.name for t in result] == ["c", "a", "b"]

    async def test_max_tools_trunca_el_resultado(self, make_toolset):
        """Con max_tools > 0, el resultado se recorta a esa cantidad."""
        tools = [FakeTool(n) for n in ["a", "b", "c", "d"]]
        toolset = make_toolset(tools, max_tools=2)

        result = await toolset.get_tools()

        assert [t.name for t in result] == ["a", "b"]

    async def test_max_tools_cero_significa_sin_limite(self, make_toolset):
        """max_tools=0 (default de la fixture) no recorta la lista."""
        tools = [FakeTool(n) for n in ["a", "b", "c"]]
        toolset = make_toolset(tools, max_tools=0)

        result = await toolset.get_tools()

        assert len(result) == 3

    async def test_required_tool_names_sobrevive_al_truncar(self, make_toolset):
        """Al ir primero en la lista, una tool requerida sobrevive el corte de
        max_tools aunque el resto se descarte."""
        tools = [FakeTool(n) for n in ["a", "b", "c"]]
        toolset = make_toolset(tools, required_tool_names=["c"], max_tools=1)

        result = await toolset.get_tools()

        assert [t.name for t in result] == ["c"]


# ── Tests de _build_stdio_toolset() ──────────────────────────────────────────


class TestBuildStdioToolset:
    def test_retorna_none_sin_command(self, caplog):
        """Sin 'command' configurado, el servidor se omite con un warning."""
        server = _server_config(command=None)

        with caplog.at_level(logging.WARNING):
            result = tf._build_stdio_toolset(server)

        assert result is None
        assert "missing command" in caplog.text

    def test_retorna_none_con_args_invalidos(self, caplog):
        """Un arg vacío/solo-espacios invalida toda la lista de args."""
        server = _server_config(args=["--flag", "   "])

        with caplog.at_level(logging.WARNING):
            result = tf._build_stdio_toolset(server)

        assert result is None
        assert "invalid args" in caplog.text

    def test_construye_toolset_con_los_parametros_correctos(self):
        """El CappedMcpToolset resultante refleja command/args/timeout y los
        límites de filtrado del McpServerConfig."""
        server = _server_config(
            command="python3",
            args=["-m", "mi_server"],
            timeout_seconds=15.0,
            max_tools=5,
            include_name_patterns=["foo"],
            required_tool_names=["bar"],
            tool_name_prefix="pref",
        )

        result = tf._build_stdio_toolset(server)

        assert isinstance(result, tf.CappedMcpToolset)
        assert result.max_tools == 5
        assert result.include_name_patterns == ["foo"]
        assert result.required_tool_names == {"bar"}
        assert result.tool_name_prefix == "pref"
        assert result._connection_params.server_params.command == "python3"
        assert result._connection_params.server_params.args == ["-m", "mi_server"]
        assert result._connection_params.timeout == 15.0

    def test_env_combina_os_environ_con_env_del_servidor(self, monkeypatch):
        """El entorno del proceso actual y el env propio del servidor se
        fusionan en server_params.env."""
        monkeypatch.setenv("VARIABLE_HEREDADA", "valor-del-sistema")
        server = _server_config(env={"VARIABLE_PROPIA": "valor-propio"})

        result = tf._build_stdio_toolset(server)

        merged_env = result._connection_params.server_params.env
        assert merged_env["VARIABLE_HEREDADA"] == "valor-del-sistema"
        assert merged_env["VARIABLE_PROPIA"] == "valor-propio"

    def test_env_del_servidor_sobrescribe_el_del_sistema(self, monkeypatch):
        """Si una variable existe en ambos, gana el valor propio del servidor."""
        monkeypatch.setenv("VARIABLE_COMPARTIDA", "valor-sistema")
        server = _server_config(env={"VARIABLE_COMPARTIDA": "valor-servidor"})

        result = tf._build_stdio_toolset(server)

        merged_env = result._connection_params.server_params.env
        assert merged_env["VARIABLE_COMPARTIDA"] == "valor-servidor"

    def test_tool_filter_se_pasa_como_lista(self):
        """Un tool_filter iterable se normaliza a list antes de pasarlo al
        toolset base."""
        server = _server_config()

        result = tf._build_stdio_toolset(server, tool_filter=("a", "b"))

        assert result.tool_filter == ["a", "b"]

    def test_tool_filter_ausente_queda_en_none(self):
        """Sin tool_filter, se pasa None (no una lista vacía)."""
        server = _server_config()

        result = tf._build_stdio_toolset(server, tool_filter=None)

        assert result.tool_filter is None

    def test_retorna_none_si_stdioconnectionparams_no_disponible(self, monkeypatch, caplog):
        """Si el import de StdioConnectionParams falla (ADK sin soporte MCP),
        se registra un warning y se retorna None en vez de propagar la excepción."""
        monkeypatch.setitem(sys.modules, "google.adk.tools.mcp_tool", None)
        server = _server_config()

        with caplog.at_level(logging.WARNING):
            result = tf._build_stdio_toolset(server)

        assert result is None
        assert "MCP tools not available in ADK" in caplog.text


# ── Tests de _build_streamable_http_toolset() ────────────────────────────────


class TestBuildStreamableHttpToolset:
    def test_retorna_none_sin_url(self, caplog):
        """Sin 'url' configurada, el servidor se omite con un warning."""
        server = _server_config(transport="streamable_http", url=None)

        with caplog.at_level(logging.WARNING):
            result = tf._build_streamable_http_toolset(server)

        assert result is None
        assert "missing url" in caplog.text

    def test_construye_toolset_con_los_parametros_correctos(self):
        """El CappedMcpToolset resultante refleja url/timeout y los límites de
        filtrado del McpServerConfig."""
        server = _server_config(
            transport="streamable_http",
            url="https://mcp.ejemplo.com/mcp",
            timeout_seconds=30.0,
            max_tools=60,
            include_name_patterns=["Ticket"],
            required_tool_names=["getTicket"],
            tool_name_prefix="zoho",
        )

        result = tf._build_streamable_http_toolset(server)

        assert isinstance(result, tf.CappedMcpToolset)
        assert result.max_tools == 60
        assert result.include_name_patterns == ["Ticket"]
        assert result.required_tool_names == {"getTicket"}
        assert result.tool_name_prefix == "zoho"
        assert result._connection_params.url == "https://mcp.ejemplo.com/mcp"
        assert result._connection_params.timeout == 30.0

    def test_headers_por_defecto_incluyen_accept_y_content_type(self):
        """Sin headers propios, se usan los headers JSON/SSE por defecto."""
        server = _server_config(transport="streamable_http", url="https://mcp.ejemplo.com")

        result = tf._build_streamable_http_toolset(server)

        headers = result._connection_params.headers
        assert headers["Accept"] == "application/json, text/event-stream"
        assert headers["Content-Type"] == "application/json"

    def test_headers_del_servidor_sobrescriben_los_default(self):
        """Los headers del servidor tienen prioridad sobre los default, y se
        combinan con ellos (no los reemplazan por completo)."""
        server = _server_config(
            transport="streamable_http",
            url="https://mcp.ejemplo.com",
            headers={"Accept": "application/json", "Authorization": "Bearer tok"},
        )

        result = tf._build_streamable_http_toolset(server)

        headers = result._connection_params.headers
        assert headers["Accept"] == "application/json"
        assert headers["Authorization"] == "Bearer tok"
        assert headers["Content-Type"] == "application/json"

    def test_tool_filter_se_pasa_como_lista(self):
        """Un tool_filter iterable se normaliza a list antes de pasarlo al
        toolset base."""
        server = _server_config(transport="streamable_http", url="https://mcp.ejemplo.com")

        result = tf._build_streamable_http_toolset(server, tool_filter=["x"])

        assert result.tool_filter == ["x"]

    def test_retorna_none_si_streamablehttpconnectionparams_no_disponible(
        self, monkeypatch, caplog
    ):
        """Si el import de StreamableHTTPConnectionParams falla (ADK sin
        soporte MCP), se registra un warning y se retorna None en vez de
        propagar la excepción."""
        monkeypatch.setitem(sys.modules, "google.adk.tools.mcp_tool", None)
        server = _server_config(transport="streamable_http", url="https://mcp.ejemplo.com")

        with caplog.at_level(logging.WARNING):
            result = tf._build_streamable_http_toolset(server)

        assert result is None
        assert "MCP tools not available in ADK" in caplog.text


# ── Tests de build_mcp_toolsets() ────────────────────────────────────────────


class TestBuildMcpToolsets:
    def test_omite_servidores_deshabilitados(self, monkeypatch):
        """Un servidor con enabled=False no genera ningún toolset."""
        server = _server_config(enabled=False)
        monkeypatch.setattr(tf, "load_mcp_servers", lambda: [server])

        result = tf.build_mcp_toolsets()

        assert result == []

    def test_construye_toolset_para_transporte_stdio(self, monkeypatch):
        server = _server_config(transport="stdio", command="python3", args=[])
        monkeypatch.setattr(tf, "load_mcp_servers", lambda: [server])

        result = tf.build_mcp_toolsets()

        assert len(result) == 1
        assert isinstance(result[0], tf.CappedMcpToolset)

    def test_construye_toolset_para_transporte_streamable_http(self, monkeypatch):
        server = _server_config(transport="streamable_http", url="https://mcp.ejemplo.com")
        monkeypatch.setattr(tf, "load_mcp_servers", lambda: [server])

        result = tf.build_mcp_toolsets()

        assert len(result) == 1
        assert isinstance(result[0], tf.CappedMcpToolset)

    @pytest.mark.parametrize("transport", ["http", "https"])
    def test_acepta_http_y_https_como_alias_de_streamable_http(self, monkeypatch, transport):
        """'http'/'https' se enrutan por la misma rama que 'streamable_http'."""
        server = _server_config(transport=transport, url="https://mcp.ejemplo.com")
        monkeypatch.setattr(tf, "load_mcp_servers", lambda: [server])

        result = tf.build_mcp_toolsets()

        assert len(result) == 1

    def test_omite_transporte_no_soportado(self, monkeypatch, caplog):
        """Un transporte desconocido se omite con un warning, sin lanzar error."""
        server = _server_config(transport="sse")
        monkeypatch.setattr(tf, "load_mcp_servers", lambda: [server])

        with caplog.at_level(logging.WARNING):
            result = tf.build_mcp_toolsets()

        assert result == []
        assert "unsupported transport" in caplog.text

    def test_omite_toolset_cuando_el_builder_retorna_none(self, monkeypatch):
        """Si el builder correspondiente retorna None (config inválida), no se
        agrega nada a la lista final."""
        server = _server_config(transport="stdio", command=None)
        monkeypatch.setattr(tf, "load_mcp_servers", lambda: [server])

        result = tf.build_mcp_toolsets()

        assert result == []

    def test_pasa_tool_filter_a_los_builders(self, monkeypatch):
        """El tool_filter recibido por build_mcp_toolsets llega hasta el
        toolset construido."""
        server = _server_config(transport="stdio", command="python3", args=[])
        monkeypatch.setattr(tf, "load_mcp_servers", lambda: [server])

        result = tf.build_mcp_toolsets(tool_filter=["solo_esta_tool"])

        assert result[0].tool_filter == ["solo_esta_tool"]

    def test_combina_varios_servidores_y_respeta_enabled(self, monkeypatch):
        """Los servidores habilitados se combinan en una sola lista; el
        deshabilitado se ignora."""
        servers = [
            _server_config(name="a", transport="stdio", command="python3", args=[]),
            _server_config(name="b", transport="streamable_http", url="https://mcp.ejemplo.com"),
            _server_config(name="c", enabled=False),
        ]
        monkeypatch.setattr(tf, "load_mcp_servers", lambda: servers)

        result = tf.build_mcp_toolsets()

        assert len(result) == 2
