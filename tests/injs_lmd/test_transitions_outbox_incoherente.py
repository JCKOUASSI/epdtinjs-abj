"""Transitions sur historiques Outbox contradictoires construits fictivement.

Les anomalies sont insérées directement ou obtenues par suppression dans la
base de test : elles ne démontrent pas leur existence sur une instance réelle.
"""

from __future__ import annotations

import datetime
import json
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import transaction
from django.urls import reverse

from apps.injs_lmd.models import NotificationPointageEnQuarantaine, SeancePublicationRegistry, SyncOutboxEvent
from apps.injs_lmd.services import sync_presences
from apps.injs_lmd.services.sync_presences import (
    CallbackEnQuarantaine,
    HistoriquePublicationIncoherent,
    annuler_ou_supprimer_seance,
    depublier_seance,
    enregistrer_modification_seance,
    notifier_etat_pointage_depuis_presences_qr,
    preparer_regeneration_groupe,
    publier_seance,
    reprogrammer_seance_annulee,
    synchroniser_snapshot_registre,
)
from apps.seances.models import Seance
from tests.injs_lmd import test_rejeu_publication_outbox as ressources_rejeu
from tests.injs_lmd.test_rejeu_publication_outbox import _alterer_historique, _etat_local

# Réutiliser les fixtures réalistes de publication et d'accès aux API.
acces = ressources_rejeu.acces
publication_fictive = ressources_rejeu.publication_fictive
MOTIF = "HISTORIQUE_OUTBOX_INCOHERENT"


def _audit_signale(registre):
    sortie = StringIO()
    with pytest.raises(CommandError, match="incohérences interop"):
        call_command("auditer_historiques_interop", database="default", stdout=sortie)
    rapport = json.loads(sortie.getvalue())
    ligne = next(item for item in rapport["details"] if item["seance_uuid"] == str(registre.seance_uuid))
    assert "EVENEMENT_REJEU_PUBLICATION_INDISPONIBLE_OU_INCOHERENT" in ligne["anomalies"]


@pytest.mark.django_db
@pytest.mark.parametrize("anomalie", ["absent", "deux_types", "cle_ligne", "dernier_payload", "futur"])
@pytest.mark.parametrize(
    "operation", ["synchroniser", "modifier", "depublier_registre", "depublier_seance", "annuler", "regenerer"]
)
def test_transition_refuse_historique_actif_incoherent_et_garde_toutes_les_traces(
    publication_fictive, anomalie, operation
):
    seance, registre, evenement = publication_fictive
    _alterer_historique(registre, evenement, anomalie)
    avant = _etat_local()

    # La sauvegarde de séance et le service partagent la transaction de
    # l'appelant : la modification de séance doit elle aussi être annulée.
    with pytest.raises(HistoriquePublicationIncoherent), transaction.atomic():
        if operation == "synchroniser":
            synchroniser_snapshot_registre(seance)
        elif operation == "modifier":
            seance.salle_nom = "Modification fictive à annuler"
            seance.save(update_fields=["salle_nom"])
            enregistrer_modification_seance(seance, confirmer_seance_proche=True)
        elif operation == "depublier_registre":
            depublier_seance(registre, confirmer_seance_proche=True)
        elif operation == "depublier_seance":
            depublier_seance(seance, confirmer_seance_proche=True)
        elif operation == "annuler":
            annuler_ou_supprimer_seance(seance, confirmer_seance_proche=True)
        else:
            preparer_regeneration_groupe(seance.groupe_id)

    assert _etat_local() == avant
    assert not registre.notifications_pointage_quarantaine.exists()
    _audit_signale(registre)


@pytest.mark.django_db
@pytest.mark.parametrize("protegee", [False, True])
@pytest.mark.parametrize("etat,nombre", [("AUCUN", 0), ("OUVERTE_EN_COURS", 0), ("DEJA_POINTEE", 2), ("CLOTUREE", 5)])
@pytest.mark.parametrize("anomalie", ["absent", "deux_types", "cle_ligne", "dernier_payload", "futur"])
def test_callback_suspect_est_conserve_sans_transition_ni_remplacement_des_traces(
    publication_fictive, anomalie, etat, nombre, protegee, client, acces
):
    seance, registre, evenement = publication_fictive
    if protegee:
        notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="OUVERTE_EN_COURS")
    _alterer_historique(registre, evenement, anomalie)
    ancien_registre = SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get()
    ancienne_seance = Seance.objects.filter(pk=seance.pk).values().get()
    anciennes_photos = list(registre.instantanes_attendus.order_by("pk").values())
    anciens_evenements = list(SyncOutboxEvent.objects.order_by("pk").values())

    reponse = client.post(
        f"/api/interop/seances/{registre.seance_uuid}/notifier-pointage/",
        data=json.dumps({"etat_pointage": etat, "nb_pointages": nombre}),
        content_type="application/json",
        **acces,
    )

    assert reponse.status_code == 409
    assert reponse.json()["mise_en_quarantaine"] and reponse.json()["resume_enregistre"]
    registre.refresh_from_db()
    assert registre.est_en_quarantaine and registre.quarantaine_pointage_at is not None
    nouveau_registre = SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get()
    for champ in ("quarantaine_pointage_at", "updated_at"):
        nouveau_registre.pop(champ)
        ancien_registre.pop(champ)
    assert nouveau_registre == ancien_registre
    assert Seance.objects.filter(pk=seance.pk).values().get() == ancienne_seance
    assert list(registre.instantanes_attendus.order_by("pk").values()) == anciennes_photos
    assert list(SyncOutboxEvent.objects.order_by("pk").values()) == anciens_evenements
    signal = registre.notifications_pointage_quarantaine.get()
    assert (signal.etat_pointage, signal.nb_pointages, signal.motif) == (etat, nombre, MOTIF)
    _audit_signale(registre)

    # Sans identifiant distant, le même couple ne crée pas de second signal.
    assert (
        client.post(
            f"/api/interop/seances/{registre.seance_uuid}/notifier-pointage/",
            data=json.dumps({"etat_pointage": etat, "nb_pointages": nombre}),
            content_type="application/json",
            **acces,
        ).status_code
        == 409
    )
    assert registre.notifications_pointage_quarantaine.count() == 1
    assert list(SyncOutboxEvent.objects.order_by("pk").values()) == anciens_evenements


@pytest.mark.django_db
@pytest.mark.parametrize("incident", ["panne", "rollback"])
def test_panne_ou_rollback_ne_pretend_pas_conserver_une_quarantaine(publication_fictive, incident, monkeypatch):
    _seance, registre, evenement = publication_fictive
    _alterer_historique(registre, evenement, "absent")
    avant = _etat_local()
    if incident == "panne":

        def echouer(*_args, **_kwargs):
            raise RuntimeError("panne fictive")

        monkeypatch.setattr(NotificationPointageEnQuarantaine.objects, "get_or_create", echouer)
        with pytest.raises(RuntimeError, match="panne fictive"):
            notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
    else:
        with pytest.raises(RuntimeError, match="rollback fictif"), transaction.atomic():
            resultat = notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
            assert isinstance(resultat, CallbackEnQuarantaine)
            assert registre.notifications_pointage_quarantaine.get().motif == MOTIF
            raise RuntimeError("rollback fictif")
    assert _etat_local() == avant


@pytest.mark.django_db
def test_callback_incoherent_suspend_les_evenements_etrangers_des_le_premier_id(
    formation, module_referentiel, client, acces, admin_client
):
    from apps.groupes.models import Groupe

    autre = SeancePublicationRegistry.objects.create(formation=formation)
    premier = SyncOutboxEvent.objects.create(
        registre=autre,
        event_type="SEANCE_PUBLIEE",
        idempotency_key="autre-evenement-anterieur-fictif",
        payload={"autre": "fictif"},
    )
    groupe = Groupe.objects.create(formation=formation, nom="TEST-HISTORIQUE-OUTBOX")
    seance = Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        date=datetime.date(2099, 3, 5),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    registre, publication = publier_seance(seance)
    publication.delete()
    reponse = client.post(
        f"/api/interop/seances/{registre.seance_uuid}/notifier-pointage/",
        data=json.dumps({"etat_pointage": "AUCUN", "nb_pointages": 0}),
        content_type="application/json",
        **acces,
    )
    assert reponse.status_code == 409 and reponse.json()["mise_en_quarantaine"]
    attendu = {
        "evenement_id": premier.pk,
        "seance_uuid": str(registre.seance_uuid),
        "suspension_globale_historique_outbox": True,
    }
    page = client.get("/api/interop/evenements/", **acces)
    assert page.status_code == 409 and page.json()["barriere_quarantaine"] == attendu
    assert "evenements" not in page.json()
    acquittement = client.post(f"/api/interop/evenements/{premier.pk}/acquitter/", **acces)
    assert acquittement.status_code == 409 and acquittement.json()["barriere_quarantaine"] == attendu
    tableau = admin_client.get(reverse("injs_lmd:sync_dashboard"))
    assert tableau.status_code == 200
    assert "suspension globale" in tableau.content.decode().lower()
    assert "historique" in tableau.content.decode().lower()


@pytest.mark.django_db
@pytest.mark.parametrize("premier_motif", ["historique", "collision"])
def test_causes_globales_mixtes_renvoient_la_premiere_cause_sans_les_effacer(formation, premier_motif):
    registres = [SeancePublicationRegistry.objects.create(formation=formation) for _ in range(3)]
    event = SyncOutboxEvent.objects.create(
        registre=registres[2], event_type="SEANCE_PUBLIEE", idempotency_key="cause-mixte-fictive", payload={}
    )
    motifs = {
        "historique": MOTIF,
        "collision": NotificationPointageEnQuarantaine.MOTIF_COLLISION_CLE_OUTBOX,
    }
    second_motif = "collision" if premier_motif == "historique" else "historique"
    for registre, nom in zip(registres, (premier_motif, second_motif)):
        NotificationPointageEnQuarantaine.objects.create(
            registre=registre, etat_pointage="AUCUN", nb_pointages=0, motif=motifs[nom]
        )
    barriere = sync_presences.premiere_barriere_quarantaine_outbox()
    champ = (
        "suspension_globale_historique_outbox" if premier_motif == "historique" else "suspension_globale_collision_cle"
    )
    assert barriere.as_dict() == {"evenement_id": event.pk, "seance_uuid": str(registres[0].seance_uuid), champ: True}
    assert NotificationPointageEnQuarantaine.objects.count() == 2


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["republication", "modifier", "annuler", "regenerer", "callback"])
@pytest.mark.parametrize("anomalie", ["absent", "cle_ligne", "dernier_payload", "futur"])
def test_evenement_de_depublication_incoherent_ne_doit_pas_etre_masque(publication_fictive, operation, anomalie):
    seance, registre, _publication = publication_fictive
    depub = depublier_seance(registre, confirmer_seance_proche=True)
    registre.refresh_from_db()
    _alterer_historique(registre, depub, anomalie)
    avant = _etat_local()

    if operation == "callback":
        resultat = notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
        assert isinstance(resultat, CallbackEnQuarantaine)
        assert registre.notifications_pointage_quarantaine.get().motif == MOTIF
        # La quarantaine seule peut changer ; le reste reste photographié.
        apres = _etat_local()
        assert apres[0] == avant[0] and apres[2:4] == avant[2:4]
        assert apres[1][0]["version"] == avant[1][0]["version"]
        assert apres[1][0]["dernier_payload"] == avant[1][0]["dernier_payload"]
    else:
        with pytest.raises(HistoriquePublicationIncoherent), transaction.atomic():
            if operation == "republication":
                publier_seance(seance)
            elif operation == "modifier":
                seance.salle_nom = "Changement fictif à annuler"
                seance.save(update_fields=["salle_nom"])
                enregistrer_modification_seance(seance, confirmer_seance_proche=True)
            elif operation == "annuler":
                annuler_ou_supprimer_seance(seance, confirmer_seance_proche=True)
            else:
                preparer_regeneration_groupe(seance.groupe_id)
        assert _etat_local() == avant
        assert not registre.notifications_pointage_quarantaine.exists()

    registre.refresh_from_db()
    assert (registre.statut, registre.version) == ("DEPUBLIEE", 2)
    from apps.injs_lmd.management.commands.auditer_historiques_interop import _conflits

    assert "EVENEMENT_COURANT_INACTIF_INDISPONIBLE_OU_INCOHERENT" in _conflits(registre)


@pytest.mark.django_db
def test_callback_sur_seance_annulee_sans_evenement_courant_preserve_lhistorique(publication_fictive):
    seance, registre, _publication = publication_fictive
    _, annulation = annuler_ou_supprimer_seance(seance, confirmer_seance_proche=True)
    annulation.delete()
    registre.refresh_from_db()
    avant = _etat_local()
    resultat = notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
    assert isinstance(resultat, CallbackEnQuarantaine)
    registre.refresh_from_db()
    assert (registre.statut, registre.version, registre.dernier_payload) == (
        "ANNULEE",
        2,
        avant[1][0]["dernier_payload"],
    )
    assert registre.notifications_pointage_quarantaine.get().motif == MOTIF
    assert _etat_local()[2:4] == avant[2:4]
    from apps.injs_lmd.management.commands.auditer_historiques_interop import _conflits

    assert "EVENEMENT_COURANT_INACTIF_INDISPONIBLE_OU_INCOHERENT" in _conflits(registre)


@pytest.mark.django_db
@pytest.mark.parametrize("anomalie", ["evenement_absent", "etats_differents", "dernier_payload"])
def test_callback_sur_cloture_incoherente_ne_modifie_pas_les_etats_ou_compteurs(publication_fictive, anomalie):
    _seance, registre, _publication = publication_fictive
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=2)
    registre.refresh_from_db()
    if anomalie == "evenement_absent":
        registre.evenements_sync.get(event_type="SEANCE_CLOTUREE").delete()
    elif anomalie == "etats_differents":
        SeancePublicationRegistry.objects.filter(pk=registre.pk).update(etat_pointage="AUCUN")
    else:
        SeancePublicationRegistry.objects.filter(pk=registre.pk).update(dernier_payload={"trace": "à préserver"})
    registre.refresh_from_db()
    avant = _etat_local()
    resultat = notifier_etat_pointage_depuis_presences_qr(
        str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=5
    )
    assert isinstance(resultat, CallbackEnQuarantaine)
    registre.refresh_from_db()
    assert registre.notifications_pointage_quarantaine.get().motif == MOTIF
    apres = _etat_local()
    assert apres[0] == avant[0] and apres[2:4] == avant[2:4]
    for champ in ("statut", "etat_pointage", "version", "nb_pointages_signales", "dernier_payload"):
        assert apres[1][0][champ] == avant[1][0][champ]


@pytest.mark.django_db
def test_api_patch_et_depublication_renvoient_409_sans_bloquer_loutbox_ni_inventer_de_signal(
    publication_fictive, client, admin_client, acces
):
    seance, registre, evenement = publication_fictive
    _alterer_historique(registre, evenement, "cle_ligne")
    avant = _etat_local()
    patch = admin_client.patch(
        reverse("api_seance_detail", kwargs={"pk": seance.pk}),
        data=json.dumps({"heure_fin": "11:00"}),
        content_type="application/json",
    )
    assert patch.status_code == 409 and patch.json()["seance_uuid"] == str(registre.seance_uuid)
    depub = client.post(f"/api/interop/seances/{registre.seance_uuid}/depublier/", **acces)
    assert depub.status_code == 409 and depub.json()["seance_uuid"] == str(registre.seance_uuid)
    assert _etat_local() == avant
    assert not registre.notifications_pointage_quarantaine.exists()
    # Le refus n'a pas créé de suspension durable : ne pas confondre le 409
    # d'une transition avec la quarantaine d'un callback effectivement reçu.
    page = client.get("/api/interop/evenements/", **acces)
    assert page.status_code == 200 and "barriere_quarantaine" not in page.json()
    assert page.json()["evenements"][0]["id"] == evenement.pk


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_callback_historique_suspend_le_push_des_evenements_etrangers(publication_fictive, settings):
    _seance, registre, evenement = publication_fictive
    autre = SeancePublicationRegistry.objects.create(formation=registre.formation)
    etranger = SyncOutboxEvent.objects.create(
        registre=autre,
        event_type="SEANCE_PUBLIEE",
        idempotency_key="etranger-historique-fictif",
        payload={"donnee": "fictive"},
    )
    evenement.delete()
    resultat = notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="AUCUN")
    assert isinstance(resultat, CallbackEnQuarantaine)
    settings.PRESENCES_QR_WEBHOOK_SECRET = "secret-historique-fictif"
    transmissions = []

    def transport(_url, body, _headers):
        transmissions.append(body)
        return 202, ""

    avant = list(SyncOutboxEvent.objects.order_by("pk").values())
    bilan = sync_presences.livrer_evenements_outbox_vers_presences_qr(
        webhook_url="https://example.invalid/historique", transport=transport
    )
    assert bilan["suspendue_par_quarantaine"] is True
    assert bilan["barriere_quarantaine"] == {
        "evenement_id": etranger.pk,
        "seance_uuid": str(registre.seance_uuid),
        "suspension_globale_historique_outbox": True,
    }
    assert bilan["processed"] == bilan["delivered"] == bilan["failed"] == 0
    assert transmissions == [] and list(SyncOutboxEvent.objects.order_by("pk").values()) == avant


@pytest.mark.django_db
def test_historique_en_quarantaine_sans_evenement_prend_effet_quand_une_ligne_apparait(
    publication_fictive, client, acces
):
    _seance, registre, evenement = publication_fictive
    evenement.delete()
    resultat = notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
    assert isinstance(resultat, CallbackEnQuarantaine)
    # Pas d'ID frontière tant que l'Outbox est vide, même si la trace existe.
    assert sync_presences.premiere_barriere_quarantaine_outbox() is None
    assert client.get("/api/interop/evenements/", **acces).json() == {"count": 0, "evenements": []}
    autre = SeancePublicationRegistry.objects.create(formation=registre.formation)
    evenement = SyncOutboxEvent.objects.create(
        registre=autre, event_type="SEANCE_PUBLIEE", idempotency_key="evenement-apparu-plus-tard", payload={}
    )
    page = client.get("/api/interop/evenements/", **acces)
    assert page.status_code == 409
    assert page.json()["barriere_quarantaine"] == {
        "evenement_id": evenement.pk,
        "seance_uuid": str(registre.seance_uuid),
        "suspension_globale_historique_outbox": True,
    }


@pytest.mark.django_db
def test_motif_prioritaire_est_conserve_et_lhistorique_incoherent_est_aussi_observe(publication_fictive, client, acces):
    """La photo orpheline garde sa priorité sans masquer le second défaut."""
    from apps.injs_lmd.models import InstantaneAttendusSeance

    _seance, registre, evenement = publication_fictive
    evenement.delete()
    InstantaneAttendusSeance.objects.create(registre=registre, version_seance=1, motif="CLOTURE")
    autre = SeancePublicationRegistry.objects.create(formation=registre.formation)
    etranger = SyncOutboxEvent.objects.create(
        registre=autre, event_type="SEANCE_PUBLIEE", idempotency_key="avant-priorite-fictive", payload={}
    )
    resultat = notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
    assert isinstance(resultat, CallbackEnQuarantaine)
    notification = registre.notifications_pointage_quarantaine.get()
    assert notification.motif == "CLOTURE_SANS_ETAT"
    assert notification.historique_outbox_incoherent_observe is True
    page = client.get("/api/interop/evenements/", **acces)
    assert page.status_code == 409
    assert page.json()["barriere_quarantaine"] == {
        "evenement_id": etranger.pk,
        "seance_uuid": str(registre.seance_uuid),
        "suspension_globale_historique_outbox": True,
    }


@pytest.mark.django_db
def test_rejeu_dun_couple_en_quarantaine_ajoute_lobservation_sans_reecrire_le_motif(publication_fictive, client, acces):
    from apps.injs_lmd.models import InstantaneAttendusSeance
    from apps.injs_lmd.management.commands.auditer_historiques_interop import _conflits

    _seance, registre, evenement = publication_fictive
    InstantaneAttendusSeance.objects.create(registre=registre, version_seance=1, motif="DEBUT_POINTAGE")
    etranger = SyncOutboxEvent.objects.create(
        registre=SeancePublicationRegistry.objects.create(formation=registre.formation),
        event_type="SEANCE_PUBLIEE",
        idempotency_key="notification-preexistante-fictive",
        payload={},
    )
    resultat = notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
    assert isinstance(resultat, CallbackEnQuarantaine)
    signal = registre.notifications_pointage_quarantaine.get()
    assert (signal.motif, signal.historique_outbox_incoherent_observe) == ("PHOTO_DEBUT_ORPHELINE", False)
    premier_recu = signal.recu_at

    # Une suppression hors protocole intervient après le premier callback.
    evenement.delete()
    resultat = notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
    assert isinstance(resultat, CallbackEnQuarantaine)
    signal.refresh_from_db()
    assert signal.recu_at == premier_recu and signal.motif == "PHOTO_DEBUT_ORPHELINE"
    assert signal.historique_outbox_incoherent_observe is True
    assert registre.notifications_pointage_quarantaine.count() == 1
    assert "HISTORIQUE_OUTBOX_INCOHERENT_OBSERVE" in _conflits(SeancePublicationRegistry.objects.get(pk=registre.pk))
    page = client.get("/api/interop/evenements/", **acces)
    assert page.status_code == 409 and page.json()["barriere_quarantaine"] == {
        "evenement_id": etranger.pk,
        "seance_uuid": str(registre.seance_uuid),
        "suspension_globale_historique_outbox": True,
    }


@pytest.mark.django_db
@pytest.mark.parametrize("anomalie", ["absent", "cle_ligne", "dernier_payload", "futur"])
def test_reprogrammation_refuse_une_annulation_au_courant_incoherent(publication_fictive, anomalie):
    seance, origine, _publication = publication_fictive
    groupe, module = seance.groupe, seance.module
    _, annulation = annuler_ou_supprimer_seance(seance, confirmer_seance_proche=True)
    origine.refresh_from_db()
    _alterer_historique(origine, annulation, anomalie)
    nouvelle = Seance.objects.create(
        groupe=groupe,
        module=module,
        date=datetime.date(2099, 3, 6),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    avant = _etat_local()
    with pytest.raises(HistoriquePublicationIncoherent):
        reprogrammer_seance_annulee(origine, nouvelle)
    assert _etat_local() == avant
    assert not origine.notifications_pointage_quarantaine.exists()
    assert not SeancePublicationRegistry.objects.filter(seance_id=nouvelle.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["synchroniser", "modifier", "annuler", "regenerer"])
def test_statut_inconnu_ne_contourne_pas_la_garde_avant_transition(publication_fictive, operation):
    seance, registre, _publication = publication_fictive
    SeancePublicationRegistry.objects.filter(pk=registre.pk).update(statut="STATUT_FICTIF")
    avant = _etat_local()
    with pytest.raises(HistoriquePublicationIncoherent), transaction.atomic():
        if operation == "synchroniser":
            synchroniser_snapshot_registre(seance)
        elif operation == "modifier":
            seance.heure_fin = datetime.time(11)
            seance.save(update_fields=["heure_fin"])
            enregistrer_modification_seance(seance, confirmer_seance_proche=True)
        elif operation == "annuler":
            annuler_ou_supprimer_seance(seance, confirmer_seance_proche=True)
        else:
            preparer_regeneration_groupe(seance.groupe_id)
    assert _etat_local() == avant


@pytest.mark.django_db
def test_statut_invalide_garde_son_motif_et_observe_aussi_lhistorique(publication_fictive):
    _seance, registre, _publication = publication_fictive
    SeancePublicationRegistry.objects.filter(pk=registre.pk).update(statut="STATUT_FICTIF")
    resultat = notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
    assert isinstance(resultat, CallbackEnQuarantaine)
    signal = registre.notifications_pointage_quarantaine.get()
    assert signal.motif == "STATUT_ENREGISTRE_INVALIDE"
    assert signal.historique_outbox_incoherent_observe is True


@pytest.mark.django_db
def test_preparation_ne_detache_pas_les_premieres_lignes_avant_un_refus_du_lot(publication_fictive):
    """Un appelant qui intercepte le refus n'enregistre pas une préparation partielle."""
    seance, registre, evenement = publication_fictive
    premiere = Seance.objects.create(
        groupe=seance.groupe,
        module=seance.module,
        date=datetime.date(2099, 2, 4),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    publier_seance(premiere)
    evenement.delete()
    avant = _etat_local()
    with transaction.atomic():
        try:
            preparer_regeneration_groupe(seance.groupe_id)
        except HistoriquePublicationIncoherent:
            pass
        else:
            raise AssertionError("Le lot fictif contradictoire n'a pas été refusé.")
        assert _etat_local() == avant
    assert _etat_local() == avant
    assert not registre.notifications_pointage_quarantaine.exists()


@pytest.mark.django_db
def test_callback_conserve_une_observation_devenue_invisible_avant_la_decision(publication_fictive, monkeypatch):
    """Une restauration artificielle intercalée ne doit pas effacer le premier constat."""
    _seance, registre, evenement = publication_fictive
    cle_initiale = evenement.idempotency_key
    SyncOutboxEvent.objects.filter(pk=evenement.pk).update(idempotency_key="cle-fictive-incoherente")
    verifier = sync_presences._evenement_rejeu_publication

    def verifier_puis_simuler_une_ecriture_directe(reg):
        try:
            return verifier(reg)
        except HistoriquePublicationIncoherent:
            # Intercalation simulée dans le même fil, pas preuve d'une course réelle.
            SyncOutboxEvent.objects.filter(pk=evenement.pk).update(idempotency_key=cle_initiale)
            raise

    monkeypatch.setattr(sync_presences, "_evenement_rejeu_publication", verifier_puis_simuler_une_ecriture_directe)
    resultat = notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="AUCUN")
    assert isinstance(resultat, CallbackEnQuarantaine)
    signal = registre.notifications_pointage_quarantaine.get()
    assert signal.motif == MOTIF and signal.historique_outbox_incoherent_observe is True
    assert sync_presences.premiere_barriere_quarantaine_outbox().suspension_globale_historique_outbox is True


@pytest.mark.django_db
def test_callback_detecte_une_incoherence_apparue_entre_deux_lectures(publication_fictive, monkeypatch):
    """Intercalation simulée, pas protection générale des écritures directes."""
    _seance, registre, evenement = publication_fictive
    verifier = sync_presences._evenement_rejeu_publication
    nombre_lectures = 0

    def verifier_puis_simuler_une_ecriture_directe(reg):
        nonlocal nombre_lectures
        resultat = verifier(reg)
        nombre_lectures += 1
        if nombre_lectures == 1:
            SyncOutboxEvent.objects.filter(pk=evenement.pk).update(idempotency_key="cle-fictive-incoherente")
        return resultat

    monkeypatch.setattr(sync_presences, "_evenement_rejeu_publication", verifier_puis_simuler_une_ecriture_directe)
    resultat = notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="AUCUN")
    assert isinstance(resultat, CallbackEnQuarantaine)
    signal = registre.notifications_pointage_quarantaine.get()
    assert signal.motif == MOTIF and signal.historique_outbox_incoherent_observe is True


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
@pytest.mark.parametrize("motif", ["PHOTO_DEBUT_ORPHELINE", "CLE_OUTBOX_DEJA_UTILISEE"])
def test_migration_ne_reconstitue_pas_lobservation_ancienne(publication_fictive, motif):
    """Une trace d'avant 0005 ne devient pas une observation Outbox fictive."""
    from django.db import IntegrityError, connection
    from django.db.migrations.executor import MigrationExecutor
    from django.utils import timezone

    from apps.injs_lmd.management.commands.auditer_historiques_interop import _conflits

    _seance, registre, evenement = publication_fictive
    SyncOutboxEvent.objects.filter(pk=evenement.pk).update(idempotency_key="cle-ancienne-incoherente")
    SeancePublicationRegistry.objects.filter(pk=registre.pk).update(quarantaine_pointage_at=timezone.now())
    try:
        MigrationExecutor(connection).migrate([("injs_lmd", "0004_quarantaine_pointage")])
        executor = MigrationExecutor(connection)
        anciennes_apps = executor.loader.project_state([("injs_lmd", "0004_quarantaine_pointage")]).apps
        AncienneNotification = anciennes_apps.get_model("injs_lmd", "NotificationPointageEnQuarantaine")
        ancienne = AncienneNotification.objects.create(
            registre_id=registre.pk, etat_pointage="CLOTUREE", nb_pointages=3, motif=motif
        )
        ancien_recu_at = ancienne.recu_at

        executor.migrate([("injs_lmd", "0005_observation_historique_outbox")])
        signal = NotificationPointageEnQuarantaine.objects.get(pk=ancienne.pk)
        assert (signal.motif, signal.recu_at, signal.historique_outbox_incoherent_observe) == (
            motif,
            ancien_recu_at,
            False,
        )
        assert SyncOutboxEvent.objects.get(pk=evenement.pk).idempotency_key == "cle-ancienne-incoherente"
        conflits = _conflits(SeancePublicationRegistry.objects.get(pk=registre.pk))
        assert "EVENEMENT_REJEU_PUBLICATION_INDISPONIBLE_OU_INCOHERENT" in conflits
        assert "HISTORIQUE_OUTBOX_INCOHERENT_OBSERVE" not in conflits
        barriere = sync_presences.premiere_barriere_quarantaine_outbox().as_dict()
        assert "suspension_globale_historique_outbox" not in barriere
        assert (barriere.get("suspension_globale_collision_cle") is True) == (motif == "CLE_OUTBOX_DEJA_UTILISEE")

        # Caractérisation d'une incompatibilité, pas une stratégie de déploiement :
        # l'ancien modèle ne fournit pas la colonne obligatoire ajoutée en 0005.
        with pytest.raises(IntegrityError), transaction.atomic():
            AncienneNotification.objects.create(
                registre_id=registre.pk, etat_pointage="AUCUN", nb_pointages=99, motif="ANCIEN_PROCESSUS_FICTIF"
            )
        assert not NotificationPointageEnQuarantaine.objects.filter(registre_id=registre.pk, nb_pointages=99).exists()
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_generation_formation_peut_commettre_un_groupe_avant_un_refus_interop(
    formation, module_referentiel, formateur_general_planning, monkeypatch
):
    """Caractérisation sans transaction englobante, pas une garantie de lot atomique."""
    from apps.formations.models import FormationModule
    from apps.seances.models import PlanningRun
    from apps.seances.repositories import SeanceRepository
    from apps.seances.services import PlanningService
    from tests.seances.test_planning_service import _creer_groupe_configure

    premier = _creer_groupe_configure(formation, "FORMATION-AVANT-CONFLIT", jours=[0])
    suspect = _creer_groupe_configure(formation, "FORMATION-CONFLIT", jours=[0])
    FormationModule.objects.create(
        formation=formation,
        module=module_referentiel,
        volume_horaire=4,
        site_nom="Site fictif",
        batiment_nom="Bâtiment fictif",
        salle_nom="Salle fictive",
    )
    seance = Seance.objects.create(
        groupe=suspect,
        module=module_referentiel,
        date=datetime.date(2099, 4, 6),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    registre, publication = publier_seance(seance)
    publication.delete()
    avant_suspect = Seance.objects.filter(pk=seance.pk).values().get()
    service = PlanningService(SeanceRepository())
    monkeypatch.setattr(service, "ordonner_groupes_par_difficulte", lambda _formation_id: [premier.pk, suspect.pk])

    with pytest.raises(HistoriquePublicationIncoherent):
        service.generer_pour_formation(formation.pk, mode="best_effort")

    assert Seance.objects.filter(groupe=premier).exists()
    assert Seance.objects.filter(pk=seance.pk).values().get() == avant_suspect
    assert not registre.notifications_pointage_quarantaine.exists()
    run = PlanningRun.objects.filter(formation=formation).latest("pk")
    assert run.statut == PlanningRun.Statut.ERREUR
