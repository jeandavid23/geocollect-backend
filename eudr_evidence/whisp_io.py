"""
WHISP sans Earth Engine : export GeoJSON pour whisp.earthmap.org et import du CSV de résultats (jointure par
identifiant de parcelle), plus l'appel direct au paquet `openforis-whisp` quand Earth Engine est configuré.
"""
import csv
import io
import json

from .classify import concordance
from .geometry import round_geometry

ID_FIELD = "external_id"      # colonne conservée telle quelle par WHISP dans sa sortie


def export_geojson(features):
    """FeatureCollection prête pour whisp.earthmap.org (WGS84, 6 décimales, identifiant dans `external_id`)."""
    out = []
    for f in features:
        g = f.get("geometry")
        if not g:
            continue
        out.append({"type": "Feature", "geometry": round_geometry(g, 6),
                    "properties": {ID_FIELD: str(f.get("id")), **{k: v for k, v in (f.get("properties") or {}).items()
                                                                  if isinstance(v, (str, int, float)) and k != ID_FIELD}}})
    return json.dumps({"type": "FeatureCollection", "features": out}, ensure_ascii=False)


RISK_COLUMNS = ("risk_pcrop", "risk_acrop", "risk_timber", "risk_livestock")
RISK_VALUES = ("low", "more_info_needed", "high")   # toute autre valeur = colonne mal lue : ignorée


def _rows_to_dict(rows, commodity):
    col = f"risk_{commodity}"
    out = {}
    for n, row in enumerate(rows, start=1):
        ident = row.get(ID_FIELD)
        if ident is None or str(ident).strip() in ("", "nan", "None"):
            ident = row.get("plotId")
        key = str(ident).strip() if ident is not None and str(ident).strip() else f"#{n}"
        risk = str(row.get(col) or "").strip()
        out[key] = {"risk": risk if risk in RISK_VALUES else "", "raw": {k: "" if v is None else str(v)
                                                                          for k, v in row.items()}}
    return out


def import_records(records, commodity="pcrop"):
    """Résultats WHISP déjà en mémoire (DataFrame.to_dict("records")) : pas de relecture CSV."""
    return _rows_to_dict(records, commodity)


def import_csv(text, commodity="pcrop"):
    """
    Lit le CSV de résultats WHISP. Renvoie {identifiant: {"risk": …, "raw": {colonne: valeur}}}.
    Jointure sur `external_id` (repli sur `plotId`, puis sur l'ordre des lignes : « #1 », « #2 »…).
    """
    if text.startswith("﻿"):
        text = text[1:]
    sample = text[:4096]
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
    except csv.Error:
        delimiter = ","
    # seul le séparateur est deviné : le guillemet reste « " » (les colonnes géométrie / métadonnées de WHISP 3
    # contiennent des apostrophes que le détecteur prenait pour des guillemets, ce qui décalait les colonnes)
    rows = list(csv.DictReader(io.StringIO(text), delimiter=delimiter, quotechar='"', doublequote=True))
    return _rows_to_dict(rows, commodity)


def apply(results, whisp_rows, commodity="pcrop"):
    """Ajoute la sortie WHISP brute et la concordance à chaque résultat (jointure sur l'identifiant)."""
    for r in results:
        if not r or r.get("rejected"):
            continue
        w = whisp_rows.get(str(r.get("id")))
        r["whisp"] = w["raw"] if w else None
        r["whisp_risk"] = w["risk"] if w else None
        r["whisp_concordance"] = concordance(r["classification"]["risk"], w["risk"] if w else None)
    return results


WHISP_MAX_BYTES = 3_000_000      # Earth Engine refuse les requêtes de plus de 10 Mo : lots bien en dessous
WHISP_MAX_COUNT = 100


def chunk_features(features, max_bytes=WHISP_MAX_BYTES, max_count=WHISP_MAX_COUNT):
    """Lots de parcelles (ordre conservé) dont le GeoJSON envoyé reste sous `max_bytes` et `max_count`."""
    chunks, current, size = [], [], 0
    for f in features:
        fsize = len(export_geojson([f]).encode("utf-8"))
        if current and (size + fsize > max_bytes or len(current) >= max_count):
            chunks.append(current)
            current, size = [], 0
        current.append(f)
        size += fsize
    if current:
        chunks.append(current)
    return chunks


def _whisp_stats(whisp, features):
    """Statistiques WHISP d'un lot (une requête Earth Engine)."""
    import os
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".geojson", delete=False, encoding="utf-8") as fh:
        fh.write(export_geojson(features))
        path = fh.name
    try:
        return whisp.whisp_formatted_stats_geojson_to_df(path, external_id_column=ID_FIELD)
    finally:
        os.unlink(path)


def run_whisp(features, commodity="pcrop", project=None, service_account=None, key_file=None, t=None):
    """
    Appel direct de WHISP (Earth Engine requis). Renvoie (lignes indexées comme import_csv, version du paquet).
    Lève RuntimeError avec un message clair si le paquet ou l'authentification manque.
    """
    try:
        import ee
        import openforis_whisp as whisp
    except ImportError as exc:
        raise RuntimeError("WHISP non installé : pip install openforis-whisp earthengine-api") from exc
    try:
        if service_account and key_file:
            ee.Initialize(ee.ServiceAccountCredentials(service_account, key_file), project=project)
        else:
            ee.Initialize(project=project)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Earth Engine non configuré ou refusé : {exc}") from exc
    import pandas as pd
    frames = [_whisp_stats(whisp, chunk) for chunk in chunk_features(features)]
    df = pd.concat(frames, ignore_index=True) if len(frames) > 1 else frames[0]
    # mêmes seuils que notre classement pour les 4 indicateurs « cultures pérennes » ; risque calculé une fois
    from .config import thresholds
    t = t or thresholds()
    df = whisp.whisp_risk(df, ind_1_pcent_threshold=t["whisp_treecover_pct"],
                          ind_2_pcent_threshold=t["commodity_share_low"],
                          ind_3_pcent_threshold=t["predisturbance_share_low"],
                          ind_4_pcent_threshold=t["whisp_disturbance_after_pct"])
    version = getattr(whisp, "__version__", None)
    if version is None:
        try:
            from importlib.metadata import version as _v
            version = _v("openforis-whisp")
        except Exception:  # noqa: BLE001
            version = "inconnue"
    return import_records(df.to_dict("records"), commodity), version
