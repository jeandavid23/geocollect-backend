# Copie générée par scripts/sync_reports.py du plugin Deforestation check : NE PAS MODIFIER ICI.
# -*- coding: utf-8 -*-
"""
Images très haute résolution datées (Esri World Imagery Wayback) pour les fiches des rapports serveur, rendues avec
Pillow — même logique que le plugin (vhr_core : versions, dates de prise de vue, choix sans nuages, image récente
prise après 2020 obligatoire). Copié vers les serveurs par scripts/sync_reports.py (source : plugin).
"""
import io
import math
from concurrent.futures import ThreadPoolExecutor

from PIL import Image, ImageDraw

from . import vhr_core as core

SIZE = (680, 510)
MAX_FICHES = 12
FICHE_WORKERS = 3
MISSING = "#E5E7EB"


def _tile(rel, z, row, col, get):
    data = core.tile_bytes(rel, z, row, col, get)
    if not data:
        return None
    try:
        return Image.open(io.BytesIO(data)).convert("RGB")
    except OSError:
        return None


def render(geometry, release, size, get=None, shot=None):
    """(image Pillow nette avec contour jaune, infos {release, zoom, capture}) ou (None, None)."""
    if release is None or geometry.get("type") not in ("Polygon", "MultiPolygon"):
        return None, None
    z = core.best_zoom(release, geometry, get)
    if z is None:
        return None, None
    window = core._window(geometry, z, size)
    cols, rows = core.tile_range(window)
    jobs = [(r, c) for r in rows for c in cols]
    with ThreadPoolExecutor(core.WORKERS) as pool:
        tiles = list(pool.map(lambda rc: _tile(release["id"], z, rc[0], rc[1], get), jobs))
    if not any(t is not None for t in tiles):
        return None, None
    mosaic = Image.new("RGB", (len(cols) * core.TILE_PX, len(rows) * core.TILE_PX), MISSING)
    for (r, c), tile in zip(jobs, tiles):
        if tile is not None:
            mosaic.paste(tile, ((c - cols[0]) * core.TILE_PX, (r - rows[0]) * core.TILE_PX))
    x0, y0, x1, y1 = window
    ox, oy = cols[0] * core.TILE_PX, rows[0] * core.TILE_PX
    box = (int(x0 - ox), int(y0 - oy), int(x0 - ox + math.ceil(x1 - x0)), int(y0 - oy + math.ceil(y1 - y0)))
    img = mosaic.crop(box).resize(size, Image.LANCZOS)
    draw = ImageDraw.Draw(img)
    for ring in core.outline_pixels(geometry, z, window, size[0], size[1]):
        draw.line(ring + ring[:1], fill=core.OUTLINE_COLOR, width=core.OUTLINE_PX)
    return img, {"release": release, "zoom": z,
                 "capture": shot if shot is not None else core.capture(release, geometry, get)}


def cloud_pct(img):
    pts = core.central_samples(*img.size)
    px = img.load()
    return 100.0 * sum(1 for x, y in pts if core.is_cloud(*px[x, y][:3])) / len(pts) if pts else 0.0


def choose(geometry, rels, side, size=SIZE, get=None):
    return core.choose(geometry, rels, side, size, get, render_fn=render, cloud_fn=cloud_pct)


def _placeholder(size=SIZE):
    img = Image.new("RGB", size, MISSING)
    ImageDraw.Draw(img).text((size[0] // 2, size[1] // 2), "pas d'image très haute résolution", fill="#6B7280",
                             anchor="mm")
    return img


def fiches(analysis, max_fiches=MAX_FICHES, get=None):
    """
    Fiches des parcelles les plus risquées : ([(résultat, clé)], {clé_avant / clé_apres: image}, {…: légende}).
    Sans couverture ni réseau : image grise et légende explicite (le rapport sort quand même).
    """
    order = {"eleve": 0, "a_verifier": 1}
    risky = [r for r in analysis.get("results") or []
             if r and not r.get("rejected") and (r.get("classification") or {}).get("risk") in order]
    risky = sorted(risky, key=lambda r: (order[r["classification"]["risk"]], -(r["classification"].get("score") or 0)))
    chosen = [(r, f"fiche{i}") for i, r in enumerate(risky[:max_fiches])]
    if not chosen:
        return [], {}, {}
    rels = core.releases(get)
    geoms = {str(f["id"]): f.get("geometry") for f in analysis.get("features") or []}
    jobs = [(r, key, side) for r, key in chosen for side in ("before", "after")]

    def run(job):
        r, _key, side = job
        g = geoms.get(str(r["id"]))
        if not rels or not g:
            return None, None
        try:
            return choose(g, rels, side, SIZE, get)
        except Exception:  # noqa: BLE001 — une vignette manquante ne bloque pas le rapport
            return None, None

    with ThreadPoolExecutor(FICHE_WORKERS) as pool:
        results = list(pool.map(run, jobs))
    images, captions = {}, {}
    for (r, key, side), (img, info) in zip(jobs, results):
        name = f"{key}_{'avant' if side == 'before' else 'apres'}"
        images[name] = img if img is not None else _placeholder()
        captions[name] = core.caption(info) if img is not None else (
            "aucune image très haute résolution prise après 2020 à cet endroit" if side == "after"
            else "pas d'image très haute résolution d'avant 2021 à cet endroit")
    return chosen, images, captions
