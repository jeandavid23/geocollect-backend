# Copie générée par scripts/sync_reports.py du plugin Deforestation check : NE PAS MODIFIER ICI.
# -*- coding: utf-8 -*-
"""
dd_report_score.py
==================
Preuve du score dans le rapport de diligence raisonnée : barème publié
(méthodologie) et tableau couche par couche de chaque parcelle à risque
(annexes). Le calcul est fait par le moteur commun (eudr_evidence/score.py) ;
ce module ne fait que le mettre en page.
"""

from html import escape

from eudr_evidence import dd
from eudr_evidence.catalog import COMMODITY_LABELS, FOREST_LABELS, LOSS_LABELS
from eudr_evidence.config import RISK_LABELS, SCORE_VERSION, SCORE_WEIGHTS

MAX_PROOFS = 200        # au-delà, le détail de chaque parcelle est dans parcelles.xlsx (colonne detail_score)
GROUPS = (("forest2020", "Forêt au 31/12/2020 (la couche classe ≥ le seuil de la parcelle en forêt)", FOREST_LABELS),
          ("loss_post2020", "Perte après 2020 dans la forêt 2020 (au-delà des seuils de surface ou de part)",
           LOSS_LABELS),
          ("crop", "Usage agricole avant 2021 (culture sur plus de la part seuil de la parcelle)", COMMODITY_LABELS))
CONTEXT_LABELS = {"rdue_illegal": "Parcelle illégale selon la matrice RDUE",
                  "protected_full": "Aire protégée au-delà du seuil",
                  "protected_partial": "Aire protégée sous le seuil"}


def e(x):
    return escape("" if x is None else str(x))


def _table(rows, head):
    th = "".join(f"<th bgcolor='#e5e7eb' align='left'>{e(h)}</th>" for h in head)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table width='100%' cellspacing='0' cellpadding='3' border='1'><tr>{th}</tr>{body}</table>"


def _signed(points):
    return f"+{points}" if points > 0 else (f"−{abs(points)}" if points < 0 else "0")


def scale_rows():
    """[(groupe, couche, points)] du barème publié."""
    rows = []
    for key, title, labels in GROUPS:
        for src, pts in SCORE_WEIGHTS[key].items():
            if key == "crop" and src == "cacao":       # même carte FDaP que « cacao_fdap » (chemin Earth Engine serveur)
                continue
            rows.append((title, labels.get(src, src), _signed(pts)))
    rows.append((GROUPS[2][1], "Perturbation avant 2020 (Hansen, TMF)", _signed(SCORE_WEIGHTS["predisturbance"])))
    for src, pts in SCORE_WEIGHTS["context"].items():
        rows.append(("Contexte (compté une seule fois : le plus fort)", CONTEXT_LABELS[src], _signed(pts)))
    rows.append(("Information (sans points)", "Type de forêt 2020 — JRC GFT : primaire, régénération, plantée", "0"))
    return rows


def scale_html():
    rows = [[e(g), e(c), f"<b>{e(p)}</b>"] for g, c, p in scale_rows()]
    return (f"<p><b>Barème du score final</b> ({e(SCORE_VERSION)}) — score = somme des points des couches, "
            "borné entre 0 et 100 ; une couche non disponible n'apporte aucun point et est signalée comme telle. "
            "Le niveau de risque est fixé par les règles ci-dessus ; le score en donne la preuve détaillée.</p>"
            + _table(rows, ["Groupe", "Couche", "Points"]))


def parcel_proof_html(label, classification):
    """Tableau de preuve d'une parcelle : ce que chaque couche a observé et les points qu'elle apporte."""
    c = classification or {}
    detail = c.get("score_detail")
    if not detail:
        return ""
    rows = [[e(layer), e(obs), f"<b>{e(pts)}</b>" if pts not in ("0", "—") else e(pts), e(_signed(mx))]
            for layer, obs, pts, mx in dd.score_rows(detail)]
    risk = RISK_LABELS["fr"].get(c.get("risk"), "")
    return (f"<p><b>{e(label)}</b> — risque {e(risk.lower())}, <b>score {e(detail['total'])}/100</b> "
            f"({e(dd.score_text(detail))})</p>"
            + _table(rows, ["Couche", "Observation sur la parcelle", "Points", "Max"]))


def proofs_html(stats):
    """Preuves détaillées des parcelles à vérifier ou à risque élevé (les plus hauts scores d'abord)."""
    risky = sorted(stats.at_risk(), key=lambda r: -(stats.cls(r).get("score") or 0))
    if not risky:
        return ""
    out = ("<p><b>Preuve du score, couche par couche</b> — parcelles à vérifier ou à risque élevé "
           f"({len(risky)})</p>")
    for r in risky[:MAX_PROOFS]:
        out += parcel_proof_html(stats.label(r), stats.cls(r))
    if len(risky) > MAX_PROOFS:
        out += (f"<p><i>{len(risky) - MAX_PROOFS} autre(s) parcelle(s) : détail dans parcelles.xlsx "
                "(colonne detail_score).</i></p>")
    return out
