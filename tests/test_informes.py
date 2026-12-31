"""Informes y actas de la Inspección. Solo datos inventados; los modelos se sustituyen por listas fijas."""
import io, json, os, zipfile

import docx
import openpyxl
import pymupdf
import pytest

from anonimizador import informe_pdf, informes, pipeline, tabla, word
from anonimizador.pipeline import Settings, anonimizar
from anonimizador.restore import restore


def caso(*textos, personas=(), empresas=(), direcciones=(), lugares=()):
    c = informes.Caso(textos)
    c.candidatos['PERSONA'] |= set(personas); c.candidatos['EMPRESA'] |= set(empresas)
    c.candidatos['DIRECCION'] |= set(direcciones); c.candidatos['LUGAR'] |= set(lugares)
    c.resolver()
    return c, [informes.aplicar(t, tr) for t, tr in zip(c.textos, c.tramos)]


def tabla_de(c):
    return {f.etiqueta: f.equivalencia for f in c.filas}


# ---------------------------------------------------------------- reglas
def test_ejemplo_completo_de_las_instrucciones():
    t = ('José Pérez Gil (DNI: 00000000T) y su hijo José Pérez Gil, ambos con domicilio en C/ Mayor 5, Villainventada, trabajan para '
         'Bar Ejemplo, S.L., con centros en C/ Sol 1 y C/ Luna 2, desde el 03/02/2025.')
    c, (out,) = caso(t, personas=['José Pérez Gil'], empresas=['Bar Ejemplo, S.L.'])
    assert out == ('(TRABAJADOR_1) (DNI TRABAJADOR_1) y su hijo (TRABAJADOR_2), ambos con domicilio en (DIRECCION TRABAJADOR_1_Y_2), trabajan para '
                   '(EMPRESA_1), con centros en (DIRECCION EMPRESA_1A) y (DIRECCION EMPRESA_1B), desde el 03/02/2025.')
    eq = tabla_de(c)
    assert eq['(DNI TRABAJADOR_1)'] == '(DNI: 00000000T)' and eq['(EMPRESA_1)'] == 'BAR EJEMPLO, S.L.'
    # deshacer el cambio recupera el original (la empresa va en mayúsculas en la tabla)
    assert restore(out, {k: [v] for k, v in eq.items()}).upper() == t.upper()


def test_erratas_misma_persona_y_aviso():
    t = 'El trabajador José Antonio Pérez Gil (DNI: 12345678Z) cobra. JOSE ANTONIO PERES GIL (DNI: 12345679Z), figura en alta. El Sr. Pérez firma.'
    c, (out,) = caso(t, personas=['José Antonio Pérez Gil'])       # ningún modelo ha señalado la errata
    assert out == 'El trabajador (TRABAJADOR_1) (DNI TRABAJADOR_1) cobra. (TRABAJADOR_1) (DNI TRABAJADOR_1), figura en alta. El Sr. (TRABAJADOR_1) firma.'
    avisos = ' '.join(a for _, a, _ in c.avisos)
    assert 'errata' in avisos and 'cifra o letra distinta' in avisos
    assert tabla_de(c)['(TRABAJADOR_1)'] == 'José Antonio Pérez Gil'


def test_nombres_parecidos_pero_distintos():
    assert informes.comparar_nombres(['ANTONIO', 'GIL', 'PAZ'], ['ANTONIA', 'GIL', 'PAZ']) is None
    assert informes.comparar_nombres(['ANA', 'GIL', 'PAZ'], ['GIL', 'PAZ', 'ANA']) == 'igual'


def test_mismo_nombre_con_dni_distinto():
    t = ('La trabajadora Ana Gil Paz (DNI 11111111H) cobra más que la trabajadora Ana Gil Paz (DNI 98765432M). Ana Gil Paz no firma.')
    _, (out,) = caso(t, personas=['Ana Gil Paz'])
    assert '(TRABAJADOR_1) (DNI TRABAJADOR_1)' in out and '(TRABAJADOR_2) (DNI TRABAJADOR_2)' in out
    assert '[COMPROBAR: TRABAJADOR_1 O TRABAJADOR_2] no firma' in out


def test_domicilios():
    t = ('La empresa TALLERES EJEMPLO S.L., con domicilio social en Avda. de la Constitución nº 7, 2º B, 49001 Zamora, y centro de trabajo en C/ Mayor 5. '
         'El centro de trabajo de Calle Mayor, 5 estaba cerrado.')
    c, (out,) = caso(t)
    assert out == ('La empresa (EMPRESA_1), con domicilio social en (DIRECCION EMPRESA_1A), y centro de trabajo en (DIRECCION EMPRESA_1B). '
                   'El centro de trabajo de (DIRECCION EMPRESA_1B) estaba cerrado.')


def test_actas_ordenes_y_cuentas():
    t = ('La empresa TALLERES EJEMPLO S.L. con CIF: B12345674 y CCC: 49123456789. OS 49/0000001/25. Acta de Liquidación 492025008000001 y acta de infracción '
         'I492025000000002. También el acta 492025000000003. Pago en la cuenta ES91 2100 0418 4502 0005 1332.')
    c, (out,) = caso(t)
    assert out == ('La empresa (EMPRESA_1) con CIF: (CIF EMPRESA_1) y CCC: (CCC EMPRESA_1). (OS_1). Acta de Liquidación (ACTA LIQUIDACION_1) y acta de infracción '
                   '(ACTA INFRACCION_1). También el acta (ACTA_1). Pago en la cuenta.')
    assert any(e == '(ACTA_1)' for e, *_ in c.avisos)


def test_datos_de_la_inspeccion_se_borran():
    t = ('Remita los registros a la dirección de correo electrónico ana.inspectora@mites.gob.es.\nAcuda a las oficinas de esta Inspección, sitas en Plaza de España 3, '
         'teléfono 980 11 22 33.')
    c, (out,) = caso(t)
    assert out.startswith('Remita los registros a la dirección de correo electrónico.')
    assert 'España' not in out and '980' not in out and not c.filas


def test_firma_y_validacion():
    t = ('CONCLUSIÓN:\nLo que se informa.\nZamora, a 3 de marzo de 2025\nLA SUBINSPECTORA DE EMPLEO Y SEGURIDAD SOCIAL\nPágina 2\nFdo.: ELENA PRADO VIDAL\n'
         '(documento firmado electrónicamente)\nCSV: ABCD1234EFGH5678\nDirección de validación: https://sede.example.es\nFirmante: ELENA PRADO VIDAL Fecha: 03/03/2025')
    c, (out,) = caso('FECHA: 03/03/2025\nLa subinspectora Elena Prado Vidal informa.\n' + t, personas=['Elena Prado Vidal'])
    assert [x for x in out.split('\n') if x.strip()] == ['FECHA: 03/03/2025', 'La subinspectora informa.', 'CONCLUSIÓN:', 'Lo que se informa.', 'Página 2']


def test_varios_documentos_mismas_etiquetas():
    a = 'El trabajador Luis Ros Mas (DNI 11111111H) trabaja en BAR UNO S.L.'
    b = 'La empresa BAR DOS S.L. contrata a Luis Ros Mas. Y BAR UNO S.L. también.'
    _, (x, y) = caso(a, b, personas=['Luis Ros Mas'])
    assert x == 'El trabajador (TRABAJADOR_1) (DNI TRABAJADOR_1) trabaja en (EMPRESA_1)'
    assert y == 'La empresa (EMPRESA_2) contrata a (TRABAJADOR_1). Y (EMPRESA_1) también.'


def test_persona_y_empresa_seguidas():
    _, (out,) = caso('Comparecen la trabajadora Ana Gil Paz y BAR UNO S.L. en la visita.', personas=['Ana Gil Paz'])
    assert out == 'Comparecen la trabajadora (TRABAJADOR_1) y (EMPRESA_1) en la visita.'


def test_dato_sin_titular():
    c, (out,) = caso('Llamar al teléfono 600 11 22 33.')
    assert out == 'Llamar al teléfono [DATO SIN TITULAR].' and c.sueltos


def test_municipios():
    _, (out,) = caso('La empresa tiene actividad en Zamora. Viajó de Zamora a Toro. Según el Tribunal Superior de Justicia de Madrid, procede.', lugares=['Toro'])
    assert out == ('La empresa tiene actividad. Viajó de (MUNICIPIO_1) a (MUNICIPIO_2). Según el Tribunal Superior de Justicia de Madrid, procede.')


def test_la_comprobacion_detecta_lo_que_queda():
    t = 'El trabajador Luis Ros Mas (DNI 11111111H) vive en C/ Mayor 5.'
    c, (out,) = caso(t, personas=['Luis Ros Mas'])
    assert c.restos(out) == ([], [])
    seguros, dudas = c.restos(t)
    assert len(seguros) >= 2 and dudas


def test_reconoce_un_informe():
    assert informes.es_informe('INFORME INTERNO\nLa Subinspectora que suscribe\nHECHOS COMPROBADOS:')
    assert not informes.es_informe('NÓMINA marzo\nEmpresa: X S.L.\nSeguridad Social 30,00\nTotal devengado 1.200,00')


# ---- fallos vistos al pasar un informe inventado por la aplicación con los modelos de verdad
def test_domicilio_de_trabajadores_tras_la_cabecera_no_se_borra():
    t = ('La Subinspectora que suscribe informa:\nHECHOS COMPROBADOS:\nJosé Pérez Gil (DNI: 00000000T) y su hijo José Pérez Gil, ambos con domicilio en '
         'C/ Mayor 5, Villainventada, trabajan para Bar Ejemplo, S.L.')
    _, (out,) = caso(t, personas=['José Pérez Gil'], lugares=['Villainventada'])
    assert 'ambos con domicilio en (DIRECCION TRABAJADOR_1_Y_2), trabajan' in out


def test_domicilio_al_final_de_un_parrafo_no_se_come_el_siguiente():
    _, (out,) = caso('La empresa BAR UNO S.L. tiene su centro de trabajo en Calle Luna, 12.\nAtiende la visita el encargado.')
    assert out == 'La empresa (EMPRESA_1) tiene su centro de trabajo en (DIRECCION EMPRESA_1).\nAtiende la visita el encargado.'


def test_centro_de_trabajo_y_gestoria_en_el_mismo_parrafo():
    t = ('La empresa BAR UNO S.L. tiene centro de trabajo en C/ Mayor 5. La gestoría de la empresa, Asesores Dos S.L.P., escribe desde '
         'laboral@asesoresdos.es. El centro de trabajo de Calle Mayor, 5 estaba cerrado.')
    _, (out,) = caso(t)
    assert out.count('(DIRECCION EMPRESA_1)') == 2 and '(CORREO ASESORIA_1)' in out


def test_datos_partidos_entre_dos_lineas():
    t = 'La empresa BAR UNO S.L. (en adelante, LA\nPARRILLA), con CIF B12345674, paga en la cuenta ES91 2100 0418\n4502 0005 1332. LA PARRILLA abre.'
    c, (out,) = caso(t)
    assert out == 'La empresa (EMPRESA_1) (en adelante, (EMPRESA_1)), con CIF (CIF EMPRESA_1), paga en la cuenta. (EMPRESA_1) abre.'
    assert any('bancaria' in x for x in c.restos('cuenta ES91 2100 0418\n4502 0005 1332')[0])


def test_apellido_en_otra_linea_de_la_celda():
    t = 'El trabajador José Pérez Gil cobra.\nJosé Pérez   40 horas   15/01/2024\nGil\nLucía   20 horas'
    c, (out,) = caso(t, personas=['José Pérez Gil'])
    assert 'Gil' not in out and '(TRABAJADOR_1)   40 horas' in out
    assert c.restos('(TRABAJADOR_1)   40 horas\nGil')[1]


def test_sindicato_no_es_empresa(monkeypatch):
    monkeypatch.setattr(informes, '_preguntar', lambda m, p, **k: {'borrar': ['está afiliada a CCOO']} if 'afiliación' in p else {})
    c = informes.Caso(['La trabajadora Ana Gil Paz está afiliada a CCOO y se encuentra de baja.'])
    c.candidatos['PERSONA'].add('Ana Gil Paz'); c.candidatos['EMPRESA'].add('CCOO'); c.resolver('x')
    assert informes.aplicar(c.textos[0], c.tramos[0]) == 'La trabajadora (TRABAJADOR_1) se encuentra de baja.' and not c.empresas


def test_expediente_y_registro_conservan_la_palabra():
    _, (out,) = caso('Consta el registro de entrada 2025000123456 y el expediente 1234/2025.')
    assert out == 'Consta el registro de entrada y el expediente.'


def test_posible_misma_persona_y_dato_sin_titular():
    t = ('El trabajador Tomás Herrero Blasco cobra. El trabajador Tomas Herreros Blascos figura de alta. Se facilita el teléfono 611 22 33 44.')
    _, (out,) = caso(t, personas=['Tomás Herrero Blasco', 'Tomas Herreros Blascos'])
    assert '(TRABAJADOR_1) cobra' in out and '(TRABAJADOR_2) [COMPROBAR: POSIBLE MISMA PERSONA] figura' in out and 'teléfono [DATO SIN TITULAR]' in out


def test_papel_que_el_texto_no_dice(monkeypatch):
    monkeypatch.setattr(informes, '_preguntar', lambda *a, **k: {'respuestas': [{'n': 1, 'opcion': 'TESTIGO'}]})
    c = informes.Caso(['Declara un testigo. Se entrevista a Pablo Marcos Rivas.']); c.candidatos['PERSONA'].add('Pablo Marcos Rivas'); c.resolver('x')
    assert '(PERSONA_1)' in informes.aplicar(c.textos[0], c.tramos[0])


def test_observaciones_de_la_tabla():
    t = ('N/REF: 49/0000001/25\nSe asigna la Orden de Servicio 49/0000001/25 relativa a BAR UNO S.L. con centro de trabajo en C/ Mayor 5.\n'
         'La visita es atendida por Luis Ros Mas (DNI: 11111111H), quien dice ser el encargado.\nConstan como antecedentes de BAR UNO S.L. las actuaciones de la OS 49/0000002/22. '
         'En ella se extendió el Acta de Liquidación 492022008000001.\nLos afectados por dicha actuación fueron Luis Ros Mas y Ana Gil Paz.\n'
         'El seguro médico SALUD INVENTADA S.A. no se declara.')
    c, _ = caso(t, personas=['Luis Ros Mas', 'Ana Gil Paz'])
    o = {f.etiqueta: f.observaciones for f in c.filas}
    assert o == {'(OS_1)': 'Actuación actual', '(OS_2)': 'Antecedente', '(ACTA LIQUIDACION_1)': 'Extendida en OS_2', '(EMPRESA_1)': o['(EMPRESA_1)'],
                 '(DIRECCION EMPRESA_1)': 'Centro de trabajo', '(EMPRESA_2)': 'Seguro médico', '(TRABAJADOR_1)': 'Encargado; atiende la visita',
                 '(DNI TRABAJADOR_1)': '', o and next(k for k in o if o[k].startswith('Solo')): 'Solo consta en ACTA LIQUIDACION_1'}


def test_observaciones_vacias_si_el_texto_no_lo_dice():
    c, _ = caso('El trabajador Luis Ros Mas (DNI 11111111H) vive en C/ Mayor 5. OS 49/0000001/25.', personas=['Luis Ros Mas'])
    assert not any(f.observaciones for f in c.filas)


# ---------------------------------------------------------------- Word
CUERPO = ['INFORME INTERNO', 'La Subinspectora que suscribe informa:', 'HECHOS COMPROBADOS:']
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


@pytest.fixture
def informe_word(tmp_path):
    from docx.oxml import parse_xml
    d = docx.Document()
    d.core_properties.author = 'ELENA PRADO VIDAL'; d.core_properties.title = 'Informe BAR UNO'
    d.sections[0].header.paragraphs[0].text = 'INSPECCIÓN PROVINCIAL DE ZAMORA'
    d.sections[0].footer.paragraphs[0].text = 'CSV: ABCD1234EFGH5678'
    for x in CUERPO:
        d.add_paragraph(x)
    p = d.add_paragraph('El trabajador ')
    p.add_run('Luis Ros').bold = True                               # el nombre, partido en dos formatos
    p.add_run(' Mas').italic = True
    p.add_run(' (DNI: 11111111H) trabaja en BAR UNO S.L.')
    p._p.append(parse_xml(f'<w:del {W} w:id="1" w:author="ELENA PRADO"><w:r><w:delText>Pedro Oculto Paz</w:delText></w:r></w:del>'))
    p._p.append(parse_xml(f'<w:ins {W} w:id="2" w:author="ELENA PRADO"><w:r><w:t xml:space="preserve"> desde 2024.</w:t></w:r></w:ins>'))
    t = d.add_table(rows=1, cols=2); t.cell(0, 0).text = 'N/REF:'; t.cell(0, 1).text = '49/0000001/25'
    d.add_paragraph('Lo que se informa.')
    d.add_page_break()
    d.add_paragraph('LA SUBINSPECTORA DE EMPLEO Y SEGURIDAD SOCIAL'); d.add_paragraph('Fdo.: Elena Prado Vidal')
    ruta = str(tmp_path / 'informe bar uno.docx'); d.save(ruta)
    return ruta


def _con_modelos(monkeypatch, personas):
    monkeypatch.setattr(informes.Caso, 'detectar', lambda self, **k: self.candidatos['PERSONA'].update(personas))


def test_word_completo(informe_word, tmp_path, monkeypatch):
    _con_modelos(monkeypatch, ['Luis Ros Mas'])
    out = str(tmp_path / 'caso')
    r = anonimizar([informe_word], out, Settings(modo='informes'))
    assert r.docs[0].copia == 'documento_01.docx', r.warnings
    data = open(os.path.join(out, 'salida', 'documento_01.docx'), 'rb').read()
    todo = word.texto_total(data).upper()
    for x in ('LUIS', 'ROS', '11111111H', 'BAR UNO', 'ELENA', 'PRADO', 'OCULTO', 'ZAMORA', 'ABCD1234', '49/0000001/25', 'FDO', 'SUBINSPECTORA DE EMPLEO'):
        assert x not in todo, x
    d = docx.Document(io.BytesIO(data))
    p = next(p for p in d.paragraphs if 'TRABAJADOR_1' in p.text)
    assert p.text == 'El trabajador (TRABAJADOR_1) (DNI TRABAJADOR_1) trabaja en (EMPRESA_1) desde 2024.'
    assert next(x for x in p.runs if 'TRABAJADOR_1' in x.text).bold       # conserva el formato
    assert d.tables[0].cell(0, 1).text == '(OS_1)'
    assert d.paragraphs[-1].text == 'Lo que se informa.'                   # la página de la firma desaparece
    # la tabla va en privado/, nunca en salida/
    assert not any(f.endswith('.xlsx') for f in os.listdir(os.path.join(out, 'salida')))
    wb = openpyxl.load_workbook(os.path.join(out, 'privado', pipeline.TABLA_XLSX))
    assert wb.sheetnames == ['Etiquetas', 'AVISOS']
    filas = list(wb['Etiquetas'].iter_rows(values_only=True))
    assert filas[0] == ('ETIQUETA', 'EQUIVALENCIA', 'TIPO DE DATO', 'TITULAR', 'OBSERVACIONES')
    assert ('(DNI TRABAJADOR_1)', '(DNI: 11111111H)', 'DNI/NIE', 'TRABAJADOR_1', None) in filas


def test_otros_documentos_se_avisan_y_no_se_tocan(tmp_path, monkeypatch):
    _con_modelos(monkeypatch, [])
    d = docx.Document(); d.add_paragraph('NÓMINA de Luis Ros Mas, total 1.200,00'); ruta = str(tmp_path / 'n.docx'); d.save(ruta)
    out = str(tmp_path / 'caso')
    r = anonimizar([ruta], out, Settings(modo='informes'))
    assert not r.docs and 'NO se ha anonimizado' in r.warnings[0]
    assert os.listdir(os.path.join(out, 'salida')) == ['REVISAR.txt']


# ---------------------------------------------------------------- PDF
@pytest.fixture
def informe_en_pdf(tmp_path):
    d = pymupdf.open()
    lineas = ['INFORME INTERNO', 'La Subinspectora que suscribe, conforme a lo establecido en la norma, informa:', 'HECHOS COMPROBADOS:',
              'PRIMERO. - Atiende la visita en el centro de trabajo de la empresa BAR UNO S.L. el trabajador Luis',
              'Ros Mas con DNI: 11111111H, quien dice ser el encargado y que esa noche no hay nadie más allí.',
              'Lo que se informa.']
    for n in range(2):
        p = d.new_page()
        p.insert_text((60, 40), 'INSPECCIÓN PROVINCIAL', fontsize=7); p.insert_text((60, 48), 'DE TRABAJO DE ZAMORA', fontsize=7)
        p.insert_text((60, 815), 'Tfno.: 980 11 22 33', fontsize=7); p.insert_text((290, 815), f'Página {n + 1}', fontsize=7)
        p.insert_text((20, 600), 'CSV: ABCD1234EFGH5678 Firmante ELENA PRADO', fontsize=6, rotate=90)
        if n == 0:
            for k, x in enumerate(lineas):
                p.insert_text((60, 160 + 18 * k), x, fontsize=11)
        else:
            p.insert_text((250, 200), 'Fdo.: ELENA PRADO VIDAL', fontsize=11)
    d.set_metadata({'author': 'ELENA PRADO'})
    ruta = str(tmp_path / 'informe.pdf'); d.save(ruta)
    return ruta


def test_pdf_completo(informe_en_pdf, tmp_path, monkeypatch):
    _con_modelos(monkeypatch, ['Luis Ros Mas'])
    out = str(tmp_path / 'caso')
    r = anonimizar([informe_en_pdf], out, Settings(modo='informes'))
    assert r.docs[0].copia == 'documento_01.pdf', r.warnings
    data = open(os.path.join(out, 'salida', 'documento_01.pdf'), 'rb').read()
    todo = informe_pdf.texto_total(data)
    for x in ('Luis', 'Ros', '11111111H', 'BAR UNO', 'ELENA', 'ZAMORA', 'CSV', '980', 'Fdo', 'INSPECCIÓN PROVINCIAL'):
        assert x not in todo, x
    with pymupdf.open(stream=data, filetype='pdf') as d:
        assert d.page_count == 1                                          # la segunda página solo tenía la firma
        t = ' '.join(d[0].get_text().split())
        assert ('PRIMERO. - Atiende la visita en el centro de trabajo de la empresa (EMPRESA_1) el trabajador (TRABAJADOR_1) con (DNI TRABAJADOR_1), '
                'quien dice ser el encargado') in t
        assert max(w[2] for w in d[0].get_text('words')) < 595
    mapa = json.load(open(os.path.join(out, 'privado', 'tabla_etiquetas.json')))
    assert mapa['(TRABAJADOR_1)'] == ['Luis Ros Mas']


def test_si_queda_un_dato_no_se_entrega(informe_en_pdf, tmp_path, monkeypatch):
    _con_modelos(monkeypatch, ['Luis Ros Mas'])
    monkeypatch.setattr(informe_pdf.InformePDF, 'aplicar', lambda self, tr: (open(informe_en_pdf, 'rb').read(), []))
    out = str(tmp_path / 'caso')
    r = anonimizar([informe_en_pdf], out, Settings(modo='informes'))
    assert r.docs[0].copia is None and 'documento_01.pdf' not in os.listdir(os.path.join(out, 'salida'))
    assert 'NO está terminado' in open(os.path.join(out, 'salida', 'REVISAR.txt'), encoding='utf-8').read()
