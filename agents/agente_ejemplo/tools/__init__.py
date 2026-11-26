"""Acciones y tools compartidas por varios flujos o por el pipeline.

Una tool es una capa fina sobre ``services``: aplica la política (interruptores,
idempotencia, enmascarado) y devuelve un dict simple ``{"status": ..., ...}``
que un LLM o un paso determinista pueden interpretar. Nunca lanza excepciones
hacia el LLM: las convierte en ``status="error"``.

Si una tool solo la usa un flujo, va en ``flows/<flujo>/tools.py``.
"""
