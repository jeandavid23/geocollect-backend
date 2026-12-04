# Copie générée par scripts/sync_reports.py du plugin Deforestation check : NE PAS MODIFIER ICI.
# -*- coding: utf-8 -*-
"""
validation.py
=============
Mesure de fiabilité de l'outil sur un lot analysé (moteur : eudr_evidence.accuracy).

  1. create_plan : tirage aléatoire stratifié par niveau de risque (graine enregistrée). Deux sorties séparées :
       - plan.json (strates, allocation, échantillon AVEC le niveau de risque) : gardé par le responsable ;
       - echantillon_validation.csv / .geojson + LISEZMOI.txt : donnés aux vérificateurs, SANS niveau de risque
         ni score (vérification à l'aveugle, sinon la mesure est biaisée).
  2. Les vérificateurs remplissent la colonne `reference` (oui / non / indetermine : déforestation après le
     31/12/2020 ?), la source (terrain, image très haute résolution…), leur nom et la date.
  3. compute : contrôle du fichier, calcul (Olofsson / Stehman), fiabilite.json + copie horodatée du fichier
     de réponses avec son empreinte SHA-256.

Tout est rangé dans <dossier de l'analyse>/validation/.
"""

import csv
import datetime
import hashlib
import json
import os
import secrets
import shutil
import unicodedata

from eudr_evidence import accuracy

VALIDATION_DIR = "validation"
PLAN_FILE = "plan.json"
RESULT_FILE = "fiabilite.json"
FIELD_CSV = "echantillon_validation.csv"
FIELD_GEOJSON = "echantillon_validation.geojson"
README = "LISEZMOI.txt"
FIELD_COLUMNS = ["sample_id", "identifiant", "producteur", "village", "longitude", "latitude", "reference", "source",
                 "interprete", "date_verification", "commentaire"]
YES = {"oui", "o", "yes", "y", "1", "deforestee", "deforeste"}
NO = {"non", "n", "no", "0"}
UNKNOWN = {"indetermine", "?", "nsp", "inconnu"}
INSTRUCTIONS = """VÉRIFICATION DES PARCELLES — à remplir sans connaître le résultat de l'outil

Pour chaque ligne de echantillon_validation.csv (parcelle repérée par sample_id ; contour dans le fichier .geojson,
point de repère longitude / latitude), répondez à UNE question :

    La parcelle a-t-elle été déforestée après le 31/12/2020 ?
    (forêt présente fin 2020 puis coupée, brûlée ou remplacée par une culture)

Colonne reference : oui / non / indetermine
Colonne source    : terrain, image très haute résolution (nom, date), Collect Earth Online…
Colonnes interprete, date_verification (AAAA-MM-JJ), commentaire : à remplir.

Règles :
  - ne consultez PAS les rapports, la fiche de vérification ni les planches d'historique de l'outil (ils indiquent
    son résultat : risque de biais) ;
  - « indetermine » seulement si aucune preuve ne permet de trancher ;
  - en cas de doute, une seconde personne vérifie la parcelle sans voir la première réponse.

Renvoyez le fichier CSV rempli (séparateur point-virgule, ne modifiez pas sample_id).
"""


class ValidationError(ValueError):
    """Message lisible par l'utilisateur."""


def _vdir(folder):
    return os.path.join(folder, VALIDATION_DIR)


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _locator(geometry):
    """Point situé dans la parcelle (repère de terrain), (lon, lat) arrondis à 6 décimales."""
    from osgeo import ogr
    g = ogr.CreateGeometryFromJson(json.dumps(geometry))
    p = g.PointOnSurface() if g is not None else None
    return ("", "") if p is None else (round(p.GetX(), 6), round(p.GetY(), 6))


# ── 1. Plan d'échantillonnage ───────────────────────────────────────────────────────────────────
def population(analysis):
    """[(clé, niveau de risque)] des parcelles analysées (rejetées exclues)."""
    out = []
    for r in analysis.get("results") or []:
        risk = (r or {}).get("classification", {}).get("risk") if r and not r.get("rejected") else None
        if risk in accuracy.MAP_CLASSES:
            out.append((str(r["id"]), risk))
    return out


def create_plan(analysis, total=accuracy.DEFAULT_TOTAL, minimum=accuracy.DEFAULT_MINIMUM, seed=None):
    """Tire l'échantillon et écrit les fichiers ; refuse s'il existe déjà un plan (un seul tirage par analyse)."""
    folder = analysis["folder"]
    if os.path.exists(os.path.join(_vdir(folder), PLAN_FILE)):
        raise ValidationError("Un échantillon de validation existe déjà pour cette analyse : un second tirage "
                              "permettrait de choisir l'échantillon le plus favorable. Utilisez celui-ci.")
    pop = population(analysis)
    if not pop:
        raise ValidationError("Aucune parcelle analysée dans ce lot.")
    sizes = {h: sum(1 for _, s in pop if s == h) for h in accuracy.MAP_CLASSES}
    seed = int(seed if seed is not None else secrets.randbelow(10 ** 9))
    allocation = accuracy.allocate(sizes, total, minimum)
    samples = accuracy.draw_sample(pop, allocation, seed)
    plan = {"analysis_id": (analysis.get("manifest") or {}).get("analysis_id"), "created_utc": _now(), "seed": seed,
            "total": total, "minimum": minimum, "strata_sizes": sizes, "allocation": allocation, "samples": samples,
            "question": "Déforestation après le 31/12/2020 ? (oui / non / indetermine)"}
    os.makedirs(_vdir(folder), exist_ok=True)
    with open(os.path.join(_vdir(folder), PLAN_FILE), "w", encoding="utf-8") as fh:
        json.dump(plan, fh, ensure_ascii=False, indent=1)
    _write_field_files(folder, analysis, samples)
    return plan


def _write_field_files(folder, analysis, samples):
    props = {str(r["id"]): (r.get("properties") or {}) for r in analysis["results"] if r}
    geoms = {str(f["id"]): f["geometry"] for f in analysis.get("features") or []}
    rows, feats = [], []
    for s in sorted(samples, key=lambda x: x["sample_id"]):
        p = props.get(s["key"], {})
        lon, lat = _locator(geoms[s["key"]]) if s["key"] in geoms else ("", "")
        row = {c: "" for c in FIELD_COLUMNS}
        row.update({"sample_id": s["sample_id"], "identifiant": p.get("label") or s["key"],
                    "producteur": p.get("producer") or "", "village": p.get("village") or "",
                    "longitude": lon, "latitude": lat})
        rows.append(row)
        if s["key"] in geoms:
            feats.append({"type": "Feature", "geometry": geoms[s["key"]],
                          "properties": {"sample_id": s["sample_id"], "identifiant": row["identifiant"]}})
    with open(os.path.join(_vdir(folder), FIELD_CSV), "w", newline="", encoding="utf-8-sig") as fh:
        wr = csv.DictWriter(fh, fieldnames=FIELD_COLUMNS, delimiter=";")
        wr.writeheader()
        wr.writerows(rows)
    with open(os.path.join(_vdir(folder), FIELD_GEOJSON), "w", encoding="utf-8") as fh:
        json.dump({"type": "FeatureCollection", "features": feats}, fh, ensure_ascii=False)
    with open(os.path.join(_vdir(folder), README), "w", encoding="utf-8") as fh:
        fh.write(INSTRUCTIONS)


def load_plan(folder):
    path = os.path.join(_vdir(folder), PLAN_FILE)
    if not os.path.exists(path):
        raise ValidationError("Aucun échantillon de validation pour cette analyse : tirez-le d'abord.")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


# ── 2-3. Import des vérifications et calcul ─────────────────────────────────────────────────────
def normalize_reference(value):
    """oui / non / indetermine, ou None si vide ; la valeur d'origine sinon (signalée comme invalide)."""
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode().strip().lower()
    if not text:
        return None
    if text in YES:
        return accuracy.REF_YES
    if text in NO:
        return accuracy.REF_NO
    if text in UNKNOWN:
        return accuracy.REF_UNKNOWN
    return str(value).strip()


def _read_answers(path):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        text = fh.read()
    delimiter = ";" if text.count(";") >= text.count(",") else ","
    rows = list(csv.DictReader(text.splitlines(), delimiter=delimiter))
    if not rows or "sample_id" not in rows[0] or "reference" not in rows[0]:
        raise ValidationError("Fichier non reconnu : colonnes sample_id et reference attendues.")
    return rows


def _check(rows, plan):
    known = {s["sample_id"]: s for s in plan["samples"]}
    errors, answers = [], {}
    for i, row in enumerate(rows, start=2):
        sid = (row.get("sample_id") or "").strip()
        if sid not in known:
            errors.append(f"ligne {i} : identifiant d'échantillon inconnu « {sid} »")
            continue
        ref = normalize_reference(row.get("reference"))
        if ref is None:
            continue
        if ref not in accuracy.REFERENCES:
            errors.append(f"ligne {i} ({sid}) : réponse « {ref} » non reconnue (oui / non / indetermine)")
            continue
        answers[sid] = {"stratum": known[sid]["stratum"], "reference": ref}
    if errors:
        raise ValidationError("Fichier de vérification refusé :\n" + "\n".join(errors[:20]))
    if not answers:
        raise ValidationError("Aucune parcelle vérifiée dans ce fichier (colonne reference vide).")
    return answers


def compute(folder, answers_path, importer_name):
    """Calcule la fiabilité à partir du fichier rempli ; enregistre fiabilite.json et une copie du fichier."""
    plan = load_plan(folder)
    if not os.path.exists(answers_path):
        raise ValidationError(f"Fichier introuvable : {answers_path}")
    answers = _check(_read_answers(answers_path), plan)
    result = accuracy.estimate(plan["strata_sizes"], list(answers.values()))
    sha = _sha256(answers_path)
    copy_name = f"reponses_{sha[:12]}_{os.path.basename(answers_path)}"
    shutil.copyfile(answers_path, os.path.join(_vdir(folder), copy_name))
    record = {"result": result, "summary": accuracy.summary_text(result), "computed_utc": _now(),
              "imported_by": (importer_name or "").strip(), "reference_file": copy_name, "reference_sha256": sha,
              "n_sample": len(plan["samples"]), "n_missing": len(plan["samples"]) - len(answers),
              "seed": plan["seed"], "analysis_id": plan.get("analysis_id"), "metrics": accuracy.METRICS}
    with open(os.path.join(_vdir(folder), RESULT_FILE), "w", encoding="utf-8") as fh:
        json.dump(record, fh, ensure_ascii=False, indent=1)
    return record


def load_result(folder):
    """Dernier calcul de fiabilité du dossier, ou None."""
    path = os.path.join(_vdir(folder or ""), RESULT_FILE)
    if not folder or not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)
