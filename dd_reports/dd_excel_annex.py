# Copie générée par scripts/sync_reports.py du plugin Deforestation check : NE PAS MODIFIER ICI.
# -*- coding: utf-8 -*-
"""
dd_excel_annex.py
=================
Feuilles annexes du rapport Excel : preuve couche par couche de chaque parcelle,
légende des codes et couleurs, barème, jeux de données, seuils, décisions.
"""

from . import dd_excel_codes as codes
from . import dd_report_score
from . import gee_history
from eudr_evidence import catalog, dd
from eudr_evidence.config import FOREST_LABELS as FOREST_STATE, RISK_LABELS, SCORE_VERSION

GROUP_LABELS = {"forest2020": "Forêt au 31/12/2020", "loss_post2020": "Perte après 2020", "context": "Contexte",
                "crop": "Usage agricole avant 2021", "info": "Information"}


def _header(ws, st, heads, widths, height=30):
    for j, (head, width) in enumerate(zip(heads, widths)):
        ws.set_column(j, j, width)
        ws.write(0, j, head, st.get("header", bold=True, text_wrap=True, valign="vcenter"))
    ws.set_row(0, height)


def _signed(points):
    if points is None:
        return "—"
    return f"+{points}" if points > 0 else (f"−{abs(points)}" if points < 0 else "0")


def proof_sheet(ws, st, analysis):
    """Une ligne par couche et par parcelle : ce que la couche a observé, ses points ; trait épais entre parcelles."""
    _header(ws, st, ["Identifiant", "Code risque", "Score /100", "Groupe", "Couche", "Observation sur la parcelle",
                     "Points", "Max"], [14, 7, 8, 20, 34, 60, 7, 6])
    row = 0
    for r in analysis["results"]:
        c = (r or {}).get("classification") or {}
        detail = c.get("score_detail")
        if not r or r.get("rejected") or not detail:
            continue
        label = str((r.get("properties") or {}).get("label") or r["id"])
        code = codes.risk_code(c.get("risk"))
        for k, line in enumerate(detail["lines"]):
            row += 1
            top = {"top": 2, "top_color": "#1F3A5F"} if k == 0 else {}
            ws.write(row, 0, label, st.get(None, bold=(k == 0), **top))
            ws.write(row, 1, code, st.get(code, **top))
            ws.write(row, 2, detail["total"], st.get(code, **top))
            ws.write(row, 3, GROUP_LABELS.get(line["group"], line["group"]), st.get(None, **top))
            ws.write(row, 4, line["label"], st.get(None, **top))
            ws.write(row, 5, line["observation"], st.get(None, text_wrap=True, **top))
            ws.write(row, 6, _signed(line["points"]), st.get(codes.points_style(line["points"]), bold=True,
                                                             align="center", **top))
            ws.write(row, 7, _signed(line["max"]), st.get(None, align="center", **top))
    ws.freeze_panes(1, 1)
    ws.autofilter(0, 0, max(row, 1), 7)


def _legend_block(ws, st, row, title, items):
    """items = [(code, libellé, clé de style, explication)]"""
    ws.merge_range(row, 0, row, 3, title, st.get("section", bold=True, font_size=10))
    for code, label, key, text in items:
        row += 1
        ws.write(row, 0, code, st.get(key, bold=True, align="center"))
        ws.write(row, 1, label, st.get(key))
        ws.merge_range(row, 2, row, 3, text, st.get(None, text_wrap=True))
        ws.set_row(row, 30)
    return row + 2


def legend_sheet(ws, st):
    ws.set_column(0, 0, 8)
    ws.set_column(1, 1, 26)
    ws.set_column(2, 3, 55)
    ws.merge_range(0, 0, 0, 3, "Légende des codes et des couleurs de démarcation",
                   st.get(None, bold=True, font_size=13, border=0, font_color="#1F3A5F"))
    risks = [(codes.risk_code(k), RISK_LABELS["fr"][k], codes.risk_code(k), dd.RISK_MEANING[k]) for k in codes.RISK_CODES]
    risks.append((codes.REJECTED_CODE, "Rejetée", codes.REJECTED_CODE,
                  "Géométrie invalide ou non conforme (art. 9) : parcelle non analysée, à corriger."))
    row = _legend_block(ws, st, 2, "Niveau de risque (code risque)", risks)
    forest = [(codes.forest_code(k), FOREST_STATE["fr"][k], codes.forest_code(k), text) for k, text in (
        ("oui", "Au moins le nombre minimal de cartes classe la parcelle en forêt au 31/12/2020."),
        ("incertain", "Une seule carte (ou la carte de référence de l'UE) voit de la forêt : à vérifier."),
        ("non", "Aucune carte ne voit de forêt au 31/12/2020."))]
    row = _legend_block(ws, st, row, "Forêt au 31/12/2020 (code forêt)", forest)
    cells = [("", label, key, codes.CELL_MEANING[key]) for key, label in (
        ("vote", "Vote forêt"), ("perte", "Perte après 2020"), ("culture", "Culture avant 2021"),
        ("neutre", "Rien de signalé"), ("nd", "n.d. — non disponible"))]
    cells += [("", "Points positifs", "points_pos", "La couche apporte des points de risque (preuve d'un risque)."),
              ("", "Points négatifs", "points_neg", "La couche retire des points (usage agricole établi avant 2021)."),
              ("", "Non conforme", "legal_ko", "Illégalité foncière (matrice RDUE) ou aire protégée.")]
    row = _legend_block(ws, st, row, "Couleurs des cellules de preuve", cells)
    reasons = [(codes.reason_code(k), k, None, f"{text} — Action : {dd.REASON_ACTIONS.get(k, '—')}")
               for k, text in dd.REASON_EXPLAIN.items()]
    _legend_block(ws, st, row, "Motifs du classement (code motif)", reasons)


def scale_sheet(ws, st):
    _header(ws, st, ["Groupe", "Couche", "Points", "Version"], [48, 50, 8, 22])
    for i, (group, layer, pts) in enumerate(dd_report_score.scale_rows(), start=1):
        key = "points_pos" if pts.startswith("+") else ("points_neg" if pts.startswith("−") else "neutre")
        ws.write(i, 0, group, st.get(None, text_wrap=True))
        ws.write(i, 1, layer, st.get(None))
        ws.write(i, 2, pts, st.get(key, bold=True, align="center"))
        ws.write(i, 3, SCORE_VERSION, st.get(None))


def datasets_sheet(ws, st, analysis):
    heads = ["Jeu de données", "Producteur", "Version", "Résolution", "Licence", "Citation"]
    _header(ws, st, heads, [34, 34, 18, 10, 30, 60])
    for i, d in enumerate(catalog.dataset_table(analysis.get("datasets_used")), start=1):
        for j, key in enumerate(("name", "producer", "version", "resolution", "licence", "citation")):
            ws.write(i, j, d.get(key) or "", st.get(None, text_wrap=True))


def thresholds_sheet(ws, st, analysis):
    _header(ws, st, ["Seuil", "Valeur", "Clé"], [60, 12, 28])
    for i, (key, value) in enumerate(analysis["thresholds"].items(), start=1):
        ws.write(i, 0, dd.THRESHOLD_LABELS.get(key, key), st.get(None))
        ws.write(i, 1, dd.fmt_threshold(value), st.get(None, align="center"))
        ws.write(i, 2, key, st.get(None, font_color="#6B7280"))


def history_sheet(ws, st, analysis):
    """Historique satellite des parcelles vérifiées sur images (planches de preuve, indice NDVI, empreintes)."""
    heads = ["Parcelle", "Risque", "Années", "Scènes / an", "NDVI réf. ≤ 2020", "NDVI le plus bas après 2020",
             "Indice", "Planche (preuve)", "SHA-256 de la planche", "Produit le (UTC)"]
    _header(ws, st, heads, [16, 8, 11, 11, 11, 16, 34, 46, 30, 18])
    records = gee_history.load_records(analysis.get("folder"))
    if not records:
        ws.write(1, 0, "Aucun historique satellite produit (bouton « Historique satellite » de la fenêtre Diligence "
                       "raisonnée ou de la fiche de vérification).", st.get(None, italic=True, border=0))
        return
    for i, r in enumerate(records, start=1):
        years = [y["year"] for y in r.get("years") or []]
        scenes = [y.get("scenes") or 0 for y in r.get("years") or []]
        n = r.get("ndvi") or {}
        drop = bool(n.get("drop_after_cutoff"))
        code = codes.risk_code(r["parcel"].get("risk"))
        values = (r["parcel"]["label"], code, f"{years[0]}-{years[-1]}" if years else "",
                  f"{min(scenes)}–{max(scenes)}" if scenes else "", n.get("reference"),
                  f"{n['worst']} ({n['worst_year']})" if n.get("worst") is not None else "—",
                  "baisse nette : à examiner" if drop else "pas de baisse nette",
                  f"{gee_history.HISTORY_DIR}/{r['folder']}/{r.get('planche', '')}", r.get("planche_sha256", ""),
                  dd.fmt_date(r.get("generated_utc")))
        for j, value in enumerate(values):
            key = code if j == 1 else (("R3" if drop else "R1") if j == 6 else None)
            ws.write(i, j, "" if value is None else value, st.get(key))
    ws.freeze_panes(1, 1)


DECISION_STYLE = {"confirmer": "R3", "exclure": "R3", "lever": "R1", "visite": "R2", "documents": "R2",
                  "verification_visuelle": "R2"}
TODO_COLUMNS = (("N°", 5), ("Identifiant", 14), ("Producteur", 18), ("Village", 14), ("Surface (ha)", 8),
                ("Code risque", 7), ("Score", 6), ("Observation", 50), ("Pourquoi", 50), ("Action à mener", 44),
                ("Forêt 2020", 22), ("Perte après 2020", 22), ("Foncier", 22), ("WHISP (FAO)", 16),
                ("Historique satellite", 30), ("Statut / décision", 18), ("Commentaire", 34), ("Auteur", 12),
                ("Date", 11), ("Pièce jointe", 22))


def _at_risk(analysis):
    order = {"eleve": 0, "a_verifier": 1}
    rs = [r for r in analysis.get("results") or []
          if r and not r.get("rejected") and (r.get("classification") or {}).get("risk") in order]
    return sorted(rs, key=lambda r: (order[r["classification"]["risk"]], -(r["classification"].get("score") or 0)))


def _todo_values(i, r, row, dec, history):
    c = r.get("classification") or {}
    reasons = c.get("reasons") or []
    loss = f"{dd.fmt_num(row['perte_post2020_ha'])} ha — {row['sources_perte'] or 'aucune source'}"
    land = " — ".join(x for x in (row["categorie_fonciere"], row["zone_fonciere"], row["legalite_fonciere"]) if x)
    whisp = " / ".join(x for x in (row["whisp_risque"], row["whisp_concordance"]) if x) or "non calculé"
    return (i, row["identifiant"], row["producteur"], row["village"], row["surface_ha"], codes.risk_code(c.get("risk")),
            c.get("score"), row["justification"], " ; ".join(dd.REASON_EXPLAIN.get(x, x) for x in reasons),
            " ; ".join(dict.fromkeys(dd.REASON_ACTIONS.get(x, "") for x in reasons if dd.REASON_ACTIONS.get(x))),
            f"{row['foret_2020']} ({row['sources_foret_2020'] or '—'})", loss, land or "domaine rural",
            whisp, history.get(str(r["id"]), "—"), dec.get("decision_label") or "À traiter",
            dec.get("comment") or "", dec.get("author_name") or "", dd.fmt_date(dec.get("created_at")) if dec else "",
            dec.get("attachment_name") or "")


def _todo_table(ws, st, analysis, top):
    decisions = analysis.get("decisions") or []
    history = {h["parcel"]["key"]: h.get("ndvi_text", "") for h in gee_history.load_records(analysis.get("folder"))}
    for j, (head, width) in enumerate(TODO_COLUMNS):
        ws.set_column(j, j, width)
        ws.write(top, j, head, st.get("header", bold=True, text_wrap=True, valign="vcenter"))
    ws.set_row(top, 30)
    rows = _at_risk(analysis)
    for i, r in enumerate(rows, start=1):
        dec = dd.last_decision(decisions, r["id"]) or {}
        values = _todo_values(i, r, dd.flat_row(r, decisions), dec, history)
        status = DECISION_STYLE.get(dec.get("decision"), "R2") if dec else "R2"
        for j, v in enumerate(values):
            key = values[5] if j == 5 else (status if j == 15 else None)
            ws.write(top + i, j, "" if v is None else v, st.get(key, text_wrap=j in (7, 8, 9, 14, 16)))
    if not rows:
        ws.write(top + 1, 0, "Aucune parcelle à vérifier ni à risque élevé.", st.get(None, italic=True, border=0))
    ws.freeze_panes(top + 1, 2)
    ws.autofilter(top, 0, top + max(len(rows), 1), len(TODO_COLUMNS) - 1)
    return top + max(len(rows), 1) + 3


def _journal(ws, st, analysis, top):
    ws.merge_range(top, 0, top, 5, "Journal des décisions (ajout seul, dans l'ordre d'enregistrement)",
                   st.get("section", bold=True))
    heads = ["Parcelle", "Décision", "Commentaire", "Auteur", "Date (UTC)", "Pièce jointe"]
    for j, head in enumerate(heads):
        ws.write(top + 1, j, head, st.get("header", bold=True))
    for i, d in enumerate(analysis.get("decisions") or [], start=top + 2):
        values = (d.get("parcel_label") or d.get("parcel_key"), d.get("decision_label") or d.get("decision"),
                  d.get("comment"), d.get("author_name"), dd.fmt_date(d.get("created_at")), d.get("attachment_name"))
        for j, value in enumerate(values):
            ws.write(i, j, value or "", st.get(DECISION_STYLE.get(d.get("decision")) if j == 1 else None,
                                               text_wrap=(j == 2)))
    if not analysis.get("decisions"):
        ws.write(top + 2, 0, "Aucune décision humaine enregistrée.", st.get(None, italic=True, border=0))


def decisions_sheet(ws, st, analysis):
    """Parcelles à vérifier et à risque élevé : observations, suite à donner, décision ; puis le journal complet."""
    rows = _at_risk(analysis)
    todo = sum(1 for r in rows if not dd.last_decision(analysis.get("decisions") or [], r["id"]))
    ws.merge_range(0, 0, 0, 9, f"Parcelles à vérifier et à risque élevé — {len(rows)} parcelle(s), {todo} à traiter",
                   st.get(None, bold=True, font_size=13, border=0, font_color="#1F3A5F"))
    ws.merge_range(1, 0, 1, 9, "Une ligne par parcelle : ce que les sources observent, pourquoi la parcelle est "
                               "signalée, l'action à mener et la décision prise (fiche de vérification du plugin).",
                   st.get(None, italic=True, border=0, font_color="#4B5563"))
    _journal(ws, st, analysis, _todo_table(ws, st, analysis, 3))
