"""Collisions historiques fictives : ne pas remplacer les traces ni accepter une fausse émission.

Les événements contradictoires sont insérés directement pour construire ces cas.
Ces tests ne prouvent pas qu'ils sont atteignables par les services normaux.
"""

from __future__ import annotations

import datetime
import json

import pytest
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.groupes.models import Groupe
from apps.injs_lmd.models import NotificationPointageEnQuarantaine, SeancePublicationRegistry, SyncOutboxEvent
from apps.injs_lmd.services import sync_presences
from apps.injs_lmd.services.sync_presences import (
    CallbackEnQuarantaine,
    LectureInteropConflit,
    SeanceVerrouilleeError,
    annuler_ou_supprimer_seance,
    depublier_seance,
    enregistrer_modification_seance,
    notifier_etat_pointage_depuis_presences_qr,
    publier_seance,
    synchroniser_snapshot_registre,
    verifier_seance_modifiable,
)
from apps.seances.models import Seance


@pytest.fixture
def seance_fictive(formation, module_referentiel):
    groupe = Groupe.objects.create(formation=formation, nom="COLLISION-GROUPE-FICTIF")
    seance = Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        date=datetime.date(2099, 1, 5),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    return seance, synchroniser_snapshot_registre(seance)


@pytest.fixture
def acces(settings):
    settings.SYGET_INTEROP_API_TOKEN = "jeton-collision-fictif"
    return {"HTTP_AUTHORIZATION": "Bearer jeton-collision-fictif"}


def _collision(registre, event_type, *, proprietaire=None):
    cle = f"syget:{registre.seance_uuid}:v{registre.version + 1}:{event_type}"
    return SyncOutboxEvent.objects.create(
        registre=proprietaire or registre,
        event_type="SEANCE_MODIFIEE",
        seance_version=registre.version + 1,
        idempotency_key=cle,
        payload={"historique_fictif": ["a conserver"]},
    )


def _etat(registre):
    """Comparer toutes les données avant/après, hors seule nouvelle quarantaine."""
    valeurs = SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get()
    valeurs.pop("quarantaine_pointage_at")
    valeurs.pop("updated_at")
    return valeurs


def _poster(client, registre, acces):
    return client.post(
        f"/api/interop/seances/{registre.seance_uuid}/notifier-pointage/",
        data=json.dumps({"etat_pointage": "CLOTUREE", "nb_pointages": 5}),
        content_type="application/json",
        **acces,
    )


@pytest.mark.django_db
@pytest.mark.parametrize("proprietaire", ["meme_registre", "autre_registre"])
@pytest.mark.parametrize("ancien_type", ["SEANCE_MODIFIEE", "SEANCE_CLOTUREE"])
def test_collision_de_cloture_conserve_toutes_les_traces_et_protege_la_seance(
    seance_fictive, client, acces, proprietaire, ancien_type
):
    seance, _ = seance_fictive
    registre, _ = publier_seance(seance)
    autre = (
        SeancePublicationRegistry.objects.create(formation=registre.formation)
        if proprietaire == "autre_registre"
        else registre
    )
    collision = _collision(registre, "SEANCE_CLOTUREE", proprietaire=autre)
    SyncOutboxEvent.objects.filter(pk=collision.pk).update(event_type=ancien_type)
    avant_registre = _etat(registre)
    avant_seance = Seance.objects.filter(pk=seance.pk).values().get()
    avant_photos = list(registre.instantanes_attendus.order_by("pk").values())
    avant_evenements = list(SyncOutboxEvent.objects.order_by("pk").values())

    reponse = _poster(client, registre, acces)
    assert reponse.status_code == 409
    assert reponse.json()["mise_en_quarantaine"] is True
    assert reponse.json()["resume_enregistre"] is True
    registre.refresh_from_db()
    assert registre.est_en_quarantaine and registre.est_verrouillee_par_pointage
    assert _etat(registre) == avant_registre
    assert Seance.objects.filter(pk=seance.pk).values().get() == avant_seance
    assert list(registre.instantanes_attendus.order_by("pk").values()) == avant_photos
    assert list(SyncOutboxEvent.objects.order_by("pk").values()) == avant_evenements
    signal = registre.notifications_pointage_quarantaine.get()
    assert (signal.etat_pointage, signal.nb_pointages) == ("CLOTUREE", 5)
    # Un événement de clôture rattaché au registre est déjà détecté en amont.
    assert signal.motif == (
        "CLOTURE_SANS_ETAT"
        if proprietaire == "meme_registre" and ancien_type == "SEANCE_CLOTUREE"
        else "CLE_OUTBOX_DEJA_UTILISEE"
    )
    # Un événement futur sur le même registre constitue aussi une incohérence
    # du courant. Les deux indicateurs peuvent alors coexister sur un signal.
    barriere = sync_presences.premiere_barriere_quarantaine_outbox()
    assert signal.historique_outbox_incoherent_observe is (proprietaire == "meme_registre")
    assert barriere.suspension_globale_historique_outbox is (proprietaire == "meme_registre")
    assert barriere.suspension_globale_collision_cle is (signal.motif == "CLE_OUTBOX_DEJA_UTILISEE")
    with pytest.raises(SeanceVerrouilleeError):
        verifier_seance_modifiable(registre, confirmer_seance_proche=True)
    assert _poster(client, registre, acces).status_code == 409
    assert registre.notifications_pointage_quarantaine.count() == 1
    assert list(SyncOutboxEvent.objects.order_by("pk").values()) == avant_evenements


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["publier", "modifier", "depublier", "annuler"])
def test_transition_refuse_une_cle_future_deja_utilisee_et_annule_toute_sa_transaction(seance_fictive, operation):
    seance, registre = seance_fictive
    if operation != "publier":
        registre, _ = publier_seance(seance)
    autre = SeancePublicationRegistry.objects.create(formation=registre.formation)
    types = {
        "publier": "SEANCE_PUBLIEE",
        "modifier": "SEANCE_MODIFIEE",
        "depublier": "SEANCE_DEPUBLIEE",
        "annuler": "SEANCE_ANNULEE",
    }
    if operation == "publier":
        # La première publication utilise la version courante, pas version + 1.
        autre_evenement = SyncOutboxEvent.objects.create(
            registre=autre,
            event_type="SEANCE_MODIFIEE",
            seance_version=registre.version,
            idempotency_key=f"syget:{registre.seance_uuid}:v{registre.version}:SEANCE_PUBLIEE",
            payload={"historique_fictif": "a conserver"},
        )
    else:
        autre_evenement = _collision(registre, types[operation], proprietaire=autre)
    avant_registre = SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get()
    avant_seance = Seance.objects.filter(pk=seance.pk).values().get()
    avant_photos = list(registre.instantanes_attendus.order_by("pk").values())
    avant_evenements = list(SyncOutboxEvent.objects.order_by("pk").values())

    with pytest.raises(LectureInteropConflit), transaction.atomic():
        if operation == "publier":
            publier_seance(seance)
        elif operation == "modifier":
            seance.salle_nom = "Changement fictif annulé"
            seance.save(update_fields=["salle_nom"])
            enregistrer_modification_seance(seance, confirmer_seance_proche=True)
        elif operation == "depublier":
            depublier_seance(registre, confirmer_seance_proche=True)
        else:
            annuler_ou_supprimer_seance(seance, confirmer_seance_proche=True)

    assert SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get() == avant_registre
    assert Seance.objects.filter(pk=seance.pk).values().get() == avant_seance
    assert list(registre.instantanes_attendus.order_by("pk").values()) == avant_photos
    assert list(SyncOutboxEvent.objects.order_by("pk").values()) == avant_evenements
    assert SyncOutboxEvent.objects.filter(pk=autre_evenement.pk).exists()
    assert not registre.notifications_pointage_quarantaine.exists()  # aucune notification n'a été reçue ici


@pytest.mark.django_db
def test_un_rejeu_public_de_publication_reste_possible_sans_reemettre(seance_fictive):
    seance, _ = seance_fictive
    registre, evenement = publier_seance(seance)
    photos = list(registre.instantanes_attendus.order_by("pk").values())
    evenements = list(SyncOutboxEvent.objects.order_by("pk").values())
    rejoue, meme_evenement = publier_seance(seance)
    assert rejoue.pk == registre.pk and meme_evenement.pk == evenement.pk
    assert list(registre.instantanes_attendus.order_by("pk").values()) == photos
    assert list(SyncOutboxEvent.objects.order_by("pk").values()) == evenements


@pytest.mark.django_db
def test_emission_interne_refuse_meme_un_evenement_apparemment_identique(seance_fictive):
    seance, _ = seance_fictive
    registre, evenement = publier_seance(seance)
    payload = sync_presences.construire_payload_synchronisation(registre, event_type="SEANCE_PUBLIEE")
    assert payload == evenement.payload
    avant_registre = SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get()
    avant_evenements = list(SyncOutboxEvent.objects.order_by("pk").values())
    with pytest.raises(LectureInteropConflit), transaction.atomic():
        sync_presences._emettre_evenement_outbox(registre, "SEANCE_PUBLIEE")
    assert SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get() == avant_registre
    assert list(SyncOutboxEvent.objects.order_by("pk").values()) == avant_evenements


@pytest.mark.django_db
def test_rollback_englobant_annule_la_quarantaine_et_non_les_traces_preexistantes(seance_fictive):
    seance, _ = seance_fictive
    registre, _ = publier_seance(seance)
    autre = SeancePublicationRegistry.objects.create(formation=registre.formation)
    _collision(registre, "SEANCE_CLOTUREE", proprietaire=autre)
    avant_registre = SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get()
    avant_photos = list(registre.instantanes_attendus.order_by("pk").values())
    avant_evenements = list(SyncOutboxEvent.objects.order_by("pk").values())
    with pytest.raises(RuntimeError, match="rollback fictif"):
        with transaction.atomic():
            resultat = notifier_etat_pointage_depuis_presences_qr(
                str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=5
            )
            assert isinstance(resultat, CallbackEnQuarantaine)
            raise RuntimeError("rollback fictif")
    assert SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get() == avant_registre
    assert list(registre.instantanes_attendus.order_by("pk").values()) == avant_photos
    assert list(SyncOutboxEvent.objects.order_by("pk").values()) == avant_evenements
    assert not registre.notifications_pointage_quarantaine.exists()


@pytest.mark.django_db
def test_api_publication_signale_le_conflit_sans_annoncer_une_quarantaine(seance_fictive, client, acces):
    seance, registre = seance_fictive
    autre = SeancePublicationRegistry.objects.create(formation=registre.formation)
    SyncOutboxEvent.objects.create(
        registre=autre,
        event_type="SEANCE_MODIFIEE",
        idempotency_key=f"syget:{registre.seance_uuid}:v{registre.version}:SEANCE_PUBLIEE",
        payload={"secret_fictif": "ne pas exposer"},
    )
    avant = SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get()
    reponse = client.post(f"/api/interop/seances/syget/{seance.pk}/publier/", **acces)
    assert reponse.status_code == 409
    assert reponse.json()["seance_uuid"] == str(registre.seance_uuid)
    assert "ne pas exposer" not in reponse.content.decode()
    assert SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get() == avant
    assert not registre.notifications_pointage_quarantaine.exists()


@pytest.mark.django_db
def test_panne_de_notification_apres_collision_annule_protection_et_transition(seance_fictive, monkeypatch):
    seance, _ = seance_fictive
    registre, _ = publier_seance(seance)
    autre = SeancePublicationRegistry.objects.create(formation=registre.formation)
    _collision(registre, "SEANCE_CLOTUREE", proprietaire=autre)
    avant_registre = SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get()
    avant_photos = list(registre.instantanes_attendus.order_by("pk").values())
    avant_evenements = list(SyncOutboxEvent.objects.order_by("pk").values())

    def echouer(*_args, **_kwargs):
        raise RuntimeError("panne fictive d'écriture du signal")

    monkeypatch.setattr(sync_presences.NotificationPointageEnQuarantaine.objects, "get_or_create", echouer)
    with pytest.raises(RuntimeError, match="panne fictive"):
        notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=5)
    assert SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get() == avant_registre
    assert list(registre.instantanes_attendus.order_by("pk").values()) == avant_photos
    assert list(SyncOutboxEvent.objects.order_by("pk").values()) == avant_evenements
    assert not registre.notifications_pointage_quarantaine.exists()


@pytest.mark.django_db
def test_collision_etrangere_plus_ancienne_suspend_pull_et_acquittement_des_le_premier_evenement(
    seance_fictive, client, acces
):
    """Une collision rattachée ailleurs doit bloquer même avant la publication de la cible.

    Une écriture directe crée l'anomalie ; le test ne prouve pas son origine
    en exploitation. Le premier ID est une frontière, pas forcément l'événement
    associé à l'UUID de la séance cible dans la barrière.
    """
    seance, registre = seance_fictive
    autre = SeancePublicationRegistry.objects.create(formation=registre.formation)
    collision = _collision(registre, "SEANCE_CLOTUREE", proprietaire=autre)
    registre, publication = publier_seance(seance)
    assert collision.pk < publication.pk
    assert _poster(client, registre, acces).status_code == 409
    registre.refresh_from_db()
    assert registre.est_en_quarantaine
    avant = list(SyncOutboxEvent.objects.order_by("pk").values())
    barriere = {
        "evenement_id": collision.pk,
        "seance_uuid": str(registre.seance_uuid),
        "suspension_globale_collision_cle": True,
    }
    for query in ("", "?non_consommes=1", f"?apres={collision.pk}"):
        reponse = client.get("/api/interop/evenements/" + query, **acces)
        assert reponse.status_code == 409 and "evenements" not in reponse.json()
        assert reponse.json()["barriere_quarantaine"] == barriere
        assert "collision de clé" in reponse.json()["detail"]
    for evenement in (collision, publication):
        reponse = client.post(f"/api/interop/evenements/{evenement.pk}/acquitter/", **acces)
        assert reponse.status_code == 409 and reponse.json()["barriere_quarantaine"] == barriere
    assert list(SyncOutboxEvent.objects.order_by("pk").values()) == avant


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_collision_suspend_push_meme_pour_un_evenement_anterieur_deja_livre(seance_fictive, settings, client, acces):
    seance, registre = seance_fictive
    autre = SeancePublicationRegistry.objects.create(formation=registre.formation)
    premier = SyncOutboxEvent.objects.create(
        registre=autre,
        event_type="SEANCE_PUBLIEE",
        idempotency_key="evenement-avant-collision-fictif",
        payload={"donnee": "fictive"},
        statut_livraison="DELIVERED",
    )
    collision = _collision(registre, "SEANCE_CLOTUREE", proprietaire=autre)
    registre, publication = publier_seance(seance)
    assert premier.pk < collision.pk < publication.pk
    assert _poster(client, registre, acces).status_code == 409
    avant = list(SyncOutboxEvent.objects.order_by("pk").values())
    barriere = {
        "evenement_id": premier.pk,
        "seance_uuid": str(registre.seance_uuid),
        "suspension_globale_collision_cle": True,
    }
    settings.PRESENCES_QR_WEBHOOK_SECRET = "secret-collision-fictif"
    transmissions = []

    def transport(_url, body, _headers):
        transmissions.append(body)
        return 202, ""

    bilan = sync_presences.livrer_evenements_outbox_vers_presences_qr(
        webhook_url="https://example.invalid/collision", transport=transport
    )
    assert bilan["suspendue_par_quarantaine"] is True
    assert bilan["barriere_quarantaine"] == barriere
    assert (bilan["processed"], bilan["delivered"], bilan["failed"]) == (0, 0, 0)
    assert transmissions == []
    assert list(SyncOutboxEvent.objects.order_by("pk").values()) == avant
    # Même sans URL, la suspension reste visible sans requérir de secret ni muter les lignes.
    settings.PRESENCES_QR_WEBHOOK_URL = ""
    settings.PRESENCES_QR_WEBHOOK_SECRET = ""
    response = client.post("/api/interop/outbox/livrer/", **acces)
    assert response.status_code == 409 and response.json()["barriere_quarantaine"] == barriere
    assert list(SyncOutboxEvent.objects.order_by("pk").values()) == avant


@pytest.mark.django_db
def test_tableau_de_bord_explique_la_suspension_globale_sans_identifier_le_premier_evenement_comme_la_cause(
    seance_fictive, admin_client
):
    seance, registre = seance_fictive
    autre = SeancePublicationRegistry.objects.create(formation=registre.formation)
    collision = _collision(registre, "SEANCE_CLOTUREE", proprietaire=autre)
    registre, _ = publier_seance(seance)
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=5)
    response = admin_client.get(reverse("injs_lmd:sync_dashboard"))
    assert response.status_code == 200
    contenu = response.content.decode()
    assert "suspension globale" in contenu.lower()
    assert f"#{collision.pk}" in contenu and str(registre.seance_uuid) in contenu
    relance = admin_client.post(reverse("injs_lmd:relancer_outbox_ui"), follow=True)
    assert relance.status_code == 200
    assert "suspension globale" in relance.content.decode().lower()
    assert "frontière" in relance.content.decode()


@pytest.mark.django_db
def test_motif_de_collision_sans_date_continue_a_suspendre_toute_loutbox(seance_fictive, client, acces):
    seance, registre = seance_fictive
    autre = SeancePublicationRegistry.objects.create(formation=registre.formation)
    collision = _collision(registre, "SEANCE_CLOTUREE", proprietaire=autre)
    registre, _ = publier_seance(seance)
    assert _poster(client, registre, acces).status_code == 409
    # Anomalie fictive construite directement : ne pas réinventer la date.
    SeancePublicationRegistry.objects.filter(pk=registre.pk).update(quarantaine_pointage_at=None)
    reponse = client.get("/api/interop/evenements/", **acces)
    assert reponse.status_code == 409
    assert reponse.json()["barriere_quarantaine"] == {
        "evenement_id": collision.pk,
        "seance_uuid": str(registre.seance_uuid),
        "suspension_globale_collision_cle": True,
    }
    registre.refresh_from_db()
    assert registre.est_en_quarantaine and registre.quarantaine_pointage_at is None
    assert _poster(client, registre, acces).status_code == 409
    registre.refresh_from_db()
    assert registre.quarantaine_pointage_at is None
    assert registre.notifications_pointage_quarantaine.get().motif == "CLE_OUTBOX_DEJA_UTILISEE"


@pytest.mark.django_db
def test_modification_directe_du_motif_peut_perdre_la_suspension_globale(seance_fictive, client, acces):
    """Limite : le motif conservé en base n'est pas un journal inviolable."""
    seance, registre = seance_fictive
    autre = SeancePublicationRegistry.objects.create(formation=registre.formation)
    collision = _collision(registre, "SEANCE_CLOTUREE", proprietaire=autre)
    registre, publication = publier_seance(seance)
    assert _poster(client, registre, acces).status_code == 409
    assert client.get("/api/interop/evenements/", **acces).status_code == 409
    # Écriture artificielle hors des services et de l'admin en lecture seule.
    registre.notifications_pointage_quarantaine.update(motif="MOTIF_ALTERE_FICTIF")
    reponse = client.get("/api/interop/evenements/", **acces)
    assert reponse.status_code == 200
    assert [event["id"] for event in reponse.json()["evenements"]] == [collision.pk]
    assert reponse.json()["barriere_quarantaine"] == {
        "evenement_id": publication.pk,
        "seance_uuid": str(registre.seance_uuid),
    }


@pytest.mark.django_db
def test_collision_sans_evenement_visible_bloque_une_ligne_visible_plus_tard(formation):
    """Même une notification orpheline est prise en compte ; une lecture reste ponctuelle."""
    cible = SeancePublicationRegistry.objects.create(formation=formation)
    autre = SeancePublicationRegistry.objects.create(formation=formation)
    NotificationPointageEnQuarantaine.objects.create(
        registre=cible, etat_pointage="CLOTUREE", nb_pointages=2, motif="CLE_OUTBOX_DEJA_UTILISEE"
    )
    assert sync_presences.premiere_barriere_quarantaine_outbox() is None  # pas d'ID frontière
    evt = SyncOutboxEvent.objects.create(
        registre=autre, event_type="SEANCE_PUBLIEE", idempotency_key="evenement-futur-fictif", payload={}
    )
    with CaptureQueriesContext(connection) as requetes:
        barriere = sync_presences.premiere_barriere_quarantaine_outbox()
    assert len(requetes) == 1 and requetes[0]["sql"].lstrip().upper().startswith("SELECT ")
    assert barriere.as_dict() == {
        "evenement_id": evt.pk,
        "seance_uuid": str(cible.seance_uuid),
        "suspension_globale_collision_cle": True,
    }


@pytest.mark.django_db
@pytest.mark.parametrize("etat_initial,nombre_initial", [("OUVERTE_EN_COURS", 0), ("AUCUN", 2)])
def test_collision_apres_premier_pointage_preserve_sa_photo_et_son_etat(
    seance_fictive, client, acces, etat_initial, nombre_initial
):
    seance, _ = seance_fictive
    registre, _ = publier_seance(seance)
    notifier_etat_pointage_depuis_presences_qr(
        str(registre.seance_uuid), etat_pointage=etat_initial, nb_pointages=nombre_initial
    )
    registre.refresh_from_db()
    assert registre.instantanes_attendus.filter(motif="DEBUT_POINTAGE").count() == 1
    autre = SeancePublicationRegistry.objects.create(formation=registre.formation)
    _collision(registre, "SEANCE_CLOTUREE", proprietaire=autre)
    avant = _etat(registre)
    photos = list(registre.instantanes_attendus.order_by("pk").values())
    evenements = list(SyncOutboxEvent.objects.order_by("pk").values())

    reponse = _poster(client, registre, acces)
    assert reponse.status_code == 409 and reponse.json()["resume_enregistre"] is True
    registre.refresh_from_db()
    assert registre.est_en_quarantaine and _etat(registre) == avant
    assert list(registre.instantanes_attendus.order_by("pk").values()) == photos
    assert list(SyncOutboxEvent.objects.order_by("pk").values()) == evenements
    assert registre.notifications_pointage_quarantaine.get().motif == "CLE_OUTBOX_DEJA_UTILISEE"
