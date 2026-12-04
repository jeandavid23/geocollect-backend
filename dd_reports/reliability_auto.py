# Copie générée par scripts/sync_reports.py du plugin Deforestation check : NE PAS MODIFIER ICI.
# -*- coding: utf-8 -*-
"""
reliability_auto.py
===================
Indicateurs AUTOMATIQUES de fiabilité d'une analyse, calculables sans vérification terrain (feuille « Fiabilité ») :
concordance avec un outil indépendant (WHISP, FAO), accord entre les cartes de forêt 2020, confirmation des pertes
par plusieurs sources, couverture des données, corrections de géométrie, avancement des vérifications.

Ce sont des indices de cohérence, pas une mesure d'erreur : seule la vérification à l'aveugle d'un échantillon
(validation.py, estimateurs d'Olofsson) chiffre les erreurs avec un intervalle de confiance.
"""

from . import gee_history
from eudr_evidence.config import thresholds

AT_RISK = ("a_verifier", "eleve")


def _pct(n, d):
    return round(100.0 * n / d, 1) if d else None


def _forest_agreement(results, t):
    """Parcelles où toutes les cartes disponibles disent la même chose (toutes « forêt » ou aucune)."""
    unanimous = compared = 0
    for r in results:
        maps = (r.get("evidence") or {}).get("forest2020") or {}
        if len(maps) < 2:
            continue
        votes = sum(1 for v in maps.values() if (v.get("pct") or 0) >= t["min_forest_share"])
        compared += 1
        unanimous += votes in (0, len(maps))
    return unanimous, compared


def _whisp(results, summary):
    pairs = [(r["classification"].get("risk"), r.get("whisp_risk")) for r in results if r.get("whisp_risk")]
    matrix = {}
    for ours, theirs in pairs:
        matrix[(ours, theirs)] = matrix.get((ours, theirs), 0) + 1
    return {"executed": bool(pairs), "compared": len(pairs), "rate": (summary or {}).get("whisp_concordance_rate"),
            "matrix": matrix}


def indicators(analysis):
    t = analysis.get("thresholds") or thresholds()
    results = [r for r in analysis.get("results") or [] if r and not r.get("rejected")]
    forest_parcels = [r for r in results if (r.get("classification") or {}).get("forest2020") in ("oui", "incertain")]
    loss_counts = [len((r.get("classification") or {}).get("loss_sources") or []) for r in forest_parcels]
    unanimous, compared = _forest_agreement(results, t)
    at_risk = [r for r in results if (r.get("classification") or {}).get("risk") in AT_RISK]
    decided_keys = {d.get("parcel_key") for d in analysis.get("decisions") or []}
    corrections = [((r.get("geometry_report") or {}).get("correction") or {}).get("kind") for r in results]
    history = gee_history.load_records(analysis.get("folder"))
    summary = analysis.get("summary") or {}
    return {
        "analysed": len(results),
        "rejected": sum(1 for r in analysis.get("results") or [] if r and r.get("rejected")),
        "whisp": _whisp(results, summary),
        "forest_compared": compared, "forest_unanimous": unanimous, "forest_unanimous_pct": _pct(unanimous, compared),
        "forest_parcels": len(forest_parcels),
        "loss_two_plus": sum(1 for n in loss_counts if n >= 2), "loss_one": sum(1 for n in loss_counts if n == 1),
        "loss_none": sum(1 for n in loss_counts if n == 0),
        "datasets": len(analysis.get("datasets_used") or []),
        "unavailable": summary.get("layers_unavailable") or (analysis.get("manifest") or {}).get("layers_unavailable")
        or [],
        "corrected_invalid": corrections.count("invalide"), "corrected_rounding": corrections.count("arrondi"),
        "at_risk": len(at_risk), "decided": sum(1 for r in at_risk if str(r["id"]) in decided_keys),
        "history": len(history), "history_drop": sum(1 for h in history if (h.get("ndvi") or {}).get("drop_after_cutoff")),
    }
