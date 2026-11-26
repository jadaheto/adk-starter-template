"""Enmascarado de datos personales antes de que lleguen a logs o comentarios.

Por que existe: el pipeline maneja cedula, nombre, telefono y correos del
estudiante, y varios puntos (preview del mensaje en los hooks, el payload del
save cuando falla, el detalle tecnico del comentario interno) los volcarian en
claro a Cloud Logging. Un log no es un lugar seguro para PII: lo lee gente sin
relacion con el caso y se retiene por meses. Aqui vive la unica forma de
enmascarar para que todos los puntos lo hagan igual.

Portado de los agentes de la flota (emision-recibos, descuento-convenios)
para mantener el mismo comportamiento en todos los agentes.
"""

from __future__ import annotations

import re
from typing import Any

# 7+ digitos seguidos: cedulas (8-10), celulares (10), ids largos. Los codigos
# cortos (periodo 25V01, porcentajes) se dejan legibles.
_RE_DIGITOS_LARGOS = re.compile(r"\d{7,}")
_RE_CORREO = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_RE_NO_DIGITO = re.compile(r"\D")

CLAVES_SENSIBLES_DEFAULT: frozenset[str] = frozenset(
    {
        "identificationNumber",
        "fullName",
        "mobilePhoneNumber",
        "institutionalEmail",
        "personalEmail",
        "orderDocument",
        "numero_documento",
        "numero_de_documento",
        "identificacion",
        "email",
        "nombre",
    }
)

# Claves cuyo valor no es personal pero parece una cedula (7+ digitos): son el
# dato que un humano necesita para reproducir el caso, asi que se dejan tal
# cual. Solo aplica por clave conocida, nunca en texto libre.
CLAVES_LEGIBLES_DEFAULT: frozenset[str] = frozenset({"orderNumber", "orderPeriod", "orden_id"})


def mascara_cedula(valor: Any) -> str:
    """ "***" + ultimos 4 digitos; "" si viene vacio.

    Los ultimos 4 alcanzan para que un agente humano confirme que habla del
    mismo estudiante sin exponer el documento completo.
    """
    texto = str(valor if valor is not None else "").strip()
    if not texto:
        return ""
    digitos = _RE_NO_DIGITO.sub("", texto)
    if not digitos:
        return "***"
    return "***" + digitos[-4:]


def enmascarar_texto(texto: Any) -> str:
    """Oculta correos ("***@***") y secuencias de 7+ digitos ("***" + 4 finales).

    Los correos van primero: un correo puede contener digitos y debe quedar
    enmascarado como correo, no a medias.
    """
    s = str(texto if texto is not None else "")
    if not s:
        return ""
    s = _RE_CORREO.sub("***@***", s)
    return _RE_DIGITOS_LARGOS.sub(lambda m: "***" + m.group(0)[-4:], s)


def _enmascarar_valor_sensible(valor: Any) -> Any:
    """Valor de una clave sensible: vacio se conserva (dice "no se envio")."""
    if valor is None or valor == "":
        return valor
    texto = str(valor).strip()
    if "@" in texto:
        return "***@***"
    if texto and _RE_NO_DIGITO.sub("", texto) == texto.replace(".", "").replace(" ", ""):
        # Puramente numerico (cedula, celular): se dejan los ultimos 4.
        return mascara_cedula(texto)
    return "***"


def enmascarar_dict(
    d: dict,
    claves_sensibles: frozenset[str] = CLAVES_SENSIBLES_DEFAULT,
    claves_legibles: frozenset[str] = CLAVES_LEGIBLES_DEFAULT,
) -> dict:
    """Copia superficial de `d` apta para logs.

    Las claves sensibles se enmascaran por completo (nombre -> "***", correo ->
    "***@***", numerico -> ultimos 4); el resto de strings pasa por
    `enmascarar_texto` por si arrastran una cedula o un correo dentro de un
    texto libre, salvo las claves legibles, que se conservan aunque parezcan
    una cedula. Los valores no string se dejan tal cual.
    """
    resultado: dict = {}
    for clave, valor in (d or {}).items():
        if clave in claves_sensibles:
            resultado[clave] = _enmascarar_valor_sensible(valor)
        elif clave in claves_legibles:
            resultado[clave] = valor
        elif isinstance(valor, str):
            resultado[clave] = enmascarar_texto(valor)
        else:
            resultado[clave] = valor
    return resultado
