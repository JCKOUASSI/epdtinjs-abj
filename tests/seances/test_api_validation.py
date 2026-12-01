"""Tests validation API PATCH séances."""

import datetime
import json

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse


@pytest.fixture
def api_client(db):
    User.objects.create_superuser("apiuser", "api@example.com", "testpass123")
    client = Client()
    client.login(username="apiuser", password="testpass123")
    return client


@pytest.mark.django_db
def test_api_seance_patch_rejette_champ_inconnu(api_client, type_formation):
    from apps.formations.models import Formation
    from apps.groupes.models import Groupe
    from apps.referentiels.models import Module, Specialite
    from apps.seances.models import Seance

    spec = Specialite.objects.create(code="API-UNK", libelle="Unk")
    mod = Module.objects.create(titre="M unk", specialite=spec, actif=True)
    formation = Formation.objects.create(
        type_formation=type_formation,
        intitule="F unk",
        date_debut=datetime.date(2026, 1, 1),
        date_fin=datetime.date(2026, 12, 31),
    )
    groupe = Groupe.objects.create(formation=formation, nom="G", max_auditeurs=20)
    seance = Seance.objects.create(
        groupe=groupe,
        module=mod,
        date=datetime.date(2026, 2, 1),
        heure_debut=datetime.time(8, 0),
        heure_fin=datetime.time(12, 0),
        duree_minutes=240,
    )
    url = reverse("api_seance_detail", kwargs={"pk": seance.pk})
    response = api_client.patch(
        url,
        data=json.dumps({"foo": "bar"}),
        content_type="application/json",
    )
    assert response.status_code == 400
    assert "non autorisé" in json.loads(response.content)["detail"]


@pytest.mark.django_db
def test_api_seance_patch_rejette_jour_ferie(api_client, type_formation):
    from apps.formations.models import Formation
    from apps.groupes.models import Groupe
    from apps.parametrage.models import JourFerie
    from apps.referentiels.models import Module, Specialite
    from apps.seances.models import Seance

    JourFerie.objects.create(date=datetime.date(2026, 5, 1), libelle="Fête", actif=True)
    spec = Specialite.objects.create(code="API-FER", libelle="Férié")
    mod = Module.objects.create(titre="M férié", specialite=spec, actif=True)
    formation = Formation.objects.create(
        type_formation=type_formation,
        intitule="F férié",
        date_debut=datetime.date(2026, 1, 1),
        date_fin=datetime.date(2026, 12, 31),
    )
    groupe = Groupe.objects.create(formation=formation, nom="G", max_auditeurs=20)
    seance = Seance.objects.create(
        groupe=groupe,
        module=mod,
        date=datetime.date(2026, 2, 1),
        heure_debut=datetime.time(8, 0),
        heure_fin=datetime.time(12, 0),
        duree_minutes=240,
    )
    url = reverse("api_seance_detail", kwargs={"pk": seance.pk})
    response = api_client.patch(
        url,
        data=json.dumps({"date": "2026-05-01"}),
        content_type="application/json",
    )
    assert response.status_code == 400
    assert "férié" in json.loads(response.content)["detail"].lower()


def _contexte_seance(type_formation, *, nom_salle=""):
    """Crée formation, groupe, module et séance pour les tests de validation PATCH."""
    from apps.formations.models import Formation
    from apps.groupes.models import Groupe
    from apps.referentiels.models import Module, Specialite
    from apps.seances.models import Seance

    spec = Specialite.objects.create(code=f"API-{nom_salle or 'BASE'}", libelle="Validation")
    mod = Module.objects.create(titre=f"M {nom_salle or 'base'}", specialite=spec, actif=True)
    formation = Formation.objects.create(
        type_formation=type_formation,
        intitule=f"F {nom_salle or 'base'}",
        date_debut=datetime.date(2026, 1, 1),
        date_fin=datetime.date(2026, 12, 31),
    )
    groupe = Groupe.objects.create(formation=formation, nom="G", max_auditeurs=20)
    seance = Seance.objects.create(
        groupe=groupe,
        module=mod,
        date=datetime.date(2026, 2, 1),
        heure_debut=datetime.time(8, 0),
        heure_fin=datetime.time(12, 0),
        duree_minutes=240,
        salle_nom=nom_salle,
    )
    return formation, groupe, seance


@pytest.mark.django_db
def test_api_seance_patch_rejette_plage_horaire_inversee(api_client, type_formation):
    """Une heure de fin antérieure ou égale au début est refusée."""
    _, _, seance = _contexte_seance(type_formation)
    url = reverse("api_seance_detail", kwargs={"pk": seance.pk})
    response = api_client.patch(
        url,
        data=json.dumps({"heure_fin": "07:00"}),
        content_type="application/json",
    )
    assert response.status_code == 400
    assert "postérieure" in json.loads(response.content)["detail"]


@pytest.mark.django_db
def test_api_seance_patch_rejette_salle_inconnue(api_client, type_formation):
    """Une salle absente du référentiel de paramétrage est refusée."""
    _, _, seance = _contexte_seance(type_formation)
    url = reverse("api_seance_detail", kwargs={"pk": seance.pk})
    response = api_client.patch(
        url,
        data=json.dumps({"salle_nom": "SALLE-FANTOME"}),
        content_type="application/json",
    )
    assert response.status_code == 400
    assert "inconnue" in json.loads(response.content)["detail"].lower()


@pytest.mark.django_db
def test_api_seance_patch_rejette_capacite_insuffisante(api_client, type_formation):
    """Une salle trop petite pour l'effectif du groupe est refusée."""
    from apps.auditeurs.models import Auditeur
    from apps.groupes.models import GroupeAuditeur
    from apps.parametrage.models import Batiment, Salle, Site

    _, groupe, seance = _contexte_seance(type_formation, nom_salle="SALLE-PETITE")
    site = Site.objects.create(nom="SITE-VALID")
    batiment = Batiment.objects.create(site=site, nom="BAT-VALID")
    Salle.objects.filter(nom="SALLE-PETITE").delete()
    Salle.objects.create(batiment=batiment, nom="SALLE-PETITE", capacite_max=2)
    for index in range(5):
        auditeur = Auditeur.objects.create(matricule=f"CAP-{index}", nom="KONE", prenom="Awa", grade="A3")
        GroupeAuditeur.objects.create(groupe=groupe, auditeur=auditeur)

    url = reverse("api_seance_detail", kwargs={"pk": seance.pk})
    response = api_client.patch(
        url,
        data=json.dumps({"salle_nom": "SALLE-PETITE"}),
        content_type="application/json",
    )
    assert response.status_code == 400
    assert "capacité insuffisante" in json.loads(response.content)["detail"].lower()


@pytest.mark.django_db
def test_api_seance_patch_rejette_salle_deja_occupee(api_client, type_formation):
    """Un créneau déjà occupé dans la même salle est refusé."""
    from apps.parametrage.models import Batiment, Salle, Site
    from apps.seances.models import Seance

    _, groupe, seance = _contexte_seance(type_formation, nom_salle="SALLE-DOUBLE")
    site = Site.objects.create(nom="SITE-OCC")
    batiment = Batiment.objects.create(site=site, nom="BAT-OCC")
    Salle.objects.filter(nom="SALLE-DOUBLE").delete()
    Salle.objects.create(batiment=batiment, nom="SALLE-DOUBLE", capacite_max=30)
    Seance.objects.create(
        groupe=groupe,
        module=seance.module,
        date=datetime.date(2026, 2, 1),
        heure_debut=datetime.time(9, 0),
        heure_fin=datetime.time(11, 0),
        duree_minutes=120,
        salle_nom="SALLE-DOUBLE",
    )

    url = reverse("api_seance_detail", kwargs={"pk": seance.pk})
    response = api_client.patch(
        url,
        data=json.dumps({"salle_nom": "SALLE-DOUBLE"}),
        content_type="application/json",
    )
    assert response.status_code == 400
    assert "déjà occupée" in json.loads(response.content)["detail"].lower()


@pytest.mark.django_db
def test_api_seance_patch_rejette_site_indisponible(api_client, type_formation):
    """Une date hors des périodes de disponibilité du site est refusée."""
    from apps.parametrage.models import Batiment, PeriodeDisponibiliteSite, Salle, Site

    _, _, seance = _contexte_seance(type_formation, nom_salle="SALLE-SITE")
    site = Site.objects.create(nom="SITE-FERME")
    batiment = Batiment.objects.create(site=site, nom="BAT-FERME")
    Salle.objects.filter(nom="SALLE-SITE").delete()
    Salle.objects.create(batiment=batiment, nom="SALLE-SITE", capacite_max=30)
    PeriodeDisponibiliteSite.objects.create(
        site=site, date_debut=datetime.date(2026, 3, 1), date_fin=datetime.date(2026, 3, 31)
    )

    url = reverse("api_seance_detail", kwargs={"pk": seance.pk})
    response = api_client.patch(
        url,
        data=json.dumps({"date": "2026-02-03", "salle_nom": "SALLE-SITE"}),
        content_type="application/json",
    )
    assert response.status_code == 400
    assert "n'est pas disponible" in json.loads(response.content)["detail"]
