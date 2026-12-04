# Copie générée par scripts/sync_reports.py du plugin Deforestation check : NE PAS MODIFIER ICI.
# -*- coding: utf-8 -*-
"""
gee_history.py
==============
Historique satellite d'une parcelle (vérification visuelle des parcelles « à
vérifier » et « élevé ») : une image par année, de 2016 à aujourd'hui, lue
avec le compte Earth Engine de l'utilisateur.

  * Sentinel-2 (Copernicus, 10 m) à partir de 2016 : même produit (L1C
    harmonisé) pour toutes les années, donc comparable d'une année à l'autre ;
  * Landsat 8 (USGS, 30 m) pour 2013-2015 si l'on remonte plus loin.

Chaque image est la MÉDIANE des scènes de l'année, nuages masqués (Cloud
Score+ pour Sentinel-2, bande QA_PIXEL pour Landsat) : en zone tropicale
humide, une scène seule est presque toujours nuageuse. La période, le nombre
de scènes et la requête exacte sont enregistrés : l'image est reproductible.

Le NDVI moyen de la parcelle par année est un INDICE (chute de végétation
après 2020), pas une preuve : la preuve, c'est l'image regardée et la décision
humaine motivée.
"""

import csv
import datetime
import glob
import io
import json
import math
import os

CUTOFF_YEAR = 2020
HISTORY_DIR = "historique_satellite"   # sous-dossier du dossier d'analyse
RECORD_NAME = "historique.json"
DEFAULT_FIRST_YEAR = 2016
S2_FIRST_YEAR = 2016
L8_FIRST_YEAR = 2013
CONTEXT_MARGIN_M = 250            # marge autour de la parcelle pour voir le voisinage (lisières, défrichements)
THUMB_PX = 384
NDVI_SCALE_M = 10
NDVI_DROP = 0.15                  # baisse du NDVI moyen jugée nette (indice seulement)
STRETCH_PCT = (2, 98)             # étirement local du contraste (centiles de l'année de référence)
STATS_CHUNK = 50                  # parcelles par appel groupé de statistiques
STATS_CELL_DEG = 0.1              # un appel groupé ne couvre qu'un carré de 0,1° (~11 km) : images voisines seulement
STRETCH_WIDEN = 0.35              # marge de part et d'autre (absorbe la brume d'une année à l'autre)
M_PER_DEG = 111320.0

CS_ASSET = "GOOGLE/CLOUD_SCORE_PLUS/V1/S2_HARMONIZED"
CS_CLEAR = 0.60                   # seuil recommandé par Google pour Cloud Score+
L8_CLOUD_BITS = 0b11010           # QA_PIXEL : nuage dilaté (1), nuage (3), ombre (4)

SENSORS = {
    "s2": {"label": "Sentinel-2 (Copernicus)", "asset": "COPERNICUS/S2_HARMONIZED", "resolution_m": 10,
           "rgb": ["B4", "B3", "B2"], "nir_red": ["B8", "B4"], "vis": {"min": 0, "max": 3000, "gamma": 1.3},
           "licence": "Données Copernicus Sentinel, libres et ouvertes (usage commercial autorisé, attribution)"},
    "l8": {"label": "Landsat 8 (USGS/NASA)", "asset": "LANDSAT/LC08/C02/T1_L2", "resolution_m": 30,
           "rgb": ["SR_B4", "SR_B3", "SR_B2"], "nir_red": ["SR_B5", "SR_B4"], "vis": {"min": 0, "max": 0.3, "gamma": 1.3},
           "licence": "Landsat (USGS) : domaine public"},
}


# ── Années et périodes ──────────────────────────────────────────────────────────────────────────
def sensor_for_year(year):
    if year >= S2_FIRST_YEAR:
        return "s2"
    if year >= L8_FIRST_YEAR:
        return "l8"
    raise ValueError(f"Pas d'image annuelle comparable avant {L8_FIRST_YEAR} (année demandée : {year}).")


def history_years(first_year, today):
    return list(range(max(first_year, L8_FIRST_YEAR), today.year + 1))


def year_window(year, today):
    """(début, fin exclue) ISO ; l'année en cours s'arrête à aujourd'hui."""
    end = min(datetime.date(year + 1, 1, 1), today + datetime.timedelta(days=1))
    return f"{year}-01-01", end.isoformat()


def attribution(years):
    """Mentions obligatoires des sources, pour la planche et le dossier."""
    out = []
    s2 = sorted(y for y in years if sensor_for_year(y) == "s2")
    if s2:
        span = f"{s2[0]}-{s2[-1]}" if len(s2) > 1 else str(s2[0])
        out.append(f"Contient des données Copernicus Sentinel modifiées ({span}), traitées dans Google Earth Engine.")
    if any(sensor_for_year(y) == "l8" for y in years):
        out.append("Images Landsat 8 : avec l'aimable autorisation de l'U.S. Geological Survey.")
    return " ".join(out)


# ── Emprise ─────────────────────────────────────────────────────────────────────────────────────
def _coords(geometry):
    def walk(c):
        if isinstance(c[0], (int, float)):
            yield c
        else:
            for x in c:
                yield from walk(x)
    return list(walk(geometry["coordinates"]))


def context_bounds(geometry, margin_m=CONTEXT_MARGIN_M):
    """[ouest, sud, est, nord] de la parcelle + marge en mètres (WGS84)."""
    pts = _coords(geometry)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    dlat = margin_m / M_PER_DEG
    dlon = margin_m / (M_PER_DEG * max(math.cos(math.radians(sum(ys) / len(ys))), 0.01))
    return [min(xs) - dlon, min(ys) - dlat, max(xs) + dlon, max(ys) + dlat]


# ── Earth Engine ────────────────────────────────────────────────────────────────────────────────
def _collection(ee, sensor, region, start, end):
    s = SENSORS[sensor]
    col = ee.ImageCollection(s["asset"]).filterBounds(region).filterDate(start, end)
    if sensor == "s2":
        linked = col.linkCollection(ee.ImageCollection(CS_ASSET), ["cs"])
        clear = linked.map(lambda i: i.updateMask(i.select("cs").gte(CS_CLEAR)))
        return col, clear
    clear = col.map(lambda i: i.select("SR_B.").multiply(0.0000275).add(-0.2)
                    .updateMask(i.select("QA_PIXEL").bitwiseAnd(L8_CLOUD_BITS).eq(0)))
    return col, clear


def widen_stretch(stats, bands, reference_year):
    """Étirement {min, max} par bande à partir des centiles ; None si l'image de référence est vide."""
    lo_key, hi_key = (f"_p{STRETCH_PCT[0]}", f"_p{STRETCH_PCT[1]}")
    lows = [stats.get(b + lo_key) for b in bands]
    highs = [stats.get(b + hi_key) for b in bands]
    if any(v is None for v in lows + highs):
        return None
    width = max(h - lo for lo, h in zip(lows, highs))   # même gain pour les 3 bandes : pas de dérive de couleur
    pad = STRETCH_WIDEN * width
    mins = [lo - pad for lo in lows]                     # voile atmosphérique retiré bande par bande
    return {"min": mins, "max": [m + width + 2 * pad for m in mins], "gamma": 1.0, "reference_year": reference_year}


def reference_year(sensor):
    """Année de calage du contraste : 2020 pour Sentinel-2, dernière année Landsat sinon."""
    return CUTOFF_YEAR if sensor == "s2" else S2_FIRST_YEAR - 1


def year_meta(year, today, vis=None):
    """Capteur, période et requête exacte (reproductible) d'une année."""
    sensor = sensor_for_year(year)
    s = SENSORS[sensor]
    start, end = year_window(year, today)
    params = _vis_params(sensor, vis)
    return {"year": year, "sensor": sensor, "start": start, "end": end,
            "query": {"asset": s["asset"], "filterDate": [start, end], "composite": "median",
                      "cloud_mask": (f"{CS_ASSET} cs >= {CS_CLEAR}" if sensor == "s2" else "QA_PIXEL bits 1,3,4"),
                      "vis": {"bands": s["rgb"], **params}}}


def _vis_params(sensor, vis):
    return {k: vis[k] for k in ("min", "max", "gamma") if k in vis} if vis else dict(SENSORS[sensor]["vis"])


def chunks(items, size=STATS_CHUNK):
    return [items[i:i + size] for i in range(0, len(items), size)]


def spatial_chunks(parcels, size=STATS_CHUNK, cell_deg=STATS_CELL_DEG):
    """Lots de parcelles voisines (même carré de `cell_deg` degrés, au plus `size` par lot)."""
    cells = {}
    for p in parcels:
        pts = _coords(p["geometry"])
        cx = sum(q[0] for q in pts) / len(pts)
        cy = sum(q[1] for q in pts) / len(pts)
        cells.setdefault((math.floor(cx / cell_deg), math.floor(cy / cell_deg)), []).append(p)
    return [c for group in cells.values() for c in chunks(group, size)]


def stats_columns():
    """Colonnes du tableau de statistiques (NDVI par année, centiles de couleur par capteur)."""
    bands = sorted({b for s in SENSORS.values() for b in s["rgb"]}, reverse=True)
    pct = [f"{b}_p{q}" for b in bands for q in STRETCH_PCT]
    return ["k", "year", "scenes", "mean", "sensor"] + pct


def stats_table_url(ee, parcels, years, today):
    """
    Lien de téléchargement (CSV) des statistiques d'un lot de parcelles voisines : NDVI moyen et nombre de scènes
    par parcelle et par année, centiles de couleur de l'année de référence sur l'emprise de chaque parcelle.
    L'appel au client Earth Engine est court ; le calcul se fait au téléchargement (parallélisable).
    """
    fc = ee.FeatureCollection([ee.Feature(ee.Geometry(p["geometry"]), {"k": p["key"]}) for p in parcels])
    ctx = ee.FeatureCollection([ee.Feature(ee.Geometry.Rectangle(context_bounds(p["geometry"]), None, False),
                                           {"k": p["key"]}) for p in parcels])
    box = ctx.geometry().bounds()
    tables = []
    for year in years:
        sensor = sensor_for_year(year)
        start, end = year_window(year, today)
        raw, clear = _collection(ee, sensor, box, start, end)
        nd = clear.median().normalizedDifference(SENSORS[sensor]["nir_red"])
        tables.append(nd.reduceRegions(fc, ee.Reducer.mean(), NDVI_SCALE_M).map(
            lambda f, y=year, r=raw: f.set({"year": y, "scenes": r.filterBounds(f.geometry()).size()})))
    for sensor in sorted({sensor_for_year(y) for y in years}):
        s = SENSORS[sensor]
        start, end = year_window(reference_year(sensor), today)
        _raw, clear = _collection(ee, sensor, box, start, end)
        tables.append(clear.median().select(s["rgb"]).reduceRegions(
            ctx, ee.Reducer.percentile(list(STRETCH_PCT)), s["resolution_m"]).map(
            lambda f, name=sensor: f.set("sensor", name)))
    return ee.FeatureCollection(tables).flatten().getDownloadURL(filetype="csv", selectors=stats_columns())


def _num(value):
    try:
        return float(value) if value not in (None, "") else None
    except ValueError:
        return None


def parse_stats_csv(text):
    """Tableau CSV -> {clé: {"years": {année: {ndvi, scenes}}, "stretch": {capteur: vis ou None}}}."""
    out = {}
    for row in csv.DictReader(io.StringIO(text)):
        entry = out.setdefault(str(row["k"]), {"years": {}, "stretch": {}})
        if row.get("sensor"):
            props = {k: _num(v) for k, v in row.items()}
            entry["stretch"][row["sensor"]] = widen_stretch(props, SENSORS[row["sensor"]]["rgb"],
                                                            reference_year(row["sensor"]))
        elif row.get("year"):
            ndvi = _num(row.get("mean"))
            entry["years"][int(float(row["year"]))] = {"ndvi": round(ndvi, 3) if ndvi is not None else None,
                                                       "scenes": int(_num(row.get("scenes")) or 0)}
    return out


def filmstrip_url(ee, geometry, years, today, stretch):
    """UNE requête d'images par parcelle : les années empilées verticalement (une vignette par année)."""
    geom = ee.Geometry(geometry)
    box = ee.Geometry.Rectangle(context_bounds(geometry), None, False)
    outline = ee.Image().byte().paint(ee.FeatureCollection([ee.Feature(geom)]), 1, 2).visualize(palette=["ffff00"])
    frames = []
    for year in years:
        sensor = sensor_for_year(year)
        start, end = year_window(year, today)
        _raw, clear = _collection(ee, sensor, box, start, end)
        params = _vis_params(sensor, (stretch or {}).get(sensor))
        frames.append(clear.median().select(SENSORS[sensor]["rgb"]).visualize(**params).blend(outline))
    return ee.ImageCollection(frames).getFilmstripThumbURL({"region": box, "dimensions": THUMB_PX, "format": "png"})


def load_records(folder):
    """Historiques déjà produits dans un dossier d'analyse (un historique.json par parcelle), triés par parcelle."""
    if not folder:
        return []
    out = []
    for path in sorted(glob.glob(os.path.join(folder, HISTORY_DIR, "*", RECORD_NAME))):
        try:
            with open(path, encoding="utf-8") as fh:
                rec = json.load(fh)
        except (OSError, ValueError):
            continue                              # fichier illisible : ignoré (l'index CSV reste la trace)
        rec["folder"] = os.path.basename(os.path.dirname(path))
        out.append(rec)
    return out


# ── Indice NDVI ─────────────────────────────────────────────────────────────────────────────────
def ndvi_change(series, cutoff=CUTOFF_YEAR, threshold=NDVI_DROP):
    """
    Référence = NDVI moyen des années jusqu'à `cutoff` comprise ; signal si une année postérieure
    tombe d'au moins `threshold` sous cette référence. Indice seulement.
    """
    before = [s["ndvi"] for s in series if s["year"] <= cutoff and s.get("ndvi") is not None]
    after = [s for s in series if s["year"] > cutoff and s.get("ndvi") is not None]
    if not before or not after:
        return {"reference": None, "worst_year": None, "worst": None, "drop": None, "drop_after_cutoff": False,
                "threshold": threshold}
    reference = sum(before) / len(before)
    worst = min(after, key=lambda s: s["ndvi"])
    drop = reference - worst["ndvi"]
    return {"reference": round(reference, 3), "worst_year": worst["year"], "worst": worst["ndvi"],
            "drop": round(drop, 3), "drop_after_cutoff": drop >= threshold, "threshold": threshold}


def ndvi_text(change):
    if change.get("drop") is None:
        return "Indice NDVI : pas assez d'années avec image pour comparer avant et après 2020."
    if change["drop_after_cutoff"]:
        return (f"Indice NDVI : baisse nette en {change['worst_year']} ({_fr(change['worst'])} contre "
                f"{_fr(change['reference'])} jusqu'en {CUTOFF_YEAR}) — à confirmer sur les images.")
    return (f"Indice NDVI : pas de baisse nette après {CUTOFF_YEAR} (plus bas {_fr(change['worst'])} en "
            f"{change['worst_year']}, référence {_fr(change['reference'])}).")


def _fr(value):
    return f"{value:.2f}".replace(".", ",")
