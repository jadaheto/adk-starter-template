"""Cliente HTTP común para ``services/``.

Centraliza timeouts, manejo de errores y enmascarado de PII en los mensajes
de error. Los services no crean ``httpx.AsyncClient`` por su cuenta.
"""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

from .pii import enmascarar_texto

logger = logging.getLogger(__name__)


class ServiceError(Exception):
    """Fallo técnico al hablar con un servicio externo (red, 5xx, JSON inválido)."""


class ServiceConfigError(ServiceError):
    """Falta configuración (URL, credenciales) para llamar al servicio."""


class ServiceNotFound(ServiceError):
    """El servicio respondió 404: el recurso no existe (no es un fallo técnico)."""


def timeout_por_defecto() -> float:
    try:
        return float(os.getenv("HTTP_TIMEOUT_SECONDS", "30"))
    except ValueError:
        return 30.0


def requerir_env(nombre: str) -> str:
    valor = os.getenv(nombre, "").strip()
    if not valor:
        raise ServiceConfigError(f"{nombre} no configurado")
    return valor


async def request_json(
    method: str,
    url: str,
    *,
    timeout: float | None = None,
    **kwargs: Any,
) -> Any:
    """Hace la petición y devuelve el JSON (o ``{}`` si la respuesta está vacía).

    Raises:
        ServiceNotFound: respuesta 404.
        ServiceError: cualquier otro error HTTP, de red o de JSON.
    """
    try:
        async with httpx.AsyncClient(timeout=timeout or timeout_por_defecto()) as client:
            response = await client.request(method, url, **kwargs)
    except httpx.HTTPError as exc:
        raise ServiceError(f"{method} {url}: {type(exc).__name__}") from exc

    if response.status_code == 404:
        raise ServiceNotFound(f"{method} {url}: 404")
    if response.is_error:
        cuerpo = enmascarar_texto(response.text[:300])
        raise ServiceError(f"{method} {url}: {response.status_code} {cuerpo}")
    if not response.content:
        return {}
    try:
        return response.json()
    except ValueError as exc:
        raise ServiceError(f"{method} {url}: respuesta no es JSON") from exc
