"""Configuration de production : les paramètres de démonstration ne priment jamais."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

# Les imports sont testés dans un nouvel interpréteur sans charger le .env local
# ni ouvrir de connexion à une base. Les identifiants ci-dessous sont fictifs.
_SCRIPT = """
import json, sys, types
import config.bootstrap_env as bootstrap
bootstrap.load_env = lambda: None
if sys.argv[1] == 'avec-pytest':
    sys.modules['pytest'] = types.ModuleType('pytest')
if sys.argv[1] == 'commande-test':
    sys.argv[1] = 'test'
try:
    import config.settings as settings
except Exception as exc:
    print(json.dumps({'erreur': type(exc).__name__, 'message': str(exc)}))
    raise SystemExit(2)
print(json.dumps({
    'production': settings.IS_PRODUCTION,
    'sqlite': settings.USE_SQLITE,
    'debug': settings.DEBUG,
    'engine': settings.DATABASES['default']['ENGINE'],
    'redirect': getattr(settings, 'SECURE_SSL_REDIRECT', False),
    'cookie_secure': getattr(settings, 'SESSION_COOKIE_SECURE', False),
}))
"""


def _charger(*, production="0", sqlite="0", pytest_charge=False, commande_test=False, secret="cle-fictive", extra=None):
    env = {
        "PATH": os.defpath,
        "HOME": os.path.expanduser("~"),
        "DJANGO_PRODUCTION": production,
        "DJANGO_USE_SQLITE": sqlite,
        "ALLOWED_HOSTS": "example.test",
        "POSTGRES_DB": "db_fictive",
        "POSTGRES_USER": "utilisateur_fictif",
        "POSTGRES_PASSWORD": "mot-de-passe-fictif",
        "POSTGRES_HOST": "example.invalid",
        "POSTGRES_PORT": "5432",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if secret is not None:
        env["DJANGO_SECRET_KEY"] = secret
    if extra:
        env.update(extra)
    mode = "commande-test" if commande_test else ("avec-pytest" if pytest_charge else "sans-pytest")
    resultat = subprocess.run(
        [sys.executable, "-c", _SCRIPT, mode],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    return resultat.returncode, json.loads(resultat.stdout)


@pytest.mark.parametrize("valeur", ["1", "true", "YES", "on", "  TRUE  "])
def test_production_et_sqlite_explicite_sont_refuses(valeur):
    code, resultat = _charger(production=" 1 ", sqlite=valeur, extra={"DEBUG": "true"})
    assert code == 2
    assert resultat["erreur"] == "ImproperlyConfigured"
    assert "incompatible" in resultat["message"]


def test_production_et_pytest_sont_refuses_meme_sans_sqlite_explicite():
    code, resultat = _charger(production="1", pytest_charge=True)
    assert code == 2
    assert resultat["erreur"] == "ImproperlyConfigured"
    assert "pytest" in resultat["message"]


def test_commande_django_test_est_refusee_en_production():
    code, resultat = _charger(production="1", commande_test=True)
    assert code == 2
    assert resultat["erreur"] == "ImproperlyConfigured"
    assert "test" in resultat["message"]


def test_commande_django_test_reste_autorisee_hors_production():
    code, resultat = _charger(sqlite="1", commande_test=True)
    assert code == 0
    assert resultat["production"] is False and resultat["sqlite"] is True


@pytest.mark.parametrize("secret", [None, "", "   ", "changeme-test-only", "  changeme-in-production  "])
def test_cle_vide_ou_par_defaut_est_refusee_en_production(secret):
    code, resultat = _charger(production="1", secret=secret)
    assert code == 2
    assert resultat["erreur"] == "ImproperlyConfigured"
    assert "DJANGO_SECRET_KEY" in resultat["message"]


@pytest.mark.parametrize(
    "production,sqlite,variable", [("tru", "0", "DJANGO_PRODUCTION"), ("0", "2", "DJANGO_USE_SQLITE")]
)
def test_valeur_de_mode_inconnue_est_refusee(production, sqlite, variable):
    code, resultat = _charger(production=production, sqlite=sqlite)
    assert code == 2
    assert resultat["erreur"] == "ImproperlyConfigured"
    assert variable in resultat["message"]


def test_production_utilise_postgres_et_les_protections_meme_si_debug_est_demande():
    code, resultat = _charger(production="1", extra={"DEBUG": "true"})
    assert code == 0
    assert resultat == {
        "production": True,
        "sqlite": False,
        "debug": False,
        "engine": "django.db.backends.postgresql",
        "redirect": True,
        "cookie_secure": True,
    }


@pytest.mark.parametrize("sqlite,pytest_charge", [("1", False), ("0", True)])
def test_sqlite_reste_disponible_hors_production(sqlite, pytest_charge):
    code, resultat = _charger(sqlite=sqlite, pytest_charge=pytest_charge, extra={"DEBUG": "true"})
    assert code == 0
    assert resultat["production"] is False
    assert resultat["sqlite"] is True
    assert resultat["debug"] is True
    assert resultat["engine"] == "django.db.backends.sqlite3"
