"""
Mesure de fiabilité d'une analyse GeoCollect — même méthode que le plugin Deforestation check (validation.py) :

  1. tirage aléatoire stratifié par niveau de risque (eudr_evidence.accuracy, graine enregistrée, un seul tirage) ;
  2. fichiers pour les vérificateurs SANS niveau de risque ni score (CSV, GeoJSON) : vérification à l'aveugle ;
  3. import des réponses (oui / non / indetermine : déforestation après le 31/12/2020 ?), estimateurs d'Olofsson /
     Stehman avec intervalles de confiance à 95 %, fichier reçu conservé avec son empreinte SHA-256.
"""
import csv
import hashlib
import io
import json
import secrets

from django.utils import timezone

from eudr_evidence import accuracy
from dd_reports import validation as plugin_validation


class ValidationError(ValueError):
    """Message lisible par l'utilisateur."""


def _population(a):
    out = []
    for r in a.get_results():
        risk = (r.get('classification') or {}).get('risk') if not r.get('rejected') else None
        if risk in accuracy.MAP_CLASSES:
            out.append((str(r['id']), risk))
    return out


def create(a, total, user):
    from .models import DDValidation
    if DDValidation.objects.filter(analysis=a).exists():
        raise ValidationError("Un échantillon de validation existe déjà pour cette analyse : un second tirage "
                              "permettrait de choisir l'échantillon le plus favorable.")
    pop = _population(a)
    if not pop:
        raise ValidationError('Aucune parcelle analysée dans ce lot.')
    sizes = {h: sum(1 for _, s in pop if s == h) for h in accuracy.MAP_CLASSES}
    seed = secrets.randbelow(10 ** 9)
    total = max(1, min(int(total or accuracy.DEFAULT_TOTAL), 5000))
    allocation = accuracy.allocate(sizes, total, accuracy.DEFAULT_MINIMUM)
    plan = {'created_utc': timezone.now().isoformat(timespec='seconds'), 'seed': seed, 'total': total,
            'minimum': accuracy.DEFAULT_MINIMUM, 'strata_sizes': sizes, 'allocation': allocation,
            'samples': accuracy.draw_sample(pop, allocation, seed), 'analysis_id': str(a.pk),
            'question': 'Déforestation après le 31/12/2020 ? (oui / non / indetermine)'}
    return DDValidation.objects.create(analysis=a, created_by=user, plan=plan)


def _sample_rows(a, plan):
    """Lignes à l'aveugle : identifiant d'échantillon, parcelle, producteur, village, point de repère."""
    from shapely.geometry import shape
    from .services import load_features
    props = {str(r['id']): r.get('properties') or {} for r in a.get_results()}
    geoms = {str(f['id']): f.get('geometry') for f in load_features(a)}
    rows = []
    for s in sorted(plan['samples'], key=lambda x: x['sample_id']):
        p, g = props.get(s['key'], {}), geoms.get(s['key'])
        lon = lat = ''
        if g:
            pt = shape(g).representative_point()
            lon, lat = round(pt.x, 6), round(pt.y, 6)
        row = {c: '' for c in plugin_validation.FIELD_COLUMNS}
        row.update({'sample_id': s['sample_id'], 'identifiant': p.get('label') or '', 'producteur': p.get('producer') or '',
                    'village': p.get('village') or '', 'longitude': lon, 'latitude': lat})
        rows.append((row, g))
    return rows


def field_csv(a, plan):
    out = io.StringIO()
    out.write('﻿')
    w = csv.DictWriter(out, fieldnames=plugin_validation.FIELD_COLUMNS, delimiter=';')
    w.writeheader()
    w.writerows(row for row, _g in _sample_rows(a, plan))
    return out.getvalue()


def field_geojson(a, plan):
    feats = [{'type': 'Feature', 'geometry': g, 'properties': {'sample_id': row['sample_id'],
                                                                 'identifiant': row['identifiant']}}
             for row, g in _sample_rows(a, plan) if g]
    return {'type': 'FeatureCollection', 'features': feats}


def _rows(text):
    text = (text or '').lstrip('﻿')
    delimiter = ';' if text.count(';') >= text.count(',') else ','
    rows = list(csv.DictReader(io.StringIO(text), delimiter=delimiter))
    if not rows or 'sample_id' not in rows[0] or 'reference' not in rows[0]:
        raise ValidationError('Fichier non reconnu : colonnes sample_id et reference attendues.')
    return rows


def import_answers(v, text, user_name):
    """Contrôle et calcul ; enregistre le résultat. Lève ValidationError (message lisible) si le fichier est refusé."""
    try:
        answers = plugin_validation._check(_rows(text), v.plan)
    except plugin_validation.ValidationError as exc:
        raise ValidationError(str(exc)) from exc
    result = accuracy.estimate(v.plan['strata_sizes'], list(answers.values()))
    v.result = json.loads(json.dumps(result))
    v.summary = accuracy.summary_text(result)
    v.reference_csv = text
    v.reference_sha256 = hashlib.sha256(text.encode('utf-8')).hexdigest()
    v.imported_by = user_name
    v.imported_at = timezone.now()
    v.save()
    return v


def report_record(v):
    """Contenu de fiabilite.json (lu par la feuille « Fiabilité » du rapport Excel)."""
    answered = (v.result or {}).get('n_used', 0) + (v.result or {}).get('n_unknown', 0)
    return {'result': v.result, 'summary': v.summary, 'computed_utc': v.imported_at.isoformat(timespec='seconds'),
            'imported_by': v.imported_by, 'reference_file': 'reponses_validation.csv',
            'reference_sha256': v.reference_sha256, 'n_sample': len(v.plan.get('samples') or []),
            'n_missing': len(v.plan.get('samples') or []) - answered, 'seed': v.plan.get('seed'),
            'analysis_id': v.plan.get('analysis_id'), 'metrics': accuracy.METRICS}


def write_into(folder, v):
    """plan.json, fiabilite.json et le fichier de réponses dans <dossier>/validation/ (avant le rapport Excel)."""
    import os
    vdir = os.path.join(folder, plugin_validation.VALIDATION_DIR)
    os.makedirs(vdir, exist_ok=True)
    with open(os.path.join(vdir, plugin_validation.PLAN_FILE), 'w', encoding='utf-8') as fh:
        json.dump(v.plan, fh, ensure_ascii=False, indent=1)
    if v.result is not None:
        with open(os.path.join(vdir, plugin_validation.RESULT_FILE), 'w', encoding='utf-8') as fh:
            json.dump(report_record(v), fh, ensure_ascii=False, indent=1)
        with open(os.path.join(vdir, 'reponses_validation.csv'), 'w', encoding='utf-8') as fh:
            fh.write(v.reference_csv)
