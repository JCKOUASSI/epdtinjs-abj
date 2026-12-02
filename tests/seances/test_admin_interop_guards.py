"""L'administration ne doit pas contourner le cycle de vie interop."""

import datetime

import pytest
from django.contrib.admin.models import DELETION, LogEntry
from django.urls import reverse

from apps.groupes.models import Groupe
from apps.injs_lmd.models import SeancePublicationRegistry
from apps.injs_lmd.services import sync_presences
from apps.seances.models import Seance


@pytest.fixture
def seance_admin(formation, module_referentiel):
    groupe = Groupe.objects.create(formation=formation, nom="ADMIN-GARDE")
    return Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        date=datetime.date(2099, 1, 5),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
        formateur_nom="Initial",
    )


def _post_changement(client, seance, nom="Modifié"):
    return client.post(
        reverse("admin:seances_seance_change", args=[seance.pk]),
        {
            "groupe": seance.groupe_id,
            "module": seance.module_id,
            "date": "2099-01-05",
            "heure_debut": "08:00:00",
            "heure_fin": "10:00:00",
            "duree_minutes": "120",
            "formateur_nom": nom,
            "_save": "Enregistrer",
        },
    )


@pytest.mark.django_db
@pytest.mark.parametrize("etat", ["AUCUN", "DEJA_POINTEE", "CLOTUREE"])
def test_admin_refuse_changement_d_une_seance_avec_registre(admin_client, seance_admin, etat):
    registre, _ = sync_presences.publier_seance(seance_admin)
    registre.etat_pointage = etat
    registre.save(update_fields=["etat_pointage"])

    response = _post_changement(admin_client, seance_admin)

    assert response.status_code == 403
    seance_admin.refresh_from_db()
    registre.refresh_from_db()
    assert seance_admin.formateur_nom == "Initial"
    assert registre.version == 1 and registre.evenements_sync.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("publiee", [False, True])
def test_admin_montre_en_lecture_seule_les_seances_avec_registre(admin_client, seance_admin, publiee):
    if publiee:
        sync_presences.publier_seance(seance_admin)
    else:
        sync_presences.synchroniser_snapshot_registre(seance_admin)

    response = admin_client.get(reverse("admin:seances_seance_change", args=[seance_admin.pk]))

    assert response.status_code == 200
    assert response.context["has_view_permission"]
    assert not response.context["has_change_permission"]
    assert not response.context["has_delete_permission"]
    assert b'name="_save"' not in response.content


@pytest.mark.django_db
def test_admin_laisse_modifier_une_seance_sans_registre(admin_client, seance_admin):
    response = _post_changement(admin_client, seance_admin)

    assert response.status_code == 302
    seance_admin.refresh_from_db()
    assert seance_admin.formateur_nom == "Modifié"
    assert not SeancePublicationRegistry.objects.filter(seance_id=seance_admin.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("en_lot", [False, True])
def test_admin_laisse_supprimer_une_seance_sans_registre(admin_client, seance_admin, en_lot):
    if en_lot:
        response = admin_client.post(
            reverse("admin:seances_seance_changelist"),
            {"action": "delete_selected", "_selected_action": [str(seance_admin.pk)], "post": "yes"},
        )
    else:
        response = admin_client.post(reverse("admin:seances_seance_delete", args=[seance_admin.pk]), {"post": "yes"})

    assert response.status_code == 302
    assert not Seance.objects.filter(pk=seance_admin.pk).exists()
    assert LogEntry.objects.filter(action_flag=DELETION, object_id=str(seance_admin.pk)).exists()


@pytest.mark.django_db
def test_admin_refuse_suppression_d_une_seance_publiee(admin_client, seance_admin):
    registre, _ = sync_presences.publier_seance(seance_admin)
    response = admin_client.post(reverse("admin:seances_seance_delete", args=[seance_admin.pk]), {"post": "yes"})

    assert response.status_code == 403
    assert Seance.objects.filter(pk=seance_admin.pk).exists()
    registre.refresh_from_db()
    assert registre.statut == "PUBLIEE" and registre.evenements_sync.count() == 1


@pytest.mark.django_db
def test_admin_refuse_suppression_en_lot_mixte_sans_faux_journal(admin_client, seance_admin):
    autre = Seance.objects.create(
        groupe=seance_admin.groupe,
        module=seance_admin.module,
        date=seance_admin.date,
        heure_debut=datetime.time(13),
        heure_fin=datetime.time(14),
        duree_minutes=60,
    )
    registre, _ = sync_presences.publier_seance(seance_admin)
    before = LogEntry.objects.filter(action_flag=DELETION).count()
    response = admin_client.post(
        reverse("admin:seances_seance_changelist"),
        {"action": "delete_selected", "_selected_action": [str(seance_admin.pk), str(autre.pk)], "post": "yes"},
    )

    assert response.status_code == 403
    assert Seance.objects.filter(pk__in=[seance_admin.pk, autre.pk]).count() == 2
    registre.refresh_from_db()
    assert registre.statut == "PUBLIEE" and registre.evenements_sync.count() == 1
    assert LogEntry.objects.filter(action_flag=DELETION).count() == before
