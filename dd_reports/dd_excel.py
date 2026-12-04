# Copie générée par scripts/sync_reports.py du plugin Deforestation check : NE PAS MODIFIER ICI.
# -*- coding: utf-8 -*-
"""
dd_excel.py
===========
Rapport de diligence raisonnée au format Excel, mis en forme : codes R1/R2/R3,
F0/F1/F2, M01…, et couleurs de démarcation de chaque preuve (voir
dd_excel_codes). Feuilles : Synthèse, Parcelles, Preuve par couche, Légende,
Barème, Jeux de données, Seuils, Décisions (les quatre dernières dans
dd_excel_annex). Écrit par XlsxWriter (xlsx_lib) ; aucun calcul ici, tout vient
de l'analyse du moteur eudr_evidence.
"""

from . import dd_excel_annex as annex
from .dd_excel_reliability import reliability_sheet
from . import dd_excel_codes as codes
from . import xlsx_lib
from eudr_evidence import dd
from eudr_evidence.catalog import COMMODITY_LABELS, FOREST_LABELS, FOREST_SOURCES, LOSS_LABELS, LOSS_SOURCES
from eudr_evidence.config import FOREST_LABELS as FOREST_STATE, RISK_LABELS, SCORE_VERSION

REPORT_NAME = "rapport_diligence.xlsx"
CROPS = ("plantation_tmf", "cacao_fdap", "cacao_eth", "cacao_bnetd")
REJECTED_LABEL = "Rejetée"
WRAP_WIDTH = 22                 # colonnes de texte long : retour à la ligne


class Styles(object):
    """Cache de formats XlsxWriter : un format par combinaison (clé de palette, options)."""

    def __init__(self, workbook):
        self.wb = workbook
        self.cache = {}

    def get(self, key=None, **opts):
        ident = (key, tuple(sorted(opts.items())))
        if ident not in self.cache:
            props = {"font_name": "Arial", "font_size": 9, "valign": "top", "border": 1, "border_color": "#CBD5E1"}
            if key:
                fill, font = codes.PALETTE[key]
                props.update({"bg_color": fill, "font_color": font})
            props.update(opts)
            self.cache[ident] = self.wb.add_format(props)
        return self.cache[ident]


def write_report(path, analysis):
    """Écrit le classeur ; renvoie son chemin."""
    xlsxwriter = xlsx_lib.load()
    wb = xlsxwriter.Workbook(path, {"strings_to_numbers": False, "strings_to_urls": False})
    st = Styles(wb)
    try:
        summary_sheet(wb.add_worksheet("Synthèse"), st, analysis)
        parcels_sheet(wb.add_worksheet("Parcelles"), st, analysis)
        annex.proof_sheet(wb.add_worksheet("Preuve par couche"), st, analysis)
        annex.legend_sheet(wb.add_worksheet("Légende"), st)
        annex.scale_sheet(wb.add_worksheet("Barème"), st)
        annex.datasets_sheet(wb.add_worksheet("Jeux de données"), st, analysis)
        annex.thresholds_sheet(wb.add_worksheet("Seuils"), st, analysis)
        annex.decisions_sheet(wb.add_worksheet("Décisions"), st, analysis)
        annex.history_sheet(wb.add_worksheet("Historique satellite"), st, analysis)
        reliability_sheet(wb.add_worksheet("Fiabilité"), st, analysis)
    finally:
        wb.close()
    return path


# ── Synthèse ────────────────────────────────────────────────────────────────────────────────────
def _tool_label(tool):
    """Le manifeste range l'outil sous {"name", "version"} (ancien format : texte)."""
    if isinstance(tool, dict):
        return f"{tool.get('name', '')} {tool.get('version', '')}".strip()
    return str(tool or "Deforestation check")


def _meta_rows(analysis):
    m, meta, s = analysis["manifest"], analysis.get("meta") or {}, analysis["summary"]
    return [("Opérateur", meta.get("operator") or "—"), ("Produit", meta.get("product") or "—"),
            ("Pays / région", f"{meta.get('country') or 'CI'} — {meta.get('region') or '—'}"),
            ("Responsable", meta.get("responsible") or "—"), ("Analyse", m.get("analysis_id", "")),
            ("Date", dd.fmt_date(m.get("created_utc"))),
            ("Outil", _tool_label(m.get("tool"))),
            ("Barème du score", SCORE_VERSION),
            ("Parcelles analysées / rejetées", f"{s['analysed']} / {s['rejected']}")]


def summary_sheet(ws, st, analysis):
    s = analysis["summary"]
    ws.set_column(0, 0, 34)
    ws.set_column(1, 4, 18)
    title = st.get(None, bold=True, font_size=14, border=0, font_color="#1F3A5F")
    ws.merge_range(0, 0, 0, 4, "Rapport de diligence raisonnée EUDR — " +
                   ((analysis.get("meta") or {}).get("operator") or "opérateur"), title)
    row = 2
    for label, value in _meta_rows(analysis):
        ws.write(row, 0, label, st.get("section", bold=True))
        ws.merge_range(row, 1, row, 4, value, st.get())
        row += 1
    negligible = s.get("conclusion") == "negligeable"
    ws.merge_range(row + 1, 0, row + 1, 4, "Conclusion : risque " + ("négligeable" if negligible else
                   "NON négligeable — parcelles à vérifier ou à risque élevé"),
                   st.get("R1" if negligible else "R3", bold=True, font_size=11))
    row = _risk_table(ws, st, analysis, row + 3)
    row = _indicator_rows(ws, st, analysis, row + 1)
    ws.merge_range(row + 1, 0, row + 1, 4, "Le niveau de risque est fixé par les règles alignées sur WHISP (FAO) ; "
                   "le score (0-100) en est la preuve, détaillée dans « Preuve par couche ». Codes et couleurs : "
                   "feuille « Légende ».", st.get(None, italic=True, text_wrap=True, border=0))
    ws.set_row(row + 1, 30)


def _risk_table(ws, st, analysis, row):
    s = analysis["summary"]
    total = max(s["analysed"] + s["rejected"], 1)
    for col, head in enumerate(("Code", "Niveau de risque", "Parcelles", "% des parcelles", "Surface (ha)")):
        ws.write(row, col, head, st.get("header", bold=True))
    lines = [(codes.risk_code(k), RISK_LABELS["fr"][k], s["counts"][k], s["area_ha"][k]) for k in codes.RISK_CODES]
    lines.append((codes.REJECTED_CODE, REJECTED_LABEL, s["rejected"], None))
    for code, label, count, area in lines:
        row += 1
        fmt = st.get(code)
        for col, value in enumerate((code, label, count, round(100.0 * count / total, 1), area)):
            ws.write(row, col, "—" if value is None else value, fmt)
    return row + 1


def _indicator_rows(ws, st, analysis, row):
    ok = [r for r in analysis["results"] if r and not r.get("rejected")]
    cls = [r.get("classification") or {} for r in ok]
    count = lambda pred: sum(1 for c in cls if pred(c))      # noqa: E731
    items = [(f"{codes.forest_code(k)} — {FOREST_STATE['fr'][k]} en 2020", count(lambda c, k=k: c.get("forest2020") == k),
              codes.forest_code(k)) for k in ("oui", "incertain", "non")]
    items += [("Perte après 2020 signalée", count(lambda c: c.get("loss_sources")), "perte"),
              ("Perte confirmée par au moins deux sources", count(lambda c: len(c.get("loss_sources") or []) >= 2),
               "perte"),
              ("Usage agricole établi avant 2021", count(lambda c: c.get("agri_before_cutoff")), "culture"),
              ("Illégales selon la matrice RDUE", count(lambda c: c.get("rdue_illegal")), "legal_ko"),
              ("Dans une aire protégée", count(lambda c: (c.get("protected_max_pct") or 0) > 0), "legal_ko")]
    ws.write(row, 0, "Indicateur", st.get("header", bold=True))
    ws.write(row, 1, "Parcelles", st.get("header", bold=True))
    for label, n, key in items:
        row += 1
        ws.write(row, 0, label, st.get(key))
        ws.write(row, 1, n, st.get(key))
    unavailable = analysis["summary"].get("layers_unavailable") or []
    if unavailable:
        row += 1
        ws.merge_range(row, 0, row, 4, "Sources indisponibles pendant l'analyse : " + ", ".join(unavailable),
                       st.get("R3"))
    return row + 1


# ── Parcelles ───────────────────────────────────────────────────────────────────────────────────
def _years(evidence, t):
    years = set()
    for v in (evidence.get("loss_post2020") or {}).values():
        if codes.loss_cell(v, t) == "perte":
            years.update(y for y in (v.get("first_year"), v.get("last_year")) if y)
    return ", ".join(str(y) for y in sorted(years))


def _columns(t):
    """[(en-tête, largeur, fonction(r, row, e, c) -> (valeur, clé de style))] — r = résultat, row = flat_row."""
    cols = [("N°", 5, lambda r, row, e, c, i: (i, None)),
            ("Identifiant", 14, lambda r, row, e, c, i: (row["identifiant"], None)),
            ("Code producteur", 12, lambda r, row, e, c, i: (row["code_producteur"], None)),
            ("Producteur", 18, lambda r, row, e, c, i: (row["producteur"], None)),
            ("Village", 14, lambda r, row, e, c, i: (row["village"], None)),
            ("Surface (ha)", 9, lambda r, row, e, c, i: (row["surface_ha"], None)),
            ("Correction géométrie", 14, lambda r, row, e, c, i: (row.get("correction_geometrie", ""), None)),
            ("Code risque", 7, lambda r, row, e, c, i: (codes.risk_code(c.get("risk")), codes.risk_code(c.get("risk")))),
            ("Niveau de risque", 12, lambda r, row, e, c, i: (row["risque"] or REJECTED_LABEL,
                                                             codes.risk_code(c.get("risk")))),
            ("Score /100", 8, lambda r, row, e, c, i: (c.get("score"), None)),
            ("Détail du score", 40, lambda r, row, e, c, i: (row["detail_score"], None)),
            ("Code forêt 2020", 7, lambda r, row, e, c, i: (codes.forest_code(c.get("forest2020")),
                                                           codes.forest_code(c.get("forest2020")) or None)),
            ("Forêt 2020", 10, lambda r, row, e, c, i: (row["foret_2020"], codes.forest_code(c.get("forest2020")) or None)),
            ("Votes forêt", 7, lambda r, row, e, c, i: (row["votes_foret_2020"], None))]
    for src in FOREST_SOURCES:
        cols.append((f"Forêt {FOREST_LABELS[src]} (%)", 9, _forest_getter(src, t)))
    cols.append(("Perte après 2020 (ha)", 9, lambda r, row, e, c, i: (
        row["perte_post2020_ha"], "perte" if c.get("loss_sources") else ("neutre" if c else None))))
    for src in LOSS_SOURCES:
        cols.append((f"Perte {LOSS_LABELS[src]} (ha)", 9, _loss_getter(src, t)))
    cols.append(("Années de perte", 10, lambda r, row, e, c, i: (_years(e, t), None)))
    for crop in CROPS:
        cols.append((f"{COMMODITY_LABELS[crop].capitalize()} (%)", 9, _crop_getter(crop, t)))
    cols += [("Perturbation avant 2020 (%)", 9, lambda r, row, e, c, i: (row["perturbation_avant_2020_pct"], None)),
             ("Usage agricole avant 2021", 9, lambda r, row, e, c, i: (
                 row["usage_agricole_avant_2021"], "culture" if c.get("agri_before_cutoff") else None)),
             ("Aires protégées", 22, lambda r, row, e, c, i: (row["aires_protegees"], "legal_ko" if row["aires_protegees"]
                                                              else None)),
             ("Catégorie foncière", 14, lambda r, row, e, c, i: (row["categorie_fonciere"], None)),
             ("Légalité foncière", 11, lambda r, row, e, c, i: (row["legalite_fonciere"],
                                                               codes.LEGALITY_STYLE.get(row["legalite_fonciere"]))),
             ("Codes motifs", 9, lambda r, row, e, c, i: (" ".join(codes.reason_code(x) for x in c.get("reasons") or []),
                                                          None)),
             ("Justification", 60, lambda r, row, e, c, i: (row["justification"] or row["motif_rejet"], None)),
             ("WHISP (FAO)", 10, lambda r, row, e, c, i: (row["whisp_risque"], None)),
             ("Décision humaine", 18, lambda r, row, e, c, i: (row["decision_humaine"], None)),
             ("Auteur de la décision", 14, lambda r, row, e, c, i: (row["decision_auteur"], None)),
             ("Date de la décision", 11, lambda r, row, e, c, i: (row["decision_date"], None))]
    return cols


def _forest_getter(src, t):
    def get(r, row, e, c, i):
        if not c:
            return None, None
        pct = ((e.get("forest2020") or {}).get(src) or {}).get("pct")
        return ("n.d." if pct is None else pct), codes.forest_cell(pct, t)
    return get


def _loss_getter(src, t):
    def get(r, row, e, c, i):
        if not c:
            return None, None
        v = (e.get("loss_post2020") or {}).get(src)
        return ("n.d." if v is None else v["ha"]), codes.loss_cell(v, t)
    return get


def _crop_getter(crop, t):
    def get(r, row, e, c, i):
        if not c:
            return None, None
        pct = ((e.get("commodity2020") or {}).get(crop) or {}).get("pct")
        return ("n.d." if pct is None else pct), codes.crop_cell(pct, t)
    return get


def parcels_sheet(ws, st, analysis):
    t = analysis["thresholds"]
    cols = _columns(t)
    for j, (head, width, _get) in enumerate(cols):
        ws.set_column(j, j, width)
        ws.write(0, j, head, st.get("header", bold=True, text_wrap=True, valign="vcenter"))
    ws.set_row(0, 42)
    decisions = analysis.get("decisions") or []
    results = [r for r in analysis["results"] if r]
    for i, r in enumerate(results, start=1):
        row = dd.flat_row(r, decisions)
        e, c = r.get("evidence") or {}, r.get("classification") or {}
        for j, (_head, width, get) in enumerate(cols):
            value, key = get(r, row, e, c, i)
            ws.write(i, j, "" if value is None else value, st.get(key, text_wrap=width >= WRAP_WIDTH))
    score_col = [h for h, _w, _g in cols].index("Score /100")
    if results:
        ws.conditional_format(1, score_col, len(results), score_col, {
            "type": "3_color_scale", "min_type": "num", "min_value": 0, "min_color": "#D9F2E1",
            "mid_type": "num", "mid_value": 30, "mid_color": "#FDE7C7",
            "max_type": "num", "max_value": 80, "max_color": "#F8D4D4"})
    ws.freeze_panes(1, 2)
    ws.autofilter(0, 0, max(len(results), 1), len(cols) - 1)
