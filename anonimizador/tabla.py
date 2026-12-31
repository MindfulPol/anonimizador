"""Tabla de equivalencias en Excel: hoja "Etiquetas" y hoja "AVISOS". Contiene datos reales: va en privado/."""
import datetime

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


def _hoja(ws, cabecera, filas, anchos):
    ws.append(cabecera)
    for f in filas:
        ws.append(list(f))
    for fila in ws.iter_rows():
        for c in fila:
            c.alignment = Alignment(vertical='top', wrap_text=True)
            c.data_type = 's' if c.value is not None else c.data_type      # "=..." o "0012": siempre texto, tal cual
            c.number_format = '@'
    for c in ws[1]:
        c.font = Font(bold=True); c.fill = PatternFill('solid', fgColor='D9E6E1')
    for i, a in enumerate(anchos, 1):
        ws.column_dimensions[get_column_letter(i)].width = a
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = ws.dimensions


def guardar(path, caso):
    wb = openpyxl.Workbook()
    ws = wb.active; ws.title = 'Etiquetas'
    _hoja(ws, ['ETIQUETA', 'EQUIVALENCIA', 'TIPO DE DATO', 'TITULAR', 'OBSERVACIONES'],
          [(f.etiqueta, f.equivalencia, f.tipo, f.titular, f.observaciones or None) for f in caso.filas + caso.sueltos], [36, 52, 22, 30, 34])
    _hoja(wb.create_sheet('AVISOS'), ['ETIQUETA', 'AVISO', 'DÓNDE'], caso.avisos or [('', 'Sin avisos', '')], [36, 70, 60])
    wb.properties.creator = ''; wb.properties.lastModifiedBy = ''
    wb.properties.created = wb.properties.modified = datetime.datetime(2000, 1, 1)
    wb.save(path)
