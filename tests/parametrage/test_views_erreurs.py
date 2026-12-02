"""Branches d'erreur des écrans de paramétrage.

Les chemins nominaux sont couverts ailleurs ; ce fichier vise les refus : formulaire
invalide, doublon, suppression d'un référentiel encore utilisé. Ce sont ces branches qui
protègent les données — une régression les transformant en succès silencieux ne se verrait
nulle part ailleurs.
"""

from __future__ import annotations

import datetime

import pytest
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.test import Client
from django.urls import reverse

from apps.auditeurs.models import Auditeur
from apps.parametrage.models import Grade, JourFerie, Site, Vague
from apps.referentiels.models import TypeFormation


@pytest.fixture
def client_param(db):
    User.objects.create_superuser("param_erreurs", "param2@example.com", "testpass123")
    client = Client()
    client.login(username="param_erreurs", password="testpass123")
    return client


def _messages(reponse) -> list[str]:
    return [str(message) for message in get_messages(reponse.wsgi_request)]


@pytest.mark.django_db
class TestTypesFormation:
    def test_creation_refusee_si_formulaire_invalide(self, client_param):
        avant = TypeFormation.objects.count()

        reponse = client_param.post(reverse("parametrage:type_create"), {"code": "", "libelle": ""})

        assert reponse.status_code == 302
        assert "Formulaire invalide." in _messages(reponse)
        assert TypeFormation.objects.count() == avant

    def test_creation_refusee_si_code_deja_pris(self, client_param):
        """Le refus peut venir du formulaire (unicité) ou du service : les deux sont valides."""
        type_formation = TypeFormation.objects.create(code="LIC", libelle="Licence")
        avant = TypeFormation.objects.count()

        reponse = client_param.post(reverse("parametrage:type_create"), {"code": "LIC", "libelle": "Autre"})

        assert _messages(reponse), "un refus doit être signalé à l'utilisateur"
        assert TypeFormation.objects.count() == avant
        type_formation.refresh_from_db()
        assert type_formation.libelle == "Licence"

    def test_modification_refusee_si_formulaire_invalide(self, client_param):
        type_formation = TypeFormation.objects.create(code="MST", libelle="Master")

        reponse = client_param.post(
            reverse("parametrage:type_update", kwargs={"pk": type_formation.pk}), {"code": "", "libelle": ""}
        )

        assert "Formulaire invalide." in _messages(reponse)
        type_formation.refresh_from_db()
        assert type_formation.code == "MST"

    def test_suppression_refusee_si_type_utilise(self, client_param, formation):
        """Un type de formation porteur de formations ne doit pas disparaître."""
        type_formation = formation.type_formation

        reponse = client_param.post(reverse("parametrage:type_delete", kwargs={"pk": type_formation.pk}))

        assert reponse.status_code == 302
        assert TypeFormation.objects.filter(pk=type_formation.pk).exists()


@pytest.mark.django_db
class TestNiveauxAdministratifs:
    def test_creation_refusee_si_formulaire_invalide(self, client_param):
        avant = Grade.objects.count()

        reponse = client_param.post(reverse("parametrage:grade_create"), {"libelle": ""})

        assert "Formulaire invalide." in _messages(reponse)
        assert Grade.objects.count() == avant

    def test_creation_refusee_si_libelle_existe_deja(self, client_param):
        Grade.objects.create(libelle="Z9", ordre=99)
        avant = Grade.objects.count()

        reponse = client_param.post(reverse("parametrage:grade_create"), {"libelle": "z9"})

        assert _messages(reponse), "un doublon doit être signalé à l'utilisateur"
        assert Grade.objects.count() == avant

    def test_suppression_refusee_si_niveau_utilise_par_un_etudiant(self, client_param):
        grade = Grade.objects.create(libelle="Z8", ordre=98)
        Auditeur.objects.create(matricule="ERR-001", nom="KOFFI", prenom="Awa", grade="Z8")

        reponse = client_param.post(reverse("parametrage:grade_delete", kwargs={"pk": grade.pk}))

        assert any("ne peut pas être supprimé" in message for message in _messages(reponse))
        assert Grade.objects.filter(pk=grade.pk).exists()

    def test_suppression_signale_un_niveau_introuvable(self, client_param):
        reponse = client_param.post(reverse("parametrage:grade_delete", kwargs={"pk": 999999}))

        assert any("introuvable" in message for message in _messages(reponse))


@pytest.mark.django_db
class TestVagues:
    def test_creation_refusee_si_formulaire_invalide(self, client_param):
        avant = Vague.objects.count()

        reponse = client_param.post(reverse("parametrage:vague_create"), {"libelle": ""})

        assert "Formulaire invalide." in _messages(reponse)
        assert Vague.objects.count() == avant

    def test_suppression_refusee_si_vague_utilisee(self, client_param, formation):
        """La formation de test porte la vague « Vague 1 » : elle protège le référentiel."""
        vague, _ = Vague.objects.get_or_create(libelle="Vague 1")

        reponse = client_param.post(reverse("parametrage:vague_delete", kwargs={"pk": vague.pk}))

        assert any("utilisée par des formations" in message for message in _messages(reponse))
        assert Vague.objects.filter(pk=vague.pk).exists()


@pytest.mark.django_db
class TestLieux:
    def test_creation_site_refusee_si_nom_deja_pris(self, client_param):
        Site.objects.create(nom="Campus Marcory")

        reponse = client_param.post(reverse("parametrage:site_create"), {"nom": "campus marcory"})

        assert any("existe déjà" in message for message in _messages(reponse))
        assert Site.objects.filter(nom__iexact="Campus Marcory").count() == 1

    def test_creation_site_refusee_si_formulaire_invalide(self, client_param):
        reponse = client_param.post(reverse("parametrage:site_create"), {"nom": ""})

        assert "Formulaire site invalide." in _messages(reponse)

    def test_modification_site_refusee_si_nom_deja_pris(self, client_param):
        Site.objects.create(nom="Campus A")
        site_b = Site.objects.create(nom="Campus B")

        reponse = client_param.post(reverse("parametrage:site_update", kwargs={"pk": site_b.pk}), {"nom": "Campus A"})

        assert any("existe déjà" in message for message in _messages(reponse))
        site_b.refresh_from_db()
        assert site_b.nom == "Campus B"

    def test_modification_site_refusee_si_formulaire_invalide(self, client_param):
        site = Site.objects.create(nom="Campus C")

        reponse = client_param.post(reverse("parametrage:site_update", kwargs={"pk": site.pk}), {"nom": ""})

        assert "Formulaire site invalide." in _messages(reponse)
        site.refresh_from_db()
        assert site.nom == "Campus C"


@pytest.mark.django_db
class TestJoursFeries:
    def test_creation_refusee_si_formulaire_invalide(self, client_param):
        avant = JourFerie.objects.count()

        reponse = client_param.post(reverse("parametrage:jour_ferie_create"), {"date": "", "libelle": ""})

        assert "Formulaire jour férié invalide." in _messages(reponse)
        assert JourFerie.objects.count() == avant

    def test_creation_refusee_si_date_deja_presente(self, client_param):
        JourFerie.objects.create(date=datetime.date(2026, 1, 5), libelle="Fête fictive")

        reponse = client_param.post(
            reverse("parametrage:jour_ferie_create"),
            {"date": "2026-01-05", "libelle": "Autre fête"},
        )

        # Le refus peut venir du formulaire (unicité de la date) ou de la vue : les deux
        # empêchent le doublon, et c'est cela qui est vérifié.
        assert _messages(reponse), "un doublon de date doit être signalé"
        assert JourFerie.objects.count() == 1

    def test_suppression_aboutit_et_trace_un_message(self, client_param):
        ferie = JourFerie.objects.create(date=datetime.date(2026, 2, 2), libelle="Fête fictive")

        reponse = client_param.post(reverse("parametrage:jour_ferie_delete", kwargs={"pk": ferie.pk}))

        assert "Jour férié supprimé." in _messages(reponse)
        assert not JourFerie.objects.filter(pk=ferie.pk).exists()


@pytest.mark.django_db
def test_ecritures_refusees_sans_permission(db):
    """Sans permission, la vue ne doit rien changer (contrôle RBAC de base)."""
    User.objects.create_user("lecteur_param", "lecteur@example.com", "testpass123")
    client = Client()
    client.login(username="lecteur_param", password="testpass123")
    Site.objects.create(nom="Campus Lecture")

    reponse = client.post(reverse("parametrage:site_delete", kwargs={"pk": Site.objects.get().pk}))

    assert reponse.status_code in (302, 403)
    assert Site.objects.filter(nom="Campus Lecture").exists()
