"""Contrato entre los flujos y ``pipeline/cierre.py``.

Todo flujo termina dejando en ``state[resultado_flujo]`` un dict que valida
contra ``ResultadoFlujo``. El cierre no conoce los flujos: solo lee esto.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class ResultadoFlujo(BaseModel):
    model_config = ConfigDict(extra="ignore")

    plantilla: str = Field(description="Nombre del archivo en templates/ sin la extensión .html")
    mensaje: str = Field(description="Texto para el estudiante que se inserta en la plantilla")
    cerrar_ticket: bool = Field(default=True, description="Si el ticket se cierra tras responder")
