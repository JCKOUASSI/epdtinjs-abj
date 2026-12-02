"""Accès aux livrables téléchargeables : rien ne doit sortir sans authentification.

Constat d'audit : la page `/livrables/` et le téléchargement direct répondaient `200` à un
appelant anonyme, ce qui exposait notamment une copie de base pré-remplie.
"""

from __future__ import annotations

import pytest
from django.urls import reverse

SLUG = "code-source"
FICHIER = "01_code_source_SYGET_INJS.zip"


@pytest.fixture
def dossier_livrables(tmp_path, settings):
    settings.LIVRABLES_DIR = tmp_path
    (tmp_path / FICHIER).write_bytes(b"PK\x03\x04contenu-factice")
    return tmp_path


@pytest.mark.django_db
def test_index_refuse_un_appelant_anonyme(client, dossier_livrables):
    reponse = client.get(reverse("livrables_index"))
    assert reponse.status_code == 302
    assert reverse("login") in reponse["Location"]


@pytest.mark.django_db
def test_telechargement_refuse_un_appelant_anonyme(client, dossier_livrables):
    reponse = client.get(reverse("livrable_download", kwargs={"slug": SLUG}))
    assert reponse.status_code == 302
    assert reverse("login") in reponse["Location"]


@pytest.mark.django_db
def test_index_accessible_apres_connexion(client, admin_user, dossier_livrables):
    client.force_login(admin_user)
    reponse = client.get(reverse("livrables_index"))
    assert reponse.status_code == 200


@pytest.mark.django_db
def test_telechargement_apres_connexion(client, admin_user, dossier_livrables):
    client.force_login(admin_user)
    reponse = client.get(reverse("livrable_download", kwargs={"slug": SLUG}))
    assert reponse.status_code == 200
    assert reponse["Content-Disposition"].startswith("attachment")


@pytest.mark.django_db
def test_slug_inconnu_renvoie_404(client, admin_user, dossier_livrables):
    client.force_login(admin_user)
    assert client.get(reverse("livrable_download", kwargs={"slug": "inexistant"})).status_code == 404
