"""Garde-fous des paramètres PostgreSQL de test, sans serveur ni connexion réelle."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

_SCRIPT = r"""
import json, os, sys, types
import config.bootstrap_env as bootstrap
bootstrap.load_env = lambda: None
if os.environ.get('SIMULER_PYTEST') == '1':
    sys.modules['pytest'] = types.ModuleType('pytest')

# Doublure : même une erreur de garde ne peut ouvrir aucune connexion réelle.
faux = types.ModuleType('psycopg2')
faux.Error = type('ErreurFictive', (Exception,), {})
appels = []
class Curseur:
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def execute(self, sql):
        assert sql.startswith('SELECT current_user')
    def fetchone(self):
        return (
            os.environ.get('FAUX_USER', 'syget_test'),
            os.environ.get('FAUX_DB', 'postgres'),
            os.environ.get('FAUX_ADRESSE') or None,
            os.environ.get('FAUX_DATA', ''),
            os.environ.get('FAUX_ECOUTE', ''),
            os.environ.get('FAUX_SOCKET', ''),
            os.environ.get('FAUX_PORT', '55439'),
        )
class Connexion:
    def cursor(self): return Curseur()
    def close(self): pass
def connecter(**kwargs):
    appels.append(kwargs)
    return Connexion()
faux.connect = connecter
sys.modules['psycopg2'] = faux
try:
    import tests.settings_postgres_jetable as settings
except Exception as exc:
    print(json.dumps({'erreur': type(exc).__name__, 'appels': len(appels)}))
    raise SystemExit(2)
print(json.dumps({
    'appels': len(appels),
    'hote': settings.DATABASES['default']['HOST'],
    'base': settings.DATABASES['default']['NAME'],
    'base_test': settings.DATABASES['default']['TEST']['NAME'],
}))
"""


def _importer(extra):
    env = {
        "PATH": os.defpath,
        "HOME": os.path.expanduser("~"),
        "LC_ALL": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "DJANGO_PRODUCTION": "0",
        "DJANGO_USE_SQLITE": "0",
        "DJANGO_SECRET_KEY": "cle-fictive",
        "ALLOWED_HOSTS": "localhost",
        "SIMULER_PYTEST": "1",
        **extra,
    }
    resultat = subprocess.run(
        [sys.executable, "-c", _SCRIPT], env=env, capture_output=True, text=True, check=False, timeout=15
    )
    return resultat.returncode, json.loads(resultat.stdout)


@pytest.fixture
def cluster_fictif():
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="syget-pg-ephemere-") as chemin:
        base = Path(chemin)
        (base / "socket").mkdir(mode=0o700)
        (base / "donnees").mkdir(mode=0o700)
        marqueur = base / "marqueur-test"
        marqueur.write_text("a" * 64, encoding="ascii")
        marqueur.chmod(0o600)
        socket_fictif = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            socket_path = base / "socket" / ".s.PGSQL.55439"
            socket_fictif.bind(str(socket_path))
            socket_path.chmod(0o700)
            yield base
        finally:
            socket_fictif.close()


def _env_cluster(base):
    return {
        "SYGET_TEST_PG_REPERTOIRE": str(base),
        "SYGET_TEST_PG_MARQUEUR": "a" * 64,
        "FAUX_DATA": str(base / "donnees"),
        "FAUX_SOCKET": str(base / "socket"),
    }


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"SIMULER_PYTEST": "0"},
        {"SYGET_TEST_PG_REPERTOIRE": "/etc", "SYGET_TEST_PG_MARQUEUR": "a" * 64},
        {"SYGET_TEST_PG_REPERTOIRE": "/tmp/syget-pg-ephemere-inexistant", "SYGET_TEST_PG_MARQUEUR": "a" * 64},
        {"DJANGO_PRODUCTION": "1"},
    ],
)
def test_refus_avant_connexion_si_hors_pytest_ou_environnement_invalide(extra):
    code, resultat = _importer(extra)
    assert code == 2 and resultat == {"erreur": "ImproperlyConfigured", "appels": 0}


def test_marqueur_different_ou_permissions_trop_ouvertes_refuses_avant_connexion(cluster_fictif):
    env = _env_cluster(cluster_fictif)
    code, resultat = _importer({**env, "SYGET_TEST_PG_MARQUEUR": "b" * 64})
    assert code == 2 and resultat == {"erreur": "ImproperlyConfigured", "appels": 0}
    (cluster_fictif / "donnees").chmod(0o755)
    code, resultat = _importer(env)
    assert code == 2 and resultat == {"erreur": "ImproperlyConfigured", "appels": 0}


@pytest.mark.parametrize(
    "champ,valeur",
    [
        ("FAUX_USER", "autre"),
        ("FAUX_DB", "autre"),
        ("FAUX_ADRESSE", "127.0.0.1"),
        ("FAUX_DATA", "/autre/base"),
        ("FAUX_ECOUTE", "127.0.0.1"),
        ("FAUX_SOCKET", "/autre/socket"),
        ("FAUX_PORT", "5432"),
    ],
)
def test_identite_du_serveur_simulee_et_inattendue_est_refusee(cluster_fictif, champ, valeur):
    code, resultat = _importer({**_env_cluster(cluster_fictif), champ: valeur})
    assert code == 2 and resultat == {"erreur": "ImproperlyConfigured", "appels": 1}


def test_serveur_simule_conforme_produit_un_nom_de_base_test_aleatoire(cluster_fictif):
    env = _env_cluster(cluster_fictif)
    code1, premier = _importer(env)
    code2, second = _importer(env)
    assert code1 == code2 == 0
    assert premier["appels"] == second["appels"] == 1
    assert premier["hote"] == second["hote"] == str(cluster_fictif / "socket")
    assert premier["base"] == second["base"] == "postgres"
    assert premier["base_test"].startswith("test_syget_jetable_")
    assert premier["base_test"] != second["base_test"]
