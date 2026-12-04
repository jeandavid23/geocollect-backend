# Copie générée par scripts/sync_reports.py du plugin Deforestation check : NE PAS MODIFIER ICI.
# -*- coding: utf-8 -*-
"""
xlsx_lib.py
===========
Chargement des bibliothèques embarquées dans ext_libs/ (copies non modifiées,
utilisées seulement si aucune version n'est déjà installée) :
  XlsxWriter 3.3.3 (BSD-2) — rapport Excel mis en forme ;
  python-docx 1.2.0 (MIT)  — rapport Word (s'appuie sur lxml, livré avec QGIS).
"""

import importlib
import os
import sys

EXT_LIBS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ext_libs")


def _load(name):
    try:
        return importlib.import_module(name)
    except ImportError:
        if EXT_LIBS not in sys.path:
            sys.path.append(EXT_LIBS)            # en dernier : une version installée reste prioritaire
        return importlib.import_module(name)


def load():
    """Renvoie le module xlsxwriter (installé, sinon copie embarquée)."""
    return _load("xlsxwriter")


def load_docx():
    """Renvoie le module docx (python-docx installé, sinon copie embarquée)."""
    return _load("docx")
