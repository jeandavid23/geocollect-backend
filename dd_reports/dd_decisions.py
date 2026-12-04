# Copie générée par scripts/sync_reports.py du plugin Deforestation check : NE PAS MODIFIER ICI.
# -*- coding: utf-8 -*-
"""
dd_decisions.py
===============
Décisions humaines de vérification (art. 11), sur le modèle du magasin GPKG du
plugin IA Polygon Validator : une table `decisions` dans `decisions.gpkg`, au
sein du dossier de l'analyse.

La décision s'AJOUTE au résultat automatique sans jamais le remplacer, et la
table est en ajout seul : des déclencheurs SQLite refusent toute modification
ou suppression. Une pièce jointe (photo terrain, titre foncier) est copiée dans
le dossier `pieces_jointes/` avec son empreinte SHA-256.
"""

import datetime
import hashlib
import os
import shutil
import sqlite3

from eudr_evidence.dd import DECISIONS

STORE_FILE = "decisions.gpkg"
ATTACH_DIR = "pieces_jointes"
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
TABLE = "decisions"
FIELDS = ("parcel_key", "parcel_label", "decision", "decision_label", "comment", "author_name", "created_at",
          "attachment_name", "attachment_sha256")
REQUIRE_PROOF = ("lever",)           # lever le risque : commentaire ou pièce jointe obligatoire

_TRIGGERS = (
    f"CREATE TRIGGER IF NOT EXISTS {TABLE}_no_update BEFORE UPDATE ON {TABLE} "
    "BEGIN SELECT RAISE(ABORT, 'Décisions en ajout seul : modification interdite'); END",
    f"CREATE TRIGGER IF NOT EXISTS {TABLE}_no_delete BEFORE DELETE ON {TABLE} "
    "BEGIN SELECT RAISE(ABORT, 'Décisions en ajout seul : suppression interdite'); END",
)


class DecisionError(ValueError):
    """Décision refusée (motif lisible par l'utilisateur)."""


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class DecisionStore(object):
    def __init__(self, folder):
        self.folder = folder
        self.path = os.path.join(folder, STORE_FILE)

    def _create(self):
        """Table GeoPackage non spatiale (créée par OGR), puis déclencheurs d'ajout seul."""
        from osgeo import ogr
        ds = ogr.GetDriverByName("GPKG").CreateDataSource(self.path)
        lyr = ds.CreateLayer(TABLE, geom_type=ogr.wkbNone)
        for name in FIELDS:
            lyr.CreateField(ogr.FieldDefn(name, ogr.OFTString))
        ds = None
        with sqlite3.connect(self.path) as con:
            for sql in _TRIGGERS:
                con.execute(sql)

    def add(self, parcel_key, decision, author_name, comment="", parcel_label="", attachment=None):
        """Ajoute une décision ; renvoie le dictionnaire enregistré. Lève DecisionError si elle est incomplète."""
        if decision not in DECISIONS:
            raise DecisionError(f"Décision inconnue : {decision}")
        if not (author_name or "").strip():
            raise DecisionError("Indiquez le nom de la personne qui décide.")
        if decision in REQUIRE_PROOF and not (comment or "").strip() and not attachment:
            raise DecisionError("Pour lever le risque, expliquez pourquoi ou joignez une preuve.")
        att_name, att_sha = "", ""
        if attachment:
            if os.path.getsize(attachment) > MAX_ATTACHMENT_BYTES:
                raise DecisionError("Pièce jointe trop lourde (20 Mo maximum).")
            att_sha = _sha256(attachment)
            att_name = f"{att_sha[:12]}_{os.path.basename(attachment)}"
            os.makedirs(os.path.join(self.folder, ATTACH_DIR), exist_ok=True)
            shutil.copyfile(attachment, os.path.join(self.folder, ATTACH_DIR, att_name))
        row = {"parcel_key": str(parcel_key), "parcel_label": parcel_label or str(parcel_key), "decision": decision,
               "decision_label": DECISIONS[decision], "comment": (comment or "").strip(),
               "author_name": author_name.strip(),
               "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
               "attachment_name": att_name, "attachment_sha256": att_sha}
        if not os.path.exists(self.path):
            self._create()
        with sqlite3.connect(self.path) as con:
            con.execute(f"INSERT INTO {TABLE} ({', '.join(FIELDS)}) VALUES ({', '.join('?' * len(FIELDS))})",
                        [row[f] for f in FIELDS])
        return row

    def all(self):
        """Toutes les décisions, dans l'ordre d'enregistrement."""
        if not os.path.exists(self.path):
            return []
        with sqlite3.connect(self.path) as con:
            rows = con.execute(f"SELECT {', '.join(FIELDS)} FROM {TABLE} ORDER BY fid").fetchall()
        return [dict(zip(FIELDS, r)) for r in rows]

    def attachment_path(self, name):
        return os.path.join(self.folder, ATTACH_DIR, name) if name else ""
