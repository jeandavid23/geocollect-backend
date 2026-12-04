# Copie générée par scripts/sync_reports.py du plugin Deforestation check : NE PAS MODIFIER ICI.
# -*- coding: utf-8 -*-
"""
Historique satellite côté serveur (GeoCollect, service web) — même méthode que le plugin (gee_history, history_task),
rendu Pillow : une image Sentinel-2 sans nuages par année depuis 2016, contour de la parcelle, NDVI par année,
planche de preuve, historique.json (périodes, scènes, requêtes Earth Engine, empreintes SHA-256).

Le client Python d'Earth Engine partage une connexion entre les fils : ses appels (création de liens, courts) passent
un par un ; les calculs lourds sont téléchargés en parallèle. Copié par scripts/sync_reports.py (source : plugin).
"""
import datetime
import hashlib
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

from PIL import Image, ImageDraw, ImageFont

from . import gee_history as gh

EE_HOST = "earthengine.googleapis.com"
WORKERS = 8
TIMEOUT_S = 180
RETRIES = 3
MAX_BYTES = 40 * 1024 * 1024
EE_LOCK = threading.Lock()
CELL, GAP, MARGIN, COLS = 240, 14, 24, 4
BEFORE, AFTER, INK, MUTED = (37, 99, 235), (234, 88, 12), (17, 24, 39), (107, 114, 128)


def download(url, dest):
    """Fichier Earth Engine (https, hôte Earth Engine uniquement), avec nouvelles tentatives."""
    u = urllib.parse.urlparse(url)
    if u.scheme != "https" or u.hostname != EE_HOST:
        raise ValueError(f"URL refusée : {u.hostname}")
    last = None
    for attempt in range(RETRIES):
        try:
            with urllib.request.urlopen(url, timeout=TIMEOUT_S) as resp:  # nosec B310 (schéma et hôte vérifiés)
                data = resp.read(MAX_BYTES + 1)
            if not data or len(data) > MAX_BYTES:
                raise OSError("réponse vide ou trop lourde")
            with open(dest, "wb") as fh:
                fh.write(data)
            return
        except OSError as exc:
            last = exc
            time.sleep(2 * (attempt + 1))
    raise OSError(f"Earth Engine injoignable : {last}")


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_name(text):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(text)).strip("_")[:60] or "parcelle"


def split_strip(path, years, folder):
    strip = Image.open(path).convert("RGB")
    h = strip.height // len(years)
    out = []
    for i, year in enumerate(years):
        dest = os.path.join(folder, f"{year}.png")
        strip.crop((0, i * h, strip.width, (i + 1) * h)).save(dest, "PNG")
        out.append(dest)
    return out


def _font(size, bold=False):
    for name in (("DejaVuSans-Bold.ttf", "Arial Bold.ttf") if bold else ("DejaVuSans.ttf", "Arial.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _chart(d, items, change, box):
    x0, y0, x1, y1 = box
    d.text((x0, y0), "NDVI moyen de la parcelle (indice de végétation)", fill=INK, font=_font(13, True))
    px0, py0, px1, py1 = x0 + 34, y0 + 26, x1 - 10, y1 - 24
    d.rectangle([px0, py0, px1, py1], outline=MUTED)
    pts = [(it["year"], it["ndvi"]) for it in items if it.get("ndvi") is not None]
    years = [it["year"] for it in items]
    if len(pts) < 2 or len(years) < 2:
        return
    lo, hi = max(0.0, min(v for _, v in pts) - 0.1), min(1.0, max(v for _, v in pts) + 0.1)

    def sx(yr):
        return px0 + (yr - years[0]) / (years[-1] - years[0]) * (px1 - px0)

    def sy(v):
        return py1 - (v - lo) / max(hi - lo, 0.05) * (py1 - py0)
    if years[0] <= gh.CUTOFF_YEAR < years[-1]:
        xc = (sx(gh.CUTOFF_YEAR) + sx(gh.CUTOFF_YEAR + 1)) / 2
        d.line([(xc, py0), (xc, py1)], fill=(185, 28, 28), width=2)
        d.text((xc + 4, py0 + 2), "31/12/2020", fill=(185, 28, 28), font=_font(10))
    d.line([(sx(y), sy(v)) for y, v in pts], fill=(21, 128, 61), width=3)
    for y, v in pts:
        c = AFTER if y > gh.CUTOFF_YEAR else BEFORE
        d.ellipse([sx(y) - 4, sy(v) - 4, sx(y) + 4, sy(v) + 4], fill=c)
    for yr in years:
        d.text((sx(yr), py1 + 12), str(yr), fill=MUTED, font=_font(10), anchor="mm")


def planche(items, meta, change, out_png):
    rows = (len(items) + COLS - 1) // COLS
    width = 2 * MARGIN + COLS * CELL + (COLS - 1) * GAP
    grid_h = rows * (CELL + 40 + GAP)
    height = MARGIN + 70 + grid_h + 190 + 90 + MARGIN
    img = Image.new("RGB", (width, height), "white")
    d = ImageDraw.Draw(img)
    d.text((MARGIN, MARGIN), f"Historique satellite — {meta['label']}", fill=INK, font=_font(20, True))
    d.text((MARGIN, MARGIN + 30), f"généré le {meta['generated_utc'][:16].replace('T', ' ')} UTC · contour jaune = "
           "parcelle déclarée", fill=MUTED, font=_font(12))
    top = MARGIN + 70
    for i, it in enumerate(items):
        r, c = divmod(i, COLS)
        x, y = MARGIN + c * (CELL + GAP), top + r * (CELL + 40 + GAP)
        tile = Image.open(it["png"]).convert("RGB").resize((CELL, CELL))
        img.paste(tile, (x, y))
        col = AFTER if it["year"] > gh.CUTOFF_YEAR else BEFORE
        d.rectangle([x, y, x + CELL, y + CELL], outline=col, width=5 if it["year"] == gh.CUTOFF_YEAR else 3)
        tag = " (date butoir)" if it["year"] == gh.CUTOFF_YEAR else ""
        d.text((x, y + CELL + 4), f"{it['year']}{tag}", fill=INK, font=_font(14, True))
        ndvi = "—" if it.get("ndvi") is None else f"{it['ndvi']:.2f}".replace(".", ",")
        d.text((x, y + CELL + 22), f"Sentinel-2 · {it.get('scenes', 0)} scènes · NDVI {ndvi}", fill=MUTED,
               font=_font(11))
    chart_top = top + grid_h
    _chart(d, items, change, (MARGIN, chart_top, width - MARGIN, chart_top + 190))
    d.text((MARGIN, chart_top + 196), gh.ndvi_text(change), fill=(185, 28, 28) if change.get("drop_after_cutoff")
           else INK, font=_font(12, True))
    d.text((MARGIN, chart_top + 218), gh.attribution([it["year"] for it in items]), fill=MUTED, font=_font(11))
    img.save(out_png, "PNG")
    return out_png


def run_parcel(ee, parcel, out_dir, years, today, project, stats):
    name = safe_name(f"{parcel['label']}_{parcel['key']}")
    folder = os.path.join(out_dir, gh.HISTORY_DIR, name)
    os.makedirs(folder, exist_ok=True)
    stretch = stats.get("stretch") or {}
    strip = os.path.join(folder, "bande.png")
    with EE_LOCK:
        url = gh.filmstrip_url(ee, parcel["geometry"], years, today, stretch)
    download(url, strip)
    frames = split_strip(strip, years, folder)
    os.remove(strip)
    items = []
    for year, png in zip(years, frames):
        y = (stats.get("years") or {}).get(year) or {}
        items.append({**gh.year_meta(year, today, stretch.get(gh.sensor_for_year(year))), "scenes": y.get("scenes", 0),
                      "ndvi": y.get("ndvi"), "png": png, "file": os.path.basename(png), "sha256": _sha256(png)})
    change = gh.ndvi_change(items)
    generated = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    out = planche(items, {"label": parcel["label"], "generated_utc": generated}, change,
                  os.path.join(folder, "planche.png"))
    record = {"parcel": {"key": parcel["key"], "label": parcel["label"], "risk": parcel.get("risk")},
              "generated_utc": generated, "earth_engine_project": project,
              "region_wgs84": gh.context_bounds(parcel["geometry"]),
              "years": [{k: v for k, v in it.items() if k != "png"} for it in items], "stretch": stretch,
              "ndvi": change, "ndvi_text": gh.ndvi_text(change), "attribution": gh.attribution(years),
              "planche": os.path.basename(out), "planche_sha256": _sha256(out)}
    with open(os.path.join(folder, gh.RECORD_NAME), "w", encoding="utf-8") as fh:
        json.dump(record, fh, ensure_ascii=False, indent=1)
    return {"folder": name, **record}


def _chunk_stats(ee, chunk, years, today, folder):
    with EE_LOCK:
        url = gh.stats_table_url(ee, chunk, years, today)
    path = os.path.join(folder, f"stats_{safe_name(chunk[0]['key'])}.csv")
    download(url, path)
    try:
        with open(path, encoding="utf-8") as fh:
            return gh.parse_stats_csv(fh.read())
    finally:
        os.remove(path)


def run_batch(ee, parcels, out_dir, years, today, project, progress=None):
    """(enregistrements, erreurs) ; une parcelle en échec n'arrête pas les autres."""
    folder = os.path.join(out_dir, gh.HISTORY_DIR)
    os.makedirs(folder, exist_ok=True)
    records, errors, stats = [], [], {}
    with ThreadPoolExecutor(WORKERS) as pool:
        for part in pool.map(lambda c: _chunk_stats(ee, c, years, today, folder), gh.spatial_chunks(parcels)):
            stats.update(part)
        futures = {pool.submit(run_parcel, ee, p, out_dir, years, today, project, stats.get(p["key"]) or {}): p
                   for p in parcels}
        for done, fut in enumerate(as_completed(futures), start=1):
            try:
                records.append(fut.result())
            except Exception as exc:  # noqa: BLE001 — une parcelle en échec n'arrête pas les autres
                errors.append(f"{futures[fut]['label']} : {exc}")
            if progress:
                progress(done, len(parcels))
    order = {p["key"]: i for i, p in enumerate(parcels)}
    return sorted(records, key=lambda r: order[r["parcel"]["key"]]), errors
