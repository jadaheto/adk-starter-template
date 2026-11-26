"""Infraestructura transversal del agente (sin lógica de negocio).

Regla: ``core`` no importa de ``services``, ``tools``, ``flows`` ni
``pipeline``. Está aislado para poder extraerlo a una librería compartida
(``cun-adk-core``) sin reescribir los agentes.
"""
