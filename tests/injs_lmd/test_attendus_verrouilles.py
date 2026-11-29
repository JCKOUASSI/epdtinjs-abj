"""Attendus figés par séance dès le premier signal de pointage, données fictives."""

import copy
import datetime
import json
from io import StringIO

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext

from apps.auditeurs.models import Auditeur
from apps.groupes.models import Groupe, GroupeAuditeur
from apps.groupes.repositories import ConfigGroupeRepository, GroupeRepository, JourCoursRepository
from apps.groupes.services import GroupeService
from apps.injs_lmd.models import InstantaneAttendusSeance, SeancePublicationRegistry, SyncOutboxEvent
from apps.injs_lmd.services.sync_presences import (
    InstantaneAttendusIndisponible,
    LectureInteropConflit,
    annuler_ou_supprimer_seance,
    construire_payload_synchronisation,
    depublier_seance,
    enregistrer_modification_seance,
    notifier_etat_pointage_depuis_presences_qr,
    preparer_regeneration_groupe,
    publier_seance,
    reconcilier_registres_apres_regeneration,
    reprogrammer_seance_annulee,
    resoudre_auditeurs_attendus,
    synchroniser_snapshot_registre,
)
from apps.seances.models import Seance


@pytest.fixture
def seance_publiee(formation, module_referentiel, auditeur):
    groupe = Groupe.objects.create(formation=formation, nom="GROUPE-POINTAGE-FICTIF")
    GroupeAuditeur.objects.create(groupe=groupe, auditeur=auditeur)
    seance = Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        date=datetime.date(2099, 1, 5),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    registre, evenement = publier_seance(seance)
    return seance, registre, evenement, auditeur


@pytest.fixture
def seance_brouillon(formation, module_referentiel):
    groupe = Groupe.objects.create(formation=formation, nom="BROUILLON-HISTOIRE-FICTIF")
    seance = Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        date=datetime.date(2099, 1, 8),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    return seance, synchroniser_snapshot_registre(seance)


@pytest.fixture
def acces_interop(settings):
    settings.SYGET_INTEROP_API_TOKEN = "jeton-attendus-fictif"
    return {"HTTP_AUTHORIZATION": "Bearer jeton-attendus-fictif"}


def _service_groupes():
    return GroupeService(GroupeRepository(), ConfigGroupeRepository(), JourCoursRepository())


def _url(route, registre):
    base = f"/api/interop/seances/{registre.seance_uuid}/"
    return {"detail": base, "liste": "/api/interop/seances/", "attendus": base + "etudiants-attendus/"}[route]


@pytest.mark.django_db
@pytest.mark.parametrize("etat,nombre", [("OUVERTE_EN_COURS", 0), ("DEJA_POINTEE", 1), ("AUCUN", 1)])
def test_debut_pointage_fige_cette_seance_mais_pas_les_suivantes(seance_publiee, etat, nombre, client, acces_interop):
    seance, registre, publication, premier = seance_publiee
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage=etat, nb_pointages=nombre)
    registre.refresh_from_db()
    debut = registre.instantanes_attendus.get(motif="DEBUT_POINTAGE")
    attendus_figes = copy.deepcopy(debut.attendus_json)
    assert debut.version_seance == 1 and debut.effectif == len(attendus_figes) == 1
    assert attendus_figes == publication.payload["attendus"]["liste"]

    second = Auditeur.objects.create(matricule="SECOND-POINTAGE-FICTIF", nom="Second", prenom="Étudiant")
    service = _service_groupes()
    service.retirer_auditeur(seance.groupe_id, premier.pk)
    service.ajouter_auditeur(seance.groupe_id, second.pk)
    # Les données d'identité historiques restent elles aussi celles photographiées.
    Auditeur.objects.filter(pk=premier.pk).update(nom="NOM-APRES-POINTAGE")
    assert resoudre_auditeurs_attendus(registre) == attendus_figes
    snapshot = construire_payload_synchronisation(registre, event_type="SNAPSHOT")
    assert snapshot["attendus"]["liste"] == attendus_figes
    for route in ("detail", "liste", "attendus"):
        reponse = client.get(_url(route, registre), **acces_interop)
        assert reponse.status_code == 200
        payload = reponse.json()
        if route == "liste":
            assert payload["seances"][0]["attendus"]["liste"] == attendus_figes
        elif route == "detail":
            assert payload["attendus"]["liste"] == attendus_figes
        else:
            assert payload["etudiants_attendus"] == attendus_figes
    assert registre.version == 1 and registre.evenements_sync.count() == 1

    # Des rejeux ou une progression de l'état ne refont pas la photographie.
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="DEJA_POINTEE", nb_pointages=2)
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="AUCUN", nb_pointages=0)
    assert registre.instantanes_attendus.filter(motif="DEBUT_POINTAGE").count() == 1
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=2)
    registre.refresh_from_db()
    assert registre.instantanes_attendus.get(motif="CLOTURE").attendus_json == attendus_figes
    assert registre.evenements_sync.get(event_type="SEANCE_CLOTUREE").payload["attendus"]["liste"] == attendus_figes
    assert resoudre_auditeurs_attendus(registre) == attendus_figes

    future = Seance.objects.create(
        groupe=seance.groupe,
        module=seance.module,
        date=datetime.date(2099, 1, 6),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    _, nouvel_evenement = publier_seance(future)
    assert [a["syget_auditeur_id"] for a in nouvel_evenement.payload["attendus"]["liste"]] == [second.pk]


@pytest.mark.django_db
def test_erreur_photo_debut_annule_entierement_le_callback(seance_publiee, monkeypatch):
    _seance, registre, _publication, _premier = seance_publiee

    def echouer(**kwargs):
        raise RuntimeError("photographie fictive interrompue")

    monkeypatch.setattr(InstantaneAttendusSeance.objects, "create", echouer)
    with pytest.raises(RuntimeError, match="photographie fictive"):
        notifier_etat_pointage_depuis_presences_qr(
            str(registre.seance_uuid), etat_pointage="OUVERTE_EN_COURS", nb_pointages=0
        )
    registre.refresh_from_db()
    assert (registre.statut, registre.etat_pointage, registre.nb_pointages_signales, registre.version) == (
        "PUBLIEE",
        "AUCUN",
        0,
        1,
    )
    assert not registre.instantanes_attendus.filter(motif="DEBUT_POINTAGE").exists()
    assert registre.evenements_sync.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    "anomalie", ["absent", "doublon", "version", "effectif", "liste", "identite_manquante", "identite_double"]
)
@pytest.mark.parametrize("route", ["detail", "liste", "attendus", "cloture"])
def test_attendus_debut_manquants_ou_incoherents_sont_refuses(seance_publiee, client, acces_interop, anomalie, route):
    _seance, registre, _publication, _premier = seance_publiee
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="OUVERTE_EN_COURS")
    registre.refresh_from_db()
    debut = registre.instantanes_attendus.get(motif="DEBUT_POINTAGE")
    if anomalie == "absent":
        debut.delete()
    elif anomalie == "doublon":
        InstantaneAttendusSeance.objects.create(
            registre=registre,
            version_seance=debut.version_seance,
            motif="DEBUT_POINTAGE",
            effectif=debut.effectif,
            attendus_json=debut.attendus_json,
        )
    else:
        if anomalie == "version":
            debut.version_seance += 1
        elif anomalie == "effectif":
            debut.effectif += 1
        elif anomalie == "identite_manquante":
            del debut.attendus_json[0]["syget_auditeur_id"]
        elif anomalie == "identite_double":
            debut.attendus_json.append(copy.deepcopy(debut.attendus_json[0]))
            debut.effectif += 1
        else:
            debut.attendus_json = {"malforme": True}
        debut.save()

    if route == "cloture":
        reponse = client.post(
            f"/api/interop/seances/{registre.seance_uuid}/notifier-pointage/",
            data=json.dumps({"etat_pointage": "CLOTUREE", "nb_pointages": 1}),
            content_type="application/json",
            **acces_interop,
        )
    else:
        reponse = client.get(_url(route, registre), **acces_interop)
    assert reponse.status_code == 409
    assert reponse.json()["seance_uuid"] == str(registre.seance_uuid)
    registre.refresh_from_db()
    assert (registre.statut, registre.etat_pointage, registre.version) == ("PUBLIEE", "OUVERTE_EN_COURS", 1)
    assert not registre.instantanes_attendus.filter(motif="CLOTURE").exists()
    assert not registre.evenements_sync.filter(event_type="SEANCE_CLOTUREE").exists()


@pytest.mark.django_db
def test_photo_correspond_a_la_reception_pas_a_la_publication(seance_publiee, client, acces_interop):
    seance, registre_perime, publication, premier = seance_publiee
    second = Auditeur.objects.create(matricule="AVANT-OUVERTURE-FICTIF", nom="Avant", prenom="Deux")
    GroupeAuditeur.objects.create(groupe=seance.groupe, auditeur=second)
    notifier_etat_pointage_depuis_presences_qr(str(registre_perime.seance_uuid), etat_pointage="OUVERTE_EN_COURS")
    GroupeAuditeur.objects.filter(groupe=seance.groupe, auditeur=premier).delete()

    # L'instance n'a pas été rafraîchie ; la lecture interop doit la recharger.
    assert registre_perime.etat_pointage == "AUCUN"
    snapshot = construire_payload_synchronisation(registre_perime, event_type="SNAPSHOT")
    assert len(publication.payload["attendus"]["liste"]) == 1
    assert {a["syget_auditeur_id"] for a in snapshot["attendus"]["liste"]} == {premier.pk, second.pk}
    reponse = client.get(_url("attendus", registre_perime), **acces_interop)
    assert reponse.status_code == 200
    assert reponse.json()["etudiants_attendus"] == snapshot["attendus"]["liste"]

    # Une copie modifiée par un appelant ne réécrit pas l'instantané.
    copie = resoudre_auditeurs_attendus(registre_perime)
    copie[0]["nom"] = "MODIFICATION-LOCALE-FICTIVE"
    copie.clear()
    assert len(resoudre_auditeurs_attendus(registre_perime)) == 2


@pytest.mark.django_db
def test_cloture_directe_et_notification_tardive_ne_creent_pas_de_photo_de_debut(seance_publiee, client, acces_interop):
    seance, registre, _publication, premier = seance_publiee
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=1)
    registre.refresh_from_db()
    evenement = registre.evenements_sync.get(event_type="SEANCE_CLOTUREE")
    attendu = copy.deepcopy(evenement.payload)
    GroupeAuditeur.objects.filter(groupe=seance.groupe, auditeur=premier).delete()
    notifier_etat_pointage_depuis_presences_qr(
        str(registre.seance_uuid), etat_pointage="OUVERTE_EN_COURS", nb_pointages=3
    )
    registre.refresh_from_db()
    evenement.refresh_from_db()
    assert (registre.statut, registre.etat_pointage, registre.version, registre.nb_pointages_signales) == (
        "CLOTUREE",
        "CLOTUREE",
        2,
        3,
    )
    assert not registre.instantanes_attendus.filter(motif="DEBUT_POINTAGE").exists()
    assert registre.instantanes_attendus.filter(motif="CLOTURE").count() == 1
    assert evenement.payload == attendu
    reponse = client.get(_url("attendus", registre), **acces_interop)
    assert reponse.status_code == 200 and reponse.json()["etudiants_attendus"] == attendu["attendus"]["liste"]


@pytest.mark.django_db
def test_union_de_groupes_mutualises_est_figee_au_debut(seance_publiee):
    seance, registre, _publication, premier = seance_publiee
    autre_groupe = Groupe.objects.create(formation=seance.groupe.formation, nom="AUTRE-GROUPE-FICTIF")
    second = Auditeur.objects.create(matricule="MUTUALISE-POINTAGE-FICTIF", nom="Autre", prenom="Étudiant")
    GroupeAuditeur.objects.create(groupe=autre_groupe, auditeur=premier)
    GroupeAuditeur.objects.create(groupe=autre_groupe, auditeur=second)
    registre.groupes_mutualises.add(autre_groupe)
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="OUVERTE_EN_COURS")
    registre.refresh_from_db()
    photo = registre.instantanes_attendus.get(motif="DEBUT_POINTAGE")
    assert {item["syget_auditeur_id"] for item in photo.attendus_json} == {premier.pk, second.pk}
    assert photo.effectif == 2

    GroupeAuditeur.objects.filter(groupe=autre_groupe, auditeur=second).delete()
    assert resoudre_auditeurs_attendus(registre) == photo.attendus_json
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
    evenement = registre.evenements_sync.get(event_type="SEANCE_CLOTUREE")
    assert evenement.payload["attendus"]["liste"] == photo.attendus_json


@pytest.mark.django_db
@pytest.mark.parametrize("etat,nombre", [("OUVERTE_EN_COURS", 0), ("DEJA_POINTEE", 0), ("AUCUN", 1)])
@pytest.mark.parametrize("route", ["detail", "liste", "attendus", "callback", "cloture"])
def test_registre_historiquement_protege_sans_photo_refuse_sans_reconstitution(
    seance_publiee, client, acces_interop, etat, nombre, route
):
    _seance, registre, publication, _premier = seance_publiee
    # Simule un registre antérieur au déploiement : une photo de publication ne
    # prouve pas les appartenances au début réel du pointage.
    registre.etat_pointage = etat
    registre.nb_pointages_signales = nombre
    registre.save(update_fields=["etat_pointage", "nb_pointages_signales"])
    if route in {"callback", "cloture"}:
        reponse = client.post(
            f"/api/interop/seances/{registre.seance_uuid}/notifier-pointage/",
            data=json.dumps({"etat_pointage": "CLOTUREE" if route == "cloture" else "AUCUN", "nb_pointages": 5}),
            content_type="application/json",
            **acces_interop,
        )
    else:
        reponse = client.get(_url(route, registre), **acces_interop)
    assert reponse.status_code == 409
    assert reponse.json()["seance_uuid"] == str(registre.seance_uuid)
    registre.refresh_from_db()
    assert (registre.statut, registre.etat_pointage, registre.nb_pointages_signales, registre.version) == (
        "PUBLIEE",
        etat,
        nombre,
        1,
    )
    assert list(registre.instantanes_attendus.values_list("motif", flat=True)) == ["PUBLICATION"]
    assert registre.evenements_sync.count() == 1
    publication.refresh_from_db()
    assert publication.event_type == "SEANCE_PUBLIEE"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "route", ["detail", "liste", "attendus", "ouverture", "cloture", "publication_unitaire", "publication_groupe"]
)
def test_photo_de_debut_sans_etat_protege_est_un_conflit(seance_publiee, client, acces_interop, route):
    seance, registre, publication, _premier = seance_publiee
    InstantaneAttendusSeance.objects.create(
        registre=registre,
        version_seance=registre.version,
        motif="DEBUT_POINTAGE",
        effectif=publication.payload["attendus"]["effectif"],
        attendus_json=publication.payload["attendus"]["liste"],
    )
    if route in {"ouverture", "cloture"}:
        reponse = client.post(
            f"/api/interop/seances/{registre.seance_uuid}/notifier-pointage/",
            data=json.dumps({"etat_pointage": "OUVERTE_EN_COURS" if route == "ouverture" else "CLOTUREE"}),
            content_type="application/json",
            **acces_interop,
        )
    elif route == "publication_unitaire":
        reponse = client.post(f"/api/interop/seances/syget/{seance.pk}/publier/", **acces_interop)
    elif route == "publication_groupe":
        reponse = client.post(f"/api/interop/groupes/{seance.groupe_id}/publier/", **acces_interop)
    else:
        reponse = client.get(_url(route, registre), **acces_interop)
    assert reponse.status_code == 409
    assert reponse.json()["seance_uuid"] == str(registre.seance_uuid)
    registre.refresh_from_db()
    assert (registre.statut, registre.etat_pointage, registre.version) == ("PUBLIEE", "AUCUN", 1)
    assert registre.instantanes_attendus.filter(motif="DEBUT_POINTAGE").count() == 1
    assert not registre.instantanes_attendus.filter(motif="CLOTURE").exists()
    assert registre.evenements_sync.count() == 1


@pytest.mark.django_db
def test_republication_d_une_seance_ouverte_ne_reecrit_pas_le_registre(seance_publiee):
    seance, registre, publication, _premier = seance_publiee
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="OUVERTE_EN_COURS")
    # Écriture directe simulant un parcours non couvert par les gardes.
    Seance.objects.filter(pk=seance.pk).update(salle_nom="SALLE-ALTEREE-FICTIVE")
    reg_rejoue, evenement = publier_seance(seance)
    reg_rejoue.refresh_from_db()
    assert evenement.pk == publication.pk
    assert reg_rejoue.snapshot_salle_nom == registre.snapshot_salle_nom
    assert reg_rejoue.version == 1 and reg_rejoue.evenements_sync.count() == 1


@pytest.mark.django_db
def test_pointage_tardif_apres_depublication_interdit_republication(seance_publiee, client, acces_interop):
    from apps.injs_lmd.services.sync_presences import depublier_seance

    seance, registre, _publication, _premier = seance_publiee
    depublier_seance(registre)
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="OUVERTE_EN_COURS")
    registre.refresh_from_db()
    assert (registre.statut, registre.etat_pointage, registre.version) == ("DEPUBLIEE", "OUVERTE_EN_COURS", 2)
    reponse = client.post(f"/api/interop/seances/syget/{seance.pk}/publier/", **acces_interop)
    assert reponse.status_code == 409
    registre.refresh_from_db()
    assert (registre.statut, registre.etat_pointage, registre.version) == ("DEPUBLIEE", "OUVERTE_EN_COURS", 2)
    assert registre.instantanes_attendus.filter(motif="DEBUT_POINTAGE", version_seance=2).count() == 1
    assert not registre.evenements_sync.filter(event_type="SEANCE_PUBLIEE", seance_version=3).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("etat,nombre", [("OUVERTE_EN_COURS", 0), ("DEJA_POINTEE", 0), ("AUCUN", 1)])
@pytest.mark.parametrize("passer_objet_perime", [False, True])
def test_synchroniseur_refuse_de_reecrire_un_registre_protege(seance_publiee, etat, nombre, passer_objet_perime):
    from apps.injs_lmd.services.sync_presences import SeanceVerrouilleeError, synchroniser_snapshot_registre

    seance, registre_perime, _publication, _premier = seance_publiee
    notifier_etat_pointage_depuis_presences_qr(
        str(registre_perime.seance_uuid), etat_pointage=etat, nb_pointages=nombre
    )
    Seance.objects.filter(pk=seance.pk).update(salle_nom="SALLE-ALTEREE-FICTIVE")
    arguments = {"registre_existant": registre_perime} if passer_objet_perime else {}
    with pytest.raises(SeanceVerrouilleeError):
        synchroniser_snapshot_registre(seance, **arguments)
    registre_perime.refresh_from_db()
    assert registre_perime.snapshot_salle_nom == ""
    assert registre_perime.version == 1 and registre_perime.evenements_sync.count() == 1


@pytest.mark.django_db
def test_publication_de_groupe_annule_le_lot_si_historique_protege_incomplet(seance_publiee, client, acces_interop):
    seance, registre, _publication, _premier = seance_publiee
    nouvelle = Seance.objects.create(
        groupe=seance.groupe,
        module=seance.module,
        date=datetime.date(2099, 1, 4),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    # Ancien registre protégé sans photo de début, non reconstituable.
    registre.etat_pointage = "OUVERTE_EN_COURS"
    registre.save(update_fields=["etat_pointage"])
    reponse = client.post(f"/api/interop/groupes/{seance.groupe_id}/publier/", **acces_interop)
    assert reponse.status_code == 409 and reponse.json()["seance_uuid"] == str(registre.seance_uuid)
    assert not hasattr(nouvelle, "registre_publication")
    assert registre.evenements_sync.count() == 1


@pytest.mark.django_db
def test_modification_publiee_refuse_photo_debut_orpheline_sans_evenement(seance_publiee):
    seance, registre, _, _ = seance_publiee
    InstantaneAttendusSeance.objects.create(
        registre=registre, version_seance=registre.version, motif="DEBUT_POINTAGE", attendus_json=[], effectif=0
    )
    ancienne_version = registre.version
    avant = SyncOutboxEvent.objects.filter(registre=registre).count()
    seance.salle_nom = "Salle modifiée"
    seance.save(update_fields=["salle_nom"])

    with pytest.raises(InstantaneAttendusIndisponible):
        enregistrer_modification_seance(seance, empreinte_avant={"salle_nom": "ancienne salle"})

    registre.refresh_from_db()
    assert registre.version == ancienne_version
    assert SyncOutboxEvent.objects.filter(registre=registre).count() == avant


@pytest.mark.django_db
def test_depublication_refuse_photo_debut_orpheline_sans_evenement(seance_publiee):
    _, registre, _, _ = seance_publiee
    InstantaneAttendusSeance.objects.create(
        registre=registre, version_seance=registre.version, motif="DEBUT_POINTAGE", attendus_json=[], effectif=0
    )
    avant = SyncOutboxEvent.objects.filter(registre=registre).count()
    with pytest.raises(InstantaneAttendusIndisponible):
        depublier_seance(registre)
    registre.refresh_from_db()
    assert registre.version == 1
    assert registre.statut == "PUBLIEE"
    assert SyncOutboxEvent.objects.filter(registre=registre).count() == avant


@pytest.mark.django_db
def test_depublication_api_renvoie_la_version_et_le_statut_de_l_evenement(seance_publiee, client, acces_interop):
    _, registre, _, _ = seance_publiee
    response = client.post(f"/api/interop/seances/{registre.seance_uuid}/depublier/", **acces_interop)
    assert response.status_code == 200
    contenu = response.json()
    evenement = SyncOutboxEvent.objects.get(pk=contenu["event_id"])
    assert contenu["statut"] == evenement.payload["statut"] == "DEPUBLIEE"
    assert contenu["version"] == evenement.seance_version == evenement.payload["version"] == 2
    assert contenu["event_type"] == evenement.event_type == "SEANCE_DEPUBLIEE"
    assert contenu["seance_uuid"] == str(registre.seance_uuid)


@pytest.mark.django_db
def test_reponse_depublication_designe_son_evenement_si_une_cloture_suit(
    seance_publiee, client, acces_interop, monkeypatch
):
    from apps.injs_lmd import api_views

    _, registre, _, _ = seance_publiee
    depublier = api_views.depublier_seance

    def depublier_puis_cloturer(*args, **kwargs):
        evenement = depublier(*args, **kwargs)
        notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
        return evenement

    monkeypatch.setattr(api_views, "depublier_seance", depublier_puis_cloturer)
    response = client.post(f"/api/interop/seances/{registre.seance_uuid}/depublier/", **acces_interop)
    assert response.status_code == 200
    assert (response.json()["statut"], response.json()["version"]) == ("DEPUBLIEE", 2)
    registre.refresh_from_db()
    assert (registre.statut, registre.version) == ("CLOTUREE", 3)


@pytest.mark.django_db
def test_depublication_api_signale_conflit_de_photo_orpheline(seance_publiee, client, acces_interop):
    _, registre, _, _ = seance_publiee
    InstantaneAttendusSeance.objects.create(
        registre=registre, version_seance=registre.version, motif="DEBUT_POINTAGE", attendus_json=[], effectif=0
    )
    response = client.post(f"/api/interop/seances/{registre.seance_uuid}/depublier/", **acces_interop)
    assert response.status_code == 409
    assert response.json()["seance_uuid"] == str(registre.seance_uuid)
    registre.refresh_from_db()
    assert registre.version == 1 and registre.statut == "PUBLIEE"
    assert registre.evenements_sync.count() == 1


@pytest.mark.django_db
def test_depublication_ui_signale_conflit_sans_evenement(seance_publiee, admin_client):
    from django.urls import reverse

    _, registre, _, _ = seance_publiee
    InstantaneAttendusSeance.objects.create(
        registre=registre, version_seance=registre.version, motif="DEBUT_POINTAGE", attendus_json=[], effectif=0
    )
    response = admin_client.post(reverse("injs_lmd:depublier_seance_ui", args=[registre.seance_uuid]))
    assert response.status_code == 302
    assert any("historique des attendus" in str(message).lower() for message in response.wsgi_request._messages)
    registre.refresh_from_db()
    assert registre.version == 1 and registre.statut == "PUBLIEE" and registre.evenements_sync.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["suppression", "regeneration", "synchronisation", "publication"])
@pytest.mark.parametrize(
    "historique",
    [
        "photo",
        "evenement",
        "reprogrammation",
        "origine",
        "statut",
        "etat",
        "payload",
        "payload_malforme",
        "version",
        "publication_meta",
        "motif",
    ],
)
def test_brouillon_incoherent_ne_perd_pas_son_historique(seance_brouillon, operation, historique):
    seance, registre = seance_brouillon
    if historique == "photo":
        InstantaneAttendusSeance.objects.create(
            registre=registre, version_seance=1, motif="DEBUT_POINTAGE", effectif=0, attendus_json=[]
        )
    elif historique == "evenement":
        SyncOutboxEvent.objects.create(
            registre=registre,
            event_type="SEANCE_PUBLIEE",
            seance_version=1,
            idempotency_key="evenement-brouillon-fictif",
            payload={},
        )
    elif historique == "reprogrammation":
        SeancePublicationRegistry.objects.create(formation=registre.formation, seance_origine=registre)
    elif historique == "origine":
        registre.seance_origine = SeancePublicationRegistry.objects.create(formation=registre.formation)
        registre.save(update_fields=["seance_origine"])
    elif historique == "statut":
        registre.statut = "ANNULEE"
        registre.save(update_fields=["statut"])
    elif historique == "etat":
        registre.etat_pointage = "ETAT_INCONNU"
        registre.save(update_fields=["etat_pointage"])
    elif historique in {"payload", "payload_malforme"}:
        registre.dernier_payload = {"historique": "fictif"} if historique == "payload" else []
        registre.save(update_fields=["dernier_payload"])
    elif historique == "publication_meta":
        registre.published_at = datetime.datetime(2099, 1, 1, tzinfo=datetime.timezone.utc)
        registre.save(update_fields=["published_at"])
    elif historique == "motif":
        registre.motif_annulation = "Motif fictif"
        registre.save(update_fields=["motif_annulation"])
    else:
        registre.version = 2
        registre.save(update_fields=["version"])

    sortie = StringIO()
    with pytest.raises(CommandError, match="incohérences interop"):
        call_command("auditer_historiques_interop", stdout=sortie)
    rapport = json.loads(sortie.getvalue())
    diagnostic = next(x for x in rapport["details"] if x["seance_uuid"] == str(registre.seance_uuid))
    assert "REGISTRE_JAMAIS_PUBLIE_NON_VIDE" in diagnostic["anomalies"]

    with pytest.raises(LectureInteropConflit), transaction.atomic():
        if operation == "suppression":
            annuler_ou_supprimer_seance(seance)
        elif operation == "regeneration":
            _, preparation = preparer_regeneration_groupe(seance.groupe_id)
            reconcilier_registres_apres_regeneration(seance.groupe_id, [], preparation)
        elif operation == "synchronisation":
            synchroniser_snapshot_registre(seance)
        else:
            publier_seance(seance)

    assert Seance.objects.filter(pk=seance.pk).exists()
    registre.refresh_from_db()
    assert registre.seance_id == seance.pk
    if historique == "photo":
        assert registre.instantanes_attendus.filter(motif="DEBUT_POINTAGE").exists()
    elif historique == "evenement":
        assert registre.evenements_sync.filter(idempotency_key="evenement-brouillon-fictif").exists()
    elif historique == "reprogrammation":
        assert registre.reprogrammations.count() == 1
    elif historique == "origine":
        assert registre.seance_origine_id is not None
    elif historique == "statut":
        assert registre.statut == "ANNULEE"
    elif historique == "etat":
        assert registre.etat_pointage == "ETAT_INCONNU"
    elif historique == "payload":
        assert registre.dernier_payload == {"historique": "fictif"}
    elif historique == "payload_malforme":
        assert registre.dernier_payload == []
    elif historique == "publication_meta":
        assert registre.published_at is not None
    elif historique == "motif":
        assert registre.motif_annulation == "Motif fictif"
    else:
        assert registre.version == 2


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["synchronisation", "publication", "publication_api", "publication_groupe"])
def test_publication_refuse_brouillon_avec_evenement_et_conserve_ses_traces(
    seance_brouillon, operation, client, acces_interop
):
    seance, registre = seance_brouillon
    ancien_payload = {"historique": "fictif"}
    registre.dernier_payload = ancien_payload
    registre.save(update_fields=["dernier_payload"])
    ancien = SyncOutboxEvent.objects.create(
        registre=registre,
        event_type="SEANCE_PUBLIEE",
        seance_version=1,
        idempotency_key="publication-brouillon-fictive",
        payload={"conserve": True},
    )
    if operation in {"synchronisation", "publication"}:
        with pytest.raises(LectureInteropConflit):
            if operation == "synchronisation":
                synchroniser_snapshot_registre(seance)
            else:
                publier_seance(seance)
    else:
        url = (
            f"/api/interop/seances/syget/{seance.pk}/publier/"
            if operation == "publication_api"
            else f"/api/interop/groupes/{seance.groupe_id}/publier/"
        )
        response = client.post(url, **acces_interop)
        assert response.status_code == 409
        assert response.json()["seance_uuid"] == str(registre.seance_uuid)
    registre.refresh_from_db()
    ancien.refresh_from_db()
    assert registre.statut == "BROUILLON" and registre.version == 1
    assert registre.dernier_payload == ancien_payload
    assert ancien.payload == {"conserve": True}
    assert registre.evenements_sync.count() == 1 and not registre.instantanes_attendus.exists()


@pytest.mark.django_db
def test_caracterisation_callback_cloture_brouillon_suspect(seance_brouillon, client, acces_interop):
    """Limite connue à arbitrer : ce résultat ne constitue pas le comportement cible."""
    _, registre = seance_brouillon
    registre.dernier_payload = {"trace_preexistante": "fictive"}
    registre.save(update_fields=["dernier_payload"])
    ancien = SyncOutboxEvent.objects.create(
        registre=registre,
        event_type="SEANCE_PUBLIEE",
        seance_version=1,
        idempotency_key="callback-brouillon-fictif",
        payload={"conserve": True},
    )
    response = client.post(
        f"/api/interop/seances/{registre.seance_uuid}/notifier-pointage/",
        data=json.dumps({"etat_pointage": "CLOTUREE"}),
        content_type="application/json",
        **acces_interop,
    )
    assert response.status_code == 200
    registre.refresh_from_db()
    ancien.refresh_from_db()
    assert not registre.est_publiee_au_moins_une_fois and registre.statut == "CLOTUREE"
    assert registre.dernier_payload["event_type"] == "SEANCE_CLOTUREE"  # ancienne valeur écrasée
    assert ancien.payload == {"conserve": True}  # l'ancien événement reste présent
    sortie = StringIO()
    with pytest.raises(CommandError, match="incohérences interop"):
        call_command("auditer_historiques_interop", stdout=sortie)
    assert "REGISTRE_JAMAIS_PUBLIE_NON_VIDE" in sortie.getvalue()


@pytest.mark.django_db
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="Callback sur brouillon suspect : préserver les traces tout en protégeant le pointage reste à concevoir.",
)
def test_callback_brouillon_suspect_devrait_preserver_payload_et_protection(seance_brouillon, client, acces_interop):
    _, registre = seance_brouillon
    ancien_payload = {"trace_preexistante": "fictive"}
    registre.dernier_payload = ancien_payload
    registre.save(update_fields=["dernier_payload"])
    SyncOutboxEvent.objects.create(
        registre=registre,
        event_type="SEANCE_PUBLIEE",
        seance_version=1,
        idempotency_key="callback-brouillon-cible-fictive",
        payload={"conserve": True},
    )
    client.post(
        f"/api/interop/seances/{registre.seance_uuid}/notifier-pointage/",
        data=json.dumps({"etat_pointage": "CLOTUREE"}),
        content_type="application/json",
        **acces_interop,
    )
    registre.refresh_from_db()
    assert registre.dernier_payload == ancien_payload
    assert registre.est_verrouillee_par_pointage


@pytest.mark.django_db
def test_publication_de_groupe_annule_le_lot_si_un_brouillon_est_incoherent(seance_brouillon, client, acces_interop):
    seance, registre = seance_brouillon
    valide = Seance.objects.create(
        groupe=seance.groupe,
        module=seance.module,
        date=datetime.date(2099, 1, 7),  # avant le brouillon suspect dans le lot
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    ancien = SyncOutboxEvent.objects.create(
        registre=registre,
        event_type="SEANCE_PUBLIEE",
        seance_version=1,
        idempotency_key="lot-brouillon-fictif",
        payload={"conserve": True},
    )
    response = client.post(f"/api/interop/groupes/{seance.groupe_id}/publier/", **acces_interop)
    assert response.status_code == 409 and response.json()["seance_uuid"] == str(registre.seance_uuid)
    assert not SeancePublicationRegistry.objects.filter(seance=valide).exists()
    registre.refresh_from_db()
    ancien.refresh_from_db()
    assert registre.statut == "BROUILLON" and registre.dernier_payload == {}
    assert ancien.payload == {"conserve": True} and registre.evenements_sync.count() == 1


@pytest.mark.django_db
def test_publication_ui_signale_brouillon_avec_historique_sans_le_modifier(seance_brouillon, admin_client):
    from django.urls import reverse

    seance, registre = seance_brouillon
    registre.dernier_payload = {"historique": "fictif"}
    registre.save(update_fields=["dernier_payload"])
    response = admin_client.post(reverse("injs_lmd:publier_seance_ui", args=[seance.pk]))
    assert response.status_code == 302
    assert any("historique" in str(message).lower() for message in response.wsgi_request._messages)
    registre.refresh_from_db()
    assert registre.statut == "BROUILLON" and registre.dernier_payload == {"historique": "fictif"}
    assert not registre.evenements_sync.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("cas", ["succes", "panne_emission", "origine_preexistante"])
def test_reprogrammation_verifie_le_brouillon_avant_ajout_atomique_de_l_origine(
    seance_brouillon, seance_publiee, monkeypatch, cas
):
    from apps.injs_lmd.services import sync_presences

    nouvelle, cible = seance_brouillon
    ancienne, origine, _, _ = seance_publiee
    annuler_ou_supprimer_seance(ancienne)
    origine.refresh_from_db()
    assert origine.statut == "ANNULEE"
    Seance.objects.filter(pk=nouvelle.pk).update(salle_nom="CIBLE-ACTUALISEE-FICTIVE")

    if cas == "origine_preexistante":
        cible.seance_origine = origine
        cible.save(update_fields=["seance_origine"])
        with pytest.raises(LectureInteropConflit):
            reprogrammer_seance_annulee(origine, nouvelle)
    elif cas == "panne_emission":

        def echouer(*args, **kwargs):
            raise RuntimeError("émission fictive interrompue")

        monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", echouer)
        with pytest.raises(RuntimeError, match="émission fictive"):
            reprogrammer_seance_annulee(origine, nouvelle)
    else:
        reg, evenement = reprogrammer_seance_annulee(origine, nouvelle)
        assert reg.pk == cible.pk and reg.seance_origine_id == origine.pk
        assert reg.statut == "PUBLIEE" and reg.version == 1
        assert evenement.event_type == "SEANCE_REPROGRAMMEE"
        assert evenement.payload["annulation"]["seance_origine_uuid"] == str(origine.seance_uuid)
        assert reg.instantanes_attendus.filter(motif="PUBLICATION").count() == 1
        return

    cible.refresh_from_db()
    assert cible.statut == "BROUILLON" and not cible.est_publiee_au_moins_une_fois
    assert cible.seance_origine_id == (origine.pk if cas == "origine_preexistante" else None)
    assert cible.snapshot_salle_nom == "" and cible.dernier_payload == {}
    assert not cible.evenements_sync.exists() and not cible.instantanes_attendus.exists()


@pytest.mark.django_db
def test_suppression_ui_signale_brouillon_avec_historique_sans_le_detruire(seance_brouillon, admin_client):
    from django.urls import reverse

    seance, registre = seance_brouillon
    InstantaneAttendusSeance.objects.create(
        registre=registre, version_seance=1, motif="DEBUT_POINTAGE", effectif=0, attendus_json=[]
    )
    response = admin_client.post(reverse("seances:delete", kwargs={"pk": seance.pk}))
    assert response.status_code == 302
    assert any("historique" in str(message).lower() for message in response.wsgi_request._messages)
    assert Seance.objects.filter(pk=seance.pk).exists()
    registre.refresh_from_db()
    assert registre.seance_id == seance.pk and registre.instantanes_attendus.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("statut", ["PUBLIEE", "DEPUBLIEE"])
def test_regeneration_refuse_photo_orpheline_avant_detachement(seance_publiee, statut):
    seance, registre, _, _ = seance_publiee
    registre.statut = statut
    registre.save(update_fields=["statut"])
    InstantaneAttendusSeance.objects.create(
        registre=registre, version_seance=registre.version, motif="DEBUT_POINTAGE", effectif=0, attendus_json=[]
    )
    with pytest.raises(InstantaneAttendusIndisponible), transaction.atomic():
        preparer_regeneration_groupe(seance.groupe_id)
    registre.refresh_from_db()
    assert registre.seance_id == seance.pk
    assert Seance.objects.filter(pk=seance.pk).exists()
    assert registre.instantanes_attendus.filter(motif="DEBUT_POINTAGE").exists()
    assert registre.evenements_sync.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["suppression", "regeneration"])
def test_brouillon_sans_historique_reste_supprimable(seance_brouillon, operation):
    seance, registre = seance_brouillon
    with transaction.atomic():
        if operation == "suppression":
            mode, evenement = annuler_ou_supprimer_seance(seance)
            assert mode == "SUPPRIMEE_BROUILLON" and evenement is None
        else:
            _, preparation = preparer_regeneration_groupe(seance.groupe_id)
            reconcilier_registres_apres_regeneration(seance.groupe_id, [], preparation)
    assert not Seance.objects.filter(pk=seance.pk).exists()
    assert not SeancePublicationRegistry.objects.filter(pk=registre.pk).exists()


@pytest.mark.django_db
def test_audit_lecture_seule_sans_donnees_personnelles(seance_publiee):
    _seance, registre, _publication, premier = seance_publiee
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="OUVERTE_EN_COURS")
    sortie = StringIO()
    with CaptureQueriesContext(connection) as requetes:
        call_command("auditer_historiques_interop", stdout=sortie)
    rapport = json.loads(sortie.getvalue())
    assert rapport == {
        "base": "default",
        "registres_examines": 1,
        "registres_en_conflit": 0,
        "details_tronques": False,
        "details": [],
    }
    assert premier.matricule not in sortie.getvalue() and premier.nom not in sortie.getvalue()
    assert not any(q["sql"].lstrip().upper().startswith(("INSERT ", "UPDATE ", "DELETE ")) for q in requetes)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "anomalie,code",
    [
        ("debut_absent", "PHOTO_DEBUT_INDISPONIBLE_OU_INCOHERENTE"),
        ("debut_orphelin", "PHOTO_DEBUT_SANS_ETAT_PROTEGE"),
        ("evenement_absent", "EVENEMENT_CLOTURE_INDISPONIBLE_OU_INCOHERENT"),
        ("photo_absente", "PHOTO_CLOTURE_INDISPONIBLE_OU_INCOHERENTE"),
        ("photo_differente", "PHOTO_ET_EVENEMENT_CLOTURE_DIFFERENTS"),
        ("etat_invalide", "ETAT_POINTAGE_INVALIDE"),
    ],
)
def test_audit_identifie_conflit_sans_reparer(seance_publiee, anomalie, code):
    _seance, registre, publication, premier = seance_publiee
    if anomalie == "debut_absent":
        notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="OUVERTE_EN_COURS")
        registre.instantanes_attendus.get(motif="DEBUT_POINTAGE").delete()
    elif anomalie == "debut_orphelin":
        InstantaneAttendusSeance.objects.create(
            registre=registre,
            version_seance=registre.version,
            motif="DEBUT_POINTAGE",
            effectif=publication.payload["attendus"]["effectif"],
            attendus_json=publication.payload["attendus"]["liste"],
        )
    elif anomalie in {"evenement_absent", "photo_absente", "photo_differente"}:
        notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
        if anomalie == "evenement_absent":
            registre.evenements_sync.get(event_type="SEANCE_CLOTUREE").delete()
        elif anomalie == "photo_absente":
            registre.instantanes_attendus.get(motif="CLOTURE").delete()
        else:
            photo = registre.instantanes_attendus.get(motif="CLOTURE")
            photo.attendus_json[0]["nom"] = "NOM-DIVERGENT-FICTIF"
            photo.save(update_fields=["attendus_json"])
    else:
        SeancePublicationRegistry.objects.filter(pk=registre.pk).update(etat_pointage="ETAT_INCONNU")

    avant = (
        list(SeancePublicationRegistry.objects.values()),
        list(InstantaneAttendusSeance.objects.values()),
        list(registre.evenements_sync.values()),
    )
    sortie = StringIO()
    with CaptureQueriesContext(connection) as requetes, pytest.raises(CommandError, match="incohérences interop"):
        call_command("auditer_historiques_interop", stdout=sortie)
    rapport = json.loads(sortie.getvalue())
    assert rapport["registres_en_conflit"] == 1
    assert rapport["details"][0]["seance_uuid"] == str(registre.seance_uuid)
    assert code in rapport["details"][0]["anomalies"]
    assert premier.matricule not in sortie.getvalue() and premier.nom not in sortie.getvalue()
    assert not any(q["sql"].lstrip().upper().startswith(("INSERT ", "UPDATE ", "DELETE ")) for q in requetes)
    assert avant == (
        list(SeancePublicationRegistry.objects.values()),
        list(InstantaneAttendusSeance.objects.values()),
        list(registre.evenements_sync.values()),
    )


@pytest.mark.django_db
def test_audit_compte_tous_les_conflits_meme_si_details_limites(seance_publiee):
    _seance, registre, _publication, _premier = seance_publiee
    SeancePublicationRegistry.objects.filter(pk=registre.pk).update(etat_pointage="OUVERTE_EN_COURS")
    SeancePublicationRegistry.objects.create(
        formation=registre.formation, statut="PUBLIEE", etat_pointage="DEJA_POINTEE"
    )
    sortie = StringIO()
    with pytest.raises(CommandError):
        call_command("auditer_historiques_interop", max_affiches=1, stdout=sortie)
    rapport = json.loads(sortie.getvalue())
    assert (rapport["registres_examines"], rapport["registres_en_conflit"]) == (2, 2)
    assert len(rapport["details"]) == 1 and rapport["details_tronques"] is True


@pytest.mark.django_db
@pytest.mark.parametrize("protection", ["ouverture", "compteur", "cloture"])
@pytest.mark.parametrize(
    "operation", ["ajouter", "retirer", "vider", "remplacer", "inverse_ajouter", "inverse_retirer", "inverse_vider"]
)
def test_groupes_mutualises_d_une_seance_protegee_ne_changent_pas(seance_publiee, protection, operation):
    seance, registre_perime, _publication, _premier = seance_publiee
    groupe_existant = Groupe.objects.create(formation=seance.groupe.formation, nom="MUTUALISE-EXISTANT-FICTIF")
    groupe_nouveau = Groupe.objects.create(formation=seance.groupe.formation, nom="MUTUALISE-NOUVEAU-FICTIF")
    registre_perime.groupes_mutualises.add(groupe_existant)
    etat, nombre = {"ouverture": ("OUVERTE_EN_COURS", 0), "compteur": ("AUCUN", 1), "cloture": ("CLOTUREE", 1)}[
        protection
    ]
    notifier_etat_pointage_depuis_presences_qr(
        str(registre_perime.seance_uuid), etat_pointage=etat, nb_pointages=nombre
    )
    # L'objet est délibérément périmé : le contrôle doit relire sous verrou.
    assert registre_perime.etat_pointage == "AUCUN" and registre_perime.nb_pointages_signales == 0
    operations = {
        "ajouter": lambda: registre_perime.groupes_mutualises.add(groupe_nouveau),
        "retirer": lambda: registre_perime.groupes_mutualises.remove(groupe_existant),
        "vider": lambda: registre_perime.groupes_mutualises.clear(),
        "remplacer": lambda: registre_perime.groupes_mutualises.set([groupe_nouveau]),
        "inverse_ajouter": lambda: groupe_nouveau.registres_seances_mutualisees.add(registre_perime),
        "inverse_retirer": lambda: groupe_existant.registres_seances_mutualisees.remove(registre_perime),
        "inverse_vider": lambda: groupe_existant.registres_seances_mutualisees.clear(),
    }
    with pytest.raises(ValidationError, match="mutualis"), transaction.atomic():
        operations[operation]()
    assert list(registre_perime.groupes_mutualises.values_list("pk", flat=True)) == [groupe_existant.pk]


@pytest.mark.django_db
def test_groupes_mutualises_d_une_autre_seance_non_protegee_restent_modifiables(seance_publiee):
    seance, registre, _publication, _premier = seance_publiee
    autre = Seance.objects.create(
        groupe=seance.groupe,
        module=seance.module,
        date=datetime.date(2099, 1, 6),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    registre_autre, _ = publier_seance(autre)
    nouveau = Groupe.objects.create(formation=seance.groupe.formation, nom="MUTUALISE-AUTRE-SEANCE-FICTIF")
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="OUVERTE_EN_COURS")
    registre_autre.groupes_mutualises.add(nouveau)
    assert registre_autre.groupes_mutualises.filter(pk=nouveau.pk).exists()
    registre_autre.groupes_mutualises.remove(nouveau)
    assert not registre_autre.groupes_mutualises.exists()
