# Copie générée par scripts/sync_reports.py du plugin Deforestation check : NE PAS MODIFIER ICI.
# -*- coding: utf-8 -*-
"""
dd_excel_reliability.py
=======================
Feuille « Fiabilité » du rapport Excel : résultat de la mesure de fiabilité (validation.compute) — indicateurs avec
intervalle de confiance à 95 %, effectifs de l'échantillon par classe, traçabilité (graine, fichier de réponses et
empreinte SHA-256), méthode.
"""

from . import reliability_auto, validation
from eudr_evidence import accuracy
from eudr_evidence.config import RISK_LABELS

NOT_MEASURED = ("Mesure statistique à réaliser : fenêtre Diligence raisonnée, « Tirer l'échantillon de validation », "
                "faire vérifier les parcelles tirées à l'aveugle (terrain ou image très haute résolution), puis "
                "« Importer les vérifications et calculer ». Les erreurs de l'outil seront alors chiffrées avec un "
                "intervalle de confiance à 95 %.")
TITLE = "Fiabilité de l'analyse"
WHISP_NAMES = {"low": "faible", "more_info_needed": "plus d'informations", "high": "élevé"}
GOOD, MEDIUM = "R1", "R2"


def _pct(v):
    return accuracy.fmt_pct(v)


def _metrics(ws, st, row, rec):
    for j, head in enumerate(("Indicateur", "Valeur", "IC 95 % bas", "IC 95 % haut", "Cas observés", "Remarque")):
        ws.write(row, j, head, st.get("header", bold=True, text_wrap=True))
    for key, label in rec.get("metrics", accuracy.METRICS).items():
        m = rec["result"].get(key) or {}
        row += 1
        ws.write(row, 0, label, st.get(None, text_wrap=True))
        ws.write(row, 1, _pct(m.get("value")), st.get(None, bold=True, align="center"))
        ws.write(row, 2, _pct(m.get("ci_low")), st.get(None, align="center"))
        ws.write(row, 3, _pct(m.get("ci_high")), st.get(None, align="center"))
        ws.write(row, 4, m.get("cases", ""), st.get(None, align="center"))
        ws.write(row, 5, m.get("warning") or "", st.get(MEDIUM if m.get("warning") else None, text_wrap=True))
        ws.set_row(row, 30)
    return row + 2


def _counts(ws, st, row, rec):
    res = rec["result"]
    heads = ("Classe de l'outil", "Parcelles du lot", "Vérifiées : déforestées", "Vérifiées : non déforestées",
             "Indéterminées")
    for j, head in enumerate(heads):
        ws.write(row, j, head, st.get("header", bold=True, text_wrap=True))
    for h in accuracy.MAP_CLASSES:
        c = res["counts"].get(h) or {}
        row += 1
        code = {"faible": "R1", "a_verifier": "R2", "eleve": "R3"}[h]
        values = (RISK_LABELS["fr"][h], res["strata_sizes"].get(h, 0), c.get("oui", 0), c.get("non", 0),
                  c.get("indetermine", 0))
        for j, v in enumerate(values):
            ws.write(row, j, v, st.get(code if j == 0 else None, align="center" if j else "left"))
    return row + 2


def _trace(ws, st, row, rec):
    items = (("Calculé le (UTC)", rec.get("computed_utc", "")), ("Importé par", rec.get("imported_by", "")),
             ("Graine du tirage", rec.get("seed", "")), ("Échantillon tiré / non vérifié",
                                                          f"{rec.get('n_sample')} / {rec.get('n_missing')}"),
             ("Fichier des vérifications", f"{validation.VALIDATION_DIR}/{rec.get('reference_file', '')}"),
             ("SHA-256 du fichier", rec.get("reference_sha256", "")), ("Méthode", rec["result"].get("method", "")))
    for label, value in items:
        ws.write(row, 0, label, st.get("section", bold=True))
        ws.merge_range(row, 1, row, 5, value, st.get(None))
        row += 1
    return row


def _fmt(v, suffix=""):
    return "—" if v is None else f"{v}{suffix}".replace(".", ",")


def _auto_rows(ind):
    w = ind["whisp"]
    whisp = (f"{_fmt(w['rate'], ' %')} sur {w['compared']} parcelles" if w["executed"]
             else "non lancé (case « Lancer WHISP » de la fenêtre Diligence raisonnée)")
    unavailable = ", ".join(ind["unavailable"]) or "aucune"
    return [
        ("Concordance avec WHISP (FAO, outil indépendant)", whisp,
         "Part des parcelles où WHISP aboutit au même niveau de risque. Un écart où l'outil est plus strict est "
         "prudent ; un écart où il l'est moins est à vérifier en priorité."),
        ("Accord entre les cartes de forêt 2020",
         f"{_fmt(ind['forest_unanimous_pct'], ' %')} ({ind['forest_unanimous']} / {ind['forest_compared']} parcelles)",
         "Toutes les cartes disponibles disent la même chose (forêt ou non forêt). Un accord faible est fréquent en "
         "zone cacaoyère : le cacao sous ombrage est vu comme forêt par WorldCover et Hansen, pas par le JRC ni le "
         "TMF. C'est pourquoi le classement ne se fie jamais à une seule carte."),
        ("Pertes confirmées par au moins deux sources",
         f"{ind['loss_two_plus']} parcelle(s) ; une seule source : {ind['loss_one']} ; aucune : {ind['loss_none']}",
         f"Sur les {ind['forest_parcels']} parcelles forestières en 2020. Une perte vue par une seule source est "
         "classée « à vérifier », jamais « élevé »."),
        ("Couverture des données", f"{ind['datasets']} jeux de données ; indisponibles : {unavailable}",
         "Une source indisponible est signalée et n'est pas comptée comme une absence de risque."),
        ("Géométries", f"{ind['rejected']} rejetée(s) ; {ind['corrected_invalid']} réparée(s) ; "
                       f"{ind['corrected_rounding']} recalée(s) à 6 décimales",
         "Détail : corrections_geometrie.csv."),
        ("Vérifications humaines", f"{ind['decided']} / {ind['at_risk']} parcelles à risque décidées",
         "Feuille « Décisions » : liste des parcelles à traiter et suite à donner."),
        ("Historique satellite", f"{ind['history']} planche(s) ; baisse nette du NDVI après 2020 : "
                                 f"{ind['history_drop']}",
         "Images annuelles depuis 2016 jointes aux décisions comme preuves."),
    ]


def _auto_section(ws, st, row, analysis):
    ind = reliability_auto.indicators(analysis)
    ws.merge_range(row, 0, row, 5, "Indicateurs automatiques de fiabilité (sans vérification terrain)",
                   st.get("section", bold=True, font_size=11))
    row += 1
    for j, head in enumerate(("Indicateur", "Valeur", "", "", "", "Lecture")):
        ws.write(row, j, head, st.get("header", bold=True))
    for label, value, reading in _auto_rows(ind):
        row += 1
        ws.write(row, 0, label, st.get(None, bold=True, text_wrap=True))
        ws.merge_range(row, 1, row, 4, value, st.get(None, text_wrap=True))
        ws.write(row, 5, reading, st.get(None, text_wrap=True, font_color="#4B5563"))
        ws.set_row(row, 42)
    if ind["whisp"]["executed"]:
        row = _whisp_matrix(ws, st, row + 2, ind["whisp"]["matrix"])
    return row + 2


def _whisp_matrix(ws, st, row, matrix):
    ws.write(row, 0, "Outil (lignes) × WHISP (colonnes) — nombre de parcelles", st.get("section", bold=True))
    cols = list(WHISP_NAMES)
    for j, c in enumerate(cols, start=1):
        ws.write(row, j, f"WHISP : {WHISP_NAMES[c]}", st.get("header", bold=True, text_wrap=True))
    for h in accuracy.MAP_CLASSES:
        row += 1
        code = {"faible": "R1", "a_verifier": "R2", "eleve": "R3"}[h]
        ws.write(row, 0, f"Outil : {RISK_LABELS['fr'][h]}", st.get(code))
        for j, c in enumerate(cols, start=1):
            ws.write(row, j, matrix.get((h, c), 0), st.get(None, align="center"))
    return row


def _field_status(ws, st, row, folder):
    ws.merge_range(row, 0, row, 5, "Mesure statistique sur le terrain (vérification à l'aveugle d'un échantillon)",
                   st.get("section", bold=True, font_size=11))
    try:
        plan = validation.load_plan(folder) if folder else None
    except validation.ValidationError:
        plan = None
    text = NOT_MEASURED
    if plan:
        alloc = ", ".join(f"{RISK_LABELS['fr'].get(k, k)} {v}" for k, v in plan["allocation"].items())
        text = (f"Échantillon tiré le {plan['created_utc'][:10]} : {len(plan['samples'])} parcelles ({alloc} ; "
                f"graine {plan['seed']}). En attente des vérifications : donnez aux vérificateurs les fichiers du "
                f"dossier {validation.VALIDATION_DIR}/, puis « Importer les vérifications et calculer ».")
    ws.merge_range(row + 1, 0, row + 1, 5, text, st.get(None, text_wrap=True))
    ws.set_row(row + 1, 60)
    return row + 3


def reliability_sheet(ws, st, analysis):
    ws.set_column(0, 0, 46)
    ws.set_column(1, 4, 14)
    ws.set_column(5, 5, 62)
    ws.merge_range(0, 0, 0, 5, TITLE, st.get(None, bold=True, font_size=13, border=0, font_color="#1F3A5F"))
    row = _auto_section(ws, st, 2, analysis)
    rec = validation.load_result(analysis.get("folder"))
    if not rec:
        _field_status(ws, st, row, analysis.get("folder"))
        return
    ws.merge_range(row, 0, row, 5, "Mesure statistique sur le terrain (vérification à l'aveugle d'un échantillon)",
                   st.get("section", bold=True, font_size=11))
    ws.merge_range(row + 1, 0, row + 1, 5, rec.get("summary", ""), st.get(None, text_wrap=True, border=0))
    ws.set_row(row + 1, 48)
    row = _metrics(ws, st, row + 3, rec)
    row = _counts(ws, st, row, rec)
    _trace(ws, st, row, rec)
