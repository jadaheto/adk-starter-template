"""Ticket normalizado que la ingesta deja en ``state[ticket_context]``."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class TicketContext(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ticket_id: str
    org_id: str
    department_id: str = ""
    ticket_number: str = ""
    status: str = ""
    subject: str = ""
    description: str = ""
    email: str = ""
    numero_documento: str = ""
    categoria: str = ""
    sub_categoria: str = ""
