"""
Historique satellite d'une analyse (plugin Deforestation check) : une image Sentinel-2 sans nuages par année depuis
2016, contour de la parcelle, NDVI par année et planche de preuve — pour les parcelles à risque ou une parcelle.
Calcul par Earth Engine (compte de service du serveur : GEE_SERVICE_ACCOUNT / GEE_KEY_FILE / GEE_PROJECT), rendu par
dd_reports.history_server, en arrière-plan. Les planches rejoignent les livrables (Excel, ZIP des preuves).
"""
import datetime
import json
import logging
import os
import threading

from django.conf import settings

log = logging.getLogger(__name__)
STATUS = 'status.json'
FIRST_YEAR = 2016
_RUNNING = set()
_LOCK = threading.Lock()


class HistoryError(ValueError):
    """Message lisible par l'utilisateur."""


def root(a):
    base = str(getattr(settings, 'DD_HISTORY_DIR', None) or os.path.join(settings.MEDIA_ROOT, 'dd_historique'))
    return os.path.join(base, str(a.pk))


def ee_connect():
    """(module ee initialisé, projet) avec le compte de service du serveur ; HistoryError s'il n'est pas configuré."""
    project = getattr(settings, 'GEE_PROJECT', '') or ''
    account, key = getattr(settings, 'GEE_SERVICE_ACCOUNT', ''), getattr(settings, 'GEE_KEY_FILE', '')
    if not (account and key):
        raise HistoryError("Earth Engine n'est pas configuré sur le serveur (compte de service) : l'historique "
                           "satellite est indisponible.")
    import ee
    ee.Initialize(ee.ServiceAccountCredentials(account, key), project=project or None)
    return ee, project


def _parcels(a, scope, parcel_key):
    from .services import load_features
    results = {str(r['id']): r for r in a.get_results() if r and not r.get('rejected')}
    if scope == 'parcelle':
        keys = {str(parcel_key)} if str(parcel_key) in results else set()
    else:
        keys = {k for k, r in results.items() if (r.get('classification') or {}).get('risk') in ('a_verifier', 'eleve')}
    out = []
    for f in load_features(a):
        k = str(f['id'])
        if k in keys and (f.get('geometry') or {}).get('type') in ('Polygon', 'MultiPolygon'):
            r = results[k]
            out.append({'key': k, 'label': (r.get('properties') or {}).get('label') or k,
                        'risk': (r.get('classification') or {}).get('risk'), 'geometry': f['geometry']})
    return out


def status(a):
    path = os.path.join(root(a), STATUS)
    if not os.path.exists(path):
        return {'state': 'absent'}
    with open(path, encoding='utf-8') as fh:
        return json.load(fh)


def _write_status(a, **data):
    os.makedirs(root(a), exist_ok=True)
    tmp = os.path.join(root(a), STATUS + '.tmp')
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump({**status(a), **data}, fh, ensure_ascii=False)
    os.replace(tmp, os.path.join(root(a), STATUS))


def records(a):
    from dd_reports import gee_history
    return gee_history.load_records(root(a))


def _spawn(fn, *args):
    threading.Thread(target=fn, args=args, daemon=True, name='dd-historique').start()


def _run(a, ee, project, parcels):
    from dd_reports import gee_history, history_server
    try:
        today = datetime.date.today()
        years = gee_history.history_years(FIRST_YEAR, today)

        def progress(done, total):
            _write_status(a, done=done, total=total)
        recs, errors = history_server.run_batch(ee, parcels, root(a), years, today, project, progress=progress)
        _write_status(a, state='done', done=len(recs), errors=errors[:50],
                      finished=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds'))
    except Exception as exc:  # noqa: BLE001 — journalisé, message court pour l'utilisateur
        log.exception('Historique satellite de l\'analyse %s', a.pk)
        _write_status(a, state='error', errors=[f'Erreur pendant le calcul ({type(exc).__name__}).'])
    finally:
        with _LOCK:
            _RUNNING.discard(a.pk)


def start(a, scope='risque', parcel_key=None):
    """Lance le calcul en arrière-plan ; renvoie le nombre de parcelles. HistoryError si impossible."""
    with _LOCK:
        if a.pk in _RUNNING:
            raise HistoryError('Un historique satellite est déjà en cours pour cette analyse.')
    parcels = _parcels(a, scope, parcel_key)
    if not parcels:
        raise HistoryError('Aucune parcelle (polygone) à traiter pour cette demande.')
    ee, project = ee_connect()
    with _LOCK:
        _RUNNING.add(a.pk)
    _write_status(a, state='running', done=0, total=len(parcels), errors=[], scope=scope,
                  started=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds'))
    _spawn(_run, a, ee, project, parcels)
    return len(parcels)


def planche_path(a, parcel_key):
    for rec in records(a):
        if rec['parcel']['key'] == str(parcel_key):
            from dd_reports import gee_history
            path = os.path.join(root(a), gee_history.HISTORY_DIR, rec['folder'], rec.get('planche', 'planche.png'))
            return path if os.path.exists(path) else None
    return None
