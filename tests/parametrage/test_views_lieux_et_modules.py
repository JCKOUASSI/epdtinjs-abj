"""Écrans de lieux et de modules : branches nominales, doublons et erreurs de formulaire.

Complète `test_views.py` (qui couvre quelques mises à jour) et `test_views_erreurs.py` (qui
couvre sites, types, niveaux, vagues et jours fériés) : ici bâtiments, salles, périodes de
disponibilité et référentiel des modules.
"""

from __future__ import annotations

import datetime

import pytest
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.test import Client
from django.urls import reverse

from apps.parametrage.models import Batiment, PeriodeDisponibiliteSite, Salle, Site
from apps.referentiels.models import Module, TypeFormation


@pytest.fixture
def client_param(db):
    User.objects.create_superuser("param_lieux", "param_lieux@example.com", "testpass123")
    client = Client()
    client.login(username="param_lieux", password="testpass123")
    return client


@pytest.fixture
def site(db):
    return Site.objects.create(nom="Campus Lieux")


@pytest.fixture
def batiment(site):
    return Batiment.objects.create(site=site, nom="Bâtiment A")


def _messages(reponse) -> list[str]:
    return [str(message) for message in get_messages(reponse.wsgi_request)]


@pytest.mark.django_db
class TestBatiments:
    def test_creation_aboutit(self, client_param, site):
        reponse = client_param.post(reverse("parametrage:batiment_create"), {"site": site.pk, "nom": "Bâtiment B"})

        assert "Bâtiment ajouté." in _messages(reponse)
        assert Batiment.objects.filter(site=site, nom="Bâtiment B").exists()

    def test_creation_refusee_si_doublon_dans_le_site(self, client_param, batiment):
        reponse = client_param.post(
            reverse("parametrage:batiment_create"), {"site": batiment.site_id, "nom": "bâtiment a"}
        )

        # Refus possible au formulaire (contrainte d'unicité) ou dans la vue : l'essentiel
        # est qu'aucun doublon ne soit créé et que l'utilisateur soit informé.
        assert _messages(reponse), "un doublon de bâtiment doit être signalé"
        assert Batiment.objects.filter(site_id=batiment.site_id).count() == 1

    def test_creation_refusee_si_formulaire_invalide(self, client_param):
        avant = Batiment.objects.count()

        reponse = client_param.post(reverse("parametrage:batiment_create"), {"site": "", "nom": ""})

        assert "Formulaire bâtiment invalide." in _messages(reponse)
        assert Batiment.objects.count() == avant

    def test_modification_refusee_si_formulaire_invalide(self, client_param, batiment):
        reponse = client_param.post(
            reverse("parametrage:batiment_update", kwargs={"pk": batiment.pk}), {"site": "", "nom": ""}
        )

        assert "Formulaire bâtiment invalide." in _messages(reponse)
        batiment.refresh_from_db()
        assert batiment.nom == "Bâtiment A"

    def test_suppression_aboutit(self, client_param, batiment):
        reponse = client_param.post(reverse("parametrage:batiment_delete", kwargs={"pk": batiment.pk}))

        assert "Bâtiment supprimé." in _messages(reponse)
        assert not Batiment.objects.filter(pk=batiment.pk).exists()


@pytest.mark.django_db
class TestSalles:
    def test_creation_aboutit_avec_capacite_par_defaut(self, client_param, batiment):
        reponse = client_param.post(reverse("parametrage:salle_create"), {"batiment": batiment.pk, "nom": "Salle 101"})

        assert "Salle ajoutée." in _messages(reponse)
        salle = Salle.objects.get(nom="Salle 101")
        assert salle.capacite_max == 25

    def test_creation_refusee_si_nom_deja_pris(self, client_param, batiment):
        Salle.objects.create(batiment=batiment, nom="Salle 102", capacite_max=30)

        reponse = client_param.post(reverse("parametrage:salle_create"), {"batiment": batiment.pk, "nom": "salle 102"})

        assert any("existe déjà" in message for message in _messages(reponse))
        assert Salle.objects.filter(nom__iexact="Salle 102").count() == 1

    def test_creation_refusee_si_formulaire_invalide(self, client_param):
        avant = Salle.objects.count()

        reponse = client_param.post(reverse("parametrage:salle_create"), {"batiment": "", "nom": ""})

        assert "Formulaire salle invalide." in _messages(reponse)
        assert Salle.objects.count() == avant

    def test_modification_refusee_si_nom_deja_pris(self, client_param, batiment):
        Salle.objects.create(batiment=batiment, nom="Salle 103", capacite_max=20)
        salle_b = Salle.objects.create(batiment=batiment, nom="Salle 104", capacite_max=20)

        reponse = client_param.post(
            reverse("parametrage:salle_update", kwargs={"pk": salle_b.pk}),
            {"batiment": batiment.pk, "nom": "Salle 103", "capacite_max": 20},
        )

        assert _messages(reponse), "un doublon de nom doit être signalé"
        salle_b.refresh_from_db()
        assert salle_b.nom == "Salle 104"

    def test_modification_aboutit(self, client_param, batiment):
        salle = Salle.objects.create(batiment=batiment, nom="Salle 105", capacite_max=20)

        reponse = client_param.post(
            reverse("parametrage:salle_update", kwargs={"pk": salle.pk}),
            {"batiment": batiment.pk, "nom": "Salle 106", "capacite_max": 45},
        )

        assert "Salle modifiée." in _messages(reponse)
        salle.refresh_from_db()
        assert (salle.nom, salle.capacite_max) == ("Salle 106", 45)

    def test_suppression_aboutit(self, client_param, batiment):
        salle = Salle.objects.create(batiment=batiment, nom="Salle 107", capacite_max=20)

        reponse = client_param.post(reverse("parametrage:salle_delete", kwargs={"pk": salle.pk}))

        assert "Salle supprimée." in _messages(reponse)
        assert not Salle.objects.filter(pk=salle.pk).exists()


@pytest.mark.django_db
class TestPeriodesDisponibiliteSite:
    def test_creation_aboutit(self, client_param, site):
        reponse = client_param.post(
            reverse("parametrage:periode_disponibilite_site_create"),
            {"site": site.pk, "date_debut": "2026-01-05", "date_fin": "2026-01-30"},
        )

        assert "Période de disponibilité ajoutée." in _messages(reponse)
        assert PeriodeDisponibiliteSite.objects.filter(site=site).count() == 1

    def test_creation_refusee_si_formulaire_invalide(self, client_param):
        avant = PeriodeDisponibiliteSite.objects.count()

        reponse = client_param.post(
            reverse("parametrage:periode_disponibilite_site_create"),
            {"site": "", "date_debut": "", "date_fin": ""},
        )

        assert "Formulaire période de disponibilité invalide." in _messages(reponse)
        assert PeriodeDisponibiliteSite.objects.count() == avant

    def test_modification_et_suppression(self, client_param, site):
        periode = PeriodeDisponibiliteSite.objects.create(
            site=site, date_debut=datetime.date(2026, 1, 5), date_fin=datetime.date(2026, 1, 30)
        )

        reponse = client_param.post(
            reverse("parametrage:periode_disponibilite_site_update", kwargs={"pk": periode.pk}),
            {"site": site.pk, "date_debut": "2026-02-02", "date_fin": "2026-02-27"},
        )

        assert "Période de disponibilité modifiée." in _messages(reponse)
        periode.refresh_from_db()
        assert periode.date_debut == datetime.date(2026, 2, 2)

        reponse = client_param.post(reverse("parametrage:periode_disponibilite_site_delete", kwargs={"pk": periode.pk}))

        assert "Période de disponibilité supprimée." in _messages(reponse)
        assert not PeriodeDisponibiliteSite.objects.filter(pk=periode.pk).exists()


@pytest.mark.django_db
class TestModulesReferentiel:
    def test_creation_aboutit(self, client_param, specialite_generale):
        reponse = client_param.post(reverse("parametrage:module_create"), {"titre": "Module paramétrage"})

        assert "Module créé avec succès." in _messages(reponse)
        assert Module.objects.filter(titre="Module paramétrage").exists()

    def test_creation_refusee_si_formulaire_invalide(self, client_param):
        avant = Module.objects.count()

        reponse = client_param.post(reverse("parametrage:module_create"), {"titre": ""})

        assert "Formulaire invalide." in _messages(reponse)
        assert Module.objects.count() == avant

    def test_creation_refusee_si_titre_deja_present(self, client_param, specialite_generale):
        Module.objects.create(titre="Module existant", specialite=specialite_generale)

        reponse = client_param.post(reverse("parametrage:module_create"), {"titre": "module existant"})

        assert _messages(reponse), "un doublon de module doit être signalé"
        assert Module.objects.filter(titre__iexact="Module existant").count() == 1


@pytest.mark.django_db
def test_dissociation_historique_aboutit(client_param, specialite_generale):
    """La suppression d'une association historique reste possible et tracée."""
    from apps.parametrage.models import ModuleTypeFormation

    type_formation = TypeFormation.objects.create(code="ASSOC", libelle="Association")
    module = Module.objects.create(titre="Module associé", specialite=specialite_generale)
    association = ModuleTypeFormation.objects.create(
        module=module, type_formation=type_formation, volume_horaire_defaut=20
    )

    reponse = client_param.post(reverse("parametrage:module_dissocier", kwargs={"association_id": association.pk}))

    assert "Association historique supprimée." in _messages(reponse)
    assert not ModuleTypeFormation.objects.filter(pk=association.pk).exists()
