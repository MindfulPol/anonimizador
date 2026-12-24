"""Pruebas con datos inventados (nunca datos reales en el repositorio)."""
from anonimizador import core
from anonimizador.restore import restore

NOMINA = """EMPRESA: TALLERES EJEMPLO, S.L.   CIF: B12345674
Domicilio: CALLE INVENTADA 12, 3º B   49001 ZAMORA
TRABAJADOR: PEREZ GARCIA, LUCIA      DNI: 12345678Z
Nº AFILIACIÓN S.S.: 49 1234567890     Tel: 600 123 456
IBAN ES91 2100 0418 4502 0005 1332
Email: lucia.perez@correo.es
SALARIO BASE ......... 1.234,56      Fecha: 31/10/2025
"""
REGISTRO = """Registro de jornada de Lucía Pérez García, NIE del compañero X1234567L.
Firma el encargado: Don Mario Ruiz Soto."""


def build(texts, extra=()):
    reg = core.Registry()
    for t in texts:
        for s, typ in core.detect_regex(t):
            reg.add(s, typ)
    for s, typ in extra:          # lo que aportarían GLiNER y el LLM
        reg.add(s, typ)
    reg.compile()
    return reg


def test_ids_are_removed_and_amounts_kept():
    reg = build([NOMINA])
    out = reg.apply(NOMINA)
    for secret in ['12345678Z', 'B12345674', '1234567890', '600 123 456', 'ES91', '49001', 'lucia.perez@correo.es']:
        assert secret not in out, secret
    assert '1.234,56' in out and '31/10/2025' in out


def test_email_without_digits_is_removed():
    t = 'Contacto: maria.lopez@correo.es'
    assert 'maria.lopez' not in build([t]).apply(t)


def test_same_person_same_tag_across_documents_and_name_orders():
    reg = build([NOMINA, REGISTRO], extra=[('PEREZ GARCIA, LUCIA', 'PERSONA'), ('Mario Ruiz Soto', 'PERSONA'),
                                           ('TALLERES EJEMPLO, S.L.', 'EMPRESA')])
    a, b = reg.apply(NOMINA), reg.apply(REGISTRO)
    assert 'LUCIA' not in a.upper() and 'Lucía' not in b and 'Pérez' not in b
    tag = next(ph for ph, s in reg.surfaces.items() if 'PEREZ GARCIA, LUCIA' in s)
    assert tag in a and tag in b                     # "APELLIDOS, NOMBRE" y "Nombre Apellidos" -> misma etiqueta
    assert 'Ruiz' not in b and 'TALLERES' not in a
    assert 'X1234567L' not in b


def test_public_bodies_are_not_people():
    reg = core.Registry()
    reg.add('AGENCIA TRIBUTARIA', 'PERSONA')
    reg.add('TESORERIA GENERAL DE LA SEGURIDAD SOCIAL', 'EMPRESA')
    assert not reg.surfaces


def test_restore_puts_real_names_back():
    mapping = {'[PERSONA_1]': ['PEREZ GARCIA, LUCIA', 'Lucía Pérez García'], '[DNI_1]': ['12345678Z']}
    out = restore('[PERSONA_1] (DNI [DNI_1]) trabajó horas extra. [PERSONA_9] no existe.', mapping)
    assert 'Lucía Pérez García' in out and '12345678Z' in out and '[PERSONA_9]' in out


def test_llm_json_salvage():
    broken = '{"entidades": [{"texto": "PEREZ GARCIA, LUCIA", "tipo": "PERSONA"}, {"texto": "TALL'
    assert core.parse_json_list(broken) == [{'texto': 'PEREZ GARCIA, LUCIA', 'tipo': 'PERSONA'}]


def test_non_breaking_spaces_from_pdf_tables():
    from anonimizador.pipeline import normalize
    t = normalize('NAF\xa049\xa01234567890\xa0\xa0TRABAJADOR')
    reg = build([t])
    assert '1234567890' not in reg.apply(t)
