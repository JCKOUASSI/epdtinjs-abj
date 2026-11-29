"""Consultation d'une clôture à partir de l'événement conservé, sur données fictives."""

import copy
import datetime

import pytest

from apps.auditeurs.models import Auditeur
from apps.groupes.models import Groupe, GroupeAuditeur
from apps.injs_lmd.models import SalleProfilINJS, SeancePublicationRegistry, SyncOutboxEvent
from apps.injs_lmd.services import sync_presences
from apps.injs_lmd.services.sync_presences import (
    construire_payload_synchronisation,
    notifier_etat_pointage_depuis_presences_qr,
    publier_seance,
)
from apps.parametrage.models import Salle
from apps.seances.models import Seance


@pytest.fixture
def historique_cloture(formation, module_referentiel, auditeur):
    groupe = Groupe.objects.create(formation=formation, nom="GROUPE-CLOTURE-FICTIF")
    GroupeAuditeur.objects.create(groupe=groupe, auditeur=auditeur)
    salle = Salle.objects.create(nom="SALLE-CLOTURE-FICTIVE")
    profil = SalleProfilINJS.objects.create(
        salle=salle, latitude="5.100000", longitude="-3.900000", rayon_geofence_m=150
    )
    seance = Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        salle=salle,
        salle_nom=salle.nom,
        date=datetime.date(2099, 1, 5),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    registre, _ = publier_seance(seance)
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=1)
    registre.refresh_from_db()
    evenement = registre.evenements_sync.get(event_type="SEANCE_CLOTUREE")
    return registre, evenement, groupe, profil, auditeur


@pytest.fixture
def acces_interop(settings):
    settings.SYGET_INTEROP_API_TOKEN = "jeton-snapshot-fictif"
    return {"HTTP_AUTHORIZATION": "Bearer jeton-snapshot-fictif"}


def _url(route, registre):
    base = f"/api/interop/seances/{registre.seance_uuid}/"
    return {"detail": base, "liste": "/api/interop/seances/", "attendus": base + "etudiants-attendus/"}[route]


def _attendu_snapshot(evenement):
    payload = copy.deepcopy(evenement.payload)
    payload["event_type"] = "SNAPSHOT"
    payload["idempotency_key"] = f"syget:{payload['seance_uuid']}:v{payload['version']}:SNAPSHOT"
    return payload


@pytest.mark.django_db
def test_lectures_cloturees_reutilisent_le_payload_fige(historique_cloture, client, acces_interop):
    registre, evenement, groupe, profil, premier = historique_cloture
    evenement_original = copy.deepcopy(evenement.payload)
    attendu = _attendu_snapshot(evenement)
    assert attendu["attendus"]["effectif"] == 1
    assert attendu["salle"]["geolocalisation"]["latitude"] == 5.1

    # Ces changements fictifs représentent des mutations indirectes ultérieures.
    profil.latitude = "6.100000"
    profil.save(update_fields=["latitude"])
    Groupe.objects.filter(pk=groupe.pk).update(nom="GROUPE-RENOMME-FICTIF")
    GroupeAuditeur.objects.filter(groupe=groupe, auditeur=premier).delete()
    second = Auditeur.objects.create(matricule="AUTRE-SNAPSHOT-FICTIF", nom="Autre", prenom="Étudiant")
    GroupeAuditeur.objects.create(groupe=groupe, auditeur=second)

    detail = client.get(_url("detail", registre), **acces_interop)
    liste = client.get(_url("liste", registre), **acces_interop)
    attendus = client.get(_url("attendus", registre), **acces_interop)
    assert detail.status_code == liste.status_code == attendus.status_code == 200
    assert detail.json() == attendu
    assert liste.json() == {"count": 1, "seances": [attendu]}
    assert attendus.json() == {
        "seance_uuid": str(registre.seance_uuid),
        "statut": "CLOTUREE",
        "version": registre.version,
        "effectif": 1,
        "etudiants_attendus": evenement_original["attendus"]["liste"],
    }
    evenement.refresh_from_db()
    registre.refresh_from_db()
    assert evenement.payload == evenement_original
    assert registre.version == 2 and registre.evenements_sync.count() == 2


@pytest.mark.django_db
def test_snapshot_recharge_un_registre_devenu_perime(formation, module_referentiel):
    groupe = Groupe.objects.create(formation=formation, nom="GROUPE-PERIME-FICTIF")
    seance = Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        date=datetime.date(2099, 1, 5),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    registre_perime, _ = publier_seance(seance)
    notifier_etat_pointage_depuis_presences_qr(str(registre_perime.seance_uuid), etat_pointage="CLOTUREE")
    # L'objet reste celui lu avant le callback ; seul l'événement clôturé fait foi.
    assert registre_perime.statut == "PUBLIEE" and registre_perime.version == 1
    Groupe.objects.filter(pk=groupe.pk).update(nom="NOM-APRES-CLOTURE")
    evenement = registre_perime.evenements_sync.get(event_type="SEANCE_CLOTUREE")
    assert construire_payload_synchronisation(registre_perime, event_type="SNAPSHOT") == _attendu_snapshot(evenement)


@pytest.mark.django_db
def test_snapshot_retourne_une_copie_sans_modifier_evenement(historique_cloture):
    registre, evenement, _groupe, _profil, _auditeur = historique_cloture
    original = copy.deepcopy(evenement.payload)
    snapshot = construire_payload_synchronisation(registre, event_type="SNAPSHOT")
    snapshot["salle"]["salle_nom"] = "MODIFICATION-FICTIVE"
    snapshot["attendus"]["liste"].clear()
    evenement.refresh_from_db()
    assert evenement.payload == original
    assert construire_payload_synchronisation(registre, event_type="SNAPSHOT") == _attendu_snapshot(evenement)


@pytest.mark.django_db
@pytest.mark.parametrize("route", ["detail", "liste", "attendus"])
def test_changement_de_version_pendant_lecture_est_refuse(
    formation, module_referentiel, client, acces_interop, monkeypatch, route
):
    groupe = Groupe.objects.create(formation=formation, nom="GROUPE-LECTURE-FICTIF")
    seance = Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        date=datetime.date(2099, 1, 5),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    registre, _ = publier_seance(seance)
    resoudre_original = sync_presences.resoudre_auditeurs_attendus

    def modifier_pendant_lecture(reg):
        # Écriture fictive intercalée entre les deux lectures de l'état.
        SeancePublicationRegistry.objects.filter(pk=reg.pk).update(statut="MODIFIEE", version=2)
        return resoudre_original(reg)

    monkeypatch.setattr(sync_presences, "resoudre_auditeurs_attendus", modifier_pendant_lecture)
    reponse = client.get(_url(route, registre), **acces_interop)
    assert reponse.status_code == 409
    assert reponse.json()["seance_uuid"] == str(registre.seance_uuid)
    assert "recommencez" in reponse.json()["detail"].lower()


@pytest.mark.django_db
@pytest.mark.parametrize("route", ["detail", "liste", "attendus"])
@pytest.mark.parametrize(
    "anomalie",
    [
        "absent",
        "doublon",
        "doublon_autre_version",
        "version_evenement",
        "uuid_payload",
        "version_payload",
        "cle_payload",
        "type_payload",
        "statut_payload",
        "etat_payload",
        "effectif",
        "attendus_malformes",
        "identite_manquante",
        "identite_double",
        "champ_manquant",
        "champ_interne_manquant",
        "groupe_incomplet",
        "mutualisation_contradictoire",
    ],
)
def test_historique_cloture_incomplet_ou_incoherent_est_refuse(
    historique_cloture, client, acces_interop, route, anomalie
):
    registre, evenement, _groupe, _profil, _auditeur = historique_cloture
    payload = copy.deepcopy(evenement.payload)
    if anomalie == "absent":
        evenement.delete()
    elif anomalie in {"doublon", "doublon_autre_version"}:
        SyncOutboxEvent.objects.create(
            registre=registre,
            event_type="SEANCE_CLOTUREE",
            seance_version=registre.version + int(anomalie == "doublon_autre_version"),
            idempotency_key="cle-contradictoire-fictive",
            payload=payload,
        )
    elif anomalie == "version_evenement":
        evenement.seance_version += 1
        evenement.save(update_fields=["seance_version"])
    else:
        if anomalie == "uuid_payload":
            payload["seance_uuid"] = "00000000-0000-4000-8000-000000000001"
        elif anomalie == "version_payload":
            payload["version"] += 1
        elif anomalie == "cle_payload":
            payload["idempotency_key"] = "cle-contradictoire-fictive"
        elif anomalie == "type_payload":
            payload["event_type"] = "SEANCE_PUBLIEE"
        elif anomalie == "statut_payload":
            payload["statut"] = "PUBLIEE"
        elif anomalie == "etat_payload":
            payload["etat_pointage"] = "AUCUN"
        elif anomalie == "effectif":
            payload["attendus"]["effectif"] += 1
        elif anomalie == "attendus_malformes":
            payload["attendus"]["liste"] = None
        elif anomalie == "identite_manquante":
            del payload["attendus"]["liste"][0]["syget_auditeur_id"]
        elif anomalie == "identite_double":
            payload["attendus"]["liste"].append(copy.deepcopy(payload["attendus"]["liste"][0]))
            payload["attendus"]["effectif"] += 1
        elif anomalie == "champ_manquant":
            del payload["programmation"]
        elif anomalie == "champ_interne_manquant":
            del payload["programmation"]["date"]
        elif anomalie == "groupe_incomplet":
            del payload["groupes"][0]["nom"]
        elif anomalie == "mutualisation_contradictoire":
            payload["est_mutualisee"] = not payload["est_mutualisee"]
        evenement.payload = payload
        evenement.save(update_fields=["payload"])

    reponse = client.get(_url(route, registre), **acces_interop)
    assert reponse.status_code == 409
    assert reponse.json()["seance_uuid"] == str(registre.seance_uuid)
    assert "historique" in reponse.json()["detail"].lower()
