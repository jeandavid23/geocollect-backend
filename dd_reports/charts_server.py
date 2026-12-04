# Copie générée par scripts/sync_reports.py du plugin Deforestation check : NE PAS MODIFIER ICI.
# -*- coding: utf-8 -*-
"""Graphiques du rapport (anneau, barres, carte des parcelles) avec Pillow — équivalents serveur de report_charts.

Copié vers les serveurs par scripts/sync_reports.py (source : plugin, scripts/server/)."""

from PIL import Image, ImageDraw, ImageFont

from eudr_evidence.dd import RISK_COLORS
from eudr_evidence.config import RISK_LABELS

REJECTED_COLOR = "#9CA3AF"
INK, MUTED, GRID = "#111827", "#6B7280", "#E5E7EB"
SCALE = 2                                    # rendu en double résolution (net à l'impression)


def _font(size, bold=False):
    names = ("DejaVuSans-Bold.ttf", "Arial Bold.ttf") if bold else ("DejaVuSans.ttf", "Arial.ttf")
    for name in names:
        try:
            return ImageFont.truetype(name, size * SCALE)
        except OSError:
            continue
    return ImageFont.load_default()


def donut(pct, label):
    s = 200 * SCALE
    img = Image.new("RGB", (s, s), "white")
    d = ImageDraw.Draw(img)
    pad, width = 14 * SCALE, 26 * SCALE
    d.ellipse([pad, pad, s - pad, s - pad], outline=GRID, width=width)
    d.arc([pad, pad, s - pad, s - pad], -90, -90 + 360 * max(0.0, min(pct, 100.0)) / 100.0,
          fill=RISK_COLORS["faible"], width=width)
    text = f"{pct:.0f}%"
    d.text((s / 2, s / 2 - 8 * SCALE), text, fill=INK, font=_font(34, True), anchor="mm")
    d.text((s / 2, s / 2 + 24 * SCALE), label, fill=MUTED, font=_font(12), anchor="mm")
    return img


def bars(items, title):
    w, h = 380 * SCALE, 210 * SCALE
    img = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(img)
    d.text((w / 2, 14 * SCALE), title, fill=RISK_COLORS["faible"], font=_font(13, True), anchor="mm")
    top, bottom = 50 * SCALE, h - 34 * SCALE
    vmax = max([v for _, v, _ in items] + [1])
    slot = (w - 40 * SCALE) / max(len(items), 1)
    for i, (label, value, color) in enumerate(items):
        x0 = 20 * SCALE + i * slot + slot * 0.25
        x1 = x0 + slot * 0.5
        y0 = bottom - (bottom - top) * value / vmax
        d.rounded_rectangle([x0, min(y0, bottom - 3 * SCALE), x1, bottom], radius=4 * SCALE, fill=color)
        d.text(((x0 + x1) / 2, min(y0, bottom - 3 * SCALE) - 10 * SCALE), str(value), fill=INK,
               font=_font(12, True), anchor="mm")
        d.text(((x0 + x1) / 2, bottom + 14 * SCALE), label, fill=MUTED, font=_font(10), anchor="mm")
    return img


def _rings(geom):
    if geom["type"] == "Polygon":
        return [geom["coordinates"][0]]
    if geom["type"] == "MultiPolygon":
        return [poly[0] for poly in geom["coordinates"]]
    return []


def parcel_map(parcels):
    """parcels = [(géométrie GeoJSON, niveau de risque | None)] : carte simple, couleurs de risque, légende."""
    w, h, pad = 520 * SCALE, 360 * SCALE, 24 * SCALE
    img = Image.new("RGB", (w, h), "#F3F5F4")
    d = ImageDraw.Draw(img)
    pts = [p for g, _ in parcels for ring in _rings(g) for p in ring]
    if not pts:
        d.text((w / 2, h / 2), "Carte indisponible", fill=MUTED, font=_font(14), anchor="mm")
        return img
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    sx = (w - 2 * pad) / max(max(xs) - min(xs), 1e-6)
    sy = (h - 2 * pad - 30 * SCALE) / max(max(ys) - min(ys), 1e-6)
    k = min(sx, sy)
    ox, oy = min(xs), max(ys)
    for g, risk in parcels:
        color = RISK_COLORS.get(risk, REJECTED_COLOR)
        for ring in _rings(g):
            poly = [(pad + (x - ox) * k, pad + (oy - y) * k) for x, y in (p[:2] for p in ring)]
            if len(poly) >= 3:
                d.polygon(poly, fill=color, outline="white")
    x = pad
    for key in ("faible", "a_verifier", "eleve"):
        d.rectangle([x, h - 22 * SCALE, x + 12 * SCALE, h - 10 * SCALE], fill=RISK_COLORS[key])
        d.text((x + 16 * SCALE, h - 16 * SCALE), RISK_LABELS["fr"][key], fill=INK, font=_font(11), anchor="lm")
        x += 120 * SCALE
    return img


def build(counts, rejected, parcels):
    """Images du rapport, mêmes repères que le plugin : donut, bars, map."""
    analysed = max(sum(counts.values()), 1)
    items = [(RISK_LABELS["fr"][k], counts.get(k, 0), RISK_COLORS[k]) for k in ("faible", "a_verifier", "eleve")]
    items.append(("Rejetées", rejected, REJECTED_COLOR))
    return {"donut": donut(100.0 * counts.get("faible", 0) / analysed, "risque faible"),
            "bars": bars(items, "Répartition des parcelles"), "map": parcel_map(parcels)}
