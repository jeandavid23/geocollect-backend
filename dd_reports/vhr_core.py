# Copie générée par scripts/sync_reports.py du plugin Deforestation check : NE PAS MODIFIER ICI.
# -*- coding: utf-8 -*-
"""
vhr_core.py
===========
Logique SANS Qt de l'imagerie très haute résolution datée (Esri World Imagery Wayback) : versions, tuiles, dates
de prise de vue, contrôle des nuages, choix de la meilleure image. Partagée par le plugin (vhr_imagery, rendu Qt)
et par les serveurs (vhr_server, rendu Pillow) — voir vhr_imagery pour la méthode.
"""

import datetime
import json
import math
import os
import time
import urllib.parse
import urllib.request
import colorsys

CONFIG_URL = "https://s3-us-west-2.amazonaws.com/config.maptiles.arcgis.com/waybackconfig.json"
WB = "https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery"
TILEMAP = WB + "/MapServer/tilemap/{rel}/{z}/{row}/{col}/1/1"
TILE_TEMPLATE = WB + "/WMTS/1.0.0/default028mm/MapServer/tile/{rel}/{level}/{row}/{col}"
ALLOWED_HOSTS = {"s3-us-west-2.amazonaws.com", "wayback.maptiles.arcgis.com", "metadata.maptiles.arcgis.com"}
CUTOFF = "2020-12-31"
ZOOMS = (18, 17, 16)
TILE_PX = 256
PAD = 0.6                         # marge autour de la parcelle (part de son emprise)
OUTLINE_COLOR = "#FFEB3B"
OUTLINE_PX = 3
TIMEOUT_S = 30
WORKERS = 8
CACHE_MAX_AGE_S = 7 * 24 * 3600
MAX_CLOUD_PCT = 20.0              # au-delà, on essaie la prise de vue précédente
MAX_TRIES = 4                     # prises de vue distinctes essayées au plus
RECENT_RELEASES = 6               # versions les plus récentes examinées, puis la dernière de chaque année
CLOUD_LIGHTNESS = 0.55            # mesuré sur des voiles réels (175, 182, 149) et du sol nu (143, 129, 93)
CLOUD_SATURATION = 0.30
from .imagery_credits import ATTRIBUTION  # noqa: E402,F401  (réexporté)


def cache_path():
    return os.path.join(os.path.expanduser("~"), ".cache", "eudr_evidence", "wayback_config.json")


def fetch(url, get=None):
    """Contenu d'une URL https d'un hôte autorisé (get = fonction de test remplaçant le réseau)."""
    u = urllib.parse.urlparse(url)
    if u.scheme != "https" or u.hostname not in ALLOWED_HOSTS:
        raise ValueError(f"URL refusée : {url}")
    if get is not None:
        return get(url)
    req = urllib.request.Request(url, headers={"User-Agent": "QGIS-Deforestation-check"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:  # nosec B310 (schéma et hôte vérifiés)
        return resp.read()


def _json(url, get=None):
    return json.loads(fetch(url, get).decode("utf-8"))


# ── Versions Wayback ────────────────────────────────────────────────────────────────────────────
def releases(get=None, cache=""):
    """[{id, date, title, metadata}] triées par date ; [] si le catalogue est injoignable. Cache de 7 jours."""
    path = cache_path() if cache == "" else cache
    config = None
    if path and os.path.exists(path) and time.time() - os.path.getmtime(path) < CACHE_MAX_AGE_S:
        with open(path, encoding="utf-8") as fh:
            config = json.load(fh)
    if config is None:
        try:
            config = _json(CONFIG_URL, get)
        except (OSError, ValueError):
            return []
        if path:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(config, fh)
    out = []
    for rel, item in config.items():
        title = item.get("itemTitle", "")
        date = title[-11:-1] if title.endswith(")") else ""
        if len(date) == 10:
            out.append({"id": str(rel), "date": date, "title": title, "metadata": item.get("metadataLayerUrl", "")})
    return sorted(out, key=lambda r: r["date"])


def pick(rels, cutoff=CUTOFF):
    """(dernière version ≤ date butoir, version la plus récente), None si absente."""
    before = [r for r in rels if r["date"] <= cutoff]
    return (before[-1] if before else None), (rels[-1] if rels else None)


# ── Géométrie des tuiles (Web Mercator) ─────────────────────────────────────────────────────────
def lonlat_to_pixel(lon, lat, z):
    """Pixel global (x, y) au zoom z."""
    n = TILE_PX * 2 ** z
    x = (lon + 180.0) / 360.0 * n
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
    return x, y


def _coords(geometry):
    def walk(c):
        if isinstance(c[0], (int, float)):
            yield c
        else:
            for x in c:
                yield from walk(x)
    return list(walk(geometry["coordinates"]))


def _rings(geometry):
    if geometry["type"] == "Polygon":
        return geometry["coordinates"]
    if geometry["type"] == "MultiPolygon":
        return [ring for poly in geometry["coordinates"] for ring in poly]
    return []


def _window(geometry, z, size):
    """Fenêtre de pixels globaux (x0, y0, x1, y1) centrée sur la parcelle, marge PAD, au rapport largeur/hauteur."""
    pts = [lonlat_to_pixel(c[0], c[1], z) for c in _coords(geometry)]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    w, h = (max(xs) - min(xs)) or 1.0, (max(ys) - min(ys)) or 1.0
    side = max(w, h) * (1 + 2 * PAD)
    ratio = size[0] / size[1]
    ww, hh = (side * ratio, side) if ratio >= 1 else (side, side / ratio)
    cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
    return cx - ww / 2, cy - hh / 2, cx + ww / 2, cy + hh / 2


# ── Tuiles ──────────────────────────────────────────────────────────────────────────────────────
def _tilemap(rel, z, row, col, get):
    """Version qui contient réellement la tuile, ou None si elle n'existe pas à ce zoom."""
    try:
        tm = _json(TILEMAP.format(rel=rel, z=z, row=row, col=col), get)
    except (OSError, ValueError):
        return None
    if not (tm.get("data") or [0])[0]:
        return None
    return str((tm.get("select") or [rel])[0])


def best_zoom(release, geometry, get=None):
    """Zoom le plus fin où la tuile centrale de la parcelle existe dans cette version."""
    pts = _coords(geometry)
    lon, lat = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
    for z in ZOOMS:
        x, y = lonlat_to_pixel(lon, lat, z)
        if _tilemap(release["id"], z, int(y // TILE_PX), int(x // TILE_PX), get):
            return z
    return None


def capture(release, geometry, get=None):
    """Date de prise de vue, résolution et satellite de l'image affichée (couche la plus fine)."""
    pts = _coords(geometry)
    lon, lat = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
    q = urllib.parse.urlencode({"geometry": f"{lon},{lat}", "geometryType": "esriGeometryPoint", "sr": 4326,
                                "layers": "all", "tolerance": 0, "returnGeometry": "false", "f": "json",
                                "mapExtent": f"{lon - 0.002},{lat - 0.002},{lon + 0.002},{lat + 0.002}",
                                "imageDisplay": "400,400,96"})
    try:
        results = _json(f"{release['metadata']}/identify?{q}", get).get("results") or []
    except (OSError, ValueError):
        return None
    if not results:
        return None
    a = min(results, key=lambda r: r.get("layerId", 99))["attributes"]
    raw = str(a.get("SRC_DATE") or "")
    date = f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}" if len(raw) >= 8 and raw[:8].isdigit() else None
    try:
        res = round(float(a.get("SRC_RES")), 2)
    except (TypeError, ValueError):
        res = None
    return {"date": date, "res_m": res, "sensor": a.get("SRC_DESC") or "", "provider": a.get("NICE_DESC") or ""}


def candidates(rels, side):
    """Versions à examiner, de la plus récente à la plus ancienne : les RECENT_RELEASES dernières, puis une par an."""
    pool = [r for r in reversed(rels) if (r["date"] <= CUTOFF) == (side == "before")]
    out, years = list(pool[:RECENT_RELEASES]), set()
    for r in pool[RECENT_RELEASES:]:
        if r["date"][:4] not in years and r["date"][:4] not in {x["date"][:4] for x in out}:
            years.add(r["date"][:4])
            out.append(r)
    return out


def tile_bytes(rel, z, row, col, get=None):
    """Octets de la tuile (dans la version qui la contient réellement), ou None."""
    holder = _tilemap(rel, z, row, col, get)
    if holder is None:
        return None
    try:
        return fetch(TILE_TEMPLATE.format(rel=holder, level=z, row=row, col=col), get)
    except (OSError, ValueError):
        return None


def tile_range(window):
    x0, y0, x1, y1 = window
    return range(int(x0 // TILE_PX), int(x1 // TILE_PX) + 1), range(int(y0 // TILE_PX), int(y1 // TILE_PX) + 1)


def outline_pixels(geometry, z, window, width, height):
    """Contours de la parcelle en pixels de l'image finale : [[(x, y), …] par anneau]."""
    x0, y0, x1, y1 = window
    sx, sy = width / (x1 - x0), height / (y1 - y0)
    return [[((x - x0) * sx, (y - y0) * sy) for x, y in (lonlat_to_pixel(c[0], c[1], z) for c in ring)]
            for ring in _rings(geometry)]


def is_cloud(r, g, b):
    """Nuage ou voile : clair et peu saturé (TSL), le sol nu restant plus sombre."""
    _h, light, sat = colorsys.rgb_to_hls(r / 255.0, g / 255.0, b / 255.0)
    return light > CLOUD_LIGHTNESS and sat < CLOUD_SATURATION


def central_samples(width, height):
    """Points échantillonnés dans la zone centrale de l'image (la parcelle), pour la mesure des nuages."""
    k = 1.0 / (1 + 2 * PAD)
    x0, y0 = int(width * (1 - k) / 2), int(height * (1 - k) / 2)
    step = max(1, int(min(width, height) * k / 60))
    return [(x, y) for y in range(y0, height - y0, step) for x in range(x0, width - x0, step)]


def choose(geometry, rels, side, size, get=None, render_fn=None, cloud_fn=None):
    """
    Meilleure image « before » (versions ≤ date butoir) ou « after » (versions postérieures) : de la plus récente à
    la plus ancienne, une prise de vue par date distincte, MAX_TRIES au plus ; la première peu nuageuse, sinon la
    moins nuageuse (signalée dans la légende).
    """
    best, seen, tries = (None, None), set(), 0
    for rel in candidates(rels, side):
        if tries >= MAX_TRIES:
            break
        shot = capture(rel, geometry, get)
        key = (shot or {}).get("date") or f"inconnue-{rel['id']}"
        if key in seen:
            continue
        if side == "after" and (shot or {}).get("date") and shot["date"] <= CUTOFF:
            seen.add(key)                  # version récente qui réaffiche une vieille prise de vue : pas « récente »
            continue
        seen.add(key)
        img, info = render_fn(geometry, rel, size, get, shot=shot)
        if img is None:
            continue
        tries += 1
        info["cloud_pct"] = round(cloud_fn(img), 1)
        if best[1] is None or info["cloud_pct"] < best[1]["cloud_pct"]:
            best = (img, info)
        if info["cloud_pct"] < MAX_CLOUD_PCT:
            break
    return best


def _fr_date(iso):
    try:
        return datetime.date.fromisoformat(iso).strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        return "date inconnue"


def caption(info):
    """Légende d'une vignette : source, date de prise de vue, résolution, version Wayback."""
    c = info.get("capture") or {}
    who = " ".join(x for x in (c.get("provider"), c.get("sensor")) if x) or "Esri World Imagery"
    res = f"{c['res_m']:.2f} m".replace(".", ",") if c.get("res_m") else "résolution inconnue"
    text = (f"{who} — prise de vue du {_fr_date(c.get('date'))} — {res} "
            f"(Esri Wayback, version du {_fr_date(info['release']['date'])})")
    if info.get("cloud_pct", 0) >= MAX_CLOUD_PCT:
        text += f" — nuages sur {info['cloud_pct']:.0f} % de la parcelle (aucune prise de vue plus dégagée)"
    return text
