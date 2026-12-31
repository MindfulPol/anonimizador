"""Informes en Word: leer el texto y escribir las etiquetas en su sitio, conservando el formato.

Se trabaja sobre los párrafos del propio documento (texto, tablas y cuadros de texto): cada tramo se cambia dentro
de los trozos de formato que ya había. Los .doc antiguos se convierten antes a .docx.
"""
import datetime, io, os, re, shutil, subprocess, sys, tempfile, zipfile

import docx
from docx.oxml.ns import qn
from lxml import etree

from .core import fold
from .informes import es_pagina

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
MC = '{http://schemas.openxmlformats.org/markup-compatibility/2006}'
VML = '{urn:schemas-microsoft-com:vml}'
A = '{http://schemas.openxmlformats.org/drawingml/2006/main}'
_CAMPOS_OK = re.compile(r'^\s*(?:PAGE|NUMPAGES|SECTIONPAGES|SEQ|REF|PAGEREF|TOC|NOTEREF|LISTNUM|=)\b', re.I)


# ================================================================ .doc -> .docx
def a_docx(path):
    """Convierte un .doc. Devuelve (ruta del .docx, aviso). Word si está instalado (Windows), LibreOffice o textutil (Mac)."""
    tmp = tempfile.mkdtemp(prefix='anon_doc_')
    src, out = os.path.join(tmp, 'entrada.doc'), os.path.join(tmp, 'entrada.docx')
    shutil.copyfile(path, src)
    if sys.platform.startswith('win'):
        ps = ("$ErrorActionPreference='Stop';$w=New-Object -ComObject Word.Application;$w.Visible=$false;$w.DisplayAlerts=0;"
              "$w.AutomationSecurity=3;try{$d=$w.Documents.Open($env:ANON_SRC,$false,$true,$false);"
              "$d.SaveAs2($env:ANON_OUT,16);$d.Close(0)}finally{$w.Quit()}")
        try:
            subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', ps], capture_output=True, timeout=180,
                           env={**os.environ, 'ANON_SRC': src, 'ANON_OUT': out})
        except Exception:
            pass
        if os.path.exists(out):
            return out, None
    office = shutil.which('soffice') or next((p for p in (
        '/Applications/LibreOffice.app/Contents/MacOS/soffice', r'C:\Program Files\LibreOffice\program\soffice.exe') if os.path.exists(p)), None)
    if office:
        try:
            subprocess.run([office, '--headless', '-env:UserInstallation=file://' + ('/' if os.name == 'nt' else '') + tmp.replace('\\', '/') + '/perfil',
                            '--convert-to', 'docx', '--outdir', tmp, src], capture_output=True, timeout=180)
        except Exception:
            pass
        if os.path.exists(out):
            return out, None
    if shutil.which('textutil'):
        subprocess.run(['textutil', '-convert', 'docx', '-output', out, src], capture_output=True, timeout=120)
        if os.path.exists(out):
            return out, ('el .doc se ha convertido sin Word: puede haber perdido tablas, numeración o encabezados. '
                         'Para conservar el formato, ábrelo en Word, guárdalo como .docx y vuelve a pasarlo')
    raise RuntimeError('no se puede abrir un .doc sin Word o LibreOffice: ábrelo en Word y guárdalo como .docx')


# ================================================================ limpieza previa
def _quitar(el):
    """Quita un elemento sin perder el texto que lo sigue."""
    p = el.getparent()
    if p is not None:
        p.remove(el)


def _desenvolver(el):
    p = el.getparent(); i = p.index(el)
    for h in list(el):
        p.insert(i, h); i += 1
    p.remove(el)


def _limpiar_xml(raiz):
    """Fuera cambios registrados, comentarios, versiones duplicadas de los cuadros de texto y enlaces."""
    for el in list(raiz.iter(MC + 'AlternateContent')):          # el mismo cuadro, dos veces: queda la versión moderna
        el_ok = el.find(MC + 'Choice')
        if el_ok is None:
            el_ok = el.find(MC + 'Fallback')
        for h in list(el):
            if h is not el_ok:
                el.remove(h)
    for t in ('del', 'moveFrom', 'commentRangeStart', 'commentRangeEnd', 'commentReference', 'annotationRef', 'rPrChange', 'pPrChange',
              'sectPrChange', 'tblPrChange', 'tcPrChange', 'trPrChange', 'tblGridChange', 'tblPrExChange', 'numberingChange', 'moveFromRangeStart',
              'moveFromRangeEnd', 'moveToRangeStart', 'moveToRangeEnd', 'proofErr', 'permStart', 'permEnd'):
        for el in list(raiz.iter(W + t)):
            _quitar(el)
    for t in ('ins', 'moveTo', 'hyperlink', 'smartTag', 'customXml'):
        for el in list(raiz.iter(W + t)):
            if el.getparent() is not None:
                _desenvolver(el)
    for el in list(raiz.iter(W + 'fldSimple')):
        if not _CAMPOS_OK.match(el.get(W + 'instr') or ''):
            _desenvolver(el)
    for el in list(raiz.iter(W + 'bookmarkStart')):
        if not re.match(r'_(?:Ref|Toc)', el.get(W + 'name') or ''):
            _quitar(el)
    # campos complejos (HYPERLINK, AUTHOR, MERGEFIELD...): se queda solo su resultado
    pila = []
    for el in list(raiz.iter(W + 'fldChar', W + 'instrText', W + 'delInstrText')):
        if el.tag != W + 'fldChar':
            if pila:
                pila[-1][0] += el.text or ''; pila[-1][1].append(el)
            else:
                _quitar(el)
        elif el.get(W + 'fldCharType') == 'begin':
            pila.append(['', [el]])
        elif pila:
            pila[-1][1].append(el)
            if el.get(W + 'fldCharType') == 'end':
                instr, els = pila.pop()
                if not _CAMPOS_OK.match(instr):
                    for x in els:
                        _quitar(x)
    for el in raiz.iter():                                       # textos alternativos y nombres de objetos
        if not isinstance(el.tag, str):
            continue
        if el.tag.endswith(('}docPr', '}cNvPr')):
            for a in ('descr', 'title'):
                el.attrib.pop(a, None)
            if 'name' in el.attrib:
                el.set('name', 'Objeto')
        elif el.tag.startswith(VML):
            for a in ('alt', 'title', 'href'):
                el.attrib.pop(a, None)
        elif el.tag in (W + 'alias', W + 'tag'):
            el.set(W + 'val', '')


def _quitar_imagenes(raiz):
    """Logos, sellos y firmas escaneadas: no se pueden leer, así que no se quedan. Devuelve cuántas había."""
    n = 0
    for el in list(raiz.iter(W + 'drawing', W + 'pict', W + 'object')):
        if el.getparent() is None:
            continue
        tiene_texto = any(True for _ in el.iter(W + 'txbxContent'))
        imagenes = [x for x in el.iter() if isinstance(x.tag, str) and (x.tag in (A + 'blip', VML + 'imagedata') or x.tag.endswith(('}chart', '}relIds', '}OLEObject')))]
        if imagenes:
            n += 1
            if tiene_texto:
                for x in imagenes:
                    _quitar(x)
            else:
                _quitar(el)
    return n


def _parrafos(raiz):
    return [p for p in raiz.iter(W + 'p')]


def _nodos(p):
    """Trozos de texto de un párrafo (sin entrar en los cuadros de texto que contenga)."""
    out = []
    def ir(el):
        for h in el:
            if h.tag in (W + 'p', W + 'txbxContent') or not isinstance(h.tag, str):
                continue
            if h.tag == W + 't':
                out.append((h, h.text or ''))
            elif h.tag == W + 'tab' and el.tag == W + 'r':
                out.append((h, '\t'))
            elif h.tag in (W + 'br', W + 'cr'):
                out.append((h, '\n'))
            elif h.tag == W + 'noBreakHyphen':
                out.append((h, '-'))
            else:
                ir(h)
    ir(p)
    return out


class Word:
    """Un documento abierto. texto: todo el texto, un párrafo por línea, con espacios normales."""

    def __init__(self, path):
        self.doc = docx.Document(path)
        self.imagenes = 0
        self.partes = []
        for part in self._partes_con_texto():
            raiz = part.element if hasattr(part, 'element') else etree.fromstring(part.blob)
            _limpiar_xml(raiz)
            tipo = str(part.partname)
            if re.search(r'/(?:header|footer)\d*\.xml$', tipo):
                _quitar_imagenes(raiz)
                self._limpiar_encabezado(raiz)
            else:
                self.imagenes += _quitar_imagenes(raiz)
            self.partes.append((part, raiz))
        self.trozos, pos, txt = [], 0, []                        # (inicio, fin, párrafo, nodos)
        for _, raiz in self.partes:
            for p in _parrafos(raiz):
                nodos = _nodos(p)
                t = ''.join(x for _, x in nodos)
                self.trozos.append((pos, pos + len(t), p, nodos)); txt.append(t); pos += len(t) + 1
        self.texto = re.sub('[\xa0\u2007\u202f\u2009]', ' ', '\n'.join(txt))

    def _partes_con_texto(self):
        principal = self.doc.part
        out = [principal]
        for r in principal.rels.values():
            if not r.is_external and re.search(r'/(?:header|footer|footnotes|endnotes)$', r.reltype) and r.target_part not in out:
                out.append(r.target_part)
        return out

    @staticmethod
    def _limpiar_encabezado(raiz):
        """Encabezados y pies: fuera todo (membrete, dirección, CSV...) menos el número de página y el título INFORME/ACTA."""
        ps = _parrafos(raiz)
        for p in ps:
            t = ''.join(x for _, x in _nodos(p))
            instr = ''.join(x.text or '' for x in p.iter(W + 'instrText')) + ''.join(x.get(W + 'instr') or '' for x in p.iter(W + 'fldSimple'))
            titulo = re.match(r'^\W*(?:INFORME|ACTA|DILIGENCIA)\b[A-Z ]*\W*$', fold(t))
            if titulo or 'PAGE' in instr.upper() and (es_pagina(t) or len(t) < 25):
                continue
            for r in list(p):
                if r.tag != W + 'pPr' and not any(q is not p for q in r.iter(W + 'p')):
                    p.remove(r)
        for el in list(raiz.iter(W + 'drawing', W + 'pict')):     # cuadros que se han quedado vacíos (fondos grises...)
            if el.getparent() is not None and not ''.join(x.text or '' for x in el.iter(W + 't')).strip():
                _quitar(el)

    # ------------------------------------------------------------ escribir
    def aplicar(self, tramos):
        for ini, fin, p, nodos in self.trozos:
            mios = [(max(s, ini), min(e, fin), r if s >= ini else '') for s, e, r in tramos if s < fin and e > ini]
            if not mios:
                continue
            pos, lims = ini, []
            for el, t in nodos:
                lims.append([el, pos, pos + len(t), t]); pos += len(t)
            nuevos = {}
            for k, (el, a, b, t) in enumerate(lims):
                out, q = [], a
                for s, e, r in mios:
                    if s < b and e > a:
                        out.append(t[q - a:max(s, a) - a])
                        if a <= s < b:                             # la etiqueta va en el trozo donde empieza el dato
                            out.append(r)
                        q = min(e, b)
                out.append(t[q - a:])
                if ''.join(out) != t:
                    nuevos[k] = ''.join(out)
            for k, t in nuevos.items():
                el = lims[k][0]
                if el.tag == W + 't':
                    el.text = t
                    el.set(qn('xml:space'), 'preserve')
                elif t:
                    n = etree.SubElement(el.getparent(), W + 't'); n.text = t
                    el.getparent().replace(el, n)
                else:
                    _quitar(el)
            if any(not r for _, _, r in mios) and not ''.join(x for _, x in _nodos(p)).strip() and ''.join(t for *_, t in lims).strip():
                self._quitar_parrafo(p)

    @staticmethod
    def _quitar_parrafo(p):
        padre = p.getparent()
        if padre is None or p.find(f'{W}pPr/{W}sectPr') is not None or any(True for _ in p.iter(W + 'txbxContent')):
            return
        if padre.tag != W + 'body' and len(padre.findall(W + 'p')) < 2:      # una celda necesita al menos un párrafo
            return
        padre.remove(p)

    def _final_vacio(self):
        """Quita los párrafos vacíos y saltos que quedan al final: si la última página solo tenía la firma, desaparece."""
        body = self.doc.element.body
        for el in reversed(list(body)):
            if el.tag == W + 'sectPr':
                continue
            if el.tag != W + 'p' or ''.join(x.text or '' for x in el.iter(W + 't')).strip() \
                    or el.find(f'{W}pPr/{W}sectPr') is not None or any(True for _ in el.iter(W + 'drawing', W + 'pict')):
                break
            body.remove(el)

    def guardar(self):
        """Devuelve los bytes del .docx, sin metadatos ni piezas que puedan llevar datos."""
        self._final_vacio()
        for part, raiz in self.partes:
            if not hasattr(part, 'element'):
                part._blob = etree.tostring(raiz, xml_declaration=True, encoding='UTF-8', standalone=True)
            usados = {v for el in raiz.iter() if isinstance(el.tag, str) for v in el.attrib.values()}
            for rid, r in list(part.rels.items()):
                fijo = re.search(r'/(?:styles|settings|numbering|fontTable|theme|webSettings|footnotes|endnotes)$', r.reltype)
                if not fijo and rid not in usados or r.is_external:
                    part.rels.pop(rid)
        for r in list(self.doc.part.rels.values()):
            if r.reltype.endswith('/settings'):
                self._limpiar_ajustes(r.target_part)
        paquete = self.doc.part.package
        for rid, r in list(paquete.rels.items()):
            if not r.reltype.endswith(('/officeDocument', '/core-properties')):
                paquete.rels.pop(rid)
        cp = self.doc.core_properties
        for a in ('author', 'last_modified_by', 'title', 'subject', 'comments', 'keywords', 'category', 'content_status', 'identifier', 'version'):
            setattr(cp, a, '')
        cp.revision = 1
        cp.created = cp.modified = cp.last_printed = datetime.datetime(2000, 1, 1)
        buf = io.BytesIO()
        self.doc.save(buf)
        return buf.getvalue()

    @staticmethod
    def _limpiar_ajustes(part):
        raiz = part.element if hasattr(part, 'element') else etree.fromstring(part.blob)
        for t in ('attachedTemplate', 'docVars', 'rsids', 'mailMerge', 'documentProtection', 'writeProtection', 'trackRevisions'):
            for el in list(raiz.iter(W + t)):
                _quitar(el)
        for rid in list(part.rels):
            part.rels.pop(rid)
        if not hasattr(part, 'element'):
            part._blob = etree.tostring(raiz, xml_declaration=True, encoding='UTF-8', standalone=True)


# ================================================================ comprobación independiente
def texto_total(data):
    """Todo lo que lleva dentro el archivo ya guardado: texto y atributos de todas sus piezas, incluidos los metadatos."""
    out = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for n in z.namelist():
            if re.search(r'theme|styles|fontTable|numbering|webSettings|\[Content|\.rels$', n):
                if n.endswith('.rels'):
                    out += re.findall(r'Target="((?:https?|mailto|file)[^"]+)"', z.read(n).decode('utf-8', 'replace'))
                continue
            if not n.endswith('.xml'):
                out.append('ARCHIVO INCRUSTADO ' + os.path.splitext(n)[1])
                continue
            raiz = etree.fromstring(z.read(n))
            if n.startswith('word/'):
                for p in raiz.iter(W + 'p'):
                    out.append(''.join(x.text or ('\t' if x.tag == W + 'tab' else '') for x in p.iter(W + 't', W + 'tab')))
                out += [x.text or '' for x in raiz.iter(W + 'instrText', W + 'delText')]
                out += [v for el in raiz.iter() if isinstance(el.tag, str) for a, v in el.attrib.items()
                        if a.rsplit('}')[-1] in ('author', 'initials', 'descr', 'title', 'alt', 'name', 'href')]
            else:
                out += [x for x in raiz.itertext()]
    return '\n'.join(out)
