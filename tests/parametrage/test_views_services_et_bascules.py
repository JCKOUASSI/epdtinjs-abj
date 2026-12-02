"""Paramétrage : services en erreur, bascules d'état et paramètres de planification.

Les écrans de paramétrage délèguent l'essentiel aux services métier ; ces tests couvrent la
propagation d'un refus de service (`ValueError`) jusqu'au message utilisateur, les bascules
actif/inactif des lieux, les seuils de scoring et les branches plus rares des formulaires.
"""

from __future__ import annotations

import datetime

import pytest
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.test import Client
from django.urls import reverse

from apps.parametrage.forms import ParametreGeneralForm
from apps.parametrage.models import (
    PARAMETRES_PLANIFICATION_FIELD_NAMES,
    Batiment,
    JourFerie,
    ParametreGeneral,
    Salle,
    Site,
)
from apps.parametrage.services import VagueService
from apps.referentiels.models import TypeFormation
from apps.referentiels.services import TypeFormationService


@pytest.fixture
def client_param(db):
    User.objects.create_superuser("param_services", "param_services@example.com", "testpass123")
    client = Client()
    client.login(username="param_services", password="testpass123")
    return client


def _messages(reponse) -> list[str]:
    return [str(message) for message in get_messages(reponse.wsgi_request)]


def _refus_service(monkeypatch, classe, methode: str, detail: str = "refus du service"):
    """Force un service à refuser l'opération, comme une règle métier non satisfaite."""

    def _lever(self, *args, **kwargs):
        raise ValueError(detail)

    monkeypatch.setattr(classe, methode, _lever, raising=True)


def _payload_parametres_general() -> dict:
    """Reconstruit un POST valide à partir des valeurs courantes du modèle global."""
    params = ParametreGeneral.get()
    form = ParametreGeneralForm(instance=params)
    payload: dict = {}
    for nom in PARAMETRES_PLANIFICATION_FIELD_NAMES:
        valeur = form[nom].value()
        if isinstance(valeur, bool):
            if valeur:
                payload[nom] = "on"
        elif isinstance(valeur, (list, tuple)):
            payload[nom] = [str(element) for element in valeur]
        elif valeur is None:
            continue
        else:
            payload[nom] = str(valeur)
    payload["marge_simulation_pct"] = str(params.marge_simulation_pct)
    return payload


@pytest.mark.django_db
class TestTypesDeFormation:
    def test_creation_aboutit(self, client_param):
        reponse = client_param.post(reverse("parametrage:type_create"), {"code": "SERV", "libelle": "Service"})

        assert "Type de formation créé." in _messages(reponse)
        assert TypeFormation.objects.filter(code="SERV").exists()

    def test_creation_refusee_par_le_service(self, client_param, monkeypatch):
        _refus_service(monkeypatch, TypeFormationService, "creer", "Code déjà utilisé")

        reponse = client_param.post(reverse("parametrage:type_create"), {"code": "SERV2", "libelle": "Service 2"})

        assert "Code déjà utilisé" in _messages(reponse)
        assert not TypeFormation.objects.filter(code="SERV2").exists()

    def test_modification_aboutit(self, client_param):
        type_formation = TypeFormation.objects.create(code="MOD1", libelle="Avant")

        reponse = client_param.post(
            reverse("parametrage:type_update", kwargs={"pk": type_formation.pk}),
            {"code": "MOD1", "libelle": "Après"},
        )

        assert "Type de formation modifié." in _messages(reponse)
        type_formation.refresh_from_db()
        assert type_formation.libelle == "Après"

    def test_modification_refusee_par_le_service(self, client_param, monkeypatch):
        type_formation = TypeFormation.objects.create(code="MOD2", libelle="Avant")
        _refus_service(monkeypatch, TypeFormationService, "modifier", "Libellé réservé")

        reponse = client_param.post(
            reverse("parametrage:type_update", kwargs={"pk": type_formation.pk}),
            {"code": "MOD2", "libelle": "Après"},
        )

        assert "Libellé réservé" in _messages(reponse)
        type_formation.refresh_from_db()
        assert type_formation.libelle == "Avant"

    def test_suppression_aboutit(self, client_param):
        type_formation = TypeFormation.objects.create(code="DEL1", libelle="À supprimer")

        reponse = client_param.post(reverse("parametrage:type_delete", kwargs={"pk": type_formation.pk}))

        assert "Type de formation supprimé." in _messages(reponse)
        assert not TypeFormation.objects.filter(pk=type_formation.pk).exists()


@pytest.mark.django_db
class TestVagues:
    def test_creation_aboutit(self, client_param):
        reponse = client_param.post(reverse("parametrage:vague_create"), {"libelle": "Vague services"})

        assert "Vague ajoutée avec succès." in _messages(reponse)

    def test_creation_refusee_par_le_service(self, client_param, monkeypatch):
        _refus_service(monkeypatch, VagueService, "creer", "Vague déjà existante")

        reponse = client_param.post(reverse("parametrage:vague_create"), {"libelle": "Vague services"})

        assert "Vague déjà existante" in _messages(reponse)

    def test_suppression_aboutit(self, client_param):
        from apps.parametrage.models import Vague

        vague = Vague.objects.create(libelle="Vague supprimable")

        reponse = client_param.post(reverse("parametrage:vague_delete", kwargs={"pk": vague.pk}))

        assert "Vague supprimée." in _messages(reponse)
        assert not Vague.objects.filter(pk=vague.pk).exists()

    def test_suppression_d_une_vague_inexistante_est_signalee(self, client_param):
        reponse = client_param.post(reverse("parametrage:vague_delete", kwargs={"pk": 999_999}))

        assert _messages(reponse), "une vague inexistante doit produire un message explicite"


@pytest.mark.django_db
class TestLieuxEtBascules:
    def test_creation_et_suppression_de_site(self, client_param):
        reponse = client_param.post(reverse("parametrage:site_create"), {"nom": "Campus Services"})
        assert "Site ajouté." in _messages(reponse)
        site = Site.objects.get(nom="Campus Services")

        reponse = client_param.post(reverse("parametrage:site_delete", kwargs={"pk": site.pk}))

        assert "Site supprimé." in _messages(reponse)
        assert not Site.objects.filter(pk=site.pk).exists()

    def test_bascule_d_un_batiment(self, client_param):
        site = Site.objects.create(nom="Campus Bascule")
        batiment = Batiment.objects.create(site=site, nom="Bâtiment bascule")
        assert batiment.actif

        reponse = client_param.post(reverse("parametrage:batiment_toggle_actif", kwargs={"pk": batiment.pk}))

        assert any("Bâtiment désactivé" in message for message in _messages(reponse))
        batiment.refresh_from_db()
        assert not batiment.actif

    def test_bascule_d_une_salle(self, client_param):
        site = Site.objects.create(nom="Campus Salle")
        batiment = Batiment.objects.create(site=site, nom="Bâtiment salle")
        salle = Salle.objects.create(batiment=batiment, nom="Salle bascule", capacite_max=25)

        reponse = client_param.post(reverse("parametrage:salle_toggle_actif", kwargs={"pk": salle.pk}))

        assert any("Salle désactivée" in message for message in _messages(reponse))
        salle.refresh_from_db()
        assert not salle.actif

    def test_modification_d_un_batiment_en_doublon_est_refusee(self, client_param):
        site = Site.objects.create(nom="Campus Doublon")
        Batiment.objects.create(site=site, nom="Bâtiment X")
        autre = Batiment.objects.create(site=site, nom="Bâtiment Y")

        reponse = client_param.post(
            reverse("parametrage:batiment_update", kwargs={"pk": autre.pk}),
            {"site": site.pk, "nom": "Bâtiment X"},
        )

        assert _messages(reponse), "un doublon de bâtiment doit être signalé"
        autre.refresh_from_db()
        assert autre.nom == "Bâtiment Y"


@pytest.mark.django_db
class TestJoursFeries:
    def test_creation_aboutit_puis_suppression(self, client_param):
        reponse = client_param.post(
            reverse("parametrage:jour_ferie_create"),
            {"date": "2026-05-01", "libelle": "Fête du travail"},
        )

        assert "Jour férié ajouté." in _messages(reponse)
        jour = JourFerie.objects.get(date=datetime.date(2026, 5, 1))

        reponse = client_param.post(reverse("parametrage:jour_ferie_delete", kwargs={"pk": jour.pk}))

        assert "Jour férié supprimé." in _messages(reponse)
        assert not JourFerie.objects.filter(pk=jour.pk).exists()


@pytest.mark.django_db
class TestParametresDePlanification:
    def test_valeurs_par_defaut_enregistrees(self, client_param):
        payload = _payload_parametres_general()
        payload["max_auditeurs_groupe_defaut"] = "42"

        reponse = client_param.post(reverse("parametrage:parametres_defaut_update"), payload)

        assert "Valeurs par défaut enregistrées." in _messages(reponse)
        assert ParametreGeneral.get().max_auditeurs_groupe_defaut == 42

    def test_valeurs_par_defaut_invalides_signalees(self, client_param):
        reponse = client_param.post(
            reverse("parametrage:parametres_defaut_update"),
            {"max_auditeurs_groupe_defaut": "beaucoup"},
        )

        assert any(message.startswith("Erreur :") for message in _messages(reponse))

    def test_valeurs_par_defaut_puis_retour_sur_la_formation(self, client_param, formation):
        payload = _payload_parametres_general()
        payload["formation_id"] = str(formation.pk)

        reponse = client_param.post(reverse("parametrage:parametres_defaut_update"), payload)

        assert reponse.status_code == 302
        assert f"formation={formation.pk}" in reponse["Location"]

    def test_parametres_de_formation_invalides_signales(self, client_param, formation, parametres):
        reponse = client_param.post(
            reverse("parametrage:parametres_formation_update"),
            {"formation_id": str(formation.pk), "max_auditeurs_groupe_defaut": "beaucoup"},
        )

        assert _messages(reponse), "un formulaire de paramètres invalide doit être signalé"

    def test_formation_invalide_signalee(self, client_param):
        reponse = client_param.post(
            reverse("parametrage:parametres_formation_update"), {"formation_id": "pas-un-entier"}
        )

        assert "Formation invalide." in _messages(reponse)


@pytest.mark.django_db
class TestAssociationDeModule:
    def test_mode_de_ciblage_invalide_refuse(self, client_param, specialite_generale):
        reponse = client_param.post(
            reverse("parametrage:module_associer"),
            {"association_mode": "au_hasard", "module": "", "type_formation": ""},
        )

        assert any("type de ciblage invalide" in message for message in _messages(reponse))

    def test_ciblage_mixte_niveaux_et_historique_refuse(self, client_param, specialite_generale):
        reponse = client_param.post(
            reverse("parametrage:module_associer"),
            {"association_mode": "grades_historiques", "niveaux_cibles": ["1"], "module": "", "type_formation": ""},
        )

        assert any("choisissez un ciblage" in message for message in _messages(reponse))

    def test_refus_du_service_pour_une_association_par_niveaux(self, client_param, monkeypatch, specialite_generale):
        from apps.parametrage.services import ModuleParametrageService

        _refus_service(monkeypatch, ModuleParametrageService, "associer_niveaux", "niveau déjà associé")
        type_formation = TypeFormation.objects.create(code="NIV", libelle="Niveaux")
        from apps.referentiels.models import Module

        module = Module.objects.create(titre="Module niveaux", specialite=specialite_generale)

        reponse = client_param.post(
            reverse("parametrage:module_associer"),
            {
                "association_mode": "niveaux",
                "module": module.pk,
                "type_formation": type_formation.pk,
                "volume_horaire_defaut": 20,
            },
        )

        assert any("niveau déjà associé" in message for message in _messages(reponse))
