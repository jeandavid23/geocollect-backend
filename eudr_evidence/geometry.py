"""
Étape 1 (contrôles minimaux, communs à tous les outils) et grille d'analyse.

Coordonnées WGS84 ramenées à 6 décimales (exigence EUDR) SANS créer d'invalidité : un arrondi simple peut faire se
croiser les bords d'un polygone fin ou écraser un sommet ; on utilise la grille de précision de GEOS (set_precision),
qui garantit une géométrie valide. Les géométries réellement invalides (auto-intersections…) sont corrigées
automatiquement (make_valid) et la correction est tracée (motif, surface avant / après). Les chevauchements entre
parcelles restent du ressort des outils existants (Polygon Validator, contrôle PostGIS de GeoCollect).
Surface GÉODÉSIQUE (pyproj si présent, sinon formule sphérique), règle point / polygone (4 ha), rasterisation
identique partout (numpy pur, centre des pixels).
"""
import math

import numpy as np

GRID_RES = 1.0 / 12000.0      # ≈ 9,3 m : grille du JRC GFC2020 (la plus fine des sources)
EARTH_R = 6371007.2
AUTO_FIX_WARN_PCT = 5.0       # correction qui change la surface de plus de 5 % : contour à vérifier


def _round(c, d=6):
    return [round(float(c[0]), d), round(float(c[1]), d)]


def round_geometry(geom, d=6):
    t = geom.get("type")
    if t == "Point":
        return {"type": "Point", "coordinates": _round(geom["coordinates"], d)}
    if t == "Polygon":
        return {"type": "Polygon", "coordinates": [[_round(p, d) for p in ring] for ring in geom["coordinates"]]}
    if t == "MultiPolygon":
        return {"type": "MultiPolygon", "coordinates": [[[_round(p, d) for p in ring] for ring in poly]
                                                        for poly in geom["coordinates"]]}
    return geom


def polygons(geom):
    t = (geom or {}).get("type")
    if t == "Polygon":
        return [geom["coordinates"]]
    if t == "MultiPolygon":
        return list(geom["coordinates"])
    return []


def _ring_area_m2(ring):
    """Aire géodésique d'un anneau (formule sphérique de Chamberlain & Duquette, m²)."""
    if len(ring) < 4:
        return 0.0
    total = 0.0
    for i in range(len(ring) - 1):
        lon1, lat1 = map(math.radians, ring[i][:2])          # altitude éventuelle ignorée
        lon2, lat2 = map(math.radians, ring[i + 1][:2])
        total += (lon2 - lon1) * (2 + math.sin(lat1) + math.sin(lat2))
    return abs(total * EARTH_R * EARTH_R / 2.0)


def geodesic_area_ha(geom):
    """Surface géodésique (ha). pyproj (ellipsoïde WGS84) s'il est installé, sinon formule sphérique (écart < 0,5 %)."""
    try:
        from pyproj import Geod
        g = Geod(ellps="WGS84")
        total = 0.0
        for poly in polygons(geom):
            for k, ring in enumerate(poly):
                lons, lats = [pt[0] for pt in ring], [pt[1] for pt in ring]     # ignore l'altitude (x, y, z)
                a, _ = g.polygon_area_perimeter(lons, lats)
                total += abs(a) if k == 0 else -abs(a)
        return total / 10000.0
    except ImportError:
        total = 0.0
        for poly in polygons(geom):
            for k, ring in enumerate(poly):
                a = _ring_area_m2(ring)
                total += a if k == 0 else -a
        return total / 10000.0


def circle(lon, lat, radius_m, n=32):
    dlat = radius_m / 111320.0
    dlon = radius_m / (111320.0 * max(0.01, math.cos(math.radians(lat))))
    ring = [[lon + dlon * math.cos(2 * math.pi * k / n), lat + dlat * math.sin(2 * math.pi * k / n)] for k in range(n)]
    return {"type": "Polygon", "coordinates": [ring + [ring[0]]]}


def _clean_rings(geom):
    """Anneaux fermés, sans sommets consécutifs en double ; trous dégénérés retirés. None si un contour est dégénéré."""
    polys = []
    for poly in polygons(geom):
        rings = []
        for k, ring in enumerate(poly):
            pts = []
            for c in ring:
                p = [float(c[0]), float(c[1])]
                if not pts or p != pts[-1]:
                    pts.append(p)
            if pts and pts[0] != pts[-1]:
                pts.append(list(pts[0]))
            if len(pts) < 4:
                if k == 0:
                    return None
                continue
            rings.append(pts)
        polys.append(rings)
    if not polys:
        return None
    return {"type": "Polygon", "coordinates": polys[0]} if len(polys) == 1 else \
        {"type": "MultiPolygon", "coordinates": polys}


def _polygonal(g):
    """Parties surfaciques d'une géométrie shapely (une réparation peut renvoyer une collection), ou None."""
    from shapely.geometry import MultiPolygon, Polygon
    parts = []
    for part in getattr(g, "geoms", [g]):
        if isinstance(part, Polygon) and not part.is_empty:
            parts.append(part)
        elif isinstance(part, MultiPolygon):
            parts.extend(p for p in part.geoms if not p.is_empty)
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else MultiPolygon(parts)


def repair(geom, decimals=6):
    """
    Géométrie valide sur la grille de `decimals` décimales, et la trace de ce qui a été fait :
    (GeoJSON ou None si irréparable, {corrected, kind, detail, area_before_ha, area_after_ha, change_pct}).
    kind : None (rien à faire), « arrondi » (valide, mais l'arrondi simple l'aurait rendue invalide),
    « invalide » (géométrie source invalide, corrigée).
    """
    from shapely import make_valid, set_precision
    from shapely.geometry import mapping, shape
    from shapely.validation import explain_validity
    cleaned = _clean_rings(geom)
    if cleaned is None:
        return None, {"corrected": False, "kind": None, "detail": "contour de moins de 3 sommets distincts"}
    src = shape(cleaned)
    source_valid = src.is_valid
    detail = "" if source_valid else explain_validity(src)
    try:
        naive_ok = shape(round_geometry(cleaned, decimals)).is_valid
    except ValueError:                     # l'arrondi écrase un anneau à moins de 4 sommets
        naive_ok = False
    fixed = _polygonal(src if source_valid else make_valid(src))
    fixed = _polygonal(set_precision(fixed, 10.0 ** -decimals)) if fixed is not None else None
    if fixed is None or fixed.is_empty or not fixed.is_valid:
        return None, {"corrected": False, "kind": None, "detail": detail or "surface nulle après correction"}
    out = round_geometry(_listify(mapping(fixed)), decimals)
    before, after = geodesic_area_ha(cleaned), geodesic_area_ha(out)
    kind = None if source_valid and naive_ok else ("arrondi" if source_valid else "invalide")
    if kind is None:
        out = round_geometry(cleaned, decimals)          # rien à corriger : sommets d'origine, simplement arrondis
    change = 100.0 * (after - before) / before if before > 0 else 0.0
    return out, {"corrected": kind is not None, "kind": kind, "detail": detail, "area_before_ha": round(before, 4),
                 "area_after_ha": round(after, 4), "change_pct": round(change, 2)}


def _listify(obj):
    """Tuples de shapely.mapping -> listes (GeoJSON comparable)."""
    if isinstance(obj, (list, tuple)):
        return [_listify(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _listify(v) for k, v in obj.items()}
    return obj


def correction_reasons(info):
    """Motifs affichés pour une correction (la correction d'arrondi, bénigne, n'en produit pas)."""
    out = []
    if info.get("kind") == "invalide":
        out.append(f"Géométrie corrigée automatiquement ({info['detail']}) : surface {info['area_before_ha']:.4f} ha "
                   f"→ {info['area_after_ha']:.4f} ha.")
    if info.get("corrected") and abs(info.get("change_pct", 0)) > AUTO_FIX_WARN_PCT:
        out.append(f"La correction change la surface de {info['change_pct']:+.1f} % : vérifier le contour sur le terrain.")
    return out


def validate(geom, declared_area_ha=None, rules=None):
    """
    Contrôle d'une géométrie avant analyse. Renvoie (géométrie d'analyse ou None, rapport).
    Rapport : {valid, reasons[], area_ha, kind, needs_polygon}
    """
    from .config import REGULATION
    rules = rules or {}
    reasons = []
    if not isinstance(geom, dict) or geom.get("type") not in ("Point", "Polygon", "MultiPolygon"):
        return None, {"valid": False, "reasons": ["Géométrie absente ou type non pris en charge."]}
    decimals = REGULATION["coordinate_decimals"]
    if geom["type"] == "Point":
        geom = round_geometry(geom, decimals)
        lon, lat = geom["coordinates"][:2]
        if not (-180 <= lon <= 180 and -90 <= lat <= 90):
            return None, {"valid": False, "reasons": ["Coordonnées hors WGS84 (degrés attendus)."]}
        area = float(declared_area_ha) if declared_area_ha else None
        needs_polygon = bool(area and area > REGULATION["point_max_area_ha"])
        if needs_polygon:
            reasons.append(f"Parcelle de {area:.2f} ha déclarée par un point : un polygone est obligatoire au-delà de "
                           f"{REGULATION['point_max_area_ha']:.0f} ha (art. 9).")
        radius = math.sqrt(area * 10000.0 / math.pi) if area else rules.get("point_default_radius_m", 50.0)
        return circle(lon, lat, radius), {"valid": True, "reasons": reasons, "area_ha": round(area or math.pi * radius ** 2 / 10000, 4),
                                          "kind": "point", "needs_polygon": needs_polygon}
    for poly in polygons(geom):
        for ring in poly:
            for lon, lat in (c[:2] for c in ring):
                if not (math.isfinite(lon) and math.isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90):
                    return None, {"valid": False, "reasons": ["Coordonnées hors WGS84 (degrés attendus)."]}
    correction = None
    try:
        fixed, info = repair(geom, decimals)
        if fixed is None:
            return None, {"valid": False, "reasons": [f"Géométrie irréparable : {info['detail']}."]}
        geom = fixed
        if info["corrected"]:
            correction = info
            reasons += correction_reasons(info)
    except ImportError:                    # shapely absent : contrôle minimal, arrondi simple
        geom = round_geometry(geom, decimals)
        if any(len(ring) < 4 for poly in polygons(geom) for ring in poly):
            return None, {"valid": False, "reasons": ["Anneau de moins de 4 sommets."]}
    area = geodesic_area_ha(geom)
    if area <= 0:
        return None, {"valid": False, "reasons": ["Surface nulle."]}
    return geom, {"valid": True, "reasons": reasons, "area_ha": round(area, 4), "kind": "polygon", "needs_polygon": False,
                  "correction": correction}


def bbox(geom):
    xs, ys = [], []
    for poly in polygons(geom):
        for ring in poly:
            for c in ring:                                    # [x, y] ou [x, y, z]
                xs.append(c[0]); ys.append(c[1])
    return min(xs), min(ys), max(xs), max(ys)


def grid_for(geom, res=GRID_RES):
    """Grille commune alignée sur l'origine (0, 0) : centres des pixels (lon, lat) couvrant l'emprise."""
    minx, miny, maxx, maxy = bbox(geom)
    c0, c1 = math.floor(minx / res), math.ceil(maxx / res)
    r0, r1 = math.floor(miny / res), math.ceil(maxy / res)
    lons = (np.arange(c0, c1) + 0.5) * res
    lats = (np.arange(r1 - 1, r0 - 1, -1) + 0.5) * res      # du nord au sud
    return np.meshgrid(lons, lats)


def rasterize(geom, lon, lat):
    """Masque des pixels dont le CENTRE est dans la géométrie (pair-impair : trous gérés) ; repli sur le pixel du centroïde."""
    mask = np.zeros(lon.shape, dtype=bool)
    for poly in polygons(geom):
        inside = np.zeros(lon.shape, dtype=bool)
        for ring in poly:
            r = np.asarray(ring, dtype=np.float64)
            x1, y1 = r[:-1, 0], r[:-1, 1]
            x2, y2 = r[1:, 0], r[1:, 1]
            for a, b, c, d in zip(x1, y1, x2, y2):
                cond = (b > lat) != (d > lat)
                with np.errstate(divide="ignore", invalid="ignore"):
                    xin = (c - a) * (lat - b) / (d - b) + a
                inside ^= cond & (lon < xin)
        mask |= inside
    if not mask.any() and mask.size:
        minx, miny, maxx, maxy = bbox(geom)
        cx, cy = (minx + maxx) / 2, (miny + maxy) / 2
        i = int(np.argmin(np.abs(lat[:, 0] - cy)))
        j = int(np.argmin(np.abs(lon[0, :] - cx)))
        mask[i, j] = True
    return mask
