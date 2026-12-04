"""
Score final de la parcelle, DÉTAILLÉ COUCHE PAR COUCHE (barème config.SCORE_WEIGHTS).

Chaque ligne dit ce que la couche a observé sur la parcelle et combien de points elle apporte ; le total est la somme
des points, bornée à 0-100. Une couche absente apparaît « non disponible » (points None) : le rapport montre ainsi ce
qui a été consulté et ce qui ne l'a pas été. Le score mesure la force des preuves ; le NIVEAU de risque reste fixé
par les règles de classify.py (logique WHISP).
"""
from .catalog import COMMODITY_LABELS, FOREST_LABELS, FOREST_SOURCES, LOSS_LABELS, LOSS_SOURCES
from .config import CROPS_NOT_FOR_RISK, SCORE_VERSION, SCORE_WEIGHTS

CORE_CROPS = ("plantation_tmf", "cacao_fdap", "cacao_eth", "cacao_bnetd")   # toujours listés (disponibles ou non)
SCORE_MIN, SCORE_MAX = 0, 100


def _line(key, group, label, observation, points, maximum):
    return {"key": key, "group": group, "label": label, "observation": observation, "points": points,
            "max": maximum}


def _pct(x):
    return f"{x:.1f}".replace(".", ",") + " %"


def _forest_lines(evidence, t):
    forest = evidence.get("forest2020") or {}
    out = []
    for src in FOREST_SOURCES:
        w = SCORE_WEIGHTS["forest2020"][src]
        label = f"Forêt 2020 — {FOREST_LABELS[src]}"
        if src not in forest:
            out.append(_line(f"forest:{src}", "forest2020", label, "non disponible", None, w))
            continue
        pct = forest[src]["pct"]
        votes = pct >= t["min_forest_share"]
        obs = f"forêt sur {_pct(pct)} de la parcelle " + ("(vote forêt)" if votes else
                                                          f"(sous le seuil de {_pct(t['min_forest_share'])})")
        out.append(_line(f"forest:{src}", "forest2020", label, obs, w if votes else 0, w))
    return out


def _loss_lines(evidence, t, forest_state):
    loss = evidence.get("loss_post2020") or {}
    out = []
    for src in LOSS_SOURCES:
        w = SCORE_WEIGHTS["loss_post2020"][src]
        label = f"Perte après 2020 — {LOSS_LABELS[src]}"
        if src not in loss:
            out.append(_line(f"loss:{src}", "loss_post2020", label, "non disponible", None, w))
            continue
        v = loss[src]
        signals = v["ha"] >= t["min_loss_ha"] or v["pct"] >= t["min_loss_pct"]
        if not signals:
            obs = "aucune perte dans la forêt 2020" if v["ha"] == 0 else \
                f"{v['ha']:.2f} ha, sous les seuils ({t['min_loss_ha']} ha / {_pct(t['min_loss_pct'])})"
            out.append(_line(f"loss:{src}", "loss_post2020", label, obs.replace(".", ","), 0, w))
            continue
        years = [y for y in (v.get("first_year"), v.get("last_year")) if y]
        when = "" if not years else (f" en {years[0]}" if years[0] == years[-1] else f" de {years[0]} à {years[-1]}")
        obs = f"{v['ha']:.2f} ha ({_pct(v['pct'])}){when}".replace(".", ",", 1)
        if forest_state == "non":
            out.append(_line(f"loss:{src}", "loss_post2020", label, obs + " — non comptée : pas de forêt 2020", 0, w))
        else:
            out.append(_line(f"loss:{src}", "loss_post2020", label, obs, w, w))
    return out


def _context_lines(context, t):
    w = SCORE_WEIGHTS["context"]
    rdue = (context or {}).get("rdue") or {}
    protected = (context or {}).get("protected") or []
    pa_pct = max([p.get("pct", 0) for p in protected] or [0.0])
    illegal = rdue.get("legalite") == "Non conforme"
    out = [_line("context:rdue_illegal", "context", "Légalité foncière (matrice RDUE)",
                 f"illégale : {rdue.get('zone') or rdue.get('category')}" if illegal else
                 (f"conforme : {rdue.get('category')}" if rdue.get("category") else "non renseignée"),
                 w["rdue_illegal"] if illegal else (0 if rdue.get("category") else None), w["rdue_illegal"])]
    if pa_pct >= t["protected_high_pct"]:
        pts, obs = w["protected_full"], f"{_pct(pa_pct)} dans une aire protégée (seuil {_pct(t['protected_high_pct'])})"
    elif pa_pct > 0:
        pts, obs = w["protected_partial"], f"{_pct(pa_pct)} dans une aire protégée (sous le seuil)"
    else:
        pts, obs = 0, "aucune aire protégée"
    out.append(_line("context:protected", "context", "Aires protégées (WDPA, KBA)", obs, pts, w["protected_full"]))
    # le contexte compte une seule fois : on garde le plus fort
    best = max(out, key=lambda l: l["points"] or 0)
    for line in out:
        if line is not best and line["points"]:
            line["observation"] += " — non cumulé (contexte compté une fois)"
            line["points"] = 0
    return out


def _crop_lines(evidence, t):
    crops = evidence.get("commodity2020") or {}
    out = []
    for key in list(CORE_CROPS) + [k for k in crops if k not in CORE_CROPS]:
        w = SCORE_WEIGHTS["crop"].get(key, SCORE_WEIGHTS["crop"]["cacao"])
        label = f"Culture en 2020 — {COMMODITY_LABELS.get(key, key)}"
        if key not in crops:
            out.append(_line(f"crop:{key}", "crop", label, "non disponible", None, w))
            continue
        pct = crops[key]["pct"]
        above = t["align_whisp"] and pct > t["commodity_share_low"]
        obs = f"{_pct(pct)} de la parcelle" + (" (usage agricole avant la date butoir)" if above else
                                               f" (sous le seuil de {_pct(t['commodity_share_low'])})")
        if key in CROPS_NOT_FOR_RISK:
            obs += " — non retenu pour le niveau de risque (modèle FDaP, comme WHISP)"
        out.append(_line(f"crop:{key}", "crop", label, obs, w if above else 0, w))
    pre = evidence.get("predisturbance_pct") or {}
    if pre:
        top = max(pre.values())
        above = t["align_whisp"] and top > t["predisturbance_share_low"]
        w = SCORE_WEIGHTS["predisturbance"]
        out.append(_line("crop:predisturbance", "crop", "Perturbation avant 2020 (Hansen, TMF)",
                         f"{_pct(top)} de la parcelle" + (" (défrichement ancien)" if above else ""),
                         w if above else 0, w))
    return out


def _info_lines(evidence):
    """Information sans points : types de forêt JRC GFT 2020 (WHISP ne les utilise pas pour les cultures pérennes)."""
    types = evidence.get("forest_type2020")
    label = "Type de forêt 2020 — JRC GFT (information)"
    if types is None:
        return [_line("info:gft2020", "info", label, "non disponible", None, 0)]
    obs = (f"primaire {_pct(types['primaire'])}, régénération naturelle {_pct(types['regeneration'])}, "
           f"plantée {_pct(types['plantee'])}")
    return [_line("info:gft2020", "info", label, obs, 0, 0)]


def score_breakdown(evidence, context=None, t=None, forest_state=None):
    """{"total", "lines": [...], "version"} ; total = somme des points, bornée à 0-100."""
    from .classify import forest_vote
    from .config import thresholds
    t = t or thresholds()
    if forest_state is None:
        forest_state = forest_vote(evidence, t)[0]
    lines = (_forest_lines(evidence, t) + _loss_lines(evidence, t, forest_state) + _context_lines(context, t)
             + _crop_lines(evidence, t) + _info_lines(evidence))
    raw = sum(l["points"] for l in lines if l["points"])
    return {"total": int(min(SCORE_MAX, max(SCORE_MIN, raw))), "raw": raw, "lines": lines, "version": SCORE_VERSION}
