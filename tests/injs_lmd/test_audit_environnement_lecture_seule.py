import json
import os
from pathlib import Path
import subprocess
import sys

from scripts import audit_injs_lecture_seule as audit


def conteneur(nom, image, env, *, reseau="reseau-prive", montage="chemin-confidentiel"):
    return {
        "name": nom,
        "image": image,
        "state": "running",
        "project": "injs-projet",
        "details": {
            "Image": "sha256:" + "a" * 64,
            "Config": {"Env": env, "Labels": {"org.opencontainers.image.revision": "b" * 40}},
            "NetworkSettings": {"Networks": {reseau: {}}},
            "Mounts": [{"Type": "bind", "Source": montage}],
        },
    }


def test_rapport_pseudonymise_cibles_et_ne_revele_ni_secrets_ni_identifiants(capsys):
    env_commun = [
        "POSTGRES_HOST=hote-secret.exemple",
        "POSTGRES_DB=base-confidentielle",
        "POSTGRES_PORT=5432",
        "POSTGRES_PASSWORD=mot-de-passe-confidentiel",
        "SECRET_KEY=cle-ultra-secrete",
        "DATABASE_URL=postgresql://utilisateur-cache:jeton-cache@hote-secret.exemple:5432/base-confidentielle?token=autre-secret",
    ]
    audit.render_containers(
        [
            conteneur("injs-backend", "jckouassi/injs-be:latest", env_commun),
            conteneur("injs-worker", "jckouassi/injs-be:latest", env_commun),
        ]
    )
    resultat = capsys.readouterr().out
    for valeur in (
        "hote-secret.exemple",
        "base-confidentielle",
        "5432",
        "mot-de-passe-confidentiel",
        "cle-ultra-secrete",
        "utilisateur-cache",
        "jeton-cache",
        "autre-secret",
        "reseau-prive",
        "chemin-confidentiel",
    ):
        assert valeur not in resultat
    assert resultat.count("POSTGRES_* : hôte=hôte-1, base=base-1, port=port-1") == 2
    assert resultat.count("DATABASE_URL PostgreSQL : hôte=hôte-1, base=base-1, port=port-1") == 2
    assert resultat.count("réseaux Docker déclarés : réseau-1") == 2
    assert resultat.count("montages déclarés : montage-1") == 2
    assert "révision OCI déclarée : " + "b" * 40 in resultat


def test_valeurs_de_base_distinctes_sans_conclusion_sur_l_isolation(capsys):
    audit.render_containers(
        [
            conteneur("injs-prod", "injs-be:tag", ["POSTGRES_HOST=db", "POSTGRES_DB=prod"]),
            conteneur("injs-test", "injs-be:tag", ["POSTGRES_HOST=db", "POSTGRES_DB=test"], reseau="autre-reseau"),
        ]
    )
    resultat = capsys.readouterr().out
    assert "hôte=hôte-1, base=base-1" in resultat
    assert "hôte=hôte-1, base=base-2" in resultat
    assert "réseaux Docker déclarés : réseau-1" in resultat
    assert "réseaux Docker déclarés : réseau-2" in resultat
    assert "isolation confirmée" not in resultat.lower()


def test_url_invalide_ne_fuit_pas_sa_valeur(capsys):
    audit.render_containers(
        [conteneur("injs-backend", "injs-be:tag", ["DATABASE_URL=postgresql://alice:confidentiel@[invalide/base"])]
    )
    resultat = capsys.readouterr().out
    assert "DATABASE_URL illisible" in resultat
    assert "alice" not in resultat
    assert "confidentiel" not in resultat


def test_detection_images_et_conteneur_indique():
    assert audit.is_postgres_image("postgres:16-alpine")
    assert audit.is_postgres_image("registry/bitnami/postgresql:15")
    assert audit.is_postgres_image("postgis/postgis:16")
    assert not audit.is_postgres_image("django-backend:latest")
    assert audit.candidate("application", "django-backend:latest", "mon-lmd", [])
    assert audit.candidate("web", "syget:latest", "", [])
    # La copie SYGET-INJS du dépôt INJS utilise ce nom historique en Compose.
    assert audit.candidate("epdtcpfae-app", "epdtcpfae:local", "epdtcpfae", [])
    assert audit.candidate("application", "epdtinjs:latest", "", [])
    assert audit.candidate("base-custom", "image-custom:latest", "", ["base-custom"])
    assert not audit.candidate("base-custom", "image-custom:latest", "", [])


def test_inventaire_ne_lance_que_lectures_git_et_docker(monkeypatch, capsys):
    appels = []
    details = conteneur("injs-backend", "jckouassi/injs-be:latest", ["POSTGRES_DB=nom-secret"])["details"]

    def execute(arguments):
        appels.append(arguments)
        if arguments[:2] == ["git", "--no-optional-locks"]:
            if arguments[-2:] == ["rev-parse", "--show-toplevel"]:
                return "/opt/injs/injs-lmd\n"
            if arguments[-3:] == ["rev-parse", "--verify", "HEAD"]:
                return "c" * 40 + "\n"
            if arguments[-4:] == ["symbolic-ref", "--quiet", "--short", "HEAD"]:
                return "main\n"
        if arguments[:3] == ["docker", "context", "inspect"]:
            return json.dumps("unix:///var/run/docker.sock")
        if arguments[:5] == ["docker", "--host", "unix:///var/run/docker.sock", "ps", "-a"]:
            return "id1\tinjs-backend\tjckouassi/injs-be:latest\trunning\tinjs\n"
        if arguments[:6] == ["docker", "--host", "unix:///var/run/docker.sock", "inspect", "--type", "container"]:
            return json.dumps([details])
        raise AssertionError("Commande inattendue dans un audit en lecture seule")

    monkeypatch.setattr(audit, "execute", execute)
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    assert audit.main(["--repo", "/opt/injs/injs-lmd"]) == 0
    resultat = capsys.readouterr().out
    assert "branche=main" in resultat
    assert "commit=" + "c" * 40 in resultat
    assert "modifications locales non vérifiées" in resultat
    assert "nom-secret" not in resultat
    assert "STATUT E2E : NON CONFIRMÉ" in resultat
    assert len(appels) == 6
    assert all(appel[0] in {"git", "docker"} for appel in appels)
    assert all(not ({"exec", "run", "start", "stop", "restart", "migrate", "pull"} & set(appel)) for appel in appels)


def test_docker_inaccessible_ne_valide_pas_l_environnement(monkeypatch, capsys):
    monkeypatch.setattr(audit, "execute", lambda args: None)
    assert audit.main(["--repo", "/inaccessible"]) == 2
    resultat = capsys.readouterr().out
    assert "dépôt inaccessible ou introuvable" in resultat
    assert "Docker absent, contexte non local ou non vérifiable" in resultat
    assert "STATUT E2E : NON CONFIRMÉ" in resultat


def test_script_complet_avec_docker_simule_sans_secret_dans_la_sortie(tmp_path):
    depot = Path(__file__).resolve().parents[2]
    repertoire_bin = tmp_path / "bin"
    repertoire_bin.mkdir()
    journal = tmp_path / "commandes.jsonl"
    details = conteneur(
        "injs-backend",
        "injs-be:latest",
        ["POSTGRES_HOST=hote-prive", "POSTGRES_DB=base-privee", "POSTGRES_PASSWORD=secret-prive"],
    )["details"]
    docker = repertoire_bin / "docker"
    docker.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"with open({str(journal)!r}, 'a') as f: f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "if sys.argv[1:3] == ['context', 'inspect']:\n"
        "    print(json.dumps('unix:///var/run/docker.sock'))\n"
        "elif sys.argv[1:6] == ['--host', 'unix:///var/run/docker.sock', 'ps', '-a', '--no-trunc']:\n"
        "    print('id1\\tinjs-backend\\tinjs-be:latest\\trunning\\tinjs')\n"
        "elif sys.argv[1:6] == ['--host', 'unix:///var/run/docker.sock', 'inspect', '--type', 'container']:\n"
        f"    print(json.dumps([{details!r}]))\n"
        "else:\n"
        "    sys.exit(3)\n",
        encoding="utf-8",
    )
    docker.chmod(0o700)
    env = os.environ.copy()
    env["PATH"] = str(repertoire_bin) + os.pathsep + env.get("PATH", "")
    env.pop("DOCKER_HOST", None)
    env.pop("DOCKER_CONTEXT", None)
    resultat = subprocess.run(
        [sys.executable, "-B", str(depot / "scripts/audit_injs_lecture_seule.py"), "--repo", str(depot)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
        timeout=30,
    )
    assert resultat.returncode == 0
    assert "STATUT E2E : NON CONFIRMÉ" in resultat.stdout
    assert "hôte=hôte-1, base=base-1" in resultat.stdout
    assert all(
        valeur not in resultat.stdout + resultat.stderr for valeur in ("hote-prive", "base-privee", "secret-prive")
    )
    commandes = [json.loads(ligne) for ligne in journal.read_text(encoding="utf-8").splitlines()]
    assert len(commandes) == 3
    assert commandes[0][:2] == ["context", "inspect"]
    assert commandes[1][:4] == ["--host", "unix:///var/run/docker.sock", "ps", "-a"]
    assert commandes[2][:5] == ["--host", "unix:///var/run/docker.sock", "inspect", "--type", "container"]


def test_contexte_docker_distant_refuse_sans_fuite_d_adresse(monkeypatch, capsys):
    appels = []

    def execute(arguments):
        appels.append(arguments)
        if arguments[:3] == ["docker", "context", "inspect"]:
            return json.dumps("ssh://hote-prive.invalid")
        return None

    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setattr(audit, "execute", execute)
    assert audit.main(["--repo", "/inaccessible"]) == 2
    sortie = capsys.readouterr().out
    assert "contexte non local ou non vérifiable" in sortie
    assert "hote-prive.invalid" not in sortie
    assert not any(commande[0] == "docker" and "ps" in commande for commande in appels)


def test_surcharge_docker_host_ou_context_refusee_avant_inspection(monkeypatch):
    appels = []
    monkeypatch.setattr(audit, "execute", lambda arguments: appels.append(arguments))
    monkeypatch.setenv("DOCKER_HOST", "unix:///var/run/docker.sock")
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    assert audit.docker_local_endpoint() is None
    monkeypatch.delenv("DOCKER_HOST")
    monkeypatch.setenv("DOCKER_CONTEXT", "non-verifie")
    assert audit.docker_local_endpoint() is None
    assert appels == []


def test_aucun_candidat_et_clone_inaccessible_rendent_l_audit_partiel(monkeypatch, capsys):
    def execute(arguments):
        if arguments[:3] == ["docker", "context", "inspect"]:
            return json.dumps("unix:///var/run/docker.sock")
        if arguments[:5] == ["docker", "--host", "unix:///var/run/docker.sock", "ps", "-a"]:
            return ""
        return None

    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setattr(audit, "execute", execute)
    assert audit.main(["--repo", "/inconnu"]) == 2
    sortie = capsys.readouterr().out
    assert "dépôt inaccessible ou introuvable" in sortie
    assert "Aucun candidat détecté" in sortie
    assert "STATUT E2E : NON CONFIRMÉ" in sortie


def test_inspection_brute_epuree_avant_conservation():
    brut = conteneur(
        "injs-backend",
        "injs-be:latest",
        [
            "POSTGRES_HOST=hote-prive",
            "POSTGRES_DB=base-privee",
            "POSTGRES_PASSWORD=mot-de-passe-prive",
            "DATABASE_URL=postgresql://identite-privee:jeton-prive@hote-prive/base-privee?token=autre-secret",
            "SECRET_KEY=cle-privee",
        ],
    )["details"]
    brut["HostConfig"] = {"AutreSecret": "secret-docker-prive"}
    brut["Config"]["Labels"]["autre-label"] = "label-prive"
    epure = audit.prepare_details(brut)
    texte = json.dumps(epure, ensure_ascii=False)
    for valeur in (
        "mot-de-passe-prive",
        "identite-privee",
        "jeton-prive",
        "autre-secret",
        "cle-privee",
        "secret-docker-prive",
        "label-prive",
        "postgresql://",
    ):
        assert valeur not in texte
    assert epure["Declarations"][0] == ("POSTGRES_*", "hote-prive", "base-privee", "")
