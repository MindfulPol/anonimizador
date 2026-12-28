"""Copia anonimizada en PDF. Solo datos inventados."""
import os

import pymupdf
import pytest

from anonimizador import core, copia_pdf
from anonimizador.pipeline import Settings, anonimizar


def _nomina(path, escaneada=False):
    d = pymupdf.open()
    p = d.new_page()
    p.insert_text((40, 80), "Empresa: TALLERES EJEMPLO S.L.", fontsize=9)
    p.insert_text((320, 80), "CIF: B12345674", fontsize=9)
    p.insert_text((40, 95), "Trabajador: PEREZ GARCIA, LUCIA", fontsize=9)
    p.insert_text((320, 95), "DNI:12345678Z", fontsize=9)
    p.insert_text((40, 105), "Salario base", fontsize=9)       # línea pegada a la del nombre
    p.insert_text((300, 105), "1.250,00", fontsize=9)
    p.insert_text((40, 200), "Firmado por el trabajador MARTINEZ", fontsize=9)
    p.insert_text((40, 211), "LOPEZ, ANTONIO en Madrid", fontsize=9)
    p.insert_text((570, 700), "Inscrita en el R.M. CIF B12345674", fontsize=6, rotate=90)
    w = pymupdf.Widget(); w.field_name = "firma"; w.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    w.rect = pymupdf.Rect(40, 230, 300, 245); w.field_value = "PEREZ GARCIA, LUCIA"; p.add_widget(w)
    sello = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 30), False); sello.set_rect(sello.irect, (0, 0, 200))
    p.insert_image(pymupdf.Rect(40, 300, 160, 360), pixmap=sello)    # un "sello" de la empresa: es una imagen
    if escaneada:
        d.new_page()
    d.set_metadata({"author": "PEREZ GARCIA, LUCIA", "title": "Nomina LUCIA PEREZ"})
    d.save(path)


def _registro():
    reg = core.Registry()
    for s, t in [("PEREZ GARCIA, LUCIA", "PERSONA"), ("MARTINEZ LOPEZ, ANTONIO", "PERSONA"),
                 ("TALLERES EJEMPLO S.L.", "EMPRESA"), ("12345678Z", "DNI"), ("B12345674", "CIF")]:
        reg.add(s, t)
    reg.compile()
    return reg


def _texto(data):
    with pymupdf.open(stream=data, filetype='pdf') as d:
        return '\n'.join(pg.get_text() for pg in d), d.metadata, d.page_count


@pytest.fixture
def nomina(tmp_path):
    path = str(tmp_path / 'nomina.pdf')
    _nomina(path)
    return path


def test_spans_and_apply_agree():
    reg = _registro()
    t = 'Trabajador: PÉREZ GARCÍA, LUCÍA con DNI 12345678Z'
    out = reg.apply(t)
    assert out == 'Trabajador: [PERSONA_1] con DNI [DNI_1]'
    assert [t[s:e] for s, e, _ in reg.spans(t)] == ['PÉREZ GARCÍA, LUCÍA', '12345678Z']


def test_copy_replaces_data_and_keeps_the_rest(nomina):
    c = copia_pdf.crear_copia(nomina, _registro(), 'documento_01.txt')
    assert c.data, c.motivo
    text, meta, n = _texto(c.data)
    for real in ('PEREZ', 'GARCIA', 'MARTINEZ', 'LOPEZ', '12345678Z', 'B12345674', 'TALLERES'):
        assert real not in text
    for label in ('[PERSONA_1]', '[PERSONA_2]', '[DNI_1]', '[CIF_1]', '[EMPRESA_1]'):
        assert label in text
    assert 'Salario base' in text and '1.250,00' in text and 'en Madrid' in text   # lo de al lado sigue ahí
    assert not meta['author'] and not meta['title']
    assert n == 1


def test_form_fields_and_links_are_gone(nomina):
    c = copia_pdf.crear_copia(nomina, _registro(), 'documento_01.txt')
    with pymupdf.open(stream=c.data, filetype='pdf') as d:
        assert not list(d[0].widgets()) and not list(d[0].annots())


def test_scanned_page_becomes_a_grey_notice(tmp_path):
    path = str(tmp_path / 'n.pdf')
    _nomina(path, escaneada=True)
    c = copia_pdf.crear_copia(path, _registro(), 'documento_01.txt', paginas_escaneadas={1})
    text, _, n = _texto(c.data)
    assert n == 2 and 'Página 2: escaneada' in text and 'documento_01.txt' in text


def test_check_rejects_a_pdf_with_data_left(nomina):
    with open(nomina, 'rb') as f:
        problemas, _ = copia_pdf.comprobar(f.read(), _registro(), 1)
    assert problemas


def test_pipeline_writes_the_pdf_copy(tmp_path):
    src = str(tmp_path / 'nomina de lucia.pdf')
    _nomina(src)
    out = str(tmp_path / 'caso')
    r = anonimizar([src], out, Settings(use_gliner=False, use_llm=False))   # solo reglas: DNI y CIF
    assert r.docs[0].copia == 'documento_01.pdf'
    pdf = os.path.join(out, 'salida', 'documento_01.pdf')
    with open(pdf, 'rb') as f:
        text, _, _ = _texto(f.read())
    assert '12345678Z' not in text and '[DNI_1]' in text


def test_pictures_like_stamps_are_removed(nomina):
    c = copia_pdf.crear_copia(nomina, _registro(), 'documento_01.txt')
    assert c.data, c.motivo
    with pymupdf.open(stream=c.data, filetype='pdf') as d:
        assert not d[0].get_image_info()
        assert 'imagen quitada' in d[0].get_text()
    assert any('imágenes' in a for a in c.avisos)
