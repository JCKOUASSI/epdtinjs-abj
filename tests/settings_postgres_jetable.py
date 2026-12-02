"""Paramètres réservés à pytest avec un cluster PostgreSQL local et jetable.

Ce module refuse les hôtes TCP et exige un répertoire privé créé explicitement
pour les tests, ainsi qu'une vérification du serveur avant toute création de
base Django. Une base de nom aléatoire est créée et supprimée par pytest ; le
cluster entier doit être jetable. Ne pas utiliser une base existante.
"""

from __future__ import annotations

import contextlib
import hmac
import os
import re
import secrets
import stat
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

if "pytest" not in sys.modules:
    raise ImproperlyConfigured("Ces paramètres sont réservés à pytest.")

from config.settings import *  # noqa: E402,F403

if IS_PRODUCTION:  # noqa: F405
    raise ImproperlyConfigured("Un test PostgreSQL jetable ne doit pas utiliser les paramètres de production.")


def _repertoire_prive(chemin: Path) -> bool:
    try:
        infos = chemin.lstat()
        return stat.S_ISDIR(infos.st_mode) and infos.st_uid == os.getuid() and stat.S_IMODE(infos.st_mode) == 0o700
    except OSError:
        return False


def _verifier_cluster_jetable() -> Path:
    """Refuser toute connexion non explicitement dirigée vers le cluster privé."""
    texte = os.environ.get("SYGET_TEST_PG_REPERTOIRE", "")
    nonce = os.environ.get("SYGET_TEST_PG_MARQUEUR", "")
    base = Path(texte)
    if (
        not texte
        or not base.is_absolute()
        or base.parent != Path("/tmp")
        or not re.fullmatch(r"syget-pg-ephemere-[a-zA-Z0-9_-]+", base.name)
        or not re.fullmatch(r"[0-9a-f]{64}", nonce)
        or not _repertoire_prive(base)
    ):
        raise ImproperlyConfigured("Répertoire ou marqueur PostgreSQL de test invalide.")

    socket_dir = base / "socket"
    donnees = base / "donnees"
    if not _repertoire_prive(socket_dir) or not _repertoire_prive(donnees):
        raise ImproperlyConfigured("Les répertoires du cluster de test doivent être privés.")
    marqueur = base / "marqueur-test"
    socket = socket_dir / ".s.PGSQL.55439"
    try:
        infos = marqueur.lstat()
        socket_infos = socket.lstat()
        if (
            not stat.S_ISREG(infos.st_mode)
            or infos.st_uid != os.getuid()
            or stat.S_IMODE(infos.st_mode) != 0o600
            or infos.st_size != 64
            or not hmac.compare_digest(marqueur.read_text(encoding="ascii"), nonce)
            or not stat.S_ISSOCK(socket_infos.st_mode)
            or socket_infos.st_uid != os.getuid()
            or stat.S_IMODE(socket_infos.st_mode) != 0o700
        ):
            raise ImproperlyConfigured("Marqueur ou socket PostgreSQL de test inattendu.")
    except (OSError, UnicodeError) as exc:
        raise ImproperlyConfigured("Marqueur ou socket PostgreSQL de test inaccessible.") from exc

    # L'inspection est en lecture seule. Le nom postgres est la base système du
    # cluster fraîchement initialisé ; aucune base de test n'existe encore ici.
    import psycopg2

    try:
        with contextlib.closing(
            psycopg2.connect(
                host=str(socket_dir),
                port=55439,
                dbname="postgres",
                user="syget_test",
                connect_timeout=3,
                sslmode="disable",
            )
        ) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT current_user, current_database(), inet_server_addr(), "
                    "current_setting('data_directory'), current_setting('listen_addresses'), "
                    "current_setting('unix_socket_directories'), current_setting('port')"
                )
                user, db, adresse, repertoire, ecoute, repertoires_socket, port = cur.fetchone()
    except psycopg2.Error as exc:
        raise ImproperlyConfigured("Serveur PostgreSQL de test inaccessible.") from exc
    if (
        user != "syget_test"
        or db != "postgres"
        or adresse is not None
        or repertoire != str(donnees)
        or ecoute != ""
        or repertoires_socket != str(socket_dir)
        or port != "55439"
    ):
        raise ImproperlyConfigured("Le serveur PostgreSQL ne correspond pas au cluster privé et jetable.")
    return socket_dir


_socket_test = _verifier_cluster_jetable()
USE_SQLITE = False
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "postgres",
        "USER": "syget_test",
        "HOST": str(_socket_test),
        "PORT": "55439",
        "CONN_MAX_AGE": 0,
        "OPTIONS": {"connect_timeout": 3, "options": "-c lock_timeout=5000 -c statement_timeout=15000"},
        # Un nom aléatoire rend une collision très improbable, sans la rendre
        # mathématiquement impossible ; pytest peut créer et supprimer ce nom.
        "TEST": {"NAME": f"test_syget_jetable_{secrets.token_hex(12)}"},
    }
}
