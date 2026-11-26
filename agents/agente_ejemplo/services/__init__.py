"""Clientes HTTP, uno por sistema externo (Zoho Desk, App360, SINU, ...).

Reglas:
- Un service solo sabe hablar con su API: arma la petición, valida la
  respuesta con un schema y lanza ``core.http.ServiceError`` si falla.
- No decide nada de negocio, no lee ``session.state`` y no importa de
  ``tools``, ``flows`` ni ``pipeline``.
"""
