"""
test_pii.py — Tests para tools/pii.py (enmascarado de datos personales).

Cubre:
- mascara_cedula(): últimos 4 dígitos, casos vacíos y valores sin dígitos.
- enmascarar_texto(): correos y secuencias de 7+ dígitos dentro de texto libre.
- enmascarar_dict(): claves sensibles, claves legibles y el resto de strings.

Son funciones puras (sin I/O), así que no requieren fixtures de entorno.
"""

import agente_ejemplo.core.pii as pii

# ── Tests de mascara_cedula() ─────────────────────────────────────────────────


class TestMascaraCedula:
    def test_none_retorna_vacio(self):
        """Un valor None no tiene nada que enmascarar."""
        assert pii.mascara_cedula(None) == ""

    def test_string_vacio_retorna_vacio(self):
        assert pii.mascara_cedula("") == ""

    def test_solo_espacios_retorna_vacio(self):
        """Espacios en blanco se consideran "vacío" tras el strip()."""
        assert pii.mascara_cedula("   ") == ""

    def test_cedula_normal_deja_ultimos_4_digitos(self):
        assert pii.mascara_cedula("1000786771") == "***6771"

    def test_cedula_con_puntos_y_espacios_extrae_solo_digitos(self):
        """Los separadores tipo cédula colombiana ("1.000.786.771") no cuentan."""
        assert pii.mascara_cedula("CC 1.000.786.771") == "***6771"

    def test_acepta_valor_numerico_no_string(self):
        """El parámetro es `Any`: un int también debe funcionar (vía str())."""
        assert pii.mascara_cedula(1000786771) == "***6771"

    def test_menos_de_4_digitos_devuelve_todos(self):
        """El slicing [-4:] es seguro aunque haya menos de 4 dígitos."""
        assert pii.mascara_cedula("12") == "***12"

    def test_sin_digitos_devuelve_solo_asteriscos(self):
        """Texto no vacío pero sin ningún dígito: no hay nada que mostrar."""
        assert pii.mascara_cedula("abc") == "***"


# ── Tests de enmascarar_texto() ───────────────────────────────────────────────


class TestEnmascararTexto:
    def test_none_retorna_vacio(self):
        assert pii.enmascarar_texto(None) == ""

    def test_string_vacio_retorna_vacio(self):
        assert pii.enmascarar_texto("") == ""

    def test_texto_sin_pii_queda_intacto(self):
        assert pii.enmascarar_texto("hola mundo") == "hola mundo"

    def test_codigos_cortos_no_se_enmascaran(self):
        """Períodos ("25V01") y porcentajes son legibles: menos de 7 dígitos seguidos."""
        texto = "periodo 25V01 con descuento del 25%"
        assert pii.enmascarar_texto(texto) == texto

    def test_secuencia_de_7_digitos_se_enmascara(self):
        assert pii.enmascarar_texto("id 1234567 confirmado") == "id ***4567 confirmado"

    def test_secuencia_larga_deja_solo_ultimos_4(self):
        assert pii.enmascarar_texto("celular 3001234567") == "celular ***4567"

    def test_correo_se_reemplaza_por_marcador_fijo(self):
        assert pii.enmascarar_texto("escribe a juan.perez@cun.edu.co") == "escribe a ***@***"

    def test_correo_con_digitos_no_queda_a_medias(self):
        """El correo se enmascara ENTERO por el regex de correo, no por el de dígitos."""
        resultado = pii.enmascarar_texto("contacto: juan123456@cun.edu.co")
        assert resultado == "contacto: ***@***"
        assert "123456" not in resultado

    def test_correo_y_digitos_combinados_en_el_mismo_texto(self):
        texto = "contacto 3001234567 o juan@cun.edu.co"
        assert pii.enmascarar_texto(texto) == "contacto ***4567 o ***@***"

    def test_acepta_valor_no_string(self):
        """El parámetro es `Any`: números u otros tipos se convierten con str()."""
        assert pii.enmascarar_texto(123456789) == "***6789"


# ── Tests de enmascarar_dict() ────────────────────────────────────────────────


class TestEnmascararDict:
    def test_dict_none_retorna_dict_vacio(self):
        assert pii.enmascarar_dict(None) == {}

    def test_dict_vacio_retorna_dict_vacio(self):
        assert pii.enmascarar_dict({}) == {}

    def test_clave_sensible_numerica_deja_ultimos_4(self):
        resultado = pii.enmascarar_dict({"identificationNumber": "1000786771"})
        assert resultado == {"identificationNumber": "***6771"}

    def test_clave_sensible_vacia_se_conserva(self):
        """Un valor vacío en una clave sensible dice "no se envió", no se toca."""
        resultado = pii.enmascarar_dict({"identificationNumber": ""})
        assert resultado == {"identificationNumber": ""}

    def test_clave_sensible_none_se_conserva(self):
        resultado = pii.enmascarar_dict({"nombre": None})
        assert resultado == {"nombre": None}

    def test_clave_sensible_con_correo(self):
        resultado = pii.enmascarar_dict({"email": "juan@cun.edu.co"})
        assert resultado == {"email": "***@***"}

    def test_clave_sensible_no_numerica_ni_correo_se_oculta_completa(self):
        resultado = pii.enmascarar_dict({"fullName": "Juan Perez"})
        assert resultado == {"fullName": "***"}

    def test_clave_legible_se_conserva_aunque_parezca_cedula(self):
        resultado = pii.enmascarar_dict({"orderNumber": "1000786771"})
        assert resultado == {"orderNumber": "1000786771"}

    def test_string_regular_pasa_por_enmascarar_texto(self):
        resultado = pii.enmascarar_dict({"detalle": "cel 3001234567"})
        assert resultado == {"detalle": "cel ***4567"}

    def test_valores_no_string_quedan_intactos(self):
        entrada = {"activo": True, "cantidad": 5, "items": [1, 2, 3]}
        assert pii.enmascarar_dict(entrada) == entrada

    def test_copia_no_muta_el_dict_original(self):
        original = {"nombre": "Juan Perez"}
        resultado = pii.enmascarar_dict(original)

        assert resultado is not original
        assert original == {"nombre": "Juan Perez"}

    def test_claves_sensibles_personalizadas(self):
        """Con un set de claves_sensibles propio, sólo esas se enmascaran por completo."""
        resultado = pii.enmascarar_dict(
            {"identificationNumber": "1234567890", "customId": "1234567"},
            claves_sensibles=frozenset({"customId"}),
        )

        # customId es sensible según el set custom: se enmascara como cédula.
        assert resultado["customId"] == "***4567"
        # identificationNumber ya no está en el set custom: pasa por enmascarar_texto.
        assert resultado["identificationNumber"] == "***7890"

    def test_claves_legibles_personalizadas(self):
        resultado = pii.enmascarar_dict(
            {"foo": "1234567"},
            claves_legibles=frozenset({"foo"}),
        )
        assert resultado == {"foo": "1234567"}
