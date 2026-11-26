"""
test_zoho_attachments.py — Tests para las funciones internas de acceso a
adjuntos de Zoho Desk vía API REST directa.

Cubre:
- _get_webhook_config(): validación de variables de entorno
- _get_zoho_token(): obtención y cache del token (con mock de httpx)
- get_ticket_attachments(): recorrido de threads, extracción de adjuntos,
  reintento en 401
- download_attachment_as_base64(): descarga y codificación base64

Patrón de mocking: respx intercepta las llamadas httpx sin modificar el
código de producción, lo que hace los tests más fieles al comportamiento
real (mismo patrón que tests/unit/test_student_profile.py).
"""

import base64

import httpx
import pytest
import respx

import agente_ejemplo.tools.zoho_attachments as za

# ── Tests de _get_webhook_config() ───────────────────────────────────────────


class TestGetWebhookConfig:
    def test_raises_sin_webhook_url(self, monkeypatch):
        """Lanza ValueError descriptivo si falta ZOHO_TOKEN_WEBHOOK_URL."""
        monkeypatch.delenv("ZOHO_TOKEN_WEBHOOK_URL", raising=False)
        monkeypatch.delenv("ZOHO_TOKEN_WEBHOOK_USER", raising=False)
        monkeypatch.delenv("ZOHO_TOKEN_WEBHOOK_PASS", raising=False)

        with pytest.raises(ValueError, match="ZOHO_TOKEN_WEBHOOK_URL"):
            za._get_webhook_config()

    def test_raises_sin_user_o_password(self, monkeypatch):
        """Lanza ValueError si falta ZOHO_TOKEN_WEBHOOK_USER/PASS."""
        monkeypatch.setenv("ZOHO_TOKEN_WEBHOOK_URL", "https://webhook.ejemplo.com/token")
        monkeypatch.delenv("ZOHO_TOKEN_WEBHOOK_USER", raising=False)
        monkeypatch.delenv("ZOHO_TOKEN_WEBHOOK_PASS", raising=False)

        with pytest.raises(ValueError, match="ZOHO_TOKEN_WEBHOOK_USER"):
            za._get_webhook_config()

    def test_retorna_tupla_correcta(self, webhook_env):
        """Retorna (url, user, password) desde las variables de entorno."""
        url, user, password = za._get_webhook_config()

        assert url == "https://webhook.ejemplo.com/token"
        assert user == "webhook_user"
        assert password == "webhook_pass"  # pragma: allowlist secret

    def test_stripea_espacios(self, monkeypatch):
        """Elimina espacios en blanco al inicio/fin de las variables."""
        monkeypatch.setenv("ZOHO_TOKEN_WEBHOOK_URL", "  https://webhook.ejemplo.com/token  ")
        monkeypatch.setenv("ZOHO_TOKEN_WEBHOOK_USER", " user ")
        monkeypatch.setenv("ZOHO_TOKEN_WEBHOOK_PASS", " pass ")

        url, user, password = za._get_webhook_config()

        assert url == "https://webhook.ejemplo.com/token"
        assert user == "user"
        assert password == "pass"  # pragma: allowlist secret


# ── Tests de _get_zoho_token() ───────────────────────────────────────────────


class TestGetZohoToken:
    @respx.mock
    async def test_obtiene_token_exitosamente(self, webhook_env):
        """Obtiene el token haciendo GET al webhook configurado."""
        respx.get("https://webhook.ejemplo.com/token").mock(
            return_value=httpx.Response(200, json={"access_token": "mi-token-secreto"})
        )

        token = await za._get_zoho_token()

        assert token == "mi-token-secreto"

    @respx.mock
    async def test_cachea_el_token(self, webhook_env):
        """La segunda llamada reutiliza el token cacheado (0 requests adicionales)."""
        webhook_route = respx.get("https://webhook.ejemplo.com/token").mock(
            return_value=httpx.Response(200, json={"access_token": "token-x"})
        )

        token1 = await za._get_zoho_token()
        token2 = await za._get_zoho_token()

        assert token1 == token2 == "token-x"
        assert webhook_route.call_count == 1, "Solo debe llamar al webhook una vez"

    @respx.mock
    async def test_acepta_token_en_campos_alternativos(self, webhook_env):
        """Acepta el token en campos alternativos: 'token', 'accessToken' o 'zoho_token'."""
        respx.get("https://webhook.ejemplo.com/token").mock(
            return_value=httpx.Response(200, json={"accessToken": "token-alternativo"})
        )

        token = await za._get_zoho_token()

        assert token == "token-alternativo"

    @respx.mock
    async def test_raises_cuando_no_hay_token_en_respuesta(self, webhook_env):
        """Lanza ValueError si la respuesta del webhook no contiene ninguna clave de token."""
        respx.get("https://webhook.ejemplo.com/token").mock(
            return_value=httpx.Response(200, json={"error": "unexpected format"})
        )

        with pytest.raises(ValueError, match="No se encontró token"):
            await za._get_zoho_token()

    @respx.mock
    async def test_raises_en_error_http(self, webhook_env):
        """Propaga la excepción HTTP si el webhook responde con error."""
        respx.get("https://webhook.ejemplo.com/token").mock(return_value=httpx.Response(500))

        with pytest.raises(httpx.HTTPStatusError):
            await za._get_zoho_token()

    @respx.mock
    async def test_raises_en_excepcion_de_red(self, webhook_env):
        """Propaga la excepción de transporte si el webhook es inalcanzable."""
        respx.get("https://webhook.ejemplo.com/token").mock(
            side_effect=httpx.ConnectError("timeout")
        )

        with pytest.raises(httpx.ConnectError):
            await za._get_zoho_token()


# ── Tests de _invalidate_zoho_token() ────────────────────────────────────────


class TestInvalidateZohoToken:
    def test_limpia_el_cache(self):
        """Pone el token cacheado en None."""
        za._cached_zoho_token = "algun-token"

        za._invalidate_zoho_token()

        assert za._cached_zoho_token is None


# ── Tests de get_ticket_attachments() ────────────────────────────────────────


class TestGetTicketAttachments:
    @respx.mock
    async def test_retorna_adjuntos_de_los_threads(self, webhook_env):
        """Recorre los threads del ticket y extrae los adjuntos de cada uno."""
        respx.get("https://webhook.ejemplo.com/token").mock(
            return_value=httpx.Response(200, json={"access_token": "tk"})
        )
        respx.get("https://desk.zoho.com/api/v1/tickets/123/threads").mock(
            return_value=httpx.Response(200, json={"data": [{"id": "t1"}, {"id": "t2"}]})
        )
        respx.get("https://desk.zoho.com/api/v1/tickets/123/threads/t1").mock(
            return_value=httpx.Response(
                200,
                json={
                    "attachments": [
                        {"name": "recibo.jpg", "href": "https://desk.zoho.com/att/1", "size": 100}
                    ]
                },
            )
        )
        respx.get("https://desk.zoho.com/api/v1/tickets/123/threads/t2").mock(
            return_value=httpx.Response(200, json={"attachments": []})
        )

        attachments = await za.get_ticket_attachments(ticket_id="123", org_id="999")

        assert len(attachments) == 1
        assert attachments[0]["name"] == "recibo.jpg"
        assert attachments[0]["url"] == "https://desk.zoho.com/att/1"
        assert attachments[0]["size"] == 100

    @respx.mock
    async def test_usa_downloadurl_o_url_si_no_hay_href(self, webhook_env):
        """Usa 'downloadUrl' o 'url' como fallback cuando el adjunto no trae 'href'."""
        respx.get("https://webhook.ejemplo.com/token").mock(
            return_value=httpx.Response(200, json={"access_token": "tk"})
        )
        respx.get("https://desk.zoho.com/api/v1/tickets/123/threads").mock(
            return_value=httpx.Response(200, json={"data": [{"id": "t1"}]})
        )
        respx.get("https://desk.zoho.com/api/v1/tickets/123/threads/t1").mock(
            return_value=httpx.Response(
                200,
                json={
                    "attachments": [
                        {"name": "comprobante.png", "downloadUrl": "https://desk.zoho.com/att/2"}
                    ]
                },
            )
        )

        attachments = await za.get_ticket_attachments(ticket_id="123", org_id="999")

        assert attachments[0]["url"] == "https://desk.zoho.com/att/2"

    @respx.mock
    async def test_ignora_adjuntos_sin_nombre_o_sin_url(self, webhook_env):
        """No agrega adjuntos que no tengan 'name' y 'url' resolubles."""
        respx.get("https://webhook.ejemplo.com/token").mock(
            return_value=httpx.Response(200, json={"access_token": "tk"})
        )
        respx.get("https://desk.zoho.com/api/v1/tickets/123/threads").mock(
            return_value=httpx.Response(200, json={"data": [{"id": "t1"}]})
        )
        respx.get("https://desk.zoho.com/api/v1/tickets/123/threads/t1").mock(
            return_value=httpx.Response(
                200,
                json={
                    "attachments": [
                        {"name": "", "href": "https://desk.zoho.com/att/3"},
                        {"name": "sin-url.jpg"},
                    ]
                },
            )
        )

        attachments = await za.get_ticket_attachments(ticket_id="123", org_id="999")

        assert attachments == []

    @respx.mock
    async def test_ignora_threads_cuyo_detalle_falla(self, webhook_env):
        """Continúa con los demás threads si el detalle de uno falla (no 2xx)."""
        respx.get("https://webhook.ejemplo.com/token").mock(
            return_value=httpx.Response(200, json={"access_token": "tk"})
        )
        respx.get("https://desk.zoho.com/api/v1/tickets/123/threads").mock(
            return_value=httpx.Response(200, json={"data": [{"id": "t1"}, {"id": "t2"}]})
        )
        respx.get("https://desk.zoho.com/api/v1/tickets/123/threads/t1").mock(
            return_value=httpx.Response(500)
        )
        respx.get("https://desk.zoho.com/api/v1/tickets/123/threads/t2").mock(
            return_value=httpx.Response(
                200,
                json={"attachments": [{"name": "ok.jpg", "href": "https://desk.zoho.com/att/4"}]},
            )
        )

        attachments = await za.get_ticket_attachments(ticket_id="123", org_id="999")

        assert len(attachments) == 1
        assert attachments[0]["name"] == "ok.jpg"

    @respx.mock
    async def test_reintenta_en_401_reautenticando(self, webhook_env):
        """Si la petición de threads responde 401, invalida el token, se
        reautentica y reintenta la misma petición."""
        webhook_route = respx.get("https://webhook.ejemplo.com/token").mock(
            side_effect=[
                httpx.Response(200, json={"access_token": "token-viejo"}),
                httpx.Response(200, json={"access_token": "token-nuevo"}),
            ]
        )
        threads_route = respx.get("https://desk.zoho.com/api/v1/tickets/123/threads").mock(
            side_effect=[
                httpx.Response(401),
                httpx.Response(200, json={"data": []}),
            ]
        )

        attachments = await za.get_ticket_attachments(ticket_id="123", org_id="999")

        assert attachments == []
        assert webhook_route.call_count == 2, "Debe re-autenticar tras el 401"
        assert threads_route.call_count == 2, "Debe reintentar la petición de threads"

    @respx.mock
    async def test_raises_en_error_http_no_401(self, webhook_env):
        """Propaga la excepción HTTP si la petición de threads falla con un
        código distinto de 401 (p.ej. 404)."""
        respx.get("https://webhook.ejemplo.com/token").mock(
            return_value=httpx.Response(200, json={"access_token": "tk"})
        )
        respx.get("https://desk.zoho.com/api/v1/tickets/123/threads").mock(
            return_value=httpx.Response(404)
        )

        with pytest.raises(httpx.HTTPStatusError):
            await za.get_ticket_attachments(ticket_id="123", org_id="999")

    @respx.mock
    async def test_raises_en_excepcion_de_red(self, webhook_env):
        """Propaga la excepción de transporte si la API de Zoho es inalcanzable."""
        respx.get("https://webhook.ejemplo.com/token").mock(
            return_value=httpx.Response(200, json={"access_token": "tk"})
        )
        respx.get("https://desk.zoho.com/api/v1/tickets/123/threads").mock(
            side_effect=httpx.ConnectError("timeout")
        )

        with pytest.raises(httpx.ConnectError):
            await za.get_ticket_attachments(ticket_id="123", org_id="999")


# ── Tests de download_attachment_as_base64() ─────────────────────────────────


class TestDownloadAttachmentAsBase64:
    @respx.mock
    async def test_descarga_y_codifica_en_base64(self, webhook_env):
        """Descarga el contenido y lo retorna como (base64, media_type)."""
        respx.get("https://webhook.ejemplo.com/token").mock(
            return_value=httpx.Response(200, json={"access_token": "tk"})
        )
        contenido = b"contenido-binario-de-la-imagen"
        respx.get("https://desk.zoho.com/att/1").mock(
            return_value=httpx.Response(
                200, content=contenido, headers={"content-type": "image/png"}
            )
        )

        b64, media_type = await za.download_attachment_as_base64(
            url="https://desk.zoho.com/att/1", org_id="999"
        )

        assert media_type == "image/png"
        assert base64.b64decode(b64) == contenido

    @respx.mock
    async def test_usa_media_type_default_sin_content_type(self, webhook_env):
        """Usa 'image/jpeg' como media_type por defecto si la respuesta no
        trae el header 'content-type'."""
        respx.get("https://webhook.ejemplo.com/token").mock(
            return_value=httpx.Response(200, json={"access_token": "tk"})
        )
        respx.get("https://desk.zoho.com/att/2").mock(
            return_value=httpx.Response(200, content=b"data")
        )

        _, media_type = await za.download_attachment_as_base64(
            url="https://desk.zoho.com/att/2", org_id="999"
        )

        assert media_type == "image/jpeg"

    @respx.mock
    async def test_raises_en_error_http(self, webhook_env):
        """Propaga la excepción HTTP si la descarga del adjunto falla."""
        respx.get("https://webhook.ejemplo.com/token").mock(
            return_value=httpx.Response(200, json={"access_token": "tk"})
        )
        respx.get("https://desk.zoho.com/att/404").mock(return_value=httpx.Response(404))

        with pytest.raises(httpx.HTTPStatusError):
            await za.download_attachment_as_base64(
                url="https://desk.zoho.com/att/404", org_id="999"
            )

    @respx.mock
    async def test_raises_en_excepcion_de_red(self, webhook_env):
        """Propaga la excepción de transporte si la descarga es inalcanzable."""
        respx.get("https://webhook.ejemplo.com/token").mock(
            return_value=httpx.Response(200, json={"access_token": "tk"})
        )
        respx.get("https://desk.zoho.com/att/err").mock(side_effect=httpx.ConnectError("timeout"))

        with pytest.raises(httpx.ConnectError):
            await za.download_attachment_as_base64(
                url="https://desk.zoho.com/att/err", org_id="999"
            )
