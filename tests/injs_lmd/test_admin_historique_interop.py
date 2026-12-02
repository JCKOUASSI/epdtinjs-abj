"""L'administration consulte l'historique interop sans le réécrire."""

import datetime

import pytest
from django.contrib.admin.models import LogEntry
from django.urls import reverse

from apps.groupes.models import Groupe
from apps.injs_lmd.models import InstantaneAttendusSeance, SeancePublicationRegistry, SyncOutboxEvent
from apps.injs_lmd.services.sync_presences import publier_seance
from apps.seances.models import Seance


@pytest.fixture
def historique_interop(formation, module_referentiel):
    groupe = Groupe.objects.create(formation=formation, nom="HISTORIQUE-ADMIN-FICTIF")
    seance = Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        date=datetime.date(2099, 1, 5),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    registre, evenement = publier_seance(seance)
    instantane = registre.instantanes_attendus.get()
    return {
        "seancepublicationregistry": (SeancePublicationRegistry, registre),
        "syncoutboxevent": (SyncOutboxEvent, evenement),
        "instantaneattendusseance": (InstantaneAttendusSeance, instantane),
    }


@pytest.mark.django_db
@pytest.mark.parametrize("nom", ["seancepublicationregistry", "syncoutboxevent", "instantaneattendusseance"])
def test_consultation_mais_pas_de_modification_directe(admin_client, historique_interop, nom):
    model, objet = historique_interop[nom]
    change = reverse(f"admin:injs_lmd_{nom}_change", args=[objet.pk])
    consultation = admin_client.get(change)
    assert consultation.status_code == 200
    assert consultation.context["has_view_permission"]
    assert not consultation.context["has_change_permission"]
    assert not consultation.context["has_delete_permission"]
    assert admin_client.post(change, {"_save": "Enregistrer"}).status_code == 403
    assert admin_client.post(reverse(f"admin:injs_lmd_{nom}_add"), {}).status_code == 403
    assert (
        admin_client.post(reverse(f"admin:injs_lmd_{nom}_delete", args=[objet.pk]), {"post": "yes"}).status_code == 403
    )
    assert model.objects.filter(pk=objet.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("nom", ["seancepublicationregistry", "syncoutboxevent", "instantaneattendusseance"])
def test_suppression_admin_en_lot_nefface_pas_historique(admin_client, historique_interop, nom):
    model, objet = historique_interop[nom]
    avant = LogEntry.objects.count()
    admin_client.post(
        reverse(f"admin:injs_lmd_{nom}_changelist"),
        {"action": "delete_selected", "_selected_action": [str(objet.pk)], "post": "yes"},
    )
    assert model.objects.filter(pk=objet.pk).exists()
    assert LogEntry.objects.count() == avant
