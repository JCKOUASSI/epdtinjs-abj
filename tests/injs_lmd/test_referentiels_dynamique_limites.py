"""Limites observées des données indirectes relues dans les payloads.

Ces cas sont fictifs. Les xfail stricts signalent des blocages à arbitrer, non
une preuve que l'interopérabilité ou la clôture sont globalement immuables.
"""

import datetime

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from apps.groupes.models import Groupe
from apps.groupes.repositories import ConfigGroupeRepository, GroupeRepository, JourCoursRepository
from apps.groupes.services import GroupeService
from apps.injs_lmd.models import SalleProfilINJS
from apps.injs_lmd.services.sync_presences import (
    construire_payload_synchronisation,
    notifier_etat_pointage_depuis_presences_qr,
    publier_seance,
)
from apps.parametrage.models import Salle
from apps.seances.models import Seance


class DivergenceReferentiel(AssertionError):
    """Échec attendu réservé à la comparaison finale, pas aux préconditions."""


@pytest.fixture
def seance_synthetique(formation, module_referentiel):
    groupe = Groupe.objects.create(formation=formation, nom="REFERENTIELS-DYNAMIQUES-FICTIF")
    salle = Salle.objects.create(nom="SALLE-REFERENTIEL-FICTIF")
    SalleProfilINJS.objects.create(salle=salle, latitude="5.100000", longitude="-3.900000", rayon_geofence_m=150)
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
    registre, evenement = publier_seance(seance)
    return seance, registre, evenement, salle


@pytest.fixture
def super_client(db):
    user = get_user_model().objects.create_superuser("ref_dyn", "ref-dyn@example.test", "test-password")
    client = Client()
    client.force_login(user)
    return client


@pytest.mark.django_db
@pytest.mark.xfail(
    strict=True,
    raises=DivergenceReferentiel,
    reason="Blocage : modification du géofencing d'une séance clôturée relue sans version ni événement",
)
def test_geofence_cloturee_ne_devrait_pas_diverger_de_l_evenement(seance_synthetique, super_client):
    _seance, registre, _publication, salle = seance_synthetique
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=1)
    registre.refresh_from_db()
    cloture = registre.evenements_sync.get(event_type="SEANCE_CLOTUREE")
    geo_cloture = cloture.payload["salle"]["geolocalisation"]
    assert geo_cloture["latitude"] == 5.1
    reponse = super_client.post(
        reverse("injs_lmd:referentiel_dashboard"),
        {
            "salle_id": salle.pk,
            "type_lieu": "COURS",
            "latitude": "6.100000",
            "longitude": "-3.900000",
            "rayon_geofence_m": "150",
            "geofence_actif": "1",
        },
    )
    assert reponse.status_code == 302
    registre.refresh_from_db()
    assert registre.version == 2 and registre.evenements_sync.count() == 2
    payload_courant = construire_payload_synchronisation(registre, event_type="SNAPSHOT")
    geo_courante = payload_courant["salle"]["geolocalisation"]
    if geo_courante != geo_cloture:
        raise DivergenceReferentiel(f"Géofencing courant {geo_courante!r} différent de la clôture {geo_cloture!r}")


@pytest.mark.django_db
@pytest.mark.xfail(
    strict=True,
    raises=DivergenceReferentiel,
    reason="Blocage : qualification LMD d'une séance clôturée relue sans version ni événement",
)
def test_contexte_cloture_ne_devrait_pas_diverger_de_l_evenement(seance_synthetique, super_client):
    seance, registre, _publication, _salle = seance_synthetique
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=1)
    registre.refresh_from_db()
    cloture = registre.evenements_sync.get(event_type="SEANCE_CLOTUREE")
    assert cloture.payload["contexte_academique"]["est_cursus_lmd"] is False
    reponse = super_client.post(
        reverse("injs_lmd:formation_qualification_lmd", kwargs={"formation_pk": seance.groupe.formation_id}),
        {"est_cursus_lmd": "1"},
    )
    assert reponse.status_code == 302
    registre.refresh_from_db()
    assert registre.version == 2 and registre.evenements_sync.count() == 2
    payload_courant = construire_payload_synchronisation(registre, event_type="SNAPSHOT")
    contexte_courant = payload_courant["contexte_academique"]
    contexte_cloture = cloture.payload["contexte_academique"]
    if contexte_courant != contexte_cloture:
        raise DivergenceReferentiel(
            f"Contexte courant {contexte_courant!r} différent de la clôture {contexte_cloture!r}"
        )


@pytest.mark.django_db
def test_constat_membre_ajoute_apres_pointage_est_lu_sans_nouvel_evenement(seance_synthetique, auditeur):
    """Comportement observé, dont la sémantique distante doit être arbitrée."""
    seance, registre, publication, _salle = seance_synthetique
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="DEJA_POINTEE", nb_pointages=1)
    service = GroupeService(GroupeRepository(), ConfigGroupeRepository(), JourCoursRepository())
    service.ajouter_auditeur(seance.groupe_id, auditeur.pk)
    registre.refresh_from_db()
    payload_courant = construire_payload_synchronisation(registre, event_type="SNAPSHOT")
    assert publication.payload["attendus"]["effectif"] == 0
    assert payload_courant["attendus"]["effectif"] == 1
    assert registre.version == 1 and registre.evenements_sync.count() == 1
