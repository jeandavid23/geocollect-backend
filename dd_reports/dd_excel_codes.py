# Copie générée par scripts/sync_reports.py du plugin Deforestation check : NE PAS MODIFIER ICI.
# -*- coding: utf-8 -*-
"""
dd_excel_codes.py
=================
Codes et couleurs de démarcation du rapport Excel (aucune dépendance) :

  R1 / R2 / R3 / R0   niveau de risque : faible / à vérifier / élevé / rejetée
  F2 / F1 / F0        forêt au 31/12/2020 : forêt / incertain / non forêt
  M01…                motif du classement (dd.REASON_EXPLAIN, dans l'ordre)

Les cellules de preuve sont colorées selon ce que la couche a observé :
vote forêt (vert), perte après 2020 (rouge), culture avant 2021 (brun clair),
neutre (blanc), non disponible (gris). Couleurs proches de la charte du
rapport PDF ; texte foncé sur fond clair (lisible en noir et blanc).
"""

from eudr_evidence import dd

RISK_CODES = {"faible": "R1", "a_verifier": "R2", "eleve": "R3"}
REJECTED_CODE = "R0"
FOREST_CODES = {"non": "F0", "incertain": "F1", "oui": "F2"}
REASON_CODES = {key: f"M{i:02d}" for i, key in enumerate(dd.REASON_EXPLAIN, start=1)}
UNKNOWN_REASON = "M99"

# clé → (fond, texte)
PALETTE = {
    "R1": ("#D9F2E1", "#1E5631"), "R2": ("#FDE7C7", "#8A4B08"), "R3": ("#F8D4D4", "#7F1D1D"),
    "R0": ("#E5E7EB", "#374151"),
    "F2": ("#CDE8D5", "#14532D"), "F1": ("#FEF3C7", "#78350F"), "F0": ("#F3F4F6", "#374151"),
    "vote": ("#C7E9C0", "#00441B"), "perte": ("#FCBBA1", "#67000D"), "culture": ("#F6E8C3", "#543005"),
    "neutre": ("#FFFFFF", "#111827"), "nd": ("#E5E7EB", "#6B7280"),
    "legal_ok": ("#D9F2E1", "#1E5631"), "legal_ko": ("#F8D4D4", "#7F1D1D"),
    "points_pos": ("#FDE2E2", "#991B1B"), "points_neg": ("#DCFCE7", "#166534"),
    "header": ("#1F3A5F", "#FFFFFF"), "section": ("#E8EEF5", "#1F3A5F"),
}
CELL_MEANING = {
    "vote": "La couche classe la parcelle en forêt au 31/12/2020 (au-delà du seuil) : elle vote « forêt ».",
    "perte": "La couche détecte une perte de couvert après 2020 dans la forêt 2020, au-delà des seuils.",
    "culture": "La couche voit une culture sur plus de la part seuil de la parcelle : usage agricole avant 2021.",
    "neutre": "La couche a été consultée et ne signale rien.",
    "nd": "Couche non disponible pour cette parcelle (non demandée, hors couverture ou injoignable).",
}
LEGALITY_STYLE = {"Non conforme": "legal_ko", "Conforme": "legal_ok"}


def risk_code(risk):
    return RISK_CODES.get(risk, REJECTED_CODE)


def forest_code(state):
    return FOREST_CODES.get(state, "")


def reason_code(reason):
    return REASON_CODES.get(reason, UNKNOWN_REASON)


def forest_cell(pct, t):
    if pct is None:
        return "nd"
    return "vote" if pct >= t["min_forest_share"] else "neutre"


def loss_cell(value, t):
    if value is None:
        return "nd"
    return "perte" if value["ha"] >= t["min_loss_ha"] or value["pct"] >= t["min_loss_pct"] else "neutre"


def crop_cell(pct, t):
    if pct is None:
        return "nd"
    return "culture" if pct > t["commodity_share_low"] else "neutre"


def points_style(points):
    if points is None:
        return "nd"
    return "points_pos" if points > 0 else ("points_neg" if points < 0 else "neutre")
