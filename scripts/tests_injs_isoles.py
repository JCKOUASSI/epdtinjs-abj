#!/usr/bin/env python3
"""Lance quatre groupes de tests INJS existants sans utiliser la base de l'aperçu.

À exécuter uniquement après revue du code INJS et de ce fichier. Les garde-fous
ci-dessous concernent le processus Python et ne constituent pas un bac à sable
OS : une extension native ou du code non examiné pourrait les contourner.
Aucune installation, aucun serveur, aucune donnée de démonstration réutilisée.
"""

from __future__ import annotations

import argparse
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import types
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

GROUPES = (
    "presences.test_seances_edt",
    "presences.test_seances_edt_mobile",
    "edts.tests.test_interop_presences",
    "edts.tests.test_qr_v2_phase4",
)
FICHIERS_REQUIS = (
    "config/settings.py",
    "presences/test_seances_edt.py",
    "presences/test_seances_edt_mobile.py",
    "edts/tests/test_interop_presences.py",
    "edts/tests/test_qr_v2_phase4.py",
)


def _refuser(*_args, **_kwargs):
    raise RuntimeError("Opération réseau ou sous-processus interdite dans ce test isolé.")


def _bloquer_reseau_et_sous_processus() -> None:
    # Défense en profondeur, pas une isolation réseau au niveau du système.
    for nom in ("connect", "connect_ex", "bind", "listen", "sendto", "sendmsg"):
        if hasattr(socket.socket, nom):
            setattr(socket.socket, nom, _refuser)
    for nom in ("create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex", "getnameinfo"):
        if hasattr(socket, nom):
            setattr(socket, nom, _refuser)
    subprocess.Popen = _refuser
    for nom in (
        "system",
        "popen",
        "fork",
        "forkpty",
        "posix_spawn",
        "posix_spawnp",
        "execv",
        "execve",
        "execvp",
        "execvpe",
        "execl",
        "execle",
        "execlp",
        "execlpe",
    ):
        if hasattr(os, nom):
            setattr(os, nom, _refuser)


def _limiter_repertoires(backend: Path, temporaire: Path) -> None:
    originale = Path.mkdir
    journal_backend = (backend / "logs").resolve()
    temporaire = temporaire.resolve()

    def creer(path, *args, **kwargs):
        cible = path.resolve()
        # Les settings INJS créent systématiquement BASE_DIR/logs à l'import.
        # Ce dossier n'est pas nécessaire : la configuration de logs est
        # neutralisée avant django.setup et LOGS_DIR est redirigé ci-dessous.
        if cible == journal_backend:
            return None
        if cible != temporaire and temporaire not in cible.parents:
            raise RuntimeError("Création de répertoire hors du dossier temporaire interdite.")
        return originale(path, *args, **kwargs)

    Path.mkdir = creer


def _bloquer_sqlite_sur_disque() -> None:
    originale = sqlite3.dbapi2.connect

    def connexion(database, *args, **kwargs):
        try:
            nom = os.fsdecode(database)
        except TypeError as exc:
            raise RuntimeError("Base SQLite non identifiable : arrêt du test.") from exc
        elements_uri = urlsplit(nom)
        modes = parse_qs(elements_uri.query, keep_blank_values=True).get("mode", [])
        uri_memoire = (
            nom.startswith("file:")
            and kwargs.get("uri") is True
            and (modes == ["memory"] or (elements_uri.path == ":memory:" and not modes))
        )
        if nom != ":memory:" and not uri_memoire:
            raise RuntimeError("Ouverture d'une base SQLite sur disque interdite.")
        conn = originale(database, *args, **kwargs)

        def interdire_attach(action, _arg1, _arg2, _database, _trigger):
            return (
                sqlite3.SQLITE_DENY if action in (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH) else sqlite3.SQLITE_OK
            )

        conn.set_authorizer(interdire_attach)
        return conn

    sqlite3.connect = connexion
    sqlite3.dbapi2.connect = connexion


def executer(backend: Path) -> int:
    backend = backend.resolve()
    if not backend.is_dir() or any(not (backend / fichier).is_file() for fichier in FICHIERS_REQUIS):
        print("Backend INJS ou groupes de tests attendus introuvables : aucun test lancé.", file=sys.stderr)
        return 2

    # Jamais de .pyc dans le dépôt, même si le lanceur n'a pas reçu -B.
    sys.dont_write_bytecode = True
    # Ne pas suivre un TMPDIR hérité, qui pourrait viser un stockage partagé.
    with tempfile.TemporaryDirectory(prefix="injs-tests-isoles-", dir="/tmp") as temporaire:
        dossier = Path(temporaire)
        os.chmod(dossier, 0o700)
        os.chdir(dossier)
        os.environ.clear()
        os.environ.update(
            {
                "PATH": "/usr/bin:/bin",
                "HOME": temporaire,
                "TMPDIR": temporaire,
                "PYTHON_DOTENV_DISABLED": "1",
                "DJANGO_SETTINGS_MODULE": "config.settings",
                "DJANGO_DEBUG": "1",
                "DJANGO_SECRET_KEY": "cle-fictive-reservee-aux-tests-isoles-injs",
                "DJANGO_ALLOWED_HOSTS": "testserver,localhost,127.0.0.1",
                "USE_SQLITE": "1",
                "SQLITE_PATH": ":memory:",
                "STORAGES": "STORAGE_DE_TEST",
                "EMAIL_BACKEND": "django.core.mail.backends.locmem.EmailBackend",
                "BADGE_BASE_URL": "https://injs.invalid",
                "PUBLIC_APP_URL": "https://injs.invalid",
            }
        )
        # config.settings appelle load_dotenv(BASE_DIR / '.env'). Le remplacer
        # AVANT l'import empêche cette voie de réinjecter l'environnement réel.
        dotenv_neutre = types.ModuleType("dotenv")
        dotenv_neutre.load_dotenv = lambda *_args, **_kwargs: False
        sys.modules["dotenv"] = dotenv_neutre
        sys.path.insert(0, str(backend))
        sys.path.insert(1, str(backend.parent))
        sys.argv = ["manage.py", "test"]
        _bloquer_reseau_et_sous_processus()
        _bloquer_sqlite_sur_disque()
        _limiter_repertoires(backend, dossier)

        import django
        from django.conf import settings
        from django.core.management import call_command

        # Le code de configuration INJS doit sélectionner SQLite en mémoire et
        # ne déclarer aucune autre connexion. En cas contraire, on s'arrête.
        bases = settings.DATABASES
        if (
            set(bases) != {"default"}
            or bases["default"].get("ENGINE") != "django.db.backends.sqlite3"
            or bases["default"].get("NAME") != ":memory:"
        ):
            print("Configuration de base inattendue : aucun test lancé.", file=sys.stderr)
            return 2
        bases["default"]["TEST"] = {"NAME": ":memory:"}
        settings.MEDIA_ROOT = str(dossier / "media")
        settings.STATIC_ROOT = str(dossier / "static")
        settings.FILE_UPLOAD_TEMP_DIR = temporaire
        settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
        settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
        # Le LOGGING INJS déclare un RotatingFileHandler sur backend/logs,
        # même en DEBUG. Ne jamais le configurer dans le processus de test.
        settings.LOGGING_CONFIG = None
        settings.LOGGING = {}
        settings.LOGS_DIR = dossier / "logs"
        settings.LOGS_DIR.mkdir(exist_ok=True)
        django.setup()
        print("Tests INJS ciblés : SQLite en mémoire, médias temporaires, aucun service démarré.", flush=True)
        echecs = call_command("test", *GROUPES, interactive=False, keepdb=False, parallel=0, verbosity=1)
        return 1 if echecs else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", required=True, type=Path, help="Chemin du répertoire backend INJS examiné")
    args = parser.parse_args()
    try:
        return executer(args.backend)
    except Exception as exc:
        print(f"Tests interrompus ({type(exc).__name__}) : {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
