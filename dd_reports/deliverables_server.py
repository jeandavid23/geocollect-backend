# Copie générée par scripts/sync_reports.py du plugin Deforestation check : NE PAS MODIFIER ICI.
# -*- coding: utf-8 -*-
"""
Livrables d'une diligence raisonnée côté serveur (service web, GeoCollect) — mêmes contenus que le plugin QGIS :
rapport Word et PDF (HTML du plugin, graphiques Pillow), et ZIP de tout le dossier avec EMPREINTES.txt.
Le dossier (analyse.json, manifeste, TRACES, GeoJSON, corrections, rapport Excel) est d'abord écrit par
dd_output.write_all ; build() ajoute le reste.
"""

import base64
import hashlib
import html as html_lib
import io
import os
import zipfile

from . import charts_server, dd_report_html, html_docx

MAX_TABLE_ROWS = 500       # au-delà, le PDF / Word ne liste que les parcelles à signaler (l'Excel reste complet)


JPEG_QUALITY = 85         # photos aériennes des fiches : JPEG (≈ 10 fois plus léger que PNG, sans perte visible)


def _jpeg(img):
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=JPEG_QUALITY, optimize=True)
    return buf.getvalue()


def _data_uri(img):
    if isinstance(img, (bytes, bytearray)):            # déjà en JPEG (fiches)
        return "data:image/jpeg;base64," + base64.b64encode(img).decode("ascii")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _images(analysis):
    geoms = {str(f["id"]): f["geometry"] for f in analysis.get("features") or [] if f.get("geometry")}
    parcels = [(geoms[str(r["id"])], (r.get("classification") or {}).get("risk"))
               for r in analysis.get("results") or [] if r and str(r.get("id")) in geoms]
    s = analysis.get("summary") or {}
    return charts_server.build(s.get("counts") or {}, s.get("rejected", 0), parcels)


def _fiches(analysis):
    """Fiches des parcelles les plus risquées avec images très haute résolution datées (DD_VHR_FICHES=0 : sans)."""
    if os.environ.get("DD_VHR_FICHES", "1") == "0":
        return [], {}, {}
    from . import vhr_server
    return vhr_server.fiches(analysis)


def reports(folder, analysis, tool_version):
    """rapport.docx, rapport.html et rapport.pdf dans `folder` ; renvoie (chemin Word, chemin PDF)."""
    images = _images(analysis)
    fiches, fiche_images, captions = _fiches(analysis)
    images.update({name: _jpeg(img) for name, img in fiche_images.items()})
    html = dd_report_html.build(analysis, tool_version, fiches=fiches, max_table_rows=MAX_TABLE_ROWS)
    for name, text in captions.items():                # légendes d'abord : leurs repères commencent comme les images
        html = html.replace(f"@@{name}_legende@@", html_lib.escape(text))
    title = f"Rapport de diligence raisonnée — {(analysis.get('manifest') or {}).get('analysis_id', '')}"
    word = html_docx.write_docx(html, images, os.path.join(folder, "rapport.docx"), title)
    for name, img in images.items():
        html = html.replace(f"@@{name}@@", _data_uri(img))
    with open(os.path.join(folder, "rapport.html"), "w", encoding="utf-8") as fh:
        fh.write(html)
    from xhtml2pdf import pisa
    pdf = os.path.join(folder, "rapport.pdf")
    with open(pdf, "wb") as fh:
        status = pisa.CreatePDF(html, dest=fh, encoding="utf-8")
    if status.err:
        raise RuntimeError(f"PDF : {status.err} erreur(s) de mise en page")
    return word, pdf


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def proofs_zip(folder, analysis, dest):
    """ZIP de tout le dossier d'analyse + EMPREINTES.txt (SHA-256 de chaque fichier) ; renvoie `dest`."""
    names = sorted(os.path.relpath(os.path.join(b, f), folder) for b, _d, fs in os.walk(folder) for f in fs)
    m = analysis.get("manifest") or {}
    lines = [f"Dossier de diligence raisonnée — {(analysis.get('meta') or {}).get('operator') or 'Coopérative'}",
             f"Analyse {m.get('analysis_id', '')} du {m.get('created_utc', '')}", "",
             "Empreinte SHA-256 de chaque fichier :", ""]
    lines += [f"{_sha256(os.path.join(folder, n))}  {n}" for n in names]
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for n in names:
            zf.write(os.path.join(folder, n), n)
        zf.writestr("EMPREINTES.txt", "\n".join(lines) + "\n")
    return dest


def build(folder, analysis, tool_version, zip_path=None):
    """Tous les livrables d'un dossier déjà écrit par dd_output : {excel, word, pdf, preuves}."""
    word, pdf = reports(folder, analysis, tool_version)
    zip_path = zip_path or os.path.join(os.path.dirname(folder), "preuves.zip")
    return {"excel": os.path.join(folder, "rapport_diligence.xlsx"), "word": word, "pdf": pdf,
            "preuves": proofs_zip(folder, analysis, zip_path)}
