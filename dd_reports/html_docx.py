# Copie générée par scripts/sync_reports.py du plugin Deforestation check : NE PAS MODIFIER ICI.
# -*- coding: utf-8 -*-
"""
html_docx.py
============
Rapport Word (.docx) à partir du HTML du rapport de diligence raisonnée (dd_report_html) : même contenu que le PDF.

Le HTML du rapport est volontairement simple ; sont pris en charge : h1-h3 (titres Word), p, br, b/strong, i/em,
span/font (couleur, taille), tableaux (y compris imbriqués, en-tête coloré), images (repères @@nom@@ remplacés
par les QImage du rapport) et le saut de page (page-break-before). python-docx est embarqué (xlsx_lib.load_docx).
"""

import re
from html.parser import HTMLParser

from . import xlsx_lib

PAGE_WIDTH_CM = 18.0          # A4 moins deux marges de 1,5 cm
PX_TO_CM = 2.54 / 96.0
FONT = "Arial"
FONT_PT = 10
HEADING_COLOR = "14603A"
FONT_SIZES_PT = {"1": 8, "2": 10, "3": 12, "4": 14, "5": 18, "6": 24, "7": 36}
COLOR_RE = re.compile(r"(?<![-\w])color\s*:\s*#([0-9a-fA-F]{6})")
BG_RE = re.compile(r"background(?:-color)?\s*:\s*#([0-9a-fA-F]{6})")


# ── Modèle intermédiaire ────────────────────────────────────────────────────────────────────────
class Para:
    def __init__(self, level=0, page_break=False, color=None):
        self.level, self.page_break, self.color, self.items = level, page_break, color, []


class Table:
    def __init__(self):
        self.rows = []                    # [{"bg": "EEF3F0" | None, "cells": [Cell]}]


class Cell:
    def __init__(self, header=False):
        self.header, self.blocks = header, []      # [Para | Table]


class Parser(HTMLParser):
    """HTML du rapport -> liste de blocs (Para, Table)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []
        self.containers = [self.blocks]   # où ajouter le prochain bloc (document ou cellule)
        self.tables = []                  # pile des tableaux ouverts
        self.para = None
        self.fmt = [{"b": False, "i": False, "color": None, "size": None}]

    # pile de mise en forme
    def _push_fmt(self, **changes):
        self.fmt.append({**self.fmt[-1], **{k: v for k, v in changes.items() if v is not None}})

    def _current_para(self):
        if self.para is None:
            self.para = Para()
            self.containers[-1].append(self.para)
        return self.para

    def _close_para(self):
        self.para = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        style = a.get("style") or ""
        color = (COLOR_RE.search(style).group(1).upper() if COLOR_RE.search(style) else None)
        if tag in ("h1", "h2", "h3"):
            self._close_para()
            self.para = Para(int(tag[1]), "page-break-before" in style, color)
            self.containers[-1].append(self.para)
        elif tag == "p":
            self._close_para()
            self.para = Para(color=color)
            self.containers[-1].append(self.para)
        elif tag == "br":
            self._current_para().items.append(("br",))
        elif tag in ("b", "strong", "th"):
            if tag == "th":
                self._open_cell(header=True)
            self._push_fmt(b=True)
        elif tag in ("i", "em"):
            self._push_fmt(i=True)
        elif tag in ("span", "font"):
            col = color or ((a.get("color") or "").lstrip("#").upper() or None)
            self._push_fmt(color=col, size=FONT_SIZES_PT.get(a.get("size") or ""))
        elif tag == "table":
            self._close_para()
            table = Table()
            self.containers[-1].append(table)
            self.tables.append(table)
        elif tag == "tr" and self.tables:
            bg = BG_RE.search(style)
            self.tables[-1].rows.append({"bg": bg.group(1).upper() if bg else None, "cells": []})
        elif tag == "td":
            self._open_cell(header=False)
        elif tag == "img":
            name = (a.get("src") or "").strip("@")
            width = a.get("width")
            self._current_para().items.append(("img", name, float(width) if width else None))

    def _open_cell(self, header):
        if not self.tables or not self.tables[-1].rows:
            return
        self._close_para()
        cell = Cell(header)
        self.tables[-1].rows[-1]["cells"].append(cell)
        self.containers.append(cell.blocks)

    def handle_endtag(self, tag):
        if tag in ("h1", "h2", "h3", "p"):
            self._close_para()
        elif tag in ("b", "strong", "i", "em", "span", "font") and len(self.fmt) > 1:
            self.fmt.pop()
        elif tag in ("td", "th"):
            if tag == "th" and len(self.fmt) > 1:
                self.fmt.pop()
            self._close_para()
            if len(self.containers) > 1:
                self.containers.pop()
        elif tag == "table" and self.tables:
            self._close_para()
            self.tables.pop()

    def handle_data(self, data):
        text = re.sub(r"\s+", " ", data)
        if not text.strip() and self.para is None:
            return
        f = self.fmt[-1]
        self._current_para().items.append(("text", text, f["b"], f["i"], f["color"], f["size"]))


# ── Rendu Word ──────────────────────────────────────────────────────────────────────────────────
def _image_stream(img):
    """(flux PNG, largeur en pixels) d'une image : octets PNG/JPEG, image Pillow ou QImage ; None si vide."""
    import io
    if img is None:
        return None
    if isinstance(img, (bytes, bytearray)):
        from PIL import Image
        return (io.BytesIO(img), Image.open(io.BytesIO(img)).size[0]) if img else None
    if hasattr(img, "isNull"):                       # QImage (plugin QGIS) : Qt importé seulement ici
        if img.isNull():
            return None
        from qgis.PyQt.QtCore import QBuffer, QByteArray, QIODevice
        data = QByteArray()
        buf = QBuffer(data)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        buf.close()
        return io.BytesIO(bytes(data)), img.width()
    out = io.BytesIO()                               # image Pillow (service web)
    img.save(out, "PNG")
    out.seek(0)
    return out, img.size[0]


class Renderer:
    def __init__(self, docx, images):
        self.docx, self.images = docx, images
        from docx.shared import Cm, Pt, RGBColor
        self.Cm, self.Pt, self.RGB = Cm, Pt, RGBColor

    def para(self, container, p, width_cm, first=None):
        if p.level:
            target = container.add_heading("", level=p.level)
        else:
            target = first if first is not None else container.add_paragraph()
        if p.page_break:
            target.paragraph_format.page_break_before = True
        for item in p.items:
            if item[0] == "br":
                target.add_run().add_break()
            elif item[0] == "img":
                self._image(target, item[1], item[2], width_cm)
            else:
                self._run(target, item, p)

    def _run(self, target, item, p):
        _, text, bold, italic, color, size = item
        run = target.add_run(text)
        run.bold = bold or None
        run.italic = italic or None
        col = color or p.color or (HEADING_COLOR if p.level else None)
        if col:
            run.font.color.rgb = self.RGB.from_string(col)
        if size:
            run.font.size = self.Pt(size)

    def _image(self, target, name, width_px, width_cm):
        stream = _image_stream(self.images.get(name))
        if stream is None:
            target.add_run("[image indisponible]").italic = True
            return
        natural = (width_px or stream[1]) * PX_TO_CM
        target.add_run().add_picture(stream[0], width=self.Cm(min(natural, width_cm)))

    def blocks(self, container, blocks, width_cm, first=None):
        for b in blocks:
            if isinstance(b, Table):
                self.table(container, b, width_cm)
                first = None
            else:
                self.para(container, b, width_cm, first)
                first = None

    def table(self, container, t, width_cm):
        rows = [r for r in t.rows if r["cells"]]
        if not rows:
            return
        ncols = max(len(r["cells"]) for r in rows)
        table = container.add_table(rows=len(rows), cols=ncols)
        table.style = "Table Grid"
        cell_cm = max(width_cm / ncols - 0.3, 1.0)
        for row_data, row in zip(rows, table.rows):
            cells = row.cells
            for k, cell_data in enumerate(row_data["cells"]):
                cell = cells[k]
                self.blocks(cell, cell_data.blocks or [Para()], cell_cm, first=cell.paragraphs[0])
                if row_data["bg"] or cell_data.header:
                    _shade(cell, row_data["bg"] or "EEF3F0")


def _shade(cell, hex_color):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_color)
    cell._tc.get_or_add_tcPr().append(shd)


def write_docx(html, images, path, title):
    """Écrit le rapport Word ; `images` = {nom: QImage | image Pillow | octets PNG} (repères @@nom@@)."""
    docx = xlsx_lib.load_docx()
    from docx.shared import Cm, Pt
    parser = Parser()
    parser.feed(html)
    doc = docx.Document()
    for section in doc.sections:
        section.page_height, section.page_width = Cm(29.7), Cm(21.0)
        section.left_margin = section.right_margin = section.top_margin = section.bottom_margin = Cm(1.5)
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = FONT, Pt(FONT_PT)
    doc.core_properties.title = title
    Renderer(docx, images).blocks(doc, parser.blocks, PAGE_WIDTH_CM)
    doc.save(path)
    return path
