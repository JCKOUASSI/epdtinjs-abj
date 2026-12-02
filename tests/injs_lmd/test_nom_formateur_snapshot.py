"""Conservation des noms de formateurs et atomicité des créations fictives."""

from __future__ import annotations

import datetime

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse

from apps.formations.models import FormationModule
from apps.groupes.models import Groupe
from apps.injs_lmd.models import SeancePublicationRegistry, SyncOutboxEvent
from apps.injs_lmd.services import sync_presences
from apps.seances.models import PlanningAuditLog, Seance

NOM = "É" * 150
PRENOM = "P" * 150
NOM_COMPLET = NOM + " " + PRENOM


@pytest.fixture
def groupe_et_module(formation, module_referentiel):
    FormationModule.objects.create(formation=formation, module=module_referentiel, volume_horaire=8)
    groupe = Groupe.objects.create(formation=formation, nom="Groupe noms fictifs")
    return groupe, module_referentiel


def _seance(groupe, module, jour, nom, prenom):
    return Seance.objects.create(
        groupe=groupe,
        module=module,
        date=datetime.date(2099, 1, jour),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
        formateur_nom=nom,
        formateur_prenom=prenom,
    )


def _donnees_formulaire(module, *, nom, prenom):
    return {
        "module": str(module.pk),
        "date": "2099-01-05",
        "heure_debut": "08:00",
        "heure_fin": "10:00",
        "formateur_nom": nom,
        "formateur_prenom": prenom,
    }


@pytest.mark.django_db
@pytest.mark.parametrize("action", ["synchroniser", "publier", "groupe"])
def test_service_conserve_nom_complet_aux_limites_des_champs(groupe_et_module, action):
    groupe, module = groupe_et_module
    premiere = _seance(groupe, module, 5, "Valide", "Nom")
    longue = _seance(groupe, module, 12, NOM, PRENOM)

    if action == "synchroniser":
        sync_presences.synchroniser_snapshot_registre(longue)
        assert SyncOutboxEvent.objects.count() == 0
        assert SeancePublicationRegistry.objects.count() == 1
    elif action == "publier":
        sync_presences.publier_seance(longue)
        assert SyncOutboxEvent.objects.count() == 1
        assert SeancePublicationRegistry.objects.count() == 1
    else:
        sync_presences.publier_planning_groupe(groupe)
        assert SyncOutboxEvent.objects.count() == 2
        assert SeancePublicationRegistry.objects.count() == 2

    registre = SeancePublicationRegistry.objects.get(seance=longue)
    assert registre.snapshot_formateur_nom == NOM_COMPLET
    assert len(registre.snapshot_formateur_nom) == 301
    if action != "synchroniser":
        payload = registre.evenements_sync.get().payload
        assert (payload["enseignant"]["nom"], payload["enseignant"]["prenom"]) == (NOM, PRENOM)
    premiere.refresh_from_db()
    longue.refresh_from_db()
    assert premiere.formateur_nom == "Valide"
    assert (longue.formateur_nom, longue.formateur_prenom) == (NOM, PRENOM)


@pytest.mark.django_db
@pytest.mark.parametrize("route", ["seance", "groupe"])
def test_publication_api_conserve_nom_complet(groupe_et_module, client, settings, route):
    groupe, module = groupe_et_module
    _seance(groupe, module, 5, "Valide", "Nom")
    longue = _seance(groupe, module, 12, NOM, PRENOM)
    settings.SYGET_INTEROP_API_TOKEN = "jeton-noms-fictifs"
    path = (
        f"/api/interop/seances/syget/{longue.pk}/publier/"
        if route == "seance"
        else f"/api/interop/groupes/{groupe.pk}/publier/"
    )
    response = client.post(path, HTTP_AUTHORIZATION="Bearer jeton-noms-fictifs")
    assert response.status_code == 200
    assert SeancePublicationRegistry.objects.get(seance=longue).snapshot_formateur_nom == NOM_COMPLET
    assert SyncOutboxEvent.objects.count() == (1 if route == "seance" else 2)


@pytest.mark.django_db
@pytest.mark.parametrize("route", ["seance", "groupe"])
def test_publication_interface_conserve_nom_complet(groupe_et_module, admin_client, route):
    groupe, module = groupe_et_module
    _seance(groupe, module, 5, "Valide", "Nom")
    longue = _seance(groupe, module, 12, NOM, PRENOM)
    path = (
        reverse("injs_lmd:publier_seance_ui", args=[longue.pk])
        if route == "seance"
        else reverse("injs_lmd:publier_groupe_ui", args=[groupe.pk])
    )
    response = admin_client.post(path)
    assert response.status_code == 302
    assert any("publié" in str(message) for message in get_messages(response.wsgi_request))
    assert SeancePublicationRegistry.objects.get(seance=longue).snapshot_formateur_nom == NOM_COMPLET
    assert SyncOutboxEvent.objects.count() == (1 if route == "seance" else 2)


@pytest.mark.django_db
def test_creation_interface_conserve_nom_complet(groupe_et_module, admin_client):
    groupe, module = groupe_et_module
    response = admin_client.post(
        reverse("seances:create", args=[groupe.pk]),
        _donnees_formulaire(module, nom=NOM, prenom=PRENOM),
    )
    assert response.status_code == 302
    assert any("Séance ajoutée" in str(message) for message in get_messages(response.wsgi_request))
    seance = Seance.objects.get(groupe=groupe)
    registre = SeancePublicationRegistry.objects.get(seance=seance)
    assert registre.snapshot_formateur_nom == NOM_COMPLET
    assert not SyncOutboxEvent.objects.exists()
    assert PlanningAuditLog.objects.filter(groupe=groupe, seance=seance, action="CREATE").count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("point_de_panne", ["synchronisation", "audit"])
def test_echec_synchronisation_ou_audit_annule_creation(groupe_et_module, admin_client, monkeypatch, point_de_panne):
    from apps.seances import views

    groupe, module = groupe_et_module

    def echouer(*_args, **_kwargs):
        raise RuntimeError("panne fictive de création")

    if point_de_panne == "synchronisation":
        monkeypatch.setattr(sync_presences, "synchroniser_snapshot_registre", echouer)
    else:
        monkeypatch.setattr(views, "_log_planning_action", echouer)
    with pytest.raises(RuntimeError, match="panne fictive"):
        admin_client.post(
            reverse("seances:create", args=[groupe.pk]),
            _donnees_formulaire(module, nom="Nom", prenom="Prénom"),
        )
    assert not Seance.objects.filter(groupe=groupe).exists()
    assert not SeancePublicationRegistry.objects.exists() and not SyncOutboxEvent.objects.exists()
    assert not PlanningAuditLog.objects.filter(groupe=groupe).exists()


@pytest.mark.django_db
def test_modification_interface_conserve_nom_complet_et_emet_une_version(groupe_et_module, admin_client):
    groupe, module = groupe_et_module
    seance = _seance(groupe, module, 5, "Valide", "Nom")
    registre, publication = sync_presences.publier_seance(seance)
    response = admin_client.post(
        reverse("seances:update", args=[seance.pk]),
        _donnees_formulaire(module, nom=NOM, prenom=PRENOM),
    )
    assert response.status_code == 302
    assert any("Séance mise à jour" in str(message) for message in get_messages(response.wsgi_request))
    seance.refresh_from_db()
    registre.refresh_from_db()
    assert (seance.formateur_nom, seance.formateur_prenom) == (NOM, PRENOM)
    assert registre.snapshot_formateur_nom == NOM_COMPLET
    assert registre.version == 2 and registre.evenements_sync.count() == 2
    evenement = registre.evenements_sync.exclude(pk=publication.pk).get()
    assert (evenement.payload["enseignant"]["nom"], evenement.payload["enseignant"]["prenom"]) == (NOM, PRENOM)
    assert PlanningAuditLog.objects.filter(groupe=groupe, seance=seance, action="UPDATE").count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("route", ["seance_api", "groupe_api", "seance_ui", "groupe_ui"])
def test_nom_depassant_capacite_snapshot_refuse_sans_publication_partielle(
    groupe_et_module, client, admin_client, settings, monkeypatch, route
):
    groupe, module = groupe_et_module
    _seance(groupe, module, 5, "Valide", "Nom")
    longue = _seance(groupe, module, 12, "N" * 100, "P" * 60)
    # Simule une colonne plus étroite ou des données historiques invalides,
    # sans dépendre de l'absence de contraintes de longueur de SQLite.
    monkeypatch.setattr(SeancePublicationRegistry._meta.get_field("snapshot_formateur_nom"), "max_length", 160)
    if route.endswith("_api"):
        settings.SYGET_INTEROP_API_TOKEN = "jeton-noms-fictifs"
        path = (
            f"/api/interop/seances/syget/{longue.pk}/publier/"
            if route == "seance_api"
            else f"/api/interop/groupes/{groupe.pk}/publier/"
        )
        response = client.post(path, HTTP_AUTHORIZATION="Bearer jeton-noms-fictifs")
        assert response.status_code == 400
        assert "Nom complet du formateur trop long" in response.json()["detail"]
    else:
        path = (
            reverse("injs_lmd:publier_seance_ui", args=[longue.pk])
            if route == "seance_ui"
            else reverse("injs_lmd:publier_groupe_ui", args=[groupe.pk])
        )
        response = admin_client.post(path)
        assert response.status_code == 302
        assert any(
            "Nom complet du formateur trop long" in str(message) for message in get_messages(response.wsgi_request)
        )
    # Dans le cas d'un groupe, même la première séance n'est pas publiée.
    assert not SeancePublicationRegistry.objects.exists() and not SyncOutboxEvent.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("route", ["create", "update"])
def test_nom_depassant_capacite_snapshot_annule_creation_ou_modification_ui(
    groupe_et_module, admin_client, monkeypatch, route
):
    groupe, module = groupe_et_module
    seance = registre = None
    if route == "update":
        seance = _seance(groupe, module, 5, "Valide", "Nom")
        registre, _ = sync_presences.publier_seance(seance)
        path = reverse("seances:update", args=[seance.pk])
    else:
        path = reverse("seances:create", args=[groupe.pk])
    monkeypatch.setattr(SeancePublicationRegistry._meta.get_field("snapshot_formateur_nom"), "max_length", 160)
    response = admin_client.post(path, _donnees_formulaire(module, nom="N" * 100, prenom="P" * 60))
    assert response.status_code == 302
    assert any("Nom complet du formateur trop long" in str(message) for message in get_messages(response.wsgi_request))
    assert not PlanningAuditLog.objects.filter(groupe=groupe).exists()
    if route == "update":
        seance.refresh_from_db()
        registre.refresh_from_db()
        assert (seance.formateur_nom, seance.formateur_prenom) == ("Valide", "Nom")
        assert registre.snapshot_formateur_nom == "Valide Nom"
        assert registre.version == 1 and registre.evenements_sync.count() == 1
    else:
        assert not Seance.objects.filter(groupe=groupe).exists()
        assert not SeancePublicationRegistry.objects.exists() and not SyncOutboxEvent.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("publiee", [False, True])
def test_echec_audit_annule_suppression_ou_annulation(groupe_et_module, admin_client, monkeypatch, publiee):
    from apps.seances import views

    groupe, module = groupe_et_module
    seance = _seance(groupe, module, 5, "Valide", "Nom")
    if publiee:
        registre, evenement = sync_presences.publier_seance(seance)
    else:
        registre = sync_presences.synchroniser_snapshot_registre(seance)
        evenement = None

    def echouer(*_args, **_kwargs):
        raise RuntimeError("panne fictive d'audit")

    monkeypatch.setattr(views, "_log_planning_action", echouer)
    with pytest.raises(RuntimeError, match="panne fictive"):
        admin_client.post(reverse("seances:delete", args=[seance.pk]))
    assert Seance.objects.filter(pk=seance.pk).exists()
    registre.refresh_from_db()
    assert registre.seance_id == seance.pk
    assert registre.statut == ("PUBLIEE" if publiee else "BROUILLON")
    assert registre.version == 1
    assert list(registre.evenements_sync.values_list("pk", flat=True)) == ([evenement.pk] if evenement else [])
    assert not PlanningAuditLog.objects.filter(groupe=groupe).exists()
