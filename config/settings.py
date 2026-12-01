"""
Configuration Django unique.

- Développement : Postgres (variables POSTGRES_*), DEBUG activé par défaut.
- Tests : SQLite (fichier `test.sqlite3`) si `pytest` charge ce module ou si
  `DJANGO_USE_SQLITE=1`, uniquement hors production.
- Production : `DJANGO_PRODUCTION=1`, `DJANGO_SECRET_KEY` et `ALLOWED_HOSTS`
  obligatoires, options de sécurité HTTPS activées. SQLite, pytest et la commande
  Django `test` sont refusés.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from config.bootstrap_env import load_env

load_env()

BASE_DIR = Path(__file__).resolve().parent.parent


def _env_bool(name: str, default: str = "false") -> bool:
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


def _env_bool_critique(name: str) -> bool:
    valeur = os.environ.get(name, "").strip().lower()
    if valeur in ("1", "true", "yes", "on"):
        return True
    if valeur in ("", "0", "false", "no", "off"):
        return False
    raise ImproperlyConfigured(f"{name} doit être un booléen reconnu (1/0, true/false, yes/no ou on/off).")


def _pg_env(postgres_name: str, legacy_db_name: str, default: str) -> str:
    """
    Lit d'abord POSTGRES_*, puis DB_* (compatibilité), puis valeur par défaut.
    """
    postgres_value = os.environ.get(f"POSTGRES_{postgres_name}")
    if postgres_value is not None:
        return postgres_value
    legacy_value = os.environ.get(f"DB_{legacy_db_name}")
    if legacy_value is not None:
        return legacy_value
    return default


def _pg_required(postgres_name: str, legacy_db_name: str) -> str:
    """
    Exige une variable Postgres en production.
    """
    postgres_key = f"POSTGRES_{postgres_name}"
    legacy_key = f"DB_{legacy_db_name}"
    postgres_value = os.environ.get(postgres_key)
    if postgres_value:
        return postgres_value
    legacy_value = os.environ.get(legacy_key)
    if legacy_value:
        return legacy_value
    raise ImproperlyConfigured(f"Variable obligatoire manquante: {postgres_key} (ou {legacy_key} pour compatibilité).")


IS_PRODUCTION = _env_bool_critique("DJANGO_PRODUCTION")
_SQLITE_EXPLICITE = _env_bool_critique("DJANGO_USE_SQLITE")
# Ne jamais laisser un réglage de démonstration désactiver les protections de
# production. Refuser aussi pytest et la commande Django « test » : ils ne
# doivent pas créer ou supprimer de base à partir de paramètres de production.
_COMMANDE_TEST_DJANGO = len(sys.argv) > 1 and sys.argv[1] == "test"
if IS_PRODUCTION and (_SQLITE_EXPLICITE or "pytest" in sys.modules or _COMMANDE_TEST_DJANGO):
    raise ImproperlyConfigured("DJANGO_PRODUCTION est incompatible avec DJANGO_USE_SQLITE, pytest et la commande test.")
# Hors production, pytest utilise SQLite pour ne pas dépendre de Postgres en CI.
USE_SQLITE = _SQLITE_EXPLICITE or ("pytest" in sys.modules)

# Interopérabilité facultative : aucune URL ni aucun secret n'est inventé par défaut.
# Les secrets sont fournis par l'environnement de déploiement, jamais par le dépôt.
INJS_LMD_BASE_URL = os.environ.get("INJS_LMD_BASE_URL", "").strip()
INJS_LMD_API_TOKEN = os.environ.get("INJS_LMD_API_TOKEN", "")
SYGET_INTEROP_API_TOKEN = os.environ.get("SYGET_INTEROP_API_TOKEN", "")
PRESENCES_QR_WEBHOOK_URL = os.environ.get("PRESENCES_QR_WEBHOOK_URL", "").strip()
PRESENCES_QR_WEBHOOK_SECRET = os.environ.get("PRESENCES_QR_WEBHOOK_SECRET", "")

# Libellé d'en-tête des exports pour le niveau administratif (vocabulaire « Niveau » par défaut).
# Permet de répondre à une exigence de destinataire sans modifier le code ni les identifiants.
EXPORT_LIBELLE_NIVEAU = os.environ.get("EXPORT_LIBELLE_NIVEAU", "Niveau").strip() or "Niveau"

# Reprise Outbox v1 (R-10) : le socle (journal par consommateur, baux générationnés,
# quarantaine, purge bornée) est livré **inerte**. Tant que ce drapeau est faux, aucune
# remise n'est servie et le pull existant conserve son curseur `apres`. L'activation se
# décide par consommateur, après approbation du protocole (voir la note d'arbitrage).
INTEROP_REPRISE_OUTBOX_ACTIVE = os.environ.get("INTEROP_REPRISE_OUTBOX_ACTIVE", "").strip().lower() in {
    "1",
    "true",
    "oui",
    "yes",
}

# Reprise Outbox v1 (B2) : l'API de pull sans curseur n'est servie qu'à des consommateurs
# **nommément autorisés**. Liste vide par défaut => aucun consommateur n'est servi, même
# si le drapeau d'activation est vrai. Les valeurs ci-dessous sont des **paramètres de
# configuration**, pas des règles INJS : elles restent à confirmer par l'accord de raccordement.
INTEROP_REPRISE_CONSOMMATEURS = tuple(
    nom.strip() for nom in os.environ.get("INTEROP_REPRISE_CONSOMMATEURS", "").split(",") if nom.strip()
)


def _entier_positif_depuis_environnement(nom: str, defaut: int) -> int:
    """Lit un entier strictement positif, sans jamais faire échouer le démarrage."""
    brut = (os.environ.get(nom) or "").strip()
    try:
        valeur = int(brut)
    except (TypeError, ValueError):
        return defaut
    return valeur if valeur > 0 else defaut


# Fenêtre de rétention des couples `APPLIQUE` (purge bornée) et taille maximale d'une page.
INTEROP_REPRISE_RETENTION_JOURS = _entier_positif_depuis_environnement("INTEROP_REPRISE_RETENTION_JOURS", 90)
INTEROP_REPRISE_LIMITE_MAX = _entier_positif_depuis_environnement("INTEROP_REPRISE_LIMITE_MAX", 300)

INSTALLED_APPS = [
    "unfold",
    "unfold.contrib.filters",
    "unfold.contrib.forms",
    "unfold.contrib.inlines",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "config.apps.ConfigAppConfig",
    "apps.parametrage",
    "apps.referentiels",
    "apps.formations",
    "apps.auditeurs",
    "apps.groupes",
    "apps.seances",
    "apps.simulation",
    "apps.injs_lmd",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "shared.context_processors.perimetre_utilisateur",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "fr-fr"
# Fuseau **explicite** : les séances stockent une date et des heures murales (`TimeField`), donc
# un changement d'heure ne les déplace pas ; en revanche les horodatages techniques (création,
# livraison, quarantaine) sont affichés dans ce fuseau. INJS est à Abidjan : définir
# DJANGO_TIME_ZONE=Africa/Abidjan en déploiement plutôt que de dépendre du défaut.
TIME_ZONE = os.environ.get("DJANGO_TIME_ZONE", "Europe/Paris").strip() or "Europe/Paris"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/accueil/"
LOGOUT_REDIRECT_URL = "/login/"

UNFOLD = {
    "SITE_TITLE": "Emploi du temps INJS",
    "SITE_HEADER": "Administration EDT INJS",
    "SITE_SUBHEADER": "INJS Abidjan",
    "SITE_URL": "/accueil/",
    "SHOW_HISTORY": True,
    "SHOW_VIEW_ON_SITE": False,
    "SIDEBAR": {
        "show_search": True,
        "show_all_applications": True,
    },
}

# Admin Django : « supprimer la sélection » envoie un champ par objet (+ csrf, action, etc.).
# Au-delà de la limite → TooManyFieldsSent → HTTP 400 Bad Request.
DATA_UPLOAD_MAX_NUMBER_FIELDS = int(os.environ.get("DATA_UPLOAD_MAX_NUMBER_FIELDS", "250000"))
# Corps POST volumineux (même scénario) ; augmenter si 400 persiste malgré la limite ci-dessus.
DATA_UPLOAD_MAX_MEMORY_SIZE = int(os.environ.get("DATA_UPLOAD_MAX_MEMORY_SIZE", str(10 * 1024 * 1024)))

if USE_SQLITE:
    DEBUG = _env_bool("DEBUG", "true")
    SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "changeme-test-only")
    ALLOWED_HOSTS = [
        host.strip() for host in os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if host.strip()
    ]
    _csrf_origins = os.environ.get("CSRF_TRUSTED_ORIGINS", "")
    if _csrf_origins:
        CSRF_TRUSTED_ORIGINS = [o.strip() for o in _csrf_origins.split(",") if o.strip()]
    if _env_bool("DJANGO_TRUST_PROXY_SSL"):
        SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
        USE_X_FORWARDED_HOST = True
    if _env_bool("DJANGO_ALLOW_IFRAME"):
        MIDDLEWARE = [m for m in MIDDLEWARE if m != "django.middleware.clickjacking.XFrameOptionsMiddleware"]
    if _env_bool("DJANGO_IFRAME_COOKIES") and ("pytest" not in sys.modules):
        MIDDLEWARE = ["config.preview_middleware.PartitionedIframeCookiesMiddleware", *MIDDLEWARE]
        SESSION_COOKIE_SAMESITE = "None"
        SESSION_COOKIE_SECURE = True
        CSRF_COOKIE_SAMESITE = "None"
        CSRF_COOKIE_SECURE = True
        CSRF_FAILURE_VIEW = "config.views.csrf_failure_redirect"
    # Chemin surchargeable pour les répétitions sur base jetable (restauration, exercices) :
    # par défaut, la base de travail `test.sqlite3` du dépôt.
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": os.environ.get("DJANGO_SQLITE_PATH", "").strip() or (BASE_DIR / "test.sqlite3"),
        }
    }
elif IS_PRODUCTION:
    DEBUG = False
    SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
    if not SECRET_KEY.strip() or SECRET_KEY.strip() in {"changeme-test-only", "changeme-in-production"}:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY doit être défini avec une valeur dédiée en production.")
    ALLOWED_HOSTS = [h.strip() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()]
    if not ALLOWED_HOSTS:
        raise ImproperlyConfigured("ALLOWED_HOSTS doit être défini en production.")
    CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]
    # Requis derrière reverse proxy (Nginx/Traefik) pour fiabiliser les vérifications HTTPS/CSRF.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": _pg_required("DB", "NAME"),
            "USER": _pg_required("USER", "USER"),
            "PASSWORD": _pg_required("PASSWORD", "PASSWORD"),
            "HOST": _pg_required("HOST", "HOST"),
            "PORT": _pg_required("PORT", "PORT"),
            "CONN_MAX_AGE": 60,
        }
    }
    STATIC_ROOT = os.environ.get("STATIC_ROOT", "/var/www/emploi_du_temps/static")

    SECURE_SSL_REDIRECT = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True

    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SESSION_COOKIE_HTTPONLY = True
    CSRF_COOKIE_HTTPONLY = True

    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_BROWSER_XSS_FILTER = True
    X_FRAME_OPTIONS = "DENY"

    LOGGING = {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "verbose": {
                "format": "{levelname} {asctime} {module} {message}",
                "style": "{",
            },
        },
        "handlers": {
            "console": {
                "class": "logging.StreamHandler",
                "formatter": "verbose",
            },
        },
        "root": {
            "handlers": ["console"],
            "level": "WARNING",
        },
        "loggers": {
            "django": {
                "handlers": ["console"],
                "level": os.environ.get("DJANGO_LOG_LEVEL", "WARNING"),
                "propagate": False,
            },
            "apps.seances": {
                "handlers": ["console"],
                "level": os.environ.get("PLANNING_LOG_LEVEL", "INFO"),
                "propagate": False,
            },
            "apps.parametrage": {
                "handlers": ["console"],
                "level": os.environ.get("PLANNING_LOG_LEVEL", "INFO"),
                "propagate": False,
            },
        },
    }
else:
    DEBUG = _env_bool("DEBUG", "true")
    SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "changeme-in-production")
    ALLOWED_HOSTS = [host.strip() for host in os.environ.get("ALLOWED_HOSTS", "").split(",") if host.strip()]
    _csrf_origins = os.environ.get("CSRF_TRUSTED_ORIGINS", "")
    if _csrf_origins:
        CSRF_TRUSTED_ORIGINS = [o.strip() for o in _csrf_origins.split(",") if o.strip()]
    if _env_bool("DJANGO_TRUST_PROXY_SSL"):
        SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
        USE_X_FORWARDED_HOST = True
    if _env_bool("DJANGO_ALLOW_IFRAME"):
        MIDDLEWARE = [m for m in MIDDLEWARE if m != "django.middleware.clickjacking.XFrameOptionsMiddleware"]
    if _env_bool("DJANGO_IFRAME_COOKIES"):
        MIDDLEWARE = ["config.preview_middleware.PartitionedIframeCookiesMiddleware", *MIDDLEWARE]
        SESSION_COOKIE_SAMESITE = "None"
        SESSION_COOKIE_SECURE = True
        CSRF_COOKIE_SAMESITE = "None"
        CSRF_COOKIE_SECURE = True
        if "pytest" not in sys.modules:
            CSRF_FAILURE_VIEW = "config.views.csrf_failure_redirect"
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": _pg_env("DB", "NAME", "emploi_du_temps"),
            "USER": _pg_env("USER", "USER", "postgres"),
            "PASSWORD": _pg_env("PASSWORD", "PASSWORD", "postgres"),
            "HOST": _pg_env("HOST", "HOST", "localhost"),
            "PORT": _pg_env("PORT", "PORT", "5432"),
        }
    }
    LOGGING = {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "verbose": {
                "format": "{levelname} {asctime} {name} {message}",
                "style": "{",
            },
        },
        "handlers": {
            "console": {
                "class": "logging.StreamHandler",
                "formatter": "verbose",
            },
        },
        "root": {"handlers": ["console"], "level": "WARNING"},
        "loggers": {
            "django": {
                "handlers": ["console"],
                "level": os.environ.get("DJANGO_LOG_LEVEL", "INFO"),
                "propagate": False,
            },
            "apps.seances": {
                "handlers": ["console"],
                "level": os.environ.get("PLANNING_LOG_LEVEL", "DEBUG"),
                "propagate": False,
            },
            "apps.parametrage": {
                "handlers": ["console"],
                "level": os.environ.get("PLANNING_LOG_LEVEL", "INFO"),
                "propagate": False,
            },
        },
    }
