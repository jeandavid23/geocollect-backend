# Copie générée par scripts/sync_reports.py du plugin Deforestation check : NE PAS MODIFIER ICI.
# -*- coding: utf-8 -*-
"""
dd_output.py
============
Dossier de sortie horodaté d'une analyse de diligence raisonnée (conservé au
moins 5 ans, art. 12) :

  analyse.json        résultats complets (source des autres fichiers)
  manifest.json       traçabilité : versions des données, seuils, empreinte SHA-256
  parcelles.geojson   géométries + toutes les colonnes de preuve
  parcelles.xlsx      Synthèse, Parcelles, Jeux de données, Seuils, Décisions
  traces.geojson      parcelles retenues pour la déclaration (format TRACES)
  whisp_export.geojson  à déposer sur whisp.earthmap.org
  decisions.gpkg      décisions humaines (ajout seulement, voir dd_decisions)

Les fichiers dérivés sont régénérés par `refresh` après chaque décision.
"""

import datetime
import json
import os

from . import dd_excel, dd_report_score
from eudr_evidence import catalog, dd, whisp_io
from eudr_evidence.config import RISK_LABELS, SCORE_VERSION

ANALYSIS_FILE = "analyse.json"
RETENTION_YEARS = 5
SHEET_MAX = 31                      # longueur maximale d'un nom de feuille Excel


def new_folder(out_dir, analysis_id):
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    folder = os.path.join(out_dir, f"DD_{stamp}_{analysis_id[:8]}")
    os.makedirs(folder, exist_ok=True)
    return folder


def _dump(path, obj, indent=None):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=indent)


def geometry_lookup(analysis):
    geoms = {f["id"]: f["geometry"] for f in analysis.get("features") or []}
    return geoms.get


def write_all(out_dir, analysis, log=print):
    """Crée le dossier horodaté, y écrit l'analyse et tous les fichiers dérivés ; renvoie le chemin du dossier."""
    m = analysis["manifest"]
    folder = new_folder(out_dir, m["analysis_id"])
    created = datetime.datetime.fromisoformat(m["created_utc"])
    m["retention_until"] = created.replace(year=created.year + RETENTION_YEARS).date().isoformat()
    _dump(os.path.join(folder, ANALYSIS_FILE), {k: v for k, v in analysis.items() if k != "folder"})
    _dump(os.path.join(folder, "manifest.json"), m, indent=2)
    with open(os.path.join(folder, "whisp_export.geojson"), "w", encoding="utf-8") as fh:
        fh.write(whisp_io.export_geojson(analysis["features"]))
    refresh(folder, analysis, log)
    log(f"Dossier de l'analyse : {folder}")
    return folder


def save(folder, analysis):
    """Réécrit l'analyse et le manifeste (après un import WHISP)."""
    _dump(os.path.join(folder, ANALYSIS_FILE), {k: v for k, v in analysis.items() if k not in ("folder", "decisions")})
    _dump(os.path.join(folder, "manifest.json"), analysis["manifest"], indent=2)


def import_whisp_csv(folder, analysis, csv_text, source_name):
    """
    Joint le CSV de whisp.earthmap.org (colonne external_id) aux résultats, recalcule la synthèse et la
    concordance, et enregistre. Renvoie (parcelles rapprochées, lignes du CSV).
    """
    from eudr_evidence.classify import summarize
    rows = whisp_io.import_csv(csv_text)
    whisp_io.apply(analysis["results"], rows)
    matched = sum(1 for r in analysis["results"] if r and r.get("whisp_risk"))
    unavailable = analysis["summary"].get("layers_unavailable", [])
    analysis["summary"] = {**summarize(analysis["results"]), "layers_unavailable": unavailable}
    analysis["manifest"]["summary"] = analysis["summary"]
    analysis["manifest"]["whisp"] = {"executed": True, "version": "whisp.earthmap.org (CSV importé)",
                                     "source": source_name, "matched": matched, "rows": len(rows)}
    save(folder, analysis)
    refresh(folder, analysis, log=lambda *_: None)
    return matched, len(rows)


def write_layer(folder, layer):
    """Enregistre la couche de résultats en GeoPackage dans le dossier (elle survit à la fermeture du projet)."""
    from qgis.core import QgsCoordinateTransformContext, QgsVectorFileWriter
    path = os.path.join(folder, "resultats.gpkg")
    opts = QgsVectorFileWriter.SaveVectorOptions()
    opts.driverName = "GPKG"
    opts.layerName = "diligence"
    err = QgsVectorFileWriter.writeAsVectorFormatV3(layer, path, QgsCoordinateTransformContext(), opts)
    if err[0] != QgsVectorFileWriter.WriterError.NoError:
        raise IOError(f"Écriture de {path} impossible : {err[1]}")
    return path + "|layername=diligence"


def load(folder):
    """Recharge une analyse enregistrée (avec ses décisions humaines)."""
    from . import dd_decisions
    with open(os.path.join(folder, ANALYSIS_FILE), encoding="utf-8") as fh:
        analysis = json.load(fh)
    analysis["folder"] = folder
    analysis["decisions"] = dd_decisions.DecisionStore(folder).all()
    return analysis


CORRECTIONS_FILE = "corrections_geometrie.csv"
CORRECTION_LABELS = {"arrondi": "Recalage sur la grille des 6 décimales (l'arrondi simple créait une invalidité)",
                     "invalide": "Géométrie invalide réparée automatiquement"}


def write_corrections(folder, analysis):
    """Journal des géométries corrigées avant l'analyse (preuve de ce qui a changé) ; renvoie le chemin."""
    import csv
    path = os.path.join(folder, CORRECTIONS_FILE)
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        wr = csv.writer(fh, delimiter=";")
        wr.writerow(["identifiant", "cle", "correction", "detail", "surface_avant_ha", "surface_apres_ha",
                     "ecart_pct"])
        for r in analysis.get("results") or []:
            c = ((r or {}).get("geometry_report") or {}).get("correction")
            if not c:
                continue
            wr.writerow([(r.get("properties") or {}).get("label") or r["id"], r["id"],
                         CORRECTION_LABELS.get(c.get("kind"), c.get("kind")), c.get("detail") or "",
                         c.get("area_before_ha"), c.get("area_after_ha"), c.get("change_pct")])
    return path


def refresh(folder, analysis, log=print):
    """(Re)génère GeoJSON, TRACES et Excel à partir de l'analyse et des décisions."""
    decisions = analysis.get("decisions") or []
    geom = geometry_lookup(analysis)
    feats = [{"type": "Feature", "geometry": geom(r["id"]), "properties": dd.flat_row(r, decisions)}
             for r in analysis["results"] if r and geom(r["id"])]
    _dump(os.path.join(folder, "parcelles.geojson"), {"type": "FeatureCollection", "features": feats})
    traces = write_traces(folder, analysis)
    write_corrections(folder, analysis)
    try:
        write_xlsx(os.path.join(folder, "parcelles.xlsx"), sheets(analysis))
    except ImportError:                    # serveur sans GDAL (service web) : le rapport Excel complet suffit
        log("parcelles.xlsx non produit (GDAL absent) : voir rapport_diligence.xlsx.")
    try:
        report = dd_excel.write_report(os.path.join(folder, dd_excel.REPORT_NAME), analysis)
        log(f"Rapport Excel mis en forme : {report}")
    except Exception as exc:  # noqa: BLE001 — le rapport Excel ne doit pas faire échouer l'analyse
        log(f"⚠ Rapport Excel non généré : {exc}")
    log(f"Export TRACES : {traces['kept']} parcelle(s) retenue(s), {len(traces['excluded'])} écartée(s).")
    return traces


def write_traces(folder, analysis):
    geom = geometry_lookup(analysis)
    items = [{"id": (r.get("properties") or {}).get("label") or r["id"], "geometry": geom(r["id"]),
              "producer": (r.get("properties") or {}).get("producer", ""),
              "place": (r.get("properties") or {}).get("village", ""),
              "area_ha": (r.get("evidence") or {}).get("area_ha")}
             for r in dd.retained(analysis["results"], analysis.get("decisions"))]
    out = dd.traces_collection(items, (analysis.get("meta") or {}).get("country") or "CI")
    _dump(os.path.join(folder, "traces.geojson"), out["collection"])
    return out


# ── Excel ─────────────────────────────────────────────────────────────────────────────────────────

def sheets(analysis):
    """[(nom de feuille, [lignes dict])] — mêmes feuilles que le rapport Excel de GeoCollect."""
    s, m, meta = analysis["summary"], analysis["manifest"], analysis.get("meta") or {}
    counts = s.get("counts") or {}
    synth = [
        ("Opérateur / coopérative", meta.get("operator", "")), ("Couche de parcelles", analysis.get("layer_name")
                                                                 or m.get("layer", "")),
        ("Analyse", m["analysis_id"]), ("Date (UTC)", m["created_utc"]),
        ("Conservation jusqu'au", m.get("retention_until", "")),
        ("Parcelles analysées", s.get("analysed", 0)), ("Parcelles rejetées", s.get("rejected", 0)),
        ("Surface totale (ha)", s.get("total_area_ha", 0)),
        (RISK_LABELS["fr"]["faible"], counts.get("faible", 0)), (RISK_LABELS["fr"]["a_verifier"],
                                                                  counts.get("a_verifier", 0)),
        (RISK_LABELS["fr"]["eleve"], counts.get("eleve", 0)),
        ("Concordance WHISP (%)", s.get("whisp_concordance_rate") if s.get("whisp_concordance_rate") is not None
         else "non calculée"),
        ("WHISP", "exécuté (" + str(m["whisp"].get("version")) + ")" if m["whisp"].get("executed")
         else m["whisp"].get("reason", "non exécuté")),
        ("Conclusion", "Risque négligeable" if s.get("conclusion") == "negligeable" else "Risque non négligeable"),
    ]
    labels = {r["id"]: (r.get("properties") or {}).get("label", r["id"]) for r in analysis["results"] if r}
    return [
        ("Synthèse", [{"rubrique": k, "valeur": v} for k, v in synth]),
        ("Parcelles", [dd.flat_row(r, analysis.get("decisions")) for r in analysis["results"] if r]),
        ("Jeux de données", [{"jeu": d["name"], "producteur": d["producer"], "version": d["version"],
                              "resolution": d["resolution"], "licence": d["licence"], "citation": d["citation"]}
                             for d in catalog.dataset_table(analysis.get("datasets_used"))]),
        ("Seuils", [{"seuil": k, "valeur": str(v)} for k, v in analysis["thresholds"].items()]),
        ("Barème", [{"groupe": g, "couche": c, "points": p, "version": SCORE_VERSION}
                    for g, c, p in dd_report_score.scale_rows()]),
        ("Décisions", [{"parcelle": labels.get(d["parcel_key"], d["parcel_key"]),
                        "decision": d.get("decision_label") or dd.DECISIONS.get(d["decision"], d["decision"]),
                        "commentaire": d.get("comment", ""), "auteur": d.get("author_name", ""),
                        "date": d.get("created_at", ""), "piece_jointe": d.get("attachment_name", "")}
                       for d in analysis.get("decisions") or []]),
    ]


def _columns(rows):
    cols = []
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    return cols


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def write_xlsx(path, sheet_list):
    """Classeur Excel multi-feuilles par le pilote XLSX de GDAL (livré avec QGIS ; aucun module externe)."""
    from osgeo import ogr
    if os.path.exists(path):
        os.remove(path)
    ds = ogr.GetDriverByName("XLSX").CreateDataSource(path)
    if ds is None:
        raise IOError(f"Impossible de créer {path}")
    for name, rows in sheet_list:
        lyr = ds.CreateLayer(name[:SHEET_MAX], geom_type=ogr.wkbNone)
        cols = _columns(rows) or ["(vide)"]
        numeric = {c for c in cols if rows and all(r.get(c) is None or _is_number(r.get(c)) for r in rows)
                   and any(_is_number(r.get(c)) for r in rows)}
        for c in cols:
            lyr.CreateField(ogr.FieldDefn(c, ogr.OFTReal if c in numeric else ogr.OFTString))
        for r in rows:
            f = ogr.Feature(lyr.GetLayerDefn())
            for i, c in enumerate(cols):
                v = r.get(c)
                if v is None:
                    continue
                f.SetField(i, float(v) if c in numeric else str(v))
            lyr.CreateFeature(f)
    ds = None                       # fermeture : écriture du fichier
    return path
