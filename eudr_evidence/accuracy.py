"""
Mesure de fiabilité de l'outil (validation statistique).

Méthode de référence pour évaluer une carte ou une classification (Olofsson et al. 2014, « Good practices for
estimating area and assessing accuracy of land change », Remote Sensing of Environment 148 ; Stehman 2014, « Estimating
area and map accuracy for stratified random sampling when the strata are different from the map classes »,
Int. J. Remote Sensing 35) — celle que le JRC applique à sa carte forêt 2020 :

  1. échantillon aléatoire STRATIFIÉ par niveau de risque attribué par l'outil (graine enregistrée : reproductible) ;
  2. vérité de référence établie à l'aveugle (terrain, images très haute résolution) : « déforestation après le
     31/12/2020 » oui / non / indéterminé ;
  3. estimateurs pondérés par la taille de chaque strate, avec erreur type et intervalle de confiance à 95 %.

Unité : la parcelle (estimations en nombre de parcelles, pas en surface). Les « indéterminé » sont exclus des calculs
et comptés à part (s'ils sont nombreux, les estimations peuvent être biaisées : à dire dans le rapport).
"""
import math
import random

MAP_CLASSES = ("faible", "a_verifier", "eleve")
FLAGGED = ("a_verifier", "eleve")          # parcelles que l'outil signale (non déclarables sans vérification)
REF_YES, REF_NO, REF_UNKNOWN = "oui", "non", "indetermine"
REFERENCES = (REF_YES, REF_NO, REF_UNKNOWN)
Z95 = 1.96
SMALL_COUNT = 5                            # moins de 5 cas observés : intervalle normal seulement indicatif
DEFAULT_TOTAL = 150
DEFAULT_MINIMUM = 30                       # Olofsson : 50 à 100 par classe idéalement ; 30 au strict minimum

METRICS = {
    "prevalence": "Part réelle des parcelles déforestées après 2020 (toutes classes)",
    "missed_rate": "Parcelles classées « faible » mais déforestées (manquées par l'outil)",
    "precision_high": "Parcelles classées « élevé » réellement déforestées",
    "verify_positive_rate": "Parcelles « à vérifier » réellement déforestées",
    "sensitivity": "Sensibilité : part des parcelles déforestées que l'outil signale (à vérifier ou élevé)",
    "false_alarm": "Fausses alertes : part des parcelles non déforestées que l'outil signale",
    "binary_accuracy": "Exactitude : outil et référence d'accord (signalée = déforestée, faible = non déforestée)",
}


# ── Plan d'échantillonnage ──────────────────────────────────────────────────────────────────────
def allocate(strata_sizes, total=DEFAULT_TOTAL, minimum=DEFAULT_MINIMUM):
    """
    Effectif à vérifier par strate : proportionnel à la taille, relevé au minimum pour les petites strates (sinon
    les classes rares — « élevé » — seraient à peine vérifiées), jamais plus que la strate. Somme = total (ou moins
    si la population est plus petite).
    """
    sizes = {k: int(v) for k, v in strata_sizes.items() if int(v) > 0}
    total = min(int(total), sum(sizes.values()))
    fixed = {}
    while True:
        free = {k: v for k, v in sizes.items() if k not in fixed}
        left = total - sum(fixed.values())
        pop = sum(free.values())
        newly = {k: min(minimum, v) for k, v in free.items() if pop and left * v / pop < min(minimum, v)}
        if not newly:
            break
        fixed.update(newly)
    free = {k: v for k, v in sizes.items() if k not in fixed}
    left = total - sum(fixed.values())
    out = dict(fixed)
    out.update(_largest_remainder(free, left))
    return {k: out.get(k, 0) for k in strata_sizes}


def _largest_remainder(sizes, total):
    pop = sum(sizes.values())
    if not pop or total <= 0:
        return {k: 0 for k in sizes}
    raw = {k: total * v / pop for k, v in sizes.items()}
    out = {k: min(int(math.floor(x)), sizes[k]) for k, x in raw.items()}
    for k in sorted(raw, key=lambda k: raw[k] - math.floor(raw[k]), reverse=True):
        if sum(out.values()) >= total:
            break
        if out[k] < sizes[k]:
            out[k] += 1
    return out


def draw_sample(population, allocation, seed):
    """
    population = [(clé, strate)] ; tirage aléatoire simple sans remise dans chaque strate, reproductible (graine).
    Renvoie [{sample_id, key, stratum}] dans un ordre mélangé (le vérificateur ne devine pas la strate par l'ordre).
    """
    rng = random.Random(seed)  # nosec B311 (tirage statistique reproductible, pas de la cryptographie)
    picked = []
    for stratum in sorted(allocation):
        keys = sorted(k for k, s in population if s == stratum)
        n = min(allocation[stratum], len(keys))
        picked += [(k, stratum) for k in rng.sample(keys, n)]
    rng.shuffle(picked)
    return [{"sample_id": f"V{i:03d}", "key": k, "stratum": s} for i, (k, s) in enumerate(picked, start=1)]


# ── Estimateurs (Stehman 2014 : proportion et ratio en échantillonnage stratifié) ───────────────
def _var_terms(values_by_stratum):
    """{strate: [valeurs]} -> {strate: (n, moyenne)}."""
    return {h: (len(v), sum(v) / len(v)) for h, v in values_by_stratum.items() if v}


def _cov(a, b):
    n = len(a)
    if n < 2:
        return None
    ma, mb = sum(a) / n, sum(b) / n
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (n - 1)


def _ratio(sizes, units, y_fn, x_fn, strata=None):
    """
    R = Ŷ / X̂ avec Ŷ = Σ N_h ȳ_h ; variance (Stehman 2014, éq. 28) :
    V(R) = 1/X̂² Σ N_h² (1 − n_h/N_h) (s²_yh + R² s²_xh − 2R s_xyh) / n_h.
    `strata` limite l'estimation à certaines strates (ex. P(déforestée | faible)).
    """
    strata = strata or [h for h in sizes if sizes[h] > 0]
    missing = [h for h in strata if sizes.get(h, 0) > 0 and not units.get(h)]
    if missing:
        return {"value": None, "se": None, "warning": "strate non vérifiée : " + ", ".join(missing)}
    ys = {h: [y_fn(u) for u in units[h]] for h in strata if sizes.get(h, 0) > 0}
    xs = {h: [x_fn(u) for u in units[h]] for h in strata if sizes.get(h, 0) > 0}
    y_hat = sum(sizes[h] * sum(v) / len(v) for h, v in ys.items())
    x_hat = sum(sizes[h] * sum(v) / len(v) for h, v in xs.items())
    if x_hat == 0:
        return {"value": None, "se": None, "warning": "aucun cas de référence pour cet indicateur"}
    r = y_hat / x_hat
    var, approx = 0.0, False
    for h in ys:
        n, big_n = len(ys[h]), sizes[h]
        fpc = 1 - n / big_n
        if fpc <= 0:
            continue
        syy, sxx, sxy = _cov(ys[h], ys[h]), _cov(xs[h], xs[h]), _cov(xs[h], ys[h])
        if syy is None:
            approx = True
            continue
        var += big_n ** 2 * fpc * (syy + r * r * sxx - 2 * r * sxy) / n
    return {"value": r, "se": math.sqrt(max(var, 0.0)) / x_hat, "warning": "une seule parcelle dans une strate"
            if approx else ""}


def _finish(m, cases):
    """Intervalle à 95 % borné à [0, 1] et avertissement si peu de cas observés."""
    if m["value"] is None:
        return {**m, "ci_low": None, "ci_high": None, "cases": cases}
    lo, hi = m["value"] - Z95 * m["se"], m["value"] + Z95 * m["se"]
    warning = m.get("warning") or ""
    if cases < SMALL_COUNT:
        warning = (warning + " ; " if warning else "") + f"moins de {SMALL_COUNT} cas observés : intervalle indicatif"
    return {**m, "ci_low": max(0.0, lo), "ci_high": min(1.0, hi), "cases": cases, "warning": warning}


def estimate(strata_sizes, samples):
    """
    strata_sizes = {strate: N_h} (parcelles de la population, par niveau de risque attribué par l'outil) ;
    samples = [{stratum, reference}] avec reference ∈ oui / non / indetermine.
    """
    for s in samples:
        if s.get("reference") not in REFERENCES:
            raise ValueError(f"Référence invalide « {s.get('reference')} » (attendu : oui, non, indetermine).")
    counts = {h: {r: 0 for r in REFERENCES} for h in strata_sizes}
    for s in samples:
        counts.setdefault(s["stratum"], {r: 0 for r in REFERENCES})[s["reference"]] += 1
    used = [s for s in samples if s["reference"] != REF_UNKNOWN]
    units = {h: [s for s in used if s["stratum"] == h] for h in strata_sizes}
    sizes = {h: int(n) for h, n in strata_sizes.items()}
    is_d = lambda u: 1.0 if u["reference"] == REF_YES else 0.0             # noqa: E731
    is_n = lambda u: 1.0 - is_d(u)                                          # noqa: E731
    flagged = lambda u: 1.0 if u["stratum"] in FLAGGED else 0.0             # noqa: E731
    one = lambda u: 1.0                                                     # noqa: E731
    agree = lambda u: 1.0 if flagged(u) == is_d(u) else 0.0                 # noqa: E731
    d_cases = sum(is_d(u) for u in used)
    within = lambda h: _finish(_ratio(sizes, units, is_d, one, [h]), sum(is_d(u) for u in units.get(h, [])))  # noqa: E731
    out = {
        "prevalence": _finish(_ratio(sizes, units, is_d, one), d_cases),
        "missed_rate": within("faible"),
        "precision_high": within("eleve"),
        "verify_positive_rate": within("a_verifier"),
        "sensitivity": _finish(_ratio(sizes, units, lambda u: flagged(u) * is_d(u), is_d), d_cases),
        "false_alarm": _finish(_ratio(sizes, units, lambda u: flagged(u) * is_n(u), is_n), len(used) - d_cases),
        "binary_accuracy": _finish(_ratio(sizes, units, agree, one), len(used)),
    }
    return {**out, "counts": counts, "strata_sizes": sizes, "n_used": len(used),
            "n_unknown": len(samples) - len(used), "method": "Olofsson et al. 2014 ; Stehman 2014 (IC 95 %)"}


# ── Restitution ─────────────────────────────────────────────────────────────────────────────────
def fmt_pct(v):
    return "—" if v is None else f"{100 * v:.1f} %".replace(".", ",")


def metric_text(m):
    if m["value"] is None:
        return f"non estimable ({m.get('warning', '')})"
    return f"{fmt_pct(m['value'])} [IC 95 % : {fmt_pct(m['ci_low'])} – {fmt_pct(m['ci_high'])}]"


def summary_text(result):
    """Phrase de synthèse pour le rapport."""
    return (f"Fiabilité mesurée sur {result['n_used']} parcelles vérifiées à l'aveugle (échantillon stratifié, "
            f"{result['n_unknown']} indéterminée(s) exclue(s)) : parcelles « faible » réellement déforestées "
            f"{metric_text(result['missed_rate'])} ; sensibilité {metric_text(result['sensitivity'])} ; "
            f"exactitude {metric_text(result['binary_accuracy'])}. Méthode : {result['method']}.")
