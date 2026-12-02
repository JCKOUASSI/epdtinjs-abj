"""L'affectation RUP doit respecter le cycle de vie et être atomique."""

import datetime

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.test import Client
from django.urls import reverse

from apps.formations.models import AffectationFormateurGroupe, FormationModule
from apps.formations.views import _appliquer_formateur_aux_seances
from apps.groupes.models import Groupe
from apps.injs_lmd.models import InstantaneAttendusSeance, SeancePublicationRegistry, SyncOutboxEvent
from apps.injs_lmd.services import sync_presences
from apps.injs_lmd.services.sync_presences import publier_seance, synchroniser_snapshot_registre
from apps.seances.models import Seance


@pytest.fixture
def seance_publiee(formation, module_referentiel):
    groupe = Groupe.objects.create(formation=formation, nom="RUP-INTEROP-FICTIF")
    seance = Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        date=datetime.date(2099, 1, 5),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
        formateur_nom="Initial",
    )
    registre, _ = publier_seance(seance)
    return seance, registre


@pytest.mark.django_db
@pytest.mark.parametrize("etat", ["OUVERTE_EN_COURS", "DEJA_POINTEE", "CLOTUREE"])
def test_affectation_ne_modifie_pas_une_seance_protegee(seance_publiee, formateur_general_planning, etat):
    seance, registre = seance_publiee
    registre.etat_pointage = etat
    registre.nb_pointages_signales = int(etat == "DEJA_POINTEE")
    registre.save(update_fields=["etat_pointage", "nb_pointages_signales"])

    with pytest.raises(ValidationError):
        _appliquer_formateur_aux_seances(seance.groupe_id, seance.module_id, formateur_general_planning)

    seance.refresh_from_db()
    registre.refresh_from_db()
    assert seance.formateur_nom == "Initial"
    assert registre.version == 1 and registre.evenements_sync.count() == 1


@pytest.mark.django_db
def test_affectation_publiee_emet_un_evenement_et_actualise_le_snapshot(seance_publiee, formateur_general_planning):
    seance, registre = seance_publiee
    nb = _appliquer_formateur_aux_seances(seance.groupe_id, seance.module_id, formateur_general_planning)

    seance.refresh_from_db()
    registre.refresh_from_db()
    evenement = registre.evenements_sync.get(event_type=SyncOutboxEvent.EventType.SEANCE_MODIFIEE)
    assert nb == 1
    assert seance.formateur_referentiel_id == formateur_general_planning.pk
    assert registre.version == 2 and registre.snapshot_formateur_id == formateur_general_planning.pk
    assert evenement.seance_version == 2
    assert evenement.payload["enseignant"]["syget_formateur_id"] == formateur_general_planning.pk
    assert evenement.payload["enseignant"]["nom"] == formateur_general_planning.nom

    # Refaire exactement la même affectation ne doit pas émettre une v3.
    _appliquer_formateur_aux_seances(seance.groupe_id, seance.module_id, formateur_general_planning)
    registre.refresh_from_db()
    assert registre.version == 2 and registre.evenements_sync.count() == 2


@pytest.mark.django_db
def test_affectation_non_enregistree_preserve_le_parcours_historique(seance_publiee, formateur_general_planning):
    seance, registre = seance_publiee
    registre.delete()
    assert _appliquer_formateur_aux_seances(seance.groupe_id, seance.module_id, formateur_general_planning) == 1
    seance.refresh_from_db()
    assert seance.formateur_referentiel_id == formateur_general_planning.pk
    assert not SeancePublicationRegistry.objects.filter(seance=seance).exists()


@pytest.mark.django_db
def test_affectation_brouillon_actualise_le_snapshot_sans_evenement(seance_publiee, formateur_general_planning):
    seance, registre = seance_publiee
    registre.delete()
    registre = synchroniser_snapshot_registre(seance)
    _appliquer_formateur_aux_seances(seance.groupe_id, seance.module_id, formateur_general_planning)
    registre.refresh_from_db()
    assert registre.version == 1 and registre.statut == "BROUILLON"
    assert registre.snapshot_formateur_id == formateur_general_planning.pk
    assert not registre.evenements_sync.exists()


@pytest.mark.django_db
def test_lot_avec_seance_pointee_ne_modifie_aucune_seance(seance_publiee, formateur_general_planning):
    seance, registre = seance_publiee
    autre = Seance.objects.create(
        groupe=seance.groupe,
        module=seance.module,
        date=datetime.date(2099, 1, 6),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
        formateur_nom="Autre initial",
    )
    registre_autre, _ = publier_seance(autre)
    registre_autre.etat_pointage = "DEJA_POINTEE"
    registre_autre.nb_pointages_signales = 1
    registre_autre.save(update_fields=["etat_pointage", "nb_pointages_signales"])

    with pytest.raises(ValidationError):
        _appliquer_formateur_aux_seances(seance.groupe_id, seance.module_id, formateur_general_planning)

    seance.refresh_from_db()
    autre.refresh_from_db()
    registre.refresh_from_db()
    assert (seance.formateur_nom, autre.formateur_nom) == ("Initial", "Autre initial")
    assert registre.version == 1 and registre.evenements_sync.count() == 1


@pytest.mark.django_db
def test_erreur_emission_annule_la_modification_de_seance(seance_publiee, formateur_general_planning, monkeypatch):
    seance, registre = seance_publiee

    def erreur(*args, **kwargs):
        raise RuntimeError("erreur fictive d'émission")

    monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", erreur)
    with pytest.raises(RuntimeError, match="erreur fictive"):
        _appliquer_formateur_aux_seances(seance.groupe_id, seance.module_id, formateur_general_planning)
    seance.refresh_from_db()
    registre.refresh_from_db()
    assert seance.formateur_nom == "Initial" and registre.version == 1
    assert registre.evenements_sync.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("retirer", [False, True])
def test_vue_rup_annule_aussi_l_affectation_si_une_seance_est_pointee(
    seance_publiee, formateur_general_planning, retirer
):
    seance, registre = seance_publiee
    formation = seance.groupe.formation
    FormationModule.objects.create(formation=formation, module=seance.module, volume_horaire=8)
    affectation = AffectationFormateurGroupe.objects.create(
        groupe=seance.groupe, module=seance.module, formateur=formateur_general_planning
    )
    registre.etat_pointage = "DEJA_POINTEE"
    registre.nb_pointages_signales = 1
    registre.save(update_fields=["etat_pointage", "nb_pointages_signales"])
    client = Client()
    user = get_user_model().objects.create_superuser("rup_interop_test", "rup@example.test", "test-password")
    client.force_login(user)
    url = reverse(
        "formations:rup_affectation",
        kwargs={"formation_pk": formation.pk, "groupe_pk": seance.groupe_id, "module_pk": seance.module_id},
    )
    with transaction.atomic():
        response = client.post(url, {"formateur_id": "" if retirer else formateur_general_planning.pk})
    assert response.status_code == 302
    affectation.refresh_from_db()
    seance.refresh_from_db()
    registre.refresh_from_db()
    assert affectation.formateur_id == formateur_general_planning.pk
    assert seance.formateur_nom == "Initial"
    assert registre.version == 1 and registre.evenements_sync.count() == 1
    assert any("pointage" in str(message).lower() for message in response.wsgi_request._messages)


@pytest.mark.django_db
def test_vue_rup_refuse_photo_orpheline_sans_modifier_affectation(seance_publiee, formateur_general_planning):
    seance, registre = seance_publiee
    formation = seance.groupe.formation
    FormationModule.objects.create(formation=formation, module=seance.module, volume_horaire=8)
    InstantaneAttendusSeance.objects.create(
        registre=registre, version_seance=registre.version, motif="DEBUT_POINTAGE", attendus_json=[], effectif=0
    )
    user = get_user_model().objects.create_superuser("rup_conflit", "rup-conflit@example.test", "test-password")
    client = Client()
    client.force_login(user)
    url = reverse(
        "formations:rup_affectation",
        kwargs={"formation_pk": formation.pk, "groupe_pk": seance.groupe_id, "module_pk": seance.module_id},
    )
    response = client.post(url, {"formateur_id": formateur_general_planning.pk})
    assert response.status_code == 302
    assert any("historique des attendus" in str(message).lower() for message in response.wsgi_request._messages)
    assert not AffectationFormateurGroupe.objects.filter(groupe=seance.groupe, module=seance.module).exists()
    seance.refresh_from_db()
    registre.refresh_from_db()
    assert seance.formateur_nom == "Initial"
    assert registre.version == 1 and registre.evenements_sync.count() == 1


@pytest.mark.django_db
def test_vue_rup_notifie_affectation_puis_retrait(seance_publiee, formateur_general_planning):
    seance, registre = seance_publiee
    formation = seance.groupe.formation
    FormationModule.objects.create(formation=formation, module=seance.module, volume_horaire=8)
    user = get_user_model().objects.create_superuser("rup_interop_ok", "rup-ok@example.test", "test-password")
    client = Client()
    client.force_login(user)
    url = reverse(
        "formations:rup_affectation",
        kwargs={"formation_pk": formation.pk, "groupe_pk": seance.groupe_id, "module_pk": seance.module_id},
    )
    assert client.post(url, {"formateur_id": formateur_general_planning.pk}).status_code == 302
    assert AffectationFormateurGroupe.objects.get(
        groupe_id=seance.groupe_id, module_id=seance.module_id
    ).formateur_id == (formateur_general_planning.pk)
    registre.refresh_from_db()
    premier = registre.evenements_sync.get(seance_version=2)
    assert premier.event_type == "SEANCE_MODIFIEE"
    assert premier.payload["enseignant"]["syget_formateur_id"] == formateur_general_planning.pk

    assert client.post(url, {"formateur_id": ""}).status_code == 302
    assert not AffectationFormateurGroupe.objects.filter(
        groupe_id=seance.groupe_id, module_id=seance.module_id
    ).exists()
    registre.refresh_from_db()
    seance.refresh_from_db()
    second = registre.evenements_sync.get(seance_version=3)
    assert second.event_type == "SEANCE_MODIFIEE" and second.payload["enseignant"]["syget_formateur_id"] is None
    assert seance.formateur_referentiel_id is None and seance.formateur_nom == ""


@pytest.mark.django_db
def test_affectation_proche_du_debut_est_refusee(seance_publiee, formateur_general_planning, monkeypatch):
    from django.utils import timezone

    seance, registre = seance_publiee
    date_test = timezone.make_aware(datetime.datetime(2099, 1, 5, 7, 55))
    monkeypatch.setattr(sync_presences.timezone, "localtime", lambda: date_test)
    with pytest.raises(ValidationError, match="imminente"):
        _appliquer_formateur_aux_seances(seance.groupe_id, seance.module_id, formateur_general_planning)
    seance.refresh_from_db()
    registre.refresh_from_db()
    assert seance.formateur_nom == "Initial" and registre.version == 1
