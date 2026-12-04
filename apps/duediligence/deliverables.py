"""
Livrables du plugin QGIS « Deforestation check » pour une analyse GeoCollect : rapport Excel coloré et codé
(Synthèse, Parcelles, Preuve par couche, Décisions, Fiabilité…), rapport Word et PDF, ZIP de toutes les preuves
avec empreintes SHA-256 (pièces jointes des décisions comprises).

Le code de rendu vient du plugin (paquet dd_reports, recopié par scripts/sync_reports.py) : un seul code pour le
plugin, le service web et GeoCollect. Les fichiers sont produits à la demande puis gardés en cache tant que
l'analyse et ses décisions ne changent pas.
"""
import base64
import hashlib
import logging
import os
import shutil
import threading

from django.conf import settings

log = logging.getLogger(__name__)

KINDS = {'excel': ('rapport_diligence.xlsx',
                   'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
         'word': ('rapport.docx', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'),
         'pdf': ('rapport.pdf', 'application/pdf'),
         'preuves': ('preuves.zip', 'application/zip')}
DOWNLOAD_NAMES = {'excel': 'Rapport Excel', 'word': 'Rapport de diligence raisonnée',
                  'pdf': 'Rapport de diligence raisonnée', 'preuves': 'Preuves'}


_RUNNING = set()
_LOCK = threading.Lock()


def root():
    return str(getattr(settings, 'DD_DELIVERABLES_DIR', None) or os.path.join(settings.MEDIA_ROOT, 'dd_livrables'))


def _stamp(analysis, decisions):
    """Empreinte de l'état (analyse + décisions) : les livrables sont régénérés dès qu'elle change."""
    v = getattr(analysis, 'validation', None)
    from . import history_service
    hist = history_service.status(analysis)
    parts = [str(analysis.pk), str(analysis.updated_at), analysis.whisp_status or '',
             f"validation:{v.pk}:{v.imported_at}" if v else '', f"historique:{hist.get('finished', '')}"] + \
            [f'{d.pk}:{d.created_at.isoformat()}' for d in decisions]
    return hashlib.sha256('|'.join(parts).encode('utf-8')).hexdigest()[:16]


def _decision_dict(d, labels):
    return {'parcel_key': d.parcel_key, 'parcel_label': labels.get(d.parcel_key, d.parcel_key),
            'decision': d.decision, 'decision_label': d.get_decision_display(), 'comment': d.comment,
            'author_name': d.author_name, 'created_at': d.created_at.isoformat(timespec='seconds'),
            'attachment_name': d.attachment_name}


def _corrected(features):
    """Géométries ramenées à 6 décimales sans invalidité (mêmes géométries que celles analysées par le moteur)."""
    from eudr_evidence import geometry as geo
    out = []
    for f in features:
        g = f.get('geometry') or {}
        if g.get('type') in ('Polygon', 'MultiPolygon'):
            fixed, _info = geo.repair(g, 6)
            g = fixed or geo.round_geometry(g, 6)
        elif g.get('type') == 'Point':
            g = geo.round_geometry(g, 6)
        out.append({**f, 'geometry': g})
    return out


def _documents(a):
    """Pièces disponibles (rubrique « Documents » du rapport), comme l'ancien PDF de GeoCollect."""
    from apps.producers.models import Producer
    qs = Producer.objects.filter(cooperative=a.cooperative)
    with_id = qs.exclude(national_id='').count()
    return (f"{with_id} producteur(s) sur {qs.count()} avec pièce d'identité enregistrée ; "
            "titres ou attestations fonciers : à fournir")


def analysis_dict(a, decisions):
    """Analyse GeoCollect au format du plugin (dd_output / dd_excel / dd_report_html)."""
    from eudr_evidence.config import thresholds
    from .services import load_features
    results = a.get_results()
    labels = {r['id']: (r.get('properties') or {}).get('label') or r['id'] for r in results}
    meta = dict(a.report_meta or {})
    meta.setdefault('operator', a.cooperative.name)
    meta.setdefault('country', 'CI')
    meta.setdefault('documents', _documents(a))
    manifest = dict(a.manifest or {})
    manifest.setdefault('analysis_id', str(a.pk))
    manifest.setdefault('created_utc', a.created_at.isoformat(timespec='seconds'))
    return {'manifest': manifest, 'results': results, 'summary': a.summary or {}, 'meta': meta,
            'thresholds': thresholds(a.thresholds), 'features': _corrected(load_features(a)),
            'datasets_used': list((manifest.get('datasets') or {}).keys()),
            'decisions': [_decision_dict(d, labels) for d in decisions]}


def _attachments(folder, decisions):
    """Pièces jointes des décisions (photos terrain, titres fonciers) dans le dossier de preuves."""
    target = os.path.join(folder, 'pieces_jointes')
    for d in decisions:
        if not (d.attachment_data and d.attachment_name):
            continue
        try:
            data = base64.b64decode(d.attachment_data)
        except (ValueError, TypeError):
            log.warning('Pièce jointe illisible pour la décision %s', d.pk)
            continue
        os.makedirs(target, exist_ok=True)
        name = f"{hashlib.sha256(data).hexdigest()[:12]}_{os.path.basename(d.attachment_name)}"
        with open(os.path.join(target, name), 'wb') as fh:
            fh.write(data)


def _final_dir(a):
    return os.path.join(root(), str(a.pk), _stamp(a, list(a.decisions.order_by('created_at'))))


def ready(a):
    """Chemins des livrables à jour, ou None s'ils sont à (re)générer."""
    final = _final_dir(a)
    if not os.path.exists(os.path.join(final, 'done')):
        return None
    return {k: os.path.join(final, name) for k, (name, _t) in KINDS.items()}


def failed(a):
    """Message d'échec de la dernière génération pour l'état courant, ou None."""
    path = os.path.join(_final_dir(a), 'error')
    if not os.path.exists(path):
        return None
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def clear_failure(a):
    """Efface la trace d'échec : la prochaine demande relance la génération."""
    path = os.path.join(_final_dir(a), 'error')
    if os.path.exists(path):
        os.remove(path)


def _job(pk, close=True):
    from django.db import close_old_connections, connection
    from .models import DDAnalysis
    if close:
        close_old_connections()
    try:
        build(DDAnalysis.objects.select_related('cooperative', 'lot').get(pk=pk))
    except Exception:  # noqa: BLE001 — l'échec est écrit dans le dossier et journalisé
        log.exception('Livrables de l\'analyse %s', pk)
    finally:
        with _LOCK:
            _RUNNING.discard(pk)
        if close:
            connection.close()


def start(a):
    """Lance la génération en arrière-plan (une seule à la fois par analyse)."""
    with _LOCK:
        if a.pk in _RUNNING:
            return
        _RUNNING.add(a.pk)
    threading.Thread(target=_job, args=(a.pk,), daemon=True, name=f'dd-livrables-{a.pk}').start()


def build(a):
    """Produit les quatre livrables (cache tant que l'analyse et ses décisions ne changent pas)."""
    from dd_reports import dd_output, deliverables_server
    from .services import tool_version
    decisions = list(a.decisions.order_by('created_at'))
    base = os.path.join(root(), str(a.pk))
    final = os.path.join(base, _stamp(a, decisions))
    if os.path.exists(os.path.join(final, 'done')):
        return {k: os.path.join(final, name) for k, (name, _t) in KINDS.items()}
    shutil.rmtree(base, ignore_errors=True)                      # anciennes versions des livrables
    os.makedirs(final)
    try:
        return _produce(a, decisions, final, dd_output, deliverables_server, tool_version)
    except Exception as exc:
        with open(os.path.join(final, 'error'), 'w', encoding='utf-8') as fh:
            fh.write(f'Génération des livrables impossible ({type(exc).__name__}).')
        raise


def _produce(a, decisions, final, dd_output, deliverables_server, tool_version):
    analysis = analysis_dict(a, decisions)
    folder = dd_output.write_all(final, analysis, log=log.info)
    analysis['folder'] = folder
    _attachments(folder, decisions)
    v = getattr(a, 'validation', None)
    from . import history_service
    hist_src = os.path.join(history_service.root(a), 'historique_satellite')
    if v is not None or os.path.isdir(hist_src):    # feuilles « Fiabilité » et « Historique satellite »
        from dd_reports import dd_excel
        if v is not None:
            from . import validation_service
            validation_service.write_into(folder, v)
        if os.path.isdir(hist_src):
            shutil.copytree(hist_src, os.path.join(folder, 'historique_satellite'), dirs_exist_ok=True)
        dd_excel.write_report(os.path.join(folder, dd_excel.REPORT_NAME), analysis)
    files = deliverables_server.build(folder, analysis, tool_version(), zip_path=os.path.join(final, 'preuves.zip'))
    paths = {}
    for kind, (name, _t) in KINDS.items():
        dest = os.path.join(final, name)
        if os.path.abspath(files[kind]) != os.path.abspath(dest):
            shutil.copyfile(files[kind], dest)
        paths[kind] = dest
    open(os.path.join(final, 'done'), 'w').close()
    return paths
