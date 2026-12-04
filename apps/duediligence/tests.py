"""Diligence raisonnée : API, cloisonnement, exécution (moteur simulé, sans réseau), décisions, import WHISP."""
import os
from unittest import mock

os.environ.setdefault("DD_VHR_FICHES", "0")       # pas d'appel à Esri pendant les tests

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.cooperatives.models import Cooperative
from apps.parcels.models import LandZone, LegacyParcel, Parcel
from apps.producers.models import Producer
from .models import DDAnalysis, DDDecision, ProtectedArea
from . import services

H = {'HTTP_HOST': 'localhost'}


def sq(x, y, d=0.002):
    return {'type': 'Polygon', 'coordinates': [[[x, y], [x + d, y], [x + d, y + d], [x, y + d], [x, y]]]}


def fake_analyze(features, *a, **kw):
    """Remplace la lecture des rasters : tout est « forêt 2020 », perte sur la 1re parcelle (2 sources)."""
    from eudr_evidence.classify import classify
    from eudr_evidence.config import thresholds
    from eudr_evidence.geometry import validate
    t = kw.get('t') or thresholds()
    results = []
    for i, f in enumerate(features):
        geom, rep = validate(f['geometry'])
        item = {'index': i, 'id': f['id'], 'geometry': geom, 'report': rep}
        loss = 0.5 if i == 0 else 0.0
        ev = {'area_ha': rep['area_ha'], 'pixels': 100,
              'forest2020': {s: {'pct': 90.0, 'ha': 1.0} for s in ('jrc_gfc2020', 'tmf', 'worldcover2020', 'hansen')},
              'forest2020_union_pct': 90.0,
              'loss_post2020': {s: {'ha': loss, 'pct': 10.0 if loss else 0.0, 'first_year': 2022 if loss else None,
                                    'last_year': 2022 if loss else None, 'outside_forest_ha': 0.0}
                                for s in ('hansen', 'tmf_deforestation')},
              'loss_post2020_ha': loss, 'loss_post2020_pct': 10.0 if loss else 0.0, 'predisturbance_pct': {}, 'commodity2020': {}}
        ctx = kw['context_fn'](item) if kw.get('context_fn') else {}
        results.append({'index': i, 'id': f['id'], 'rejected': False, 'geometry_report': rep, 'evidence': ev,
                        'context': ctx, 'classification': classify(ev, ctx, t)})
        if kw.get('progress'):
            kw['progress'](i + 1, len(features))
    return {'results': results, 'rejected': 0, 'analysed': len(results), 'layers': [], 'layers_unavailable': []}


class DueDiligenceTests(TestCase):
    def setUp(self):
        from apps.parcels import rdue
        rdue.ZONES.signature, rdue.ZONES.checked_at = None, 0      # cache des zones propre à chaque test
        self.coop = Cooperative.objects.create(name='C', rccm='RC')
        self.other = Cooperative.objects.create(name='D', rccm='RD')
        self.user = User.objects.create_user(username='c', password='x-123456789', role='cooperative', cooperative=self.coop)
        self.c = APIClient()
        self.c.force_authenticate(self.user)
        p = Producer.objects.create(cooperative=self.coop, field_id_base='P1', last_name='K')
        Parcel.objects.create(producer=p, cooperative=self.coop, field_id='P1', geometry=sq(-5.0, 7.0), village='V', area_hectares=4.9)
        LegacyParcel.objects.create(cooperative=self.coop, producer=p, code='P1-P2', geometry=sq(-4.9, 7.0))
        op = Producer.objects.create(cooperative=self.other, field_id_base='O1', last_name='Z')
        Parcel.objects.create(producer=op, cooperative=self.other, field_id='O1', geometry=sq(-4.0, 7.0), village='V', area_hectares=1)

    def run_analysis(self, **body):
        with mock.patch('eudr_evidence.analyze.analyze', side_effect=fake_analyze), \
                mock.patch.object(services, 'start', side_effect=lambda pk: services.run(pk)), \
                mock.patch.object(services.connection, 'close'):
            with self.captureOnCommitCallbacks(execute=True):
                r = self.c.post('/api/v1/dd/analyses/', {'source': 'both', **body}, format='json', **H)
        self.assertEqual(r.status_code, 201, r.content)
        return DDAnalysis.objects.get(pk=r.json()['id'])

    def test_analyse_complete_et_cloisonnement(self):
        a = self.run_analysis()
        self.assertEqual(a.status, 'done', a.error)
        self.assertEqual(a.total, 2)                                       # pas la parcelle de l'autre coopérative
        d = self.c.get(f'/api/v1/dd/analyses/{a.id}/', **H).json()
        risks = {r['properties']['label']: r['classification']['risk'] for r in d['results']}
        self.assertEqual(risks, {'P1': 'eleve', 'P1-P2': 'a_verifier'})
        self.assertEqual(d['summary']['conclusion'], 'non_negligeable')
        self.assertEqual(d['manifest']['whisp']['executed'], False)
        self.assertEqual(len(d['manifest']['input']['sha256']), 64)
        self.assertGreater(a.keep_until.year - a.created_at.year, 4)        # conservation 5 ans
        u2 = User.objects.create_user(username='d', password='x-123456789', role='cooperative', cooperative=self.other)
        c2 = APIClient(); c2.force_authenticate(u2)
        self.assertEqual(c2.get(f'/api/v1/dd/analyses/{a.id}/', **H).status_code, 404)

    def test_decisions_en_ajout_seulement(self):
        a = self.run_analysis()
        key = a.get_results()[0]['id']
        for dec in ('visite', 'lever'):
            r = self.c.post(f'/api/v1/dd/analyses/{a.id}/decisions/', {'parcel_key': key, 'decision': dec, 'comment': 'ok'},
                            format='json', **H)
            self.assertEqual(r.status_code, 201)
        self.assertEqual(DDDecision.objects.filter(analysis=a).count(), 2)
        d = self.c.get(f'/api/v1/dd/analyses/{a.id}/', **H).json()
        self.assertEqual(d['results'][0]['classification']['risk'], 'eleve')  # le résultat automatique reste intact

    def test_import_whisp_concordance(self):
        a = self.run_analysis()
        ids = [r['id'] for r in a.get_results()]
        csv = f'external_id,risk_pcrop\n{ids[0]},high\n{ids[1]},low\n'
        r = self.c.post(f'/api/v1/dd/analyses/{a.id}/whisp-import/', {'csv': csv}, format='json', **H)
        self.assertEqual(r.json()['matched'], 2)
        self.assertEqual(r.json()['summary']['whisp_concordance_rate'], 50.0)
        a.refresh_from_db()
        self.assertEqual(a.whisp_status, 'importe')

    def test_foret_classee_wdpa_et_enclave(self):
        """Parcelle en enclave (RDUE) dans une forêt classée WDPA : le contour WDPA ne la pénalise pas."""
        ProtectedArea.objects.create(source='WDPA', name='FC test', designation='Classified Forest', geometry=sq(-5.1, 6.9, 0.3))
        LandZone.objects.create(category='Foret classee', name='FC test', geometry=sq(-5.1, 6.9, 0.3))
        LandZone.objects.create(category='Enclave', name='Enclave test', geometry=sq(-5.01, 6.99, 0.03))
        from apps.parcels import rdue
        rdue.ZONES.signature, rdue.ZONES.checked_at = None, 0
        a = self.run_analysis()
        by = {r['properties']['label']: r for r in a.get_results()}
        self.assertEqual(by['P1']['context']['rdue']['category'], 'Enclave')
        self.assertEqual(by['P1']['context']['protected'], [])
        self.assertTrue(by['P1-P2']['classification']['rdue_illegal'])     # hors enclave : forêt classée → élevé
        self.assertEqual(by['P1-P2']['classification']['risk'], 'eleve')

    def test_catalogue_explique_l_analyse(self):
        d = self.c.get('/api/v1/dd/catalog/', **H).json()
        self.assertEqual(len(d['explain']['method']), 5)
        self.assertIn('forest_no_agri_evidence', d['explain']['reasons'])
        self.assertIn('min_votes', d['explain']['thresholds'])

    def test_module_requis(self):
        from apps.accounts.models import AdminLicense
        sa = User.objects.create_user(username='sa', password='x-123456789', role='super_admin')
        AdminLicense.objects.create(user=sa, modules=['lots'])
        self.coop.managed_by = sa; self.coop.save()
        from apps.accounts.tenancy import invalidate_tenant_cache
        invalidate_tenant_cache()
        self.assertEqual(self.c.get('/api/v1/dd/catalog/', **H).status_code, 403)


class DeliverablesTests(TestCase):
    """Livrables du plugin Deforestation check dans GeoCollect : Excel, Word, PDF, ZIP des preuves."""

    def setUp(self):
        import tempfile
        from django.test import override_settings
        self.tmp = tempfile.TemporaryDirectory()
        self.settings_patch = override_settings(DD_DELIVERABLES_DIR=self.tmp.name)
        self.settings_patch.enable()
        DueDiligenceTests.setUp(self)

    def tearDown(self):
        self.settings_patch.disable()
        self.tmp.cleanup()

    run_analysis = DueDiligenceTests.run_analysis

    def get(self, a, kind, client=None):
        """Premier appel : génération lancée (202) — exécutée ici sur place ; second appel : le fichier."""
        from . import deliverables
        url = f'/api/v1/dd/analyses/{a.id}/livrables/{kind}/'
        with mock.patch.object(deliverables, 'start', side_effect=lambda x: deliverables._job(x.pk, close=False)):
            r = (client or self.c).get(url, **H)
        return (client or self.c).get(url, **H) if r.status_code == 202 else r

    def body(self, r):
        return b''.join(r.streaming_content) if hasattr(r, 'streaming_content') else r.content

    def test_quatre_livrables_avec_decisions_et_pieces_jointes(self):
        import base64, io, zipfile
        a = self.run_analysis()
        key = a.get_results()[0]['id']
        self.c.post(f'/api/v1/dd/analyses/{a.id}/decisions/',
                    {'parcel_key': key, 'decision': 'visite', 'comment': 'contrôle prévu', 'attachment_name': 'photo.jpg',
                     'attachment_type': 'image/jpeg', 'attachment_data': base64.b64encode(b'JPEGDATA').decode()},
                    format='json', **H)
        for kind, ctype in (('excel', 'spreadsheet'), ('word', 'word'), ('pdf', 'pdf'), ('preuves', 'zip')):
            r = self.get(a, kind)
            self.assertEqual(r.status_code, 200, kind)
            self.assertIn(ctype, r['Content-Type'], kind)
        self.assertEqual(self.body(self.get(a, 'pdf'))[:5], b'%PDF-')
        with zipfile.ZipFile(io.BytesIO(self.body(self.get(a, 'excel')))) as zf:
            strings = zf.read('xl/sharedStrings.xml').decode('utf-8')
        for text in ('P1', 'P1-P2', 'Visite terrain demandée', 'contrôle prévu', 'Parcelles à vérifier et à risque élevé'):
            self.assertIn(text, strings)
        with zipfile.ZipFile(io.BytesIO(self.body(self.get(a, 'preuves')))) as zf:
            names = zf.namelist()
            self.assertEqual(zf.read(next(n for n in names if n.endswith('photo.jpg'))), b'JPEGDATA')
        for name in ('manifest.json', 'traces.geojson', 'corrections_geometrie.csv', 'EMPREINTES.txt'):
            self.assertTrue(any(n.endswith(name) for n in names), name)

    def test_regeneres_apres_une_nouvelle_decision(self):
        import io, zipfile
        a = self.run_analysis()
        first = self.body(self.get(a, 'excel'))
        self.assertEqual(self.body(self.get(a, 'excel')), first)                       # cache : même fichier
        self.c.post(f'/api/v1/dd/analyses/{a.id}/decisions/',
                    {'parcel_key': a.get_results()[1]['id'], 'decision': 'documents', 'comment': 'titre foncier'},
                    format='json', **H)
        with zipfile.ZipFile(io.BytesIO(self.body(self.get(a, 'excel')))) as zf:
            self.assertIn('titre foncier', zf.read('xl/sharedStrings.xml').decode('utf-8'))

    def test_generation_en_arriere_plan_202_puis_fichier(self):
        from . import deliverables
        a = self.run_analysis()
        with mock.patch.object(deliverables, 'start') as start:
            r = self.c.get(f'/api/v1/dd/analyses/{a.id}/livrables/pdf/', **H)
        self.assertEqual(r.status_code, 202)
        self.assertEqual(r.json()['status'], 'en_cours')
        start.assert_called_once()
        self.assertEqual(self.get(a, 'pdf').status_code, 200)

    def test_echec_de_generation_signale(self):
        from . import deliverables
        a = self.run_analysis()
        with mock.patch('dd_reports.deliverables_server.build', side_effect=RuntimeError('panne')):
            r = self.get(a, 'word')
        self.assertEqual(r.status_code, 500)
        self.assertIn('Génération', r.json()['detail'])

    def test_cloisonnement_type_inconnu_et_analyse_non_terminee(self):
        a = self.run_analysis()
        self.assertEqual(self.get(a, 'secret').status_code, 404)
        u2 = User.objects.create_user(username='d', password='x-123456789', role='cooperative', cooperative=self.other)
        c2 = APIClient(); c2.force_authenticate(u2)
        self.assertEqual(self.get(a, 'excel', client=c2).status_code, 404)
        DDAnalysis.objects.filter(pk=a.pk).update(status='running')
        self.assertEqual(self.get(a, 'excel').status_code, 409)


class ValidationTests(TestCase):
    """Mesure de fiabilité (échantillon stratifié vérifié à l'aveugle, estimateurs d'Olofsson) dans GeoCollect."""

    def setUp(self):
        DueDiligenceTests.setUp(self)

    run_analysis = DueDiligenceTests.run_analysis

    def url(self, a, tail=''):
        return f'/api/v1/dd/analyses/{a.id}/validation/{tail}'

    def test_tirage_unique_fichiers_a_l_aveugle_import_et_resultat(self):
        import csv, io
        a = self.run_analysis()
        r = self.c.post(self.url(a), {'total': 10}, format='json', **H)
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()['n_sample'], 2)                         # 2 parcelles dans le lot de test
        self.assertEqual(self.c.post(self.url(a), {'total': 10}, format='json', **H).status_code, 409)
        text = self.c.get(self.url(a, 'fichiers/csv/'), **H).content.decode('utf-8-sig')
        for word in ('faible', 'a_verifier', 'eleve', 'risque', 'score'):
            self.assertNotIn(word, text.lower())                          # vérification à l'aveugle
        geo = self.c.get(self.url(a, 'fichiers/geojson/'), **H).json()
        self.assertEqual(len(geo['features']), 2)
        rows = list(csv.DictReader(io.StringIO(text), delimiter=';'))
        for row in rows:
            row['reference'], row['source'], row['interprete'] = 'non', 'terrain', 'Ama'
        out = io.StringIO()
        w = csv.DictWriter(out, fieldnames=list(rows[0]), delimiter=';')
        w.writeheader(); w.writerows(rows)
        r = self.c.post(self.url(a, 'reponses/'), {'csv': out.getvalue()}, format='json', **H)
        self.assertEqual(r.status_code, 200, r.content)
        res = self.c.get(self.url(a), **H).json()
        self.assertEqual(res['result']['n_used'], 2)
        self.assertIn('Fiabilité mesurée sur 2 parcelles', res['summary'])
        self.assertEqual(len(res['reference_sha256']), 64)

    def test_reponse_invalide_refusee(self):
        a = self.run_analysis()
        self.c.post(self.url(a), {'total': 10}, format='json', **H)
        r = self.c.post(self.url(a, 'reponses/'), {'csv': 'sample_id;reference\nV001;peut-être\n'}, format='json', **H)
        self.assertEqual(r.status_code, 400)
        self.assertIn('peut-être', r.json()['detail'])

    def test_sans_echantillon_et_cloisonnement(self):
        a = self.run_analysis()
        self.assertEqual(self.c.get(self.url(a), **H).json()['plan'], None)
        self.assertEqual(self.c.post(self.url(a, 'reponses/'), {'csv': 'x'}, format='json', **H).status_code, 409)
        u2 = User.objects.create_user(username='d2', password='x-123456789', role='cooperative', cooperative=self.other)
        c2 = APIClient(); c2.force_authenticate(u2)
        self.assertEqual(c2.post(self.url(a), {'total': 10}, format='json', **H).status_code, 404)

    def test_fiabilite_dans_le_rapport_excel(self):
        import io, zipfile, tempfile
        from django.test import override_settings
        from . import deliverables
        a = self.run_analysis()
        self.c.post(self.url(a), {'total': 10}, format='json', **H)
        plan = a.validation.plan
        lines = ['sample_id;reference'] + [f"{s['sample_id']};non" for s in plan['samples']]
        self.c.post(self.url(a, 'reponses/'), {'csv': '\n'.join(lines)}, format='json', **H)
        a.refresh_from_db()
        with tempfile.TemporaryDirectory() as tmp, override_settings(DD_DELIVERABLES_DIR=tmp):
            path = deliverables.build(a)['excel']
            with zipfile.ZipFile(path) as zf:
                strings = zf.read('xl/sharedStrings.xml').decode('utf-8')
        self.assertIn('Fiabilité mesurée sur 2 parcelles', strings)
        self.assertNotIn('Mesure statistique à réaliser', strings)


def fake_history(ee, parcels, out_dir, years, today, project, progress=None):
    """Remplace Earth Engine : une planche et un historique.json par parcelle."""
    import json as _json
    from PIL import Image
    from dd_reports import gee_history as gh
    records = []
    for p in parcels:
        name = p['key'].replace(':', '_')
        folder = os.path.join(out_dir, gh.HISTORY_DIR, name)
        os.makedirs(folder, exist_ok=True)
        Image.new('RGB', (50, 50), (30, 90, 40)).save(os.path.join(folder, 'planche.png'))
        rec = {'parcel': {'key': p['key'], 'label': p['label'], 'risk': p.get('risk')}, 'generated_utc': '2026-12-04T10:00:00+00:00',
               'years': [{'year': 2016, 'scenes': 50}, {'year': 2026, 'scenes': 60}],
               'ndvi': {'reference': 0.7, 'worst_year': 2023, 'worst': 0.4, 'drop': 0.3, 'drop_after_cutoff': True},
               'ndvi_text': 'Indice NDVI : baisse nette en 2023', 'planche': 'planche.png', 'planche_sha256': 'c' * 64}
        with open(os.path.join(folder, gh.RECORD_NAME), 'w', encoding='utf-8') as fh:
            _json.dump(rec, fh)
        records.append({'folder': name, **rec})
    return records, []


class HistoryTests(TestCase):
    """Historique satellite (Earth Engine) dans GeoCollect — Earth Engine simulé."""

    def setUp(self):
        import tempfile
        from django.test import override_settings
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = override_settings(DD_HISTORY_DIR=os.path.join(self.tmp.name, 'hist'),
                                       DD_DELIVERABLES_DIR=os.path.join(self.tmp.name, 'livr'))
        self.patch.enable()
        DueDiligenceTests.setUp(self)

    def tearDown(self):
        self.patch.disable()
        self.tmp.cleanup()

    run_analysis = DueDiligenceTests.run_analysis

    def start(self, a, body):
        from . import history_service as hs
        with mock.patch.object(hs, 'ee_connect', return_value=(object(), 'projet-test')), \
                mock.patch('dd_reports.history_server.run_batch', side_effect=fake_history), \
                mock.patch.object(hs, '_spawn', side_effect=lambda fn, *args: fn(*args)):
            return self.c.post(f'/api/v1/dd/analyses/{a.id}/historique/', body, format='json', **H)

    def test_parcelles_a_risque_planches_et_livrables(self):
        import io, zipfile
        from . import deliverables
        a = self.run_analysis()
        r = self.start(a, {'scope': 'risque'})
        self.assertEqual(r.status_code, 202, r.content)
        st = self.c.get(f'/api/v1/dd/analyses/{a.id}/historique/', **H).json()
        self.assertEqual(st['state'], 'done')
        self.assertEqual(len(st['records']), 2)                         # les 2 parcelles sont à risque
        key = st['records'][0]['parcel_key']
        png = self.c.get(f'/api/v1/dd/analyses/{a.id}/historique/planche/?parcel={key}', **H)
        self.assertEqual(png.status_code, 200)
        self.assertEqual(png['Content-Type'], 'image/png')
        paths = deliverables.build(a)
        with zipfile.ZipFile(paths['excel']) as zf:
            self.assertIn('baisse nette', zf.read('xl/sharedStrings.xml').decode('utf-8'))
        with zipfile.ZipFile(paths['preuves']) as zf:
            self.assertTrue(any(n.endswith('planche.png') for n in zf.namelist()))

    def test_une_seule_parcelle(self):
        a = self.run_analysis()
        key = a.get_results()[0]['id']
        self.assertEqual(self.start(a, {'scope': 'parcelle', 'parcel_key': key}).status_code, 202)
        st = self.c.get(f'/api/v1/dd/analyses/{a.id}/historique/', **H).json()
        self.assertEqual([r['parcel_key'] for r in st['records']], [key])

    def test_earth_engine_non_configure(self):
        a = self.run_analysis()
        r = self.c.post(f'/api/v1/dd/analyses/{a.id}/historique/', {'scope': 'risque'}, format='json', **H)
        self.assertEqual(r.status_code, 409)
        self.assertIn('Earth Engine', r.json()['detail'])
