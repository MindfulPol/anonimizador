"""Rellena el modelo oficial de nómina del BOE (Orden ESS/2098/2014, págs. 2-3) con datos INVENTADOS.

Todos los datos (empresa, trabajador, DNI, CIF, cuentas, importes) son inventados. El modelo es del BOE,
que se puede reutilizar libremente:

    curl -o BOE-A-2014-11637.pdf https://www.boe.es/boe/dias/2014/11/11/pdfs/BOE-A-2014-11637.pdf
    uv run python tools/nomina_ejemplo_boe.py BOE-A-2014-11637.pdf "Nomina marzo 2024 SANCHEZ.pdf"
    uv run anonimizador anonimizar "Nomina marzo 2024 SANCHEZ.pdf"

Es la nómina de las imágenes de docs/img/.
"""
import sys
import pymupdf

src, dst = sys.argv[1], sys.argv[2]
boe = pymupdf.open(src)
doc = pymupdf.open()
doc.insert_pdf(boe, from_page=1, to_page=2)
p1, p2 = doc[0], doc[1]

# Quitar la cabecera del BOE (logos, "BOLETÍN OFICIAL...") y el código cve del margen: queda la nómina sola.
for p in (p1, p2):
    p.add_redact_annot(pymupdf.Rect(0, 0, p.rect.width, 92), fill=(1, 1, 1))
    p.add_redact_annot(pymupdf.Rect(556, 690, 580, 790), fill=(1, 1, 1))
# Las líneas de puntos del periodo y de la fecha se sustituyen por los valores.
PUNTOS = {'........', '.......................', '.......................de', '20…..',
          '.............', '....................................', '20......'}
for w in p1.get_text('words'):
    if (215 < w[1] < 232 or 705 < w[1] < 720) and w[4] in PUNTOS:
        r = pymupdf.Rect(w[:4]); r.x0 += .5; r.x1 -= .5; r.y0 += 2; r.y1 -= 2
        p1.add_redact_annot(r, fill=(1, 1, 1))
for p in (p1, p2):
    p.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE)

TINTA = (0, 0, .4)


def t(p, x, y, s, size=8.5, right=False, font='cour'):
    if right:
        x -= pymupdf.get_text_length(s, fontname=font, fontsize=size)
    p.insert_text((x, y), s, fontsize=size, fontname=font, color=TINTA)


# ---------- página 1 ----------
t(p1, 106, 163.5, 'CONSTRUCCIONES RIBERA DEL TAJO, S.L.', 7.5)
t(p1, 106, 173.5, 'C/ DE LOS ALAMOS 14, 2º B, 28300 ARANJUEZ', 6.5)
t(p1, 84, 184, 'B87654321', 7.5)
t(p1, 89, 194.5, '28 1122334455', 7.5)
t(p1, 369, 158.5, 'SANCHEZ MORENO, JAVIER', 7.5)
t(p1, 340, 168.5, '50123456W', 7.5)
t(p1, 435, 179, '28 9876543210', 7.5)
t(p1, 397, 189.5, 'OFICIAL 1ª ALBAÑIL', 7.5)
t(p1, 407, 199.5, '08', 7.5)
# periodo y días
t(p1, 171, 227, '01'); t(p1, 206, 227, 'marzo'); t(p1, 276, 227, '31'); t(p1, 311, 227, 'marzo de')
t(p1, 378, 227, '2024'); t(p1, 512, 227, '30')

IMP, TOT = 438, 532      # bordes derechos de las columnas IMPORTE y TOTALES
filas_devengo = [
    (269.5, None, '1.353,60'),
    (295, 'PLUS CONVENIO', '120,00'),
    (308, 'PLUS ASISTENCIA', '60,00'),
    (334, None, '174,00'),
    (361, None, '225,60'),
    (492, 'PLUS TRANSPORTE', '93,00'),
]
for y, concepto, imp in filas_devengo:
    if concepto:
        t(p1, 80, y, concepto)
    t(p1, IMP, y, imp, right=True)
t(p1, TOT, 505, '2.026,20', right=True)
filas_deduc = [
    (558, '4,70', '82,68'),
    (571, '1,55', '29,96'),
    (584, '0,10', '1,93'),
    (597, '4,70', '8,18'),
]
for y, tipo, imp in filas_deduc:
    t(p1, 305, y, tipo)
    t(p1, IMP, y, imp, right=True)
t(p1, IMP, 611, '122,75', right=True); t(p1, TOT, 611, '122,75', right=True)
t(p1, 305, 624, '11,00'); t(p1, IMP, 624, '222,88', right=True)
t(p1, TOT, 676, '345,63', right=True)
t(p1, TOT, 703, '1.680,57', right=True, size=9.5, font='cobo')
# lugar y fecha
t(p1, 390, 716, 'Aranjuez, a 31', right=True); t(p1, 410, 716, 'marzo'); t(p1, 510, 716, '2024')

# sello de la empresa (una imagen, como en las nóminas de verdad)
sello = pymupdf.open()
sp = sello.new_page(width=200, height=70)
sp.draw_rect(sp.rect + (3, 3, -3, -3), color=(.1, .2, .7), width=3)
sp.insert_text((14, 30), 'CONSTRUCCIONES RIBERA', fontsize=13, fontname='helv', color=(.1, .2, .7))
sp.insert_text((14, 52), 'DEL TAJO S.L.  B87654321', fontsize=13, fontname='helv', color=(.1, .2, .7))
png = sp.get_pixmap(dpi=150).tobytes('png')
p1.insert_image(pymupdf.Rect(80, 735, 230, 788), stream=png)
# firma del trabajador, a mano (trazo vectorial)
sh = p1.new_shape()
sh.draw_bezier((420, 770), (440, 740), (455, 790), (475, 755))
sh.draw_bezier((475, 755), (490, 735), (500, 785), (520, 760))
sh.finish(color=TINTA, width=1.1, closePath=False)
sh.commit()
# texto del registro mercantil en el margen, girado (como suelen llevarlo)
p1.insert_text((30, 700), 'Inscrita en el Registro Mercantil de Madrid, Tomo 31.234, Folio 56, Hoja M-561234. '
               'CONSTRUCCIONES RIBERA DEL TAJO, S.L. - CIF B87654321',
               fontsize=5.5, fontname='helv', rotate=90, color=(.3, .3, .3))

# ---------- página 2: bases de cotización ----------
B, TI, AP = 372, 400, 535
t(p2, 265, 205, '1.533,60', right=True)
t(p2, 265, 226, '225,60', right=True)
t(p2, B, 236, '1.759,20', right=True); t(p2, TI, 236, '23,60'); t(p2, AP, 236, '415,17', right=True)
t(p2, B, 268, '1.933,20', right=True)
for y, tipo, ap in [(249, '1,50', '29,00'), (262, '5,50', '106,33'), (276, '0,60', '11,60'), (289, '0,20', '3,87')]:
    t(p2, TI, y, tipo); t(p2, AP, y, ap, right=True)
t(p2, B, 300, '174,00', right=True); t(p2, TI, 300, '23,60'); t(p2, AP, 306, '41,06', right=True)
t(p2, B, 317, '2.026,20', right=True)

doc.set_metadata({'title': 'Nomina marzo 2024 - SANCHEZ MORENO, JAVIER', 'author': 'CONSTRUCCIONES RIBERA DEL TAJO, S.L.',
                  'creator': 'Programa de nominas', 'producer': 'Modelo oficial Orden ESS/2098/2014'})
doc.save(dst, garbage=4, deflate=True)
print('ok', dst)
