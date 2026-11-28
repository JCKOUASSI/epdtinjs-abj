"""Vérifie le lanceur INJS avec un faux backend ; aucun backend réel n'est sollicité."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

LANCEUR = Path(__file__).resolve().parents[2] / "scripts" / "tests_injs_isoles.py"


def _faux_backend(tmp_path, configuration):
    backend = tmp_path / "backend"
    for package in ("config", "presences", "edts", "edts/tests"):
        repertoire = backend / package
        repertoire.mkdir(parents=True, exist_ok=True)
        (repertoire / "__init__.py").write_text("", encoding="utf-8")
    (backend / "config" / "settings.py").write_text(configuration, encoding="utf-8")
    (backend / ".env").write_text("MARQUEUR_INJS=valeur-privee-fictive\n", encoding="utf-8")
    (backend / "db.sqlite3").write_bytes(b"BASE-DEMONSTRATION-NE-PAS-TOUCHER")
    (backend / "logs").mkdir()
    (backend / "logs" / "injs_lmd.log").write_bytes(b"JOURNAL-EXISTANT-NE-PAS-TOUCHER")
    (backend / "presences" / "test_seances_edt.py").write_text(
        """
import os
import socket
import sqlite3
import subprocess
from pathlib import Path
from django.conf import settings
from django.test import TestCase

class TestsGardeFous(TestCase):
    def test_processus_isole(self):
        self.assertNotIn("MARQUEUR_INJS", os.environ)
        self.assertTrue(settings.DATABASES["default"]["NAME"].startswith("file:memorydb_default?mode=memory"))
        self.assertEqual(settings.EMAIL_BACKEND, "django.core.mail.backends.locmem.EmailBackend")
        self.assertEqual(Path(settings.MEDIA_ROOT).parent, Path.cwd())
        self.assertEqual(Path.cwd().parent, Path("/tmp").resolve())
        self.assertIsNone(settings.LOGGING_CONFIG)
        self.assertEqual(settings.LOGS_DIR.parent, Path.cwd())
        with self.assertRaises(RuntimeError):
            Path(__file__).parent.joinpath("ne-pas-creer").mkdir()
        with self.assertRaises(RuntimeError):
            socket.create_connection(("injs.invalid", 443))
        with self.assertRaises(RuntimeError):
            subprocess.run(["true"])
        with self.assertRaises(RuntimeError):
            sqlite3.connect("sur-disque.sqlite3")
        with self.assertRaises(RuntimeError):
            sqlite3.connect("file::memory:?mode=rw", uri=True)
        conn = sqlite3.connect(":memory:")
        with self.assertRaises(sqlite3.DatabaseError):
            conn.execute("ATTACH DATABASE 'autre.sqlite3' AS autre")
        conn.close()
""",
        encoding="utf-8",
    )
    for relatif in (
        "presences/test_seances_edt_mobile.py",
        "edts/tests/test_interop_presences.py",
        "edts/tests/test_qr_v2_phase4.py",
    ):
        (backend / relatif).write_text("", encoding="utf-8")
    return backend


def _config(bases):
    return f"""
import os
from pathlib import Path
from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent / ".env")
SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
INSTALLED_APPS = []
USE_TZ = True
DATABASES = {bases}
BASE_DIR = Path(__file__).resolve().parent.parent
LOGS_DIR = BASE_DIR / "logs"
LOGS_DIR.mkdir(exist_ok=True)
LOGGING = {{
    "version": 1,
    "handlers": {{"file": {{"class": "logging.FileHandler", "filename": str(LOGS_DIR / "injs_lmd.log")}}}},
    "root": {{"handlers": ["file"], "level": "INFO"}},
}}
"""


def _lancer(backend):
    env = {**os.environ, "MARQUEUR_INJS": "secret-hors-processus-fictif", "TMPDIR": str(backend)}
    return subprocess.run(
        [sys.executable, "-B", str(LANCEUR), "--backend", str(backend)],
        cwd=backend.parent,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_lanceur_fictif_en_memoire_sans_donnees_externes(tmp_path):
    backend = _faux_backend(
        tmp_path,
        _config("{'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': os.environ['SQLITE_PATH']}}"),
    )
    resultat = _lancer(backend)
    assert resultat.returncode == 0, resultat.stdout + resultat.stderr
    assert "Ran 1 test" in resultat.stderr
    assert "OK" in resultat.stderr
    assert "secret-hors-processus-fictif" not in resultat.stdout + resultat.stderr
    assert (backend / "db.sqlite3").read_bytes() == b"BASE-DEMONSTRATION-NE-PAS-TOUCHER"
    assert (backend / "logs" / "injs_lmd.log").read_bytes() == b"JOURNAL-EXISTANT-NE-PAS-TOUCHER"
    assert not (backend / "presences" / "ne-pas-creer").exists()
    assert not list(backend.rglob("__pycache__"))


def test_lanceur_ne_cree_pas_de_repertoire_de_logs_dans_le_backend(tmp_path):
    backend = _faux_backend(
        tmp_path,
        _config("{'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': os.environ['SQLITE_PATH']}}"),
    )
    (backend / "logs" / "injs_lmd.log").unlink()
    (backend / "logs").rmdir()
    resultat = _lancer(backend)
    assert resultat.returncode == 0, resultat.stdout + resultat.stderr
    assert not (backend / "logs").exists()
    assert (backend / "db.sqlite3").read_bytes() == b"BASE-DEMONSTRATION-NE-PAS-TOUCHER"


@pytest.mark.parametrize(
    "bases",
    [
        "{'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': '/tmp/production.sqlite3'}}",
        "{'default': {'ENGINE': 'django.db.backends.postgresql', 'NAME': 'production'}}",
        "{'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}, "
        "'other': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}}",
    ],
)
def test_lanceur_refuse_configuration_base_inattendue(tmp_path, bases):
    backend = _faux_backend(tmp_path, _config(bases))
    resultat = _lancer(backend)
    assert resultat.returncode == 2
    assert "Configuration de base inattendue" in resultat.stderr
    assert "Ran 1 test" not in resultat.stderr
    assert (backend / "db.sqlite3").read_bytes() == b"BASE-DEMONSTRATION-NE-PAS-TOUCHER"


def test_lanceur_refuse_backend_incomplet(tmp_path):
    resultat = _lancer(tmp_path)
    assert resultat.returncode == 2
    assert "aucun test lancé" in resultat.stderr
