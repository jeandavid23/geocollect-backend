# Copie générée par scripts/sync_reports.py du plugin Deforestation check : NE PAS MODIFIER ICI.
# -*- coding: utf-8 -*-
"""
dd_report_html.py
=================
Contenu du rapport de diligence raisonnée (sections 1 à 8, art. 9 à 11), en
HTML simple compris par QTextDocument (PDF) et par les navigateurs.

Aucune dépendance graphique ici : les images (graphiques, carte, vignettes)
sont désignées par des repères « @@nom@@ » remplacés par dd_report. Les textes
communs viennent du moteur (eudr_evidence.dd.TXT), pour la future version
anglaise.
"""

from html import escape

from . import dd_report_score, imagery_credits
from eudr_evidence import catalog, dd
from eudr_evidence.config import FOREST_LABELS, REGULATION, RISK_LABELS, country_risk

GREEN = "#14603A"
MUTED = "#5B6B77"
REASON_ACTIONS = dd.REASON_ACTIONS          # textes communs à tous les outils (moteur eudr_evidence)


def e(value):
    return escape("" if value is None else str(value))


def h2(n, title, new_page=False):
    brk = "page-break-before:always;" if new_page else ""
    return f"<h2 style='{brk}color:{GREEN};margin-top:18px'>{n}. {e(title)}</h2>"


def table(rows, header=None):
    """rows = [[cellule HTML déjà échappée, …]] ; en-tête en texte brut (échappé ici)."""
    out = ["<table border='1' cellspacing='0' cellpadding='4' style='border-collapse:collapse;"
           "border-color:#DDE3E8;width:100%'>"]
    if header:
        out.append("<tr style='background:#EEF3F0'>" + "".join(f"<th align='left'>{e(c)}</th>" for c in header)
                   + "</tr>")
    for r in rows:
        out.append("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>")
    return "".join(out) + "</table>"


def kv(rows):
    return table([[f"<span style='color:{MUTED}'>{e(k)}</span>", f"<b>{e(v)}</b>"] for k, v in rows])


def paragraphs(lines):
    return "".join(f"<p>{e(x)}</p>" for x in lines)


class Stats(object):
    """Chiffres du rapport, calculés une fois."""

    def __init__(self, analysis):
        self.a = analysis
        self.results = [r for r in analysis["results"] if r]
        self.ok = [r for r in self.results if not r.get("rejected")]
        self.rejected = [r for r in self.results if r.get("rejected")]
        self.decisions = analysis.get("decisions") or []
        self.summary = analysis["summary"]
        self.counts = self.summary.get("counts") or {}

    def count(self, pred):
        return sum(1 for r in self.ok if pred(r))

    def cls(self, r):
        return r.get("classification") or {}

    def ctx(self, r):
        return r.get("context") or {}

    def label(self, r):
        return (r.get("properties") or {}).get("label") or r["id"]

    def kinds(self):
        out = {"polygon": 0, "point": 0}
        for r in self.ok:
            k = (r.get("geometry_report") or {}).get("kind", "polygon")
            out[k] = out.get(k, 0) + 1
        return out

    def producers(self):
        return len({(r.get("properties") or {}).get("producer") for r in self.results
                    if (r.get("properties") or {}).get("producer")})

    def at_risk(self):
        return [r for r in self.ok if self.cls(r).get("risk") in ("a_verifier", "eleve")]


# ── Sections ──────────────────────────────────────────────────────────────────────────────────────

def cover(s, tool_version):
    m, meta = s.a["manifest"], s.a.get("meta") or {}
    product = meta.get("product") or "cacao"
    hs = meta.get("hs_code") or REGULATION["hs_codes"].get(product, "")
    rows = [("Opérateur / coopérative", meta.get("operator") or "—"),
            ("Période de production", f"du {meta['period_start']} au {meta.get('period_end') or '—'}"
             if meta.get("period_start") else "—"),
            ("Produit (code SH)", f"{product} ({hs})"),
            ("Quantité", f"{dd.fmt_num(meta.get('quantity_kg'), 0)} kg" if meta.get("quantity_kg") else "—"),
            ("Pays et région de production", f"{meta.get('country') or 'CI'} — {meta.get('region') or '—'}"),
            ("Identifiant de l'analyse", m["analysis_id"]), ("Date (UTC)", m["created_utc"]),
            ("Outil", f"{m['tool']['name']} {tool_version} — moteur {m['engine']['name']} {m['engine']['version']}"),
            ("Conservation jusqu'au", m.get("retention_until", "—"))]
    return (f"<h1 style='color:{GREEN};margin-bottom:0'>{e(dd.TXT['title'])}</h1>"
            f"<p style='color:{MUTED};margin-top:2px'>{e(dd.TXT['subtitle'])}</p>" + kv(rows))


def executive(s):
    sm = s.summary
    negligible = sm.get("conclusion") == "negligeable"
    color = "#15803d" if negligible else "#b91c1c"
    verdict = "Risque négligeable" if negligible else "Risque non négligeable : mesures d'atténuation requises"
    rate = sm.get("whisp_concordance_rate")
    rows = [("Parcelles analysées", sm.get("analysed", 0)), ("Parcelles rejetées", sm.get("rejected", 0)),
            ("Surface totale (ha)", dd.fmt_num(sm.get("total_area_ha"))),
            *[(RISK_LABELS["fr"][k], f"{s.counts.get(k, 0)} ({dd.fmt_num((sm.get('area_ha') or {}).get(k), 2)} ha)")
              for k in ("faible", "a_verifier", "eleve")],
            ("Concordance avec WHISP", f"{dd.fmt_num(rate, 1)} %" if rate is not None else "non calculée")]
    return (h2(2, "Résumé exécutif")
            + f"<p><font size='4' color='{color}'><b>Conclusion : {e(verdict)}</b></font></p>"
            + "<table width='100%'><tr><td width='50%' valign='top'>" + kv(rows) + "</td>"
            + "<td align='center'><img src='@@donut@@' width='170'></td></tr></table>"
            + "<p align='center'><img src='@@bars@@' width='380'></p>")


def _corrections_text(s):
    kinds = [((r.get("geometry_report") or {}).get("correction") or {}).get("kind") for r in s.a.get("results") or []
             if r]
    fixed, snapped = kinds.count("invalide"), kinds.count("arrondi")
    if not fixed and not snapped:
        return "aucune"
    return f"{fixed} réparée(s), {snapped} recalée(s) sur la grille des 6 décimales (détail : corrections_geometrie.csv)"


def collection(s):
    k = s.kinds()
    checks = [[e(s.label(r)), e(" ; ".join(r.get("reasons") or []))] for r in s.rejected]
    needs_polygon = s.count(lambda r: (r.get("geometry_report") or {}).get("needs_polygon"))
    rows = [("Format de géolocalisation", "WGS84 (EPSG:4326), 6 décimales"),
            ("Polygones / points", f"{k.get('polygon', 0)} / {k.get('point', 0)}"),
            ("Points de plus de 4 ha (polygone obligatoire)", needs_polygon),
            ("Géométries corrigées automatiquement", _corrections_text(s)),
            ("Producteurs distincts", s.producers() or "—"),
            ("Documents disponibles", (s.a.get("meta") or {}).get("documents") or dd.TXT["to_provide"])]
    out = h2(3, "Collecte d'informations (art. 9)") + kv(rows)
    out += ("<p>Contrôles géométriques : validité des polygones, auto-intersections, coordonnées, règle des 4 ha. "
            "Avant l'analyse, chaque géométrie est ramenée à 6 décimales sur la grille de précision de GEOS (sans "
            "créer d'auto-intersection) et les géométries invalides réparables sont corrigées automatiquement ; "
            "chaque correction (motif, surface avant / après) figure dans corrections_geometrie.csv.</p>")
    if checks:
        out += "<p><b>Parcelles rejetées (non analysées) :</b></p>" + table(checks, ["Parcelle", "Motif"])
    else:
        out += "<p>Aucune parcelle rejetée.</p>"
    return out


def methodology(s):
    m = s.a["manifest"]
    ds = [[e(d["name"]), e(d["producer"]), e(d["version"]), e(d["resolution"]), e(d["licence"]), e(d["citation"])]
          for d in catalog.dataset_table(s.a.get("datasets_used"))]
    th = [[e(dd.THRESHOLD_LABELS.get(k, k)), e(dd.fmt_threshold(v))] for k, v in s.a["thresholds"].items()]
    whisp = m.get("whisp") or {}
    w = f"exécuté (openforis-whisp {whisp.get('version')})" if whisp.get("executed") \
        else f"non exécuté — {whisp.get('reason') or 'Earth Engine non configuré'}"
    unavailable = s.summary.get("layers_unavailable") or []
    chain = ("Parcelles → contrôle des géométries → forêt au 31/12/2020 (vote JRC, TMF, WorldCover, Hansen, BNETD) → "
             "pertes après 2020 dans la forêt 2020 (Hansen, TMF, RADD) → contexte (cultures FDaP, ETH, BNETD ; aires "
             "protégées ; domaine forestier) → classement et score détaillé par couche → vérification humaine → rapport")
    return (h2(4, "Méthodologie") + paragraphs(dd.TXT["method"])
            + f"<p><i>{e(chain)}</i></p>"
            + "<p><b>Jeux de données</b></p>"
            + table(ds, ["Jeu", "Producteur", "Version", "Résolution", "Licence", "Citation"])
            + "<p><b>Seuils utilisés</b></p>" + table(th, ["Seuil", "Valeur"])
            + dd_report_score.scale_html()
            + f"<p>WHISP (FAO) : {e(w)}.</p>"
            + (f"<p style='color:#b91c1c'>Sources indisponibles pendant l'analyse : {e(', '.join(unavailable))}.</p>"
               if unavailable else ""))


def assessment(s):
    meta = s.a.get("meta") or {}
    forest = {k: s.count(lambda r, k=k: s.cls(r).get("forest2020") == k) for k in ("oui", "incertain", "non")}
    cats = {}
    for r in s.ok:
        c = (s.ctx(r).get("rdue") or {}).get("category")
        if c:
            cats[c] = cats.get(c, 0) + 1
    iso = (meta.get("country") or "CI").upper()
    rows = [("Forêt au 31/12/2020", " ; ".join(f"{FOREST_LABELS['fr'][k]} : {v}" for k, v in forest.items())),
            ("Perte après 2020 signalée", s.count(lambda r: s.cls(r).get("loss_sources"))),
            ("Perte confirmée par au moins deux sources", s.count(lambda r: len(s.cls(r).get("loss_sources") or []) >= 2)),
            ("Usage agricole établi avant 2021", s.count(lambda r: s.cls(r).get("agri_before_cutoff"))),
            ("Dans une aire protégée (WDPA / KBA)", s.count(lambda r: s.ctx(r).get("protected"))),
            ("Domaine foncier", " ; ".join(f"{k} : {v}" for k, v in sorted(cats.items())) or "base foncière non fournie"),
            ("Illégales selon la matrice RDUE", s.count(lambda r: s.cls(r).get("rdue_illegal"))),
            ("Classement du pays par l'UE", f"{iso} : {country_risk(iso)}"),
            ("Complexité de la chaîne d'approvisionnement",
             f"{s.producers() or '—'} producteur(s), {len(s.ok)} parcelle(s)")]
    legal = meta.get("legal") or {}
    leg = [[e(label), e(legal.get(key) or dd.TXT["to_provide"])] for label, key in dd.TXT["legality"]]
    return (h2(5, "Évaluation du risque (art. 10)") + kv(rows)
            + "<p><b>Légalité (art. 2, point 40)</b> : points à documenter.</p>" + table(leg, ["Domaine", "État"]))


_RISK_ORDER = {"eleve": 0, "a_verifier": 1}


def _most_risky(s, rows, limit):
    """Les `limit` parcelles les plus risquées (élevé, puis score décroissant ; rejetées en tête)."""
    def key(r):
        c = s.cls(r)
        return (-1 if r.get("rejected") else _RISK_ORDER.get(c.get("risk"), 2), -(c.get("score") or 0))
    return sorted(rows, key=key)[:limit]


def _cap_note(shown, total):
    return (f"<p><i>Les {shown} parcelles les plus risquées sur {total} sont listées ici ; la liste complète, avec "
            "les actions et décisions de chaque parcelle, est dans le rapport Excel (feuille « Décisions »).</i></p>")


def mitigation(s, max_rows=None):
    risky = s.at_risk()
    out = h2(6, "Mesures d'atténuation (art. 11)")
    if not risky:
        return out + "<p>Aucune parcelle à risque : pas de mesure d'atténuation nécessaire.</p>"
    rows = []
    shown = _most_risky(s, risky, max_rows) if max_rows is not None and len(risky) > max_rows else risky
    for r in shown:
        c = s.cls(r)
        d = dd.last_decision(s.decisions, r["id"]) or {}
        action = " ".join(dict.fromkeys(REASON_ACTIONS.get(x, "") for x in c.get("reasons") or []))
        rows.append([e(s.label(r)), f"<b style='color:{dd.RISK_TEXT_COLORS[c['risk']]}'>{e(RISK_LABELS['fr'][c['risk']])}</b>",
                     e(c.get("score")), e(action),
                     e(f"{d.get('decision_label', '')} — {d.get('author_name', '')}" if d else "en attente")])
    out += f"<p>{len(risky)} parcelle(s) à vérifier ou à risque élevé.</p>"
    out += table(rows, ["Parcelle", "Risque", "Score", "Action recommandée", "Décision"])
    if len(shown) < len(risky):
        out += _cap_note(len(shown), len(risky))
    if s.decisions:
        drows = [[e(d.get("parcel_label") or d["parcel_key"]), e(d.get("decision_label")), e(d.get("comment")),
                  e(d.get("author_name")), e(dd.fmt_date(d.get("created_at"))), e(d.get("attachment_name"))]
                 for d in s.decisions]
        out += "<p><b>Décisions humaines enregistrées</b> (elles complètent le résultat automatique sans le " \
               "remplacer) :</p>" + table(drows, ["Parcelle", "Décision", "Commentaire", "Auteur", "Date", "Pièce"])
    return out


def conclusion(s):
    meta = s.a.get("meta") or {}
    rows = [("Responsable", meta.get("responsible") or "—"), ("Date", dd.fmt_date(s.a["manifest"]["created_utc"])),
            ("Signature", " ")]
    return h2(7, "Conclusion et signature") + f"<p>{e(dd.TXT['declaration'])}</p>" + kv(rows) + \
        "<p style='height:60px'>&nbsp;</p>"


def annexes(s, fiches, max_table_rows=None):
    rows, listed = [], s.results
    limited = max_table_rows is not None and len(s.results) > max_table_rows
    if limited:                        # gros lots (service web, GeoCollect) : les plus risquées seulement
        flagged = [r for r in s.results if r.get("rejected") or (s.cls(r) or {}).get("risk") in ("a_verifier", "eleve")]
        listed = _most_risky(s, flagged, max_table_rows)
    for r in listed:
        row = dd.flat_row(r, s.decisions)
        rows.append([e(row["identifiant"]), e(row["risque"] or "Rejetée"), e(row["score_convergence"]),
                     e(row["detail_score"]), e(row["foret_2020"]), e(dd.fmt_num(row["perte_post2020_ha"])),
                     e(row["justification"] or row["motif_rejet"])])
    out = h2(8, "Annexes", new_page=True) + "<p><b>Carte de synthèse</b></p><p align='center'><img src='@@map@@' width='520'></p>"
    out += ("<p><b>Tableau complet par parcelle</b> (toutes les colonnes de preuve : parcelles.xlsx)</p>" if not limited
            else f"<p><b>Parcelles à vérifier, à risque élevé ou rejetées</b> ({len(listed)} sur {len(s.results)}, "
                 "les plus risquées d'abord) — la liste complète, avec toutes les colonnes de preuve, est dans le "
                 "rapport Excel.</p>")
    out += table(rows, ["Parcelle", "Risque", "Score", "Détail du score", "Forêt 2020", "Perte (ha)",
                        "Justification"])
    out += dd_report_score.proofs_html(s)
    if fiches:
        out += ("<p><b>Fiches des parcelles à risque</b> — à gauche, l'image la plus récente prise AVANT le "
                "31/12/2020 ; à droite, l'image récente la plus dégagée. Contour jaune : parcelle déclarée. Date de "
                "prise de vue, satellite et résolution sous chaque image.</p>")
        legend = f"<span style='font-size:8pt;color:{MUTED}'>"
        for r, key in fiches:
            c = s.cls(r)
            out += (f"<p><b>{e(s.label(r))}</b> — {e(RISK_LABELS['fr'][c['risk']])}, score {e(c.get('score'))} : "
                    f"{e((c.get('justification') or {}).get('fr'))}</p>"
                    "<table cellspacing='0' cellpadding='3' style='width:100%'><tr>"
                    f"<td><img src='@@{key}_avant@@' width='340'><br>{legend}<b>Avant 2021</b> — "
                    f"@@{key}_avant_legende@@</span></td>"
                    f"<td><img src='@@{key}_apres@@' width='340'><br>{legend}<b>Récente</b> — "
                    f"@@{key}_apres_legende@@</span></td></tr></table>")
        out += f"<p>{legend}{e(imagery_credits.ATTRIBUTION)}</span></p>"
    out += "<p><b>Limites de la méthode</b></p>" + paragraphs(dd.TXT["limits"])
    return out


def build(analysis, tool_version, fiches=(), max_table_rows=None):
    """HTML complet ; les images sont des repères @@donut@@, @@bars@@, @@map@@, @@<clé>_avant@@, @@<clé>_apres@@."""
    s = Stats(analysis)
    body = "".join([cover(s, tool_version), executive(s), collection(s), methodology(s), assessment(s),
                    mitigation(s, max_table_rows), conclusion(s), annexes(s, fiches, max_table_rows)])
    return "<html><head><meta charset='utf-8'></head><body style='font-family:Arial,Helvetica;font-size:10pt'>" \
           + body + "</body></html>"
