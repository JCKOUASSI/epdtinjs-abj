"""Conservation de l'historique interop lors des suppressions de parents.

Politique prudente : tant qu'un registre référence le parent, sa suppression est
refusée, même après annulation. Aucune annulation implicite n'est fabriquée.
"""

import datetime

import pytest
from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models.deletion import ProtectedError
from django.test import Client
from django.urls import reverse

from apps.formations.models import Formation, FormationModule
from apps.formations.repositories import FormationRepository
from apps.groupes.models import Groupe
from apps.groupes.repositories import ConfigGroupeRepository, GroupeRepository, JourCoursRepository
from apps.groupes.services import GroupeService
from apps.injs_lmd.models import SeancePublicationRegistry, SyncOutboxEvent
from apps.injs_lmd.services.sync_presences import (
    annuler_ou_supprimer_seance,
    publier_seance,
    synchroniser_snapshot_registre,
)
from apps.seances.models import Seance

REFUS = (PermissionDenied, ProtectedError, ValidationError)


@pytest.fixture
def seance_publiee(formation, module_referentiel):
    groupe = Groupe.objects.create(formation=formation, nom="PARENT-FICTIF")
    seance = Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        date=datetime.date(2099, 1, 5),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    registre, evenement = publier_seance(seance)
    return formation, groupe, seance, registre, evenement


@pytest.fixture
def super_client(db):
    utilisateur = get_user_model().objects.create_superuser("parent_interop", "parent@example.test", "test-password")
    client = Client()
    client.force_login(utilisateur)
    return client, utilisateur


def _service_groupes():
    return GroupeService(GroupeRepository(), ConfigGroupeRepository(), JourCoursRepository())


def _verifier_historique(groupe, seance, registre, evenement):
    assert Groupe.objects.filter(pk=groupe.pk).exists()
    assert Seance.objects.filter(pk=seance.pk).exists()
    assert SeancePublicationRegistry.objects.filter(pk=registre.pk, statut="PUBLIEE", seance_id=seance.pk).exists()
    assert SyncOutboxEvent.objects.filter(pk=evenement.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("parent", ["groupe", "formation"])
@pytest.mark.parametrize("par_query", [False, True])
def test_suppression_parent_refusee_tant_qu_une_seance_est_publiee(seance_publiee, parent, par_query):
    formation, groupe, seance, registre, evenement = seance_publiee
    objet = groupe if parent == "groupe" else formation
    with pytest.raises(REFUS):
        with transaction.atomic():
            if par_query:
                type(objet).objects.filter(pk=objet.pk).delete()
            else:
                objet.delete()
    assert Formation.objects.filter(pk=formation.pk).exists()
    _verifier_historique(groupe, seance, registre, evenement)


@pytest.mark.django_db
@pytest.mark.parametrize("parent", ["groupe", "formation"])
def test_historique_annule_sans_seance_protege_ses_parents(seance_publiee, parent):
    formation, groupe, seance, registre, evenement = seance_publiee
    mode, annulation = annuler_ou_supprimer_seance(seance, motif="test fictif")
    assert mode == "ANNULEE_PUBLIEE" and annulation is not None
    objet = groupe if parent == "groupe" else formation
    with pytest.raises(REFUS):
        with transaction.atomic():
            objet.delete()
    registre.refresh_from_db()
    assert registre.seance_id is None and registre.statut == "ANNULEE"
    assert SyncOutboxEvent.objects.filter(pk__in=[evenement.pk, annulation.pk]).count() == 2
    assert Groupe.objects.filter(pk=groupe.pk).exists()


@pytest.mark.django_db
def test_groupe_mutualise_est_protege_meme_sans_seance_propre(seance_publiee):
    formation, groupe, seance, registre, evenement = seance_publiee
    mutualise = Groupe.objects.create(formation=formation, nom="GROUPE-MUTUALISE")
    registre.groupes_mutualises.add(mutualise)
    with pytest.raises(REFUS):
        with transaction.atomic():
            mutualise.delete()
    assert Groupe.objects.filter(pk=mutualise.pk).exists()
    assert registre.groupes_mutualises.filter(pk=mutualise.pk).exists()
    _verifier_historique(groupe, seance, registre, evenement)


@pytest.mark.django_db
def test_groupe_protege_si_registre_lie_par_seance_mais_sans_groupe_principal(seance_publiee):
    _, groupe, seance, registre, evenement = seance_publiee
    registre.groupe_principal = None
    registre.save(update_fields=["groupe_principal"])
    with pytest.raises(REFUS):
        with transaction.atomic():
            groupe.delete()
    _verifier_historique(groupe, seance, registre, evenement)


@pytest.mark.django_db
def test_brouillon_avec_registre_est_aussi_conserve(seance_publiee):
    _, groupe, seance, registre, _ = seance_publiee
    registre.delete()  # montage fictif : aucun historique n'est conservé pour ce brouillon
    registre = synchroniser_snapshot_registre(seance)
    with pytest.raises(REFUS):
        with transaction.atomic():
            groupe.delete()
    assert Seance.objects.filter(pk=seance.pk).exists()
    assert SeancePublicationRegistry.objects.filter(pk=registre.pk, statut="BROUILLON").exists()


@pytest.mark.django_db
def test_suppression_lot_ne_supprime_aucun_groupe_si_un_est_protege(seance_publiee):
    formation, groupe, seance, registre, evenement = seance_publiee
    autre = Groupe.objects.create(formation=formation, nom="AUTRE-GROUPE")
    with pytest.raises(REFUS):
        with transaction.atomic():
            Groupe.objects.filter(pk__in=[autre.pk, groupe.pk]).delete()
    assert Groupe.objects.filter(pk=autre.pk).exists()
    _verifier_historique(groupe, seance, registre, evenement)


@pytest.mark.django_db
def test_repository_formation_ne_supprime_pas_le_programme_si_historique_protege(seance_publiee):
    formation, groupe, seance, registre, evenement = seance_publiee
    fm = FormationModule.objects.create(formation=formation, module=seance.module, volume_horaire=8)
    with pytest.raises(REFUS):
        FormationRepository().delete(formation.pk)
    assert FormationModule.objects.filter(pk=fm.pk).exists()
    assert Formation.objects.filter(pk=formation.pk).exists()
    _verifier_historique(groupe, seance, registre, evenement)


@pytest.mark.django_db
def test_reset_ne_supprime_aucun_groupe_si_un_est_protege(seance_publiee):
    formation, groupe, seance, registre, evenement = seance_publiee
    autre = Groupe.objects.create(formation=formation, nom="AUTRE-GROUPE")
    with pytest.raises(REFUS):
        _service_groupes().generer_automatiquement_par_grade(formation.pk, reset=True)
    assert Groupe.objects.filter(pk=autre.pk).exists()
    _verifier_historique(groupe, seance, registre, evenement)


@pytest.mark.django_db
@pytest.mark.parametrize("route", ["groupe", "formation", "reset"])
def test_vues_informent_du_refus_et_conservent_tout(seance_publiee, super_client, route):
    formation, groupe, seance, registre, evenement = seance_publiee
    client, _ = super_client
    if route == "groupe":
        url = reverse("groupes:groupe_delete", kwargs={"groupe_pk": groupe.pk})
    elif route == "formation":
        FormationModule.objects.create(formation=formation, module=seance.module, volume_horaire=8)
        url = reverse("formations:delete", kwargs={"pk": formation.pk})
    else:
        url = reverse("groupes:auto_generate", kwargs={"formation_pk": formation.pk})
    response = client.post(url)
    assert response.status_code == 302
    assert any("registre" in str(message).lower() for message in response.wsgi_request._messages)
    assert Formation.objects.filter(pk=formation.pk).exists()
    _verifier_historique(groupe, seance, registre, evenement)


@pytest.mark.django_db
def test_admin_lot_groupe_mutualise_refuse_sans_journal_de_suppression(seance_publiee, super_client):
    formation, groupe, seance, registre, evenement = seance_publiee
    client, utilisateur = super_client
    mutualise = Groupe.objects.create(formation=formation, nom="GROUPE-MUTUALISE-ADMIN")
    registre.groupes_mutualises.add(mutualise)
    response = client.post(
        reverse("admin:groupes_groupe_changelist"),
        {"action": "delete_selected", "_selected_action": [str(mutualise.pk)], "post": "yes"},
    )
    assert response.status_code in {200, 403}
    assert Groupe.objects.filter(pk=mutualise.pk).exists()
    assert registre.groupes_mutualises.filter(pk=mutualise.pk).exists()
    assert not LogEntry.objects.filter(user=utilisateur, object_id=str(mutualise.pk)).exists()
    _verifier_historique(groupe, seance, registre, evenement)


@pytest.mark.django_db
@pytest.mark.parametrize("par_query", [False, True])
def test_suppression_directe_seance_enregistree_refusee(seance_publiee, par_query):
    _, groupe, seance, registre, evenement = seance_publiee
    with pytest.raises(REFUS):
        with transaction.atomic():
            if par_query:
                Seance.objects.filter(pk=seance.pk).delete()
            else:
                seance.delete()
    _verifier_historique(groupe, seance, registre, evenement)


@pytest.mark.django_db
def test_suppression_directe_d_un_brouillon_enregistre_refusee(seance_publiee):
    _, _, seance, registre, _ = seance_publiee
    registre.delete()
    registre = synchroniser_snapshot_registre(seance)
    with pytest.raises(REFUS):
        with transaction.atomic():
            seance.delete()
    assert Seance.objects.filter(pk=seance.pk).exists()
    assert SeancePublicationRegistry.objects.filter(pk=registre.pk, statut="BROUILLON").exists()
