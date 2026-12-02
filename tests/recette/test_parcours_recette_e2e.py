"""Recette E2E SYGET → Présences QR (MISSION 7) — parcours complet, sans intermédiaire.

Ce test ne vérifie pas des unités : il **joue le parcours d'exploitation** entre les deux
modules par les mêmes interfaces qu'en recette réelle (HTTP, jeton, journal de reprise) et
consigne chaque étape dans une trace JSON (`RECETTE_TRACE`) exploitable par
`scripts/recette_e2e.sh`.

Ce qui est réellement prouvé ici : la publication d'une séance par l'API, l'authentification
de la reprise, la remise sans curseur, l'acquittement, le refus de re-remise, la
re-publication après dépublication (version 2), la suspension par quarantaine et la levée
tracée par décision humaine.

Ce qui n'est **pas** prouvé ici : la réception réelle par Présences QR (récepteur absent),
la conformité du protocole côté INJS (non approuvé), et le fonctionnement sous Docker
(docker indisponible dans l'environnement de travail).
"""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path

import pytest
from django.test import Client
from django.urls import reverse

from apps.groupes.models import Groupe
from apps.injs_lmd.models import OutboxConsommateur, SeancePublicationRegistry, SyncOutboxEvent
from apps.injs_lmd.services import reprise_outbox
from apps.seances.models import Seance

CONSOMMATEUR = "presences-qr"
JETON = "jeton-recette-e2e"

ETAPES: list[dict[str, object]] = []


def _consigner(etape: str, statut: str, detail: str = "") -> None:
    ETAPES.append({"etape": etape, "statut": statut, "detail": detail})


@pytest.fixture(scope="module", autouse=True)
def _trace(request):
    ETAPES.clear()
    yield
    chemin = os.environ.get("RECETTE_TRACE")
    if chemin:
        Path(chemin).parent.mkdir(parents=True, exist_ok=True)
        Path(chemin).write_text(
            json.dumps({"etapes": ETAPES}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


@pytest.fixture
def interop(settings):
    settings.SYGET_INTEROP_API_TOKEN = JETON
    settings.INTEROP_REPRISE_OUTBOX_ACTIVE = True
    settings.INTEROP_REPRISE_CONSOMMATEURS = (CONSOMMATEUR,)
    return settings


@pytest.fixture
def seance(formation, module_referentiel):
    groupe = Groupe.objects.create(formation=formation, nom="RECETTE-E2E")
    return Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        date=datetime.date(2099, 3, 2),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
        formateur_nom="Formateur Recette",
    )


@pytest.fixture
def consommateur(interop):
    return OutboxConsommateur.objects.create(nom=CONSOMMATEUR)


@pytest.fixture
def client_consommateur():
    return Client(HTTP_AUTHORIZATION=f"Bearer {JETON}")


def _pull(client, **params):
    return client.get(reverse("interop_reprise_evenements"), {"consommateur": CONSOMMATEUR, **params})


def _accuse(client, event_uid, generation, etat="APPLIQUE", **extra):
    return client.post(
        reverse("interop_reprise_accuse", kwargs={"event_uid": event_uid}),
        data=json.dumps({"consommateur": CONSOMMATEUR, "etat": etat, "generation": generation, **extra}),
        content_type="application/json",
    )


@pytest.mark.django_db
def test_parcours_complet_publication_remise_quarantaine(admin_client, client_consommateur, consommateur, seance):
    # 1. Publication par l'API SYGET (interface publique, pas l'ORM).
    reponse = admin_client.post(reverse("interop_publier_seance", kwargs={"seance_pk": seance.pk}))
    assert reponse.status_code == 200, reponse.content[:300]
    corps = reponse.json()
    assert corps["statut"] == "PUBLIEE"
    assert corps["version"] == 1
    registre = SeancePublicationRegistry.objects.get(seance_uuid=corps["seance_uuid"])
    assert registre.statut == "PUBLIEE"
    _consigner("publication_api", "OK", f"séance {seance.pk} → version {registre.version}, statut {registre.statut}")

    # 2. La reprise refuse tout appelant non authentifié.
    anonyme = Client()
    assert _pull(anonyme).status_code == 401
    _consigner("reprise_sans_jeton", "OK", "401 attendu et obtenu")

    # 3. Remise nominale au consommateur déclaré.
    reponse = _pull(client_consommateur)
    assert reponse.status_code == 200, reponse.content[:300]
    proposition = reponse.json()[0]
    for champ in ("event_uid", "type", "seance_uuid", "version", "empreinte", "generation", "payload"):
        assert champ in proposition, f"champ contractuel absent : {champ}"
    assert proposition["version"] == 1
    event_uid = proposition["event_uid"]
    generation = proposition["generation"]
    _consigner("remise_nominale", "OK", f"event {event_uid[:8]} version 1, génération {generation}")

    # 4. Tant que le bail court, l'événement n'est pas re-servi (pas de doublon de remise).
    assert _pull(client_consommateur).status_code == 204
    _consigner("pas_de_double_remise", "OK", "204 pendant le bail")

    # 5. Acquittement explicite.
    reponse = _accuse(client_consommateur, event_uid, generation)
    assert reponse.status_code == 200, reponse.content[:300]
    _consigner("acquittement", "OK", "APPLIQUE accepté")

    # 6. Plus rien à remettre après application.
    assert _pull(client_consommateur).status_code == 204
    _consigner("file_videe", "OK", "204 après acquittement")

    # 7. Acquittement rejoué : ne casse pas, ne duplique pas.
    rejoue = _accuse(client_consommateur, event_uid, generation)
    assert rejoue.status_code in (200, 409, 422), rejoue.content[:300]
    _consigner("acquittement_rejoue", "OK", f"code {rejoue.status_code} (rejeu toléré, pas de corruption)")

    # 8. Dépublication (API) puis re-publication (API) : la version avance, un nouvel événement est émis.
    depub = admin_client.post(
        reverse("injs_lmd:api_depublier_seance", kwargs={"seance_uuid": registre.seance_uuid}),
    )
    assert depub.status_code == 200, depub.content[:300]
    registre.refresh_from_db()
    assert registre.statut == "DEPUBLIEE"
    # La dépublication est elle-même un événement de synchronisation : elle consomme une version.
    version_depublication = depub.json()["version"]
    assert version_depublication == 2
    republication = admin_client.post(reverse("interop_publier_seance", kwargs={"seance_pk": seance.pk}))
    assert republication.status_code == 200, republication.content[:300]
    assert republication.json()["version"] == version_depublication + 1
    assert republication.json()["statut"] == "PUBLIEE"
    evt2 = SyncOutboxEvent.objects.get(pk=republication.json()["event_id"])
    assert str(evt2.event_uuid) != event_uid
    reponse = _pull(client_consommateur)
    assert reponse.status_code == 200
    propositions = {str(item["event_uid"]): item for item in reponse.json()}
    assert str(evt2.event_uuid) in propositions
    assert propositions[str(evt2.event_uuid)]["version"] == republication.json()["version"]
    _consigner(
        "republication",
        "OK",
        f"version {republication.json()['version']}, event {str(evt2.event_uuid)[:8]}, "
        f"{len(propositions)} événement(s) remis",
    )

    # 9. Quarantaine : le consommateur est suspendu explicitement (409), jamais en boucle.
    reprise_outbox.mettre_en_quarantaine(
        consommateur,
        evt2,
        motif="Empreinte contradictoire constatée en recette.",
    )
    suspendu = _pull(client_consommateur)
    assert suspendu.status_code == 409
    assert suspendu.json().get("code") == "quarantaine_ouverte"
    _consigner("quarantaine", "OK", "409 quarantaine_ouverte")

    # 10. Levée sur décision humaine tracée : la remise reprend.
    reprise_outbox.lever_quarantaine(
        consommateur,
        evt2,
        motif="Contradiction levée après vérification du planning.",
        decideur="agent-recette",
    )
    repris = _pull(client_consommateur)
    assert repris.status_code == 200
    assert repris.json()[0]["event_uid"] == str(evt2.event_uuid)
    _consigner("levee_quarantaine", "OK", "remise reprise après décision tracée")
