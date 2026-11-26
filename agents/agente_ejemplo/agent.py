"""Punto de entrada que descubre ``adk web`` / ``adk api_server``."""

from .orchestrator import build_root_agent

root_agent = build_root_agent()
