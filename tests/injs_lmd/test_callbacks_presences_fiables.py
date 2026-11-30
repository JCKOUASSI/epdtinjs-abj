"""Régressions locales du callback de pointage ; aucune instance externe n'est sollicitée."""

from __future__ import annotations

import datetime
import json

import pytest
from django.core.exceptions import ValidationError

from apps.auditeurs.models import Auditeur
from apps.formations.models import Formation
from apps.groupes.models import Groupe, GroupeAuditeur
from apps.injs_lmd.models import SeancePublicationRegistry, SyncOutboxEvent
from apps.injs_lmd.services import sync_presences
from apps.injs_lmd.services.sync_presences import (
    CallbackEnQuarantaine,
    SeanceVerrouilleeError,
    depublier_seance,
    notifier_etat_pointage_depuis_presences_qr,
    resoudre_auditeurs_attendus,
)
from apps.referentiels.models import TypeFormation


@pytest.fixture
def registre(db):
    typ = TypeFormation.objects.create(code="TF-CALLBACK", libelle="Formation synthétique")
    formation = Formation.objects.create(
        type_formation=typ,
        intitule="Formation synthétique",
        date_debut=datetime.date(2027, 1, 1),
        date_fin=datetime.date(2027, 2, 1),
    )
    registre = SeancePublicationRegistry.objects.create(
        formation=formation,
        statut=SeancePublicationRegistry.StatutPublication.PUBLIEE,
        est_publiee_au_moins_une_fois=True,
    )
    # Cette fixture reste volontairement détachée d'une séance, mais les
    # callbacks normaux doivent partir d'un événement courant cohérent.
    sync_presences._emettre_evenement_outbox(registre, SyncOutboxEvent.EventType.SEANCE_PUBLIEE)
    return registre


def _publication_seule(registre):
    return list(registre.evenements_sync.values_list("event_type", flat=True)) == ["SEANCE_PUBLIEE"]


@pytest.fixture
def appeler(client, settings, registre):
    settings.SYGET_INTEROP_API_TOKEN = "jeton-synthetique-callback"
    url = f"/api/interop/seances/{registre.seance_uuid}/notifier-pointage/"

    def poster(payload):
        return client.post(
            url,
            data=payload if isinstance(payload, bytes) else json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer jeton-synthetique-callback",
        )

    return poster


@pytest.mark.django_db
def test_rejeu_cloture_ne_cree_ni_version_ni_evenement_ni_instantane_supplementaire(registre, appeler):
    version_initiale = registre.version
    premier = appeler({"etat_pointage": "CLOTUREE", "nb_pointages": 2})
    assert premier.status_code == 200
    registre.refresh_from_db()
    version_cloture = registre.version
    assert version_cloture == version_initiale + 1
    assert registre.instantanes_attendus.filter(motif="CLOTURE").count() == 1
    assert registre.evenements_sync.filter(event_type=SyncOutboxEvent.EventType.SEANCE_CLOTUREE).count() == 1
    date_cloture = registre.updated_at
    evenement_original = registre.evenements_sync.get(event_type=SyncOutboxEvent.EventType.SEANCE_CLOTUREE)
    payload_original = evenement_original.payload

    reponse_identique = appeler({"etat_pointage": "CLOTUREE", "nb_pointages": 2})
    assert reponse_identique.status_code == 200
    registre.refresh_from_db()
    assert registre.updated_at == date_cloture

    for nombre in (2, 1, 4):
        reponse = appeler({"etat_pointage": "CLOTUREE", "nb_pointages": nombre})
        assert reponse.status_code == 200
        registre.refresh_from_db()
        assert registre.version == version_cloture
        assert registre.instantanes_attendus.filter(motif="CLOTURE").count() == 1
        assert registre.evenements_sync.filter(event_type=SyncOutboxEvent.EventType.SEANCE_CLOTUREE).count() == 1
    assert registre.nb_pointages_signales == 4
    assert registre.etat_pointage == "CLOTUREE"
    assert registre.est_verrouillee_par_pointage
    evenement_original.refresh_from_db()
    assert evenement_original.payload == payload_original
    assert registre.dernier_payload == payload_original


@pytest.mark.django_db
def test_depublication_recharge_la_version_dun_registre_perime(registre):
    SeancePublicationRegistry.objects.filter(pk=registre.pk).update(statut="MODIFIEE", version=7)
    courant = SeancePublicationRegistry.objects.get(pk=registre.pk)
    sync_presences._emettre_evenement_outbox(courant, SyncOutboxEvent.EventType.SEANCE_MODIFIEE)
    evenement = depublier_seance(registre)
    registre.refresh_from_db()
    assert (registre.statut, registre.version) == ("DEPUBLIEE", 8)
    assert (evenement.event_type, evenement.seance_version) == ("SEANCE_DEPUBLIEE", 8)
    assert evenement.payload["version"] == 8


@pytest.mark.django_db
def test_depublication_ne_recree_pas_un_registre_supprime(registre):
    identifiant = registre.pk
    SeancePublicationRegistry.objects.filter(pk=identifiant).delete()
    with pytest.raises(ValidationError, match="actuellement publiée"):
        depublier_seance(registre)
    assert not SeancePublicationRegistry.objects.filter(pk=identifiant).exists()


@pytest.mark.django_db
def test_notification_ancienne_ne_deverrouille_pas_une_seance_ouverte(registre, appeler):
    assert appeler({"etat_pointage": "OUVERTE_EN_COURS", "nb_pointages": 0}).status_code == 200
    reponse = appeler({"etat_pointage": "AUCUN", "nb_pointages": 0})
    assert reponse.status_code == 200
    registre.refresh_from_db()
    assert registre.etat_pointage == "OUVERTE_EN_COURS"
    assert registre.est_verrouillee_par_pointage
    with pytest.raises(SeanceVerrouilleeError):
        depublier_seance(registre, confirmer_seance_proche=True)

    assert appeler({"etat_pointage": "DEJA_POINTEE", "nb_pointages": 1}).status_code == 200
    reponse = appeler({"etat_pointage": "OUVERTE_EN_COURS", "nb_pointages": 0})
    assert reponse.status_code == 200
    registre.refresh_from_db()
    assert registre.etat_pointage == "DEJA_POINTEE"
    assert registre.nb_pointages_signales == 1


@pytest.mark.django_db
def test_evenement_retarde_apres_cloture_ne_modifie_pas_etat_ou_version(registre, appeler):
    assert appeler({"etat_pointage": "CLOTUREE", "nb_pointages": 2}).status_code == 200
    registre.refresh_from_db()
    version = registre.version
    reponse = appeler({"etat_pointage": "OUVERTE_EN_COURS", "nb_pointages": 1})
    assert reponse.status_code == 200
    registre.refresh_from_db()
    assert registre.statut == "CLOTUREE"
    assert registre.etat_pointage == "CLOTUREE"
    assert registre.version == version
    assert registre.nb_pointages_signales == 2
    assert registre.evenements_sync.filter(event_type="SEANCE_CLOTUREE").count() == 1


ETATS_ORDONNES = ["AUCUN", "OUVERTE_EN_COURS", "DEJA_POINTEE", "CLOTUREE"]


@pytest.mark.django_db
@pytest.mark.parametrize("etat_initial", ETATS_ORDONNES)
@pytest.mark.parametrize("etat_notifie", ETATS_ORDONNES)
def test_toutes_les_transitions_conservent_l_etat_le_plus_protecteur(registre, etat_initial, etat_notifie):
    # Construire les états protégés par le chemin normal, qui crée maintenant
    # leur photographie ; l'écriture directe de l'état sans photo est testée à part.
    if etat_initial != "AUCUN":
        notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage=etat_initial)
    registre.refresh_from_db()
    version_avant = registre.version
    photos_cloture_avant = registre.instantanes_attendus.filter(motif="CLOTURE").count()
    evenements_cloture_avant = registre.evenements_sync.filter(event_type="SEANCE_CLOTUREE").count()
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage=etat_notifie, nb_pointages=1)
    registre.refresh_from_db()
    assert registre.etat_pointage == max((etat_initial, etat_notifie), key=ETATS_ORDONNES.index)
    premiere_cloture = etat_notifie == "CLOTUREE" and etat_initial != "CLOTUREE"
    assert registre.version == version_avant + int(premiere_cloture)
    assert registre.instantanes_attendus.filter(motif="CLOTURE").count() == photos_cloture_avant + int(premiere_cloture)
    assert registre.evenements_sync.filter(event_type="SEANCE_CLOTUREE").count() == evenements_cloture_avant + int(
        premiere_cloture
    )


@pytest.mark.django_db
def test_rejeu_apres_changement_groupe_garde_un_instantane_et_un_payload_figes(registre, appeler):
    groupe = Groupe.objects.create(formation=registre.formation, nom="Groupe synthétique")
    premier = Auditeur.objects.create(matricule="ETU-SYN-1", nom="Exemple", prenom="Un")
    second = Auditeur.objects.create(matricule="ETU-SYN-2", nom="Exemple", prenom="Deux")
    GroupeAuditeur.objects.create(groupe=groupe, auditeur=premier)
    registre.groupe_principal = groupe
    registre.save(update_fields=["groupe_principal"])

    assert appeler({"etat_pointage": "CLOTUREE", "nb_pointages": 1}).status_code == 200
    snapshot = registre.instantanes_attendus.get(motif="CLOTURE")
    event = registre.evenements_sync.get(event_type="SEANCE_CLOTUREE")
    assert [item["matricule"] for item in snapshot.attendus_json] == ["ETU-SYN-1"]
    assert [item["matricule"] for item in event.payload["attendus"]["liste"]] == ["ETU-SYN-1"]

    GroupeAuditeur.objects.filter(groupe=groupe, auditeur=premier).delete()
    GroupeAuditeur.objects.create(groupe=groupe, auditeur=second)
    assert appeler({"etat_pointage": "CLOTUREE", "nb_pointages": 1}).status_code == 200
    registre.refresh_from_db()
    assert [item["matricule"] for item in resoudre_auditeurs_attendus(registre)] == ["ETU-SYN-1"]
    assert registre.instantanes_attendus.filter(motif="CLOTURE").count() == 1
    assert registre.evenements_sync.filter(event_type="SEANCE_CLOTUREE").count() == 1
    event.refresh_from_db()
    assert [item["matricule"] for item in event.payload["attendus"]["liste"]] == ["ETU-SYN-1"]


@pytest.mark.django_db
def test_echec_outbox_annule_cloture_et_instantane(registre, monkeypatch):
    def echec(*args, **kwargs):
        raise RuntimeError("panne synthétique")

    monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", echec)
    with pytest.raises(RuntimeError, match="panne synthétique"):
        notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=2)
    registre.refresh_from_db()
    assert (registre.statut, registre.etat_pointage, registre.version, registre.nb_pointages_signales) == (
        "PUBLIEE",
        "AUCUN",
        1,
        0,
    )
    assert not registre.instantanes_attendus.exists()
    assert _publication_seule(registre)


@pytest.mark.django_db
@pytest.mark.parametrize("statut,etat", [("CLOTUREE", "AUCUN"), ("PUBLIEE", "CLOTUREE")])
def test_registre_deja_cloture_incoherent_reste_verrouille_sans_rejouer_cloture(registre, statut, etat):
    registre.statut = statut
    registre.etat_pointage = etat
    registre.save(update_fields=["statut", "etat_pointage"])
    resultat = notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
    assert isinstance(resultat, CallbackEnQuarantaine)
    registre.refresh_from_db()
    assert (registre.statut, registre.etat_pointage, registre.version) == (statut, etat, 1)
    assert not registre.instantanes_attendus.exists()
    assert _publication_seule(registre)
    assert registre.est_verrouillee_par_pointage
    assert registre.notifications_pointage_quarantaine.get().motif == "HISTORIQUE_OUTBOX_INCOHERENT"


@pytest.mark.django_db
def test_compatibilite_chaine_nombre_et_valeur_omise(registre, appeler):
    reponse = appeler({"etat_pointage": " ouverte_en_cours ", "nb_pointages": "2"})
    assert reponse.status_code == 200
    assert reponse.json()["etat_pointage"] == "OUVERTE_EN_COURS"
    assert reponse.json()["nb_pointages_signales"] == 2
    assert appeler({"etat_pointage": "AUCUN"}).json()["nb_pointages_signales"] == 2
    assert appeler({"etat_pointage": "AUCUN", "nb_pointages": None}).json()["nb_pointages_signales"] == 2


@pytest.mark.django_db
def test_callback_sans_autorisation_ne_modifie_rien(registre, client, settings):
    settings.SYGET_INTEROP_API_TOKEN = "jeton-synthetique-callback"
    reponse = client.post(
        f"/api/interop/seances/{registre.seance_uuid}/notifier-pointage/",
        data=json.dumps({"etat_pointage": "CLOTUREE", "nb_pointages": 1}),
        content_type="application/json",
    )
    assert reponse.status_code == 401
    registre.refresh_from_db()
    assert (registre.statut, registre.etat_pointage, registre.version) == ("PUBLIEE", "AUCUN", 1)
    assert not registre.instantanes_attendus.exists()
    assert _publication_seule(registre)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "payload",
    [
        b"[]",
        b'"texte"',
        b"\xff",
        b'{"etat_pointage":"CLOTUREE","nb_pointages":' + b"9" * 5000 + b"}",
        pytest.param(b'{"etat_pointage":' + b"[" * 2000 + b"0" + b"]" * 2000 + b"}", id="json-trop-imbrique"),
        {"etat_pointage": 3, "nb_pointages": 1},
        {"etat_pointage": "INVALIDE", "nb_pointages": 0},
        {"etat_pointage": "CLOTUREE", "nb_pointages": "invalide"},
        {"etat_pointage": "CLOTUREE", "nb_pointages": -1},
        {"etat_pointage": "CLOTUREE", "nb_pointages": "-1"},
        {"etat_pointage": "CLOTUREE", "nb_pointages": 1.5},
        {"etat_pointage": "CLOTUREE", "nb_pointages": True},
        {"etat_pointage": "CLOTUREE", "nb_pointages": 2**31},
        {"etat_pointage": "CLOTUREE", "nb_pointages": "9" * 100},
    ],
)
def test_callback_invalide_rejete_sans_mutation(registre, appeler, client, payload):
    client.raise_request_exception = False
    avant = (registre.version, registre.statut, registre.etat_pointage, registre.nb_pointages_signales)
    reponse = appeler(payload)
    assert reponse.status_code == 400
    registre.refresh_from_db()
    assert (registre.version, registre.statut, registre.etat_pointage, registre.nb_pointages_signales) == avant
    assert not registre.instantanes_attendus.exists()
    assert _publication_seule(registre)


@pytest.mark.django_db
@pytest.mark.parametrize("nombre", [-1, 1.5, True, 2**31, None, "1"])
def test_service_refuse_nombre_invalide_sans_mutation(registre, nombre):
    with pytest.raises(ValidationError):
        notifier_etat_pointage_depuis_presences_qr(
            str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=nombre
        )
    registre.refresh_from_db()
    assert registre.statut == "PUBLIEE"
    assert registre.version == 1
    assert _publication_seule(registre)


@pytest.mark.django_db
def test_etat_historique_inconnu_est_preserve_et_callback_en_quarantaine(registre):
    registre.etat_pointage = "NON_RECONNU"
    registre.save(update_fields=["etat_pointage"])
    resultat = notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
    assert isinstance(resultat, CallbackEnQuarantaine)
    registre.refresh_from_db()
    assert (registre.statut, registre.etat_pointage, registre.version) == ("PUBLIEE", "NON_RECONNU", 1)
    assert registre.est_verrouillee_par_pointage
    assert registre.notifications_pointage_quarantaine.get().motif == "ETAT_ENREGISTRE_INVALIDE"
    assert not registre.instantanes_attendus.exists()
    assert _publication_seule(registre)
