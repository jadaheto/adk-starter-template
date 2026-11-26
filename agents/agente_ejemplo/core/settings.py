"""Configuración del agente leída de variables de entorno.

Único punto donde se leen variables de entorno "de plataforma" (modelo,
rutas, interruptores de seguridad). Los ``services/`` leen sus propias
credenciales, pero las banderas transversales viven aquí para que todos los
pasos las interpreten igual.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

# agents/<agente>/core/settings.py -> parents[3] = raíz del repositorio.
# En la imagen Docker: /app/agents/<agente>/core -> /app
REPO_ROOT = Path(os.getenv("ADK_REPO_ROOT") or Path(__file__).resolve().parents[3])
AGENT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = REPO_ROOT / "config"
TEMPLATES_DIR = AGENT_ROOT / "templates"

load_dotenv(REPO_ROOT / ".env", override=False)

_FALSOS = ("0", "false", "no", "off")
_VERDADEROS = ("1", "true", "yes", "on", "si", "sí")


def _valor_flag(nombre: str) -> str:
    # Tolera comillas: en .env es común escribir ZOHO_WRITE_ENABLED="true".
    return os.getenv(nombre, "").strip().strip('"').strip("'").strip().lower()


def flag_opt_in(nombre: str) -> bool:
    """Bandera apagada por defecto: solo ``true/1/on/si`` la enciende."""
    return _valor_flag(nombre) in _VERDADEROS


def flag_opt_out(nombre: str) -> bool:
    """Bandera encendida por defecto: solo ``false/0/off/no`` la apaga."""
    return _valor_flag(nombre) not in _FALSOS


def agent_model() -> str:
    """Modelo Gemini. Acepta el prefijo ``gemini/`` que usan otros entornos."""
    nombre = os.getenv("AGENT_MODEL", "gemini-2.5-pro").strip()
    return nombre.split("/", 1)[1] if nombre.startswith("gemini/") else nombre


def zoho_write_enabled() -> bool:
    """Interruptor de efectos externos en Zoho (responder, comentar, reasignar, cerrar).

    Opt-in: en un ambiente nuevo nada se escribe en Zoho hasta encenderlo
    explícitamente. Con la bandera apagada las acciones se registran en el log
    y devuelven ``status="skipped"``.
    """
    return flag_opt_in("ZOHO_WRITE_ENABLED")
