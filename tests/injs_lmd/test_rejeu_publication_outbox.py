"""Rejeux de publication et historiques Outbox construits sur données fictives.

Les anomalies sont injectées directement : ces essais ne prouvent pas qu'elles
se produisent par les services normaux ni qu'elles existent dans une base réelle.
"""

from __future__ import annotations

import copy
import datetime
import json
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext

from apps.groupes.models import Groupe
from apps.injs_lmd.models import (
    InstantaneAttendusSeance,
    NotificationPointageEnQuarantaine,
    SeancePublicationRegistry,
    SyncOutboxEvent,
)
from apps.injs_lmd.services.sync_presences import (
    LectureInteropConflit,
    annuler_ou_supprimer_seance,
    depublier_seance,
    enregistrer_modification_seance,
    notifier_etat_pointage_depuis_presences_qr,
    publier_seance,
    reprogrammer_seance_annulee,
)
from apps.seances.models import Seance


@pytest.fixture
def publication_fictive(formation, module_referentiel):
    groupe = Groupe.objects.create(formation=formation, nom="REJEU-PUBLICATION-FICTIF")
    seance = Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        date=datetime.date(2099, 2, 5),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
        salle_nom="Salle initiale fictive",
    )
    registre, evenement = publier_seance(seance)
    return seance, registre, evenement


def _etat_local():
    """Ne comparer que les données fictives, y compris les horodatages et charges."""
    return (
        list(Seance.objects.order_by("pk").values()),
        list(SeancePublicationRegistry.objects.order_by("pk").values()),
        list(InstantaneAttendusSeance.objects.order_by("pk").values()),
        list(SyncOutboxEvent.objects.order_by("pk").values()),
        list(NotificationPointageEnQuarantaine.objects.order_by("pk").values()),
    )


def _alterer_historique(registre, evenement, anomalie):
    """Simuler une écriture ou une perte historique hors des services."""
    if anomalie == "absent":
        evenement.delete()
    elif anomalie == "cle_attribuee_ailleurs":
        cle = evenement.idempotency_key
        evenement.delete()
        autre = SeancePublicationRegistry.objects.create(formation=registre.formation)
        SyncOutboxEvent.objects.create(
            registre=autre,
            event_type="SEANCE_PUBLIEE",
            seance_version=registre.version,
            idempotency_key=cle,
            payload={"trace_fictive": "ne pas remplacer"},
        )
    elif anomalie in {"deux_types", "deux_memes_types", "futur", "cloture_passee"}:
        event_type = (
            "SEANCE_CLOTUREE"
            if anomalie == "cloture_passee"
            else "SEANCE_MODIFIEE" if anomalie in {"deux_types", "futur"} else evenement.event_type
        )
        version = 0 if anomalie == "cloture_passee" else registre.version + (anomalie == "futur")
        SyncOutboxEvent.objects.create(
            registre=registre,
            event_type=event_type,
            seance_version=version,
            idempotency_key=f"anomalie-fictive:{anomalie}",
            payload={"trace_fictive": "ne pas remplacer"},
        )
    elif anomalie == "photo_cloture":
        InstantaneAttendusSeance.objects.create(registre=registre, version_seance=registre.version, motif="CLOTURE")
    elif anomalie == "charge_non_objet":
        SyncOutboxEvent.objects.filter(pk=evenement.pk).update(payload=["trace_fictive"])
        SeancePublicationRegistry.objects.filter(pk=registre.pk).update(dernier_payload=["trace_fictive"])
    elif anomalie == "dernier_payload_version_booleenne":
        payload = copy.deepcopy(evenement.payload)
        payload["version"] = True
        SeancePublicationRegistry.objects.filter(pk=registre.pk).update(dernier_payload=payload)
    elif anomalie == "jamais_publiee":
        SeancePublicationRegistry.objects.filter(pk=registre.pk).update(est_publiee_au_moins_une_fois=False)
    elif anomalie == "etat_invalide":
        SeancePublicationRegistry.objects.filter(pk=registre.pk).update(etat_pointage="INCONNU")
    elif anomalie == "dernier_payload":
        SeancePublicationRegistry.objects.filter(pk=registre.pk).update(dernier_payload={"ancien": "a conserver"})
    else:
        payload = copy.deepcopy(evenement.payload)
        if anomalie == "type_ligne":
            evenement.event_type = "SEANCE_DEPUBLIEE"
            payload["event_type"] = "SEANCE_DEPUBLIEE"
            payload["statut"] = "DEPUBLIEE"
            evenement.idempotency_key = f"syget:{registre.seance_uuid}:v{registre.version}:SEANCE_DEPUBLIEE"
            payload["idempotency_key"] = evenement.idempotency_key
        elif anomalie == "cle_ligne":
            evenement.idempotency_key = "cle-historique-fictive"
            payload["idempotency_key"] = evenement.idempotency_key
        elif anomalie == "uuid_payload":
            payload["seance_uuid"] = "00000000-0000-0000-0000-000000000001"
        elif anomalie == "type_payload":
            payload["event_type"] = "SEANCE_MODIFIEE"
        elif anomalie == "version_booleenne":
            payload["version"] = True  # En Python, True == 1 ; ce n'est pas une version valide.
        elif anomalie == "source_payload":
            payload["source"] = "AUTRE"
        elif anomalie == "cle_payload":
            payload["idempotency_key"] = "cle-autre-fictive"
        elif anomalie == "statut_payload":
            payload["statut"] = "DEPUBLIEE"
        elif anomalie == "etat_payload_invalide":
            payload["etat_pointage"] = "INCONNU"
        elif anomalie == "seance_syget_id_absent":
            del payload["seance_syget_id"]
        elif anomalie == "version_zero":
            evenement.seance_version = 0
            evenement.idempotency_key = f"syget:{registre.seance_uuid}:v0:SEANCE_PUBLIEE"
            payload["version"] = 0
            payload["idempotency_key"] = evenement.idempotency_key
            SeancePublicationRegistry.objects.filter(pk=registre.pk).update(version=0)
        else:
            raise AssertionError(anomalie)
        evenement.payload = payload
        evenement.save(update_fields=["event_type", "seance_version", "idempotency_key", "payload"])
        # Ne pas compter sur la seule comparaison au dernier payload : les deux
        # traces peuvent être altérées de la même façon.
        SeancePublicationRegistry.objects.filter(pk=registre.pk).update(dernier_payload=payload)
    registre.refresh_from_db()


@pytest.mark.django_db
@pytest.mark.parametrize("protegee", [False, True])
@pytest.mark.parametrize(
    "anomalie",
    [
        "absent",
        "cle_attribuee_ailleurs",
        "deux_types",
        "deux_memes_types",
        "futur",
        "cloture_passee",
        "photo_cloture",
        "charge_non_objet",
        "jamais_publiee",
        "etat_invalide",
        "dernier_payload",
        "dernier_payload_version_booleenne",
        "type_ligne",
        "cle_ligne",
        "uuid_payload",
        "type_payload",
        "version_booleenne",
        "version_zero",
        "source_payload",
        "cle_payload",
        "statut_payload",
        "etat_payload_invalide",
        "seance_syget_id_absent",
    ],
)
def test_rejeu_refuse_un_historique_courant_contradictoire_sans_le_modifier(publication_fictive, protegee, anomalie):
    seance, registre, evenement = publication_fictive
    if protegee:
        notifier_etat_pointage_depuis_presences_qr(
            str(registre.seance_uuid), etat_pointage="OUVERTE_EN_COURS", nb_pointages=1
        )
        registre.refresh_from_db()
    _alterer_historique(registre, evenement, anomalie)
    avant = _etat_local()

    with pytest.raises(LectureInteropConflit):
        publier_seance(seance)

    assert _etat_local() == avant
    assert not registre.notifications_pointage_quarantaine.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("protegee", [False, True])
def test_rejeu_valide_reutilise_evenement_sans_reecrire_les_traces(publication_fictive, protegee):
    seance, registre, evenement = publication_fictive
    if protegee:
        notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="OUVERTE_EN_COURS")
    avant = _etat_local()

    rejoue, evenement_rejoue = publier_seance(seance)

    assert rejoue.pk == registre.pk and evenement_rejoue.pk == evenement.pk
    assert _etat_local() == avant


@pytest.fixture
def acces(settings):
    settings.SYGET_INTEROP_API_TOKEN = "jeton-rejeu-fictif"
    return {"HTTP_AUTHORIZATION": "Bearer jeton-rejeu-fictif"}


@pytest.mark.django_db
@pytest.mark.parametrize("protegee", [False, True])
@pytest.mark.parametrize("anomalie", ["absent", "deux_types", "cle_ligne", "dernier_payload", "futur"])
def test_api_refuse_le_rejeu_suspect_sans_donner_un_evenement(publication_fictive, protegee, anomalie, client, acces):
    seance, registre, evenement = publication_fictive
    if protegee:
        notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="OUVERTE_EN_COURS")
    _alterer_historique(registre, evenement, anomalie)
    avant = _etat_local()

    reponse = client.post(f"/api/interop/seances/syget/{seance.pk}/publier/", **acces)

    assert reponse.status_code == 409
    assert reponse.json()["seance_uuid"] == str(registre.seance_uuid)
    assert "event_id" not in reponse.json() and "mise_en_quarantaine" not in reponse.json()
    assert _etat_local() == avant


@pytest.mark.django_db
@pytest.mark.parametrize("protegee", [False, True])
def test_publication_du_groupe_annule_aussi_les_premieres_seances_si_un_rejeu_est_suspect(
    publication_fictive, protegee, client, acces
):
    seance, registre, evenement = publication_fictive
    nouvelle = Seance.objects.create(
        groupe=seance.groupe,
        module=seance.module,
        date=seance.date - datetime.timedelta(days=1),
        heure_debut=seance.heure_debut,
        heure_fin=seance.heure_fin,
        duree_minutes=seance.duree_minutes,
    )
    if protegee:
        notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="OUVERTE_EN_COURS")
    _alterer_historique(registre, evenement, "deux_types")
    avant = _etat_local()

    reponse = client.post(f"/api/interop/groupes/{seance.groupe_id}/publier/", **acces)

    assert reponse.status_code == 409 and reponse.json()["seance_uuid"] == str(registre.seance_uuid)
    assert not SeancePublicationRegistry.objects.filter(seance=nouvelle).exists()
    assert _etat_local() == avant


@pytest.mark.django_db
@pytest.mark.parametrize("protegee", [False, True])
@pytest.mark.parametrize(
    "anomalie", ["absent", "deux_types", "futur", "cloture_passee", "cle_ligne", "dernier_payload", "uuid_payload"]
)
def test_audit_signale_le_rejeu_suspect_sans_ecrire_ni_divulguer_les_charges(publication_fictive, protegee, anomalie):
    _seance, registre, evenement = publication_fictive
    if protegee:
        notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="OUVERTE_EN_COURS")
    _alterer_historique(registre, evenement, anomalie)
    avant = _etat_local()
    sortie = StringIO()

    with CaptureQueriesContext(connection) as requetes, pytest.raises(CommandError, match="incohérences interop"):
        call_command("auditer_historiques_interop", database="default", stdout=sortie)

    rapport = json.loads(sortie.getvalue())
    ligne = next(item for item in rapport["details"] if item["seance_uuid"] == str(registre.seance_uuid))
    assert "EVENEMENT_REJEU_PUBLICATION_INDISPONIBLE_OU_INCOHERENT" in ligne["anomalies"]
    assert "trace_fictive" not in sortie.getvalue() and "cle-historique-fictive" not in sortie.getvalue()
    assert not any(q["sql"].lstrip().upper().startswith(("INSERT ", "UPDATE ", "DELETE ")) for q in requetes)
    assert _etat_local() == avant


@pytest.mark.django_db
@pytest.mark.parametrize("protegee", [False, True])
@pytest.mark.parametrize(
    "parcours", ["publication", "modification", "republication", "reprogrammation", "reprogrammation_republication"]
)
def test_rejeu_des_parcours_normaux_reutilise_la_version_sans_reecriture(publication_fictive, protegee, parcours):
    seance, registre, evenement = publication_fictive
    if parcours == "modification":
        with transaction.atomic():
            seance.salle_nom = "Salle modifiée par le service"
            seance.save(update_fields=["salle_nom"])
            evenement = enregistrer_modification_seance(seance, confirmer_seance_proche=True)
        registre.refresh_from_db()
        assert (registre.statut, registre.version, evenement.event_type) == ("MODIFIEE", 2, "SEANCE_MODIFIEE")
    elif parcours == "republication":
        depublier_seance(registre, confirmer_seance_proche=True)
        registre, evenement = publier_seance(seance)
        assert (registre.statut, registre.version, evenement.event_type) == ("PUBLIEE", 3, "SEANCE_PUBLIEE")
    elif parcours in {"reprogrammation", "reprogrammation_republication"}:
        groupe, module, date = seance.groupe, seance.module, seance.date
        annuler_ou_supprimer_seance(seance, confirmer_seance_proche=True)
        registre.refresh_from_db()
        seance = Seance.objects.create(
            groupe=groupe,
            module=module,
            date=date + datetime.timedelta(days=1),
            heure_debut=datetime.time(8),
            heure_fin=datetime.time(10),
            duree_minutes=120,
        )
        registre, evenement = reprogrammer_seance_annulee(registre, seance)
        assert (registre.statut, registre.version, evenement.event_type) == ("PUBLIEE", 1, "SEANCE_REPROGRAMMEE")
        if parcours == "reprogrammation_republication":
            depublier_seance(registre, confirmer_seance_proche=True)
            registre, evenement = publier_seance(seance)
            assert (registre.statut, registre.version, evenement.event_type) == ("PUBLIEE", 3, "SEANCE_REPROGRAMMEE")
    if protegee:
        notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="DEJA_POINTEE")
    avant = _etat_local()

    rejoue, evenement_rejoue = publier_seance(seance)

    assert rejoue.pk == registre.pk and evenement_rejoue.pk == evenement.pk
    assert _etat_local() == avant
    sortie = StringIO()
    call_command("auditer_historiques_interop", database="default", stdout=sortie)
    assert json.loads(sortie.getvalue())["registres_en_conflit"] == 0


@pytest.mark.django_db
@pytest.mark.parametrize("statut_livraison", ["PENDING", "FAILED", "DELIVERED"])
def test_rejeu_ne_modifie_pas_ou_ne_prouve_pas_le_statut_de_livraison(publication_fictive, statut_livraison):
    seance, registre, evenement = publication_fictive
    SyncOutboxEvent.objects.filter(pk=evenement.pk).update(statut_livraison=statut_livraison)
    avant = _etat_local()

    rejoue, evenement_rejoue = publier_seance(seance)

    assert rejoue.pk == registre.pk and evenement_rejoue.pk == evenement.pk
    assert evenement_rejoue.statut_livraison == statut_livraison
    assert _etat_local() == avant


@pytest.mark.django_db
def test_rejeu_ne_repare_pas_une_mutation_directe_de_seance(publication_fictive):
    """Limite : ce rejeu ne détecte ni ne transforme toute modification hors protocole."""
    seance, registre, evenement = publication_fictive
    Seance.objects.filter(pk=seance.pk).update(salle_nom="Modification directe fictive")
    avant = _etat_local()

    rejoue, evenement_rejoue = publier_seance(seance)

    assert evenement_rejoue.pk == evenement.pk
    assert rejoue.snapshot_salle_nom == "Salle initiale fictive"
    assert evenement_rejoue.payload["salle"]["salle_nom"] == "Salle initiale fictive"
    assert Seance.objects.get(pk=seance.pk).salle_nom == "Modification directe fictive"
    assert _etat_local() == avant


@pytest.mark.django_db
def test_controles_de_rejeu_ne_certifient_pas_tout_le_contenu_metier(publication_fictive):
    """Deux copies concordantes peuvent partager une donnée métier manquante."""
    seance, registre, evenement = publication_fictive
    payload = copy.deepcopy(evenement.payload)
    del payload["attendus"]
    SyncOutboxEvent.objects.filter(pk=evenement.pk).update(payload=payload)
    SeancePublicationRegistry.objects.filter(pk=registre.pk).update(dernier_payload=payload)
    avant = _etat_local()

    _reg, rejoue = publier_seance(seance)

    assert rejoue.pk == evenement.pk and "attendus" not in rejoue.payload
    assert _etat_local() == avant
    sortie = StringIO()
    call_command("auditer_historiques_interop", database="default", stdout=sortie)
    assert json.loads(sortie.getvalue())["registres_en_conflit"] == 0


@pytest.mark.django_db
def test_evenement_ancien_non_cloture_contradictoire_nest_pas_un_audit_complet(publication_fictive):
    """Une anomalie d'une ancienne version peut échapper au contrôle du rejeu courant."""
    seance, registre, _publication = publication_fictive
    with transaction.atomic():
        seance.salle_nom = "Salle modifiée par le service"
        seance.save(update_fields=["salle_nom"])
        evenement_courant = enregistrer_modification_seance(seance, confirmer_seance_proche=True)
    registre.refresh_from_db()
    SyncOutboxEvent.objects.create(
        registre=registre,
        event_type="SEANCE_MODIFIEE",
        seance_version=1,
        idempotency_key="ancien-conflit-fictif",
        payload={"trace": "ne pas inventer une réparation"},
    )
    avant = _etat_local()

    _reg, rejoue = publier_seance(seance)

    assert rejoue.pk == evenement_courant.pk and registre.version == 2
    assert _etat_local() == avant
    sortie = StringIO()
    call_command("auditer_historiques_interop", database="default", stdout=sortie)
    assert json.loads(sortie.getvalue())["registres_en_conflit"] == 0


@pytest.mark.django_db
def test_interface_signale_un_rejeu_suspect_sans_le_modifier(publication_fictive, admin_client):
    from django.urls import reverse

    seance, registre, evenement = publication_fictive
    _alterer_historique(registre, evenement, "deux_types")
    avant = _etat_local()

    reponse = admin_client.post(reverse("injs_lmd:publier_seance_ui", args=[seance.pk]))

    assert reponse.status_code == 302
    assert any("historique" in str(message).lower() for message in reponse.wsgi_request._messages)
    assert _etat_local() == avant


@pytest.mark.django_db
def test_conflit_de_rejeu_ne_cree_pas_de_barriere_outbox(publication_fictive, client, acces):
    """Le 409 est local au rejeu ; il ne suspend pas automatiquement les livraisons."""
    seance, registre, evenement = publication_fictive
    _alterer_historique(registre, evenement, "deux_types")

    conflit = client.post(f"/api/interop/seances/syget/{seance.pk}/publier/", **acces)
    page = client.get("/api/interop/evenements/", **acces)

    assert conflit.status_code == 409
    assert not registre.notifications_pointage_quarantaine.exists()
    assert page.status_code == 200 and "barriere_quarantaine" not in page.json()
    assert len(page.json()["evenements"]) == 2


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["modification", "depublication", "callback_cloture"])
def test_un_refus_de_rejeu_nempeche_pas_une_autre_transition_ni_un_audit_ulterieur_sans_conflit(
    publication_fictive, operation
):
    """Limite caractérisée, pas un comportement à prendre pour une reprise sûre.

    Une perte artificielle de l'événement de publication reste détectable au
    rejeu, mais les autres transitions testées ne font pas ce même contrôle.
    """
    seance, registre, publication = publication_fictive
    ancienne_charge = copy.deepcopy(registre.dernier_payload)
    publication.delete()
    avant_rejeu = _etat_local()
    with pytest.raises(LectureInteropConflit):
        publier_seance(seance)
    assert _etat_local() == avant_rejeu

    if operation == "modification":
        with transaction.atomic():
            seance.salle_nom = "Modification fictive après refus"
            seance.save(update_fields=["salle_nom"])
            evenement = enregistrer_modification_seance(seance, confirmer_seance_proche=True)
        type_attendu = "SEANCE_MODIFIEE"
    elif operation == "depublication":
        evenement = depublier_seance(registre, confirmer_seance_proche=True)
        type_attendu = "SEANCE_DEPUBLIEE"
    else:
        resultat = notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
        assert isinstance(resultat, SeancePublicationRegistry)
        evenement = SyncOutboxEvent.objects.get(registre=registre, event_type="SEANCE_CLOTUREE")
        type_attendu = "SEANCE_CLOTUREE"

    registre.refresh_from_db()
    assert evenement.event_type == type_attendu and evenement.seance_version == registre.version == 2
    assert registre.dernier_payload != ancienne_charge and registre.dernier_payload == evenement.payload
    assert not registre.est_en_quarantaine and not registre.notifications_pointage_quarantaine.exists()
    assert not SyncOutboxEvent.objects.filter(registre=registre, event_type="SEANCE_PUBLIEE").exists()
    sortie = StringIO()
    call_command("auditer_historiques_interop", database="default", stdout=sortie)
    assert json.loads(sortie.getvalue())["registres_en_conflit"] == 0
