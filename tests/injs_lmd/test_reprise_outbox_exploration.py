"""Scénarios fictifs de reprise : caractérisation, pas contrat ni récepteur INJS.

Les clients Django et les transports injectés n'effectuent aucun appel externe.
Les dictionnaires et listes de cette suite ne sont pas une inbox durable.
"""

from __future__ import annotations

import hashlib
import hmac
import json

import pytest
from django.test import Client

from apps.injs_lmd.models import SeancePublicationRegistry, SyncOutboxEvent
from apps.injs_lmd.services.sync_presences import livrer_evenements_outbox_vers_presences_qr

JETON = "jeton-fictif-reprise-outbox"
SECRET = "secret-fictif-reprise-outbox"
URL = "https://example.invalid/reprise"


@pytest.fixture
def acces(settings):
    settings.SYGET_INTEROP_API_TOKEN = JETON
    return {"HTTP_AUTHORIZATION": f"Bearer {JETON}"}


@pytest.fixture
def registre(formation):
    return SeancePublicationRegistry.objects.create(
        formation=formation, statut="PUBLIEE", est_publiee_au_moins_une_fois=True
    )


def _evenement(registre, version=1):
    cle = f"syget:{registre.seance_uuid}:v{version}:SEANCE_PUBLIEE"
    return SyncOutboxEvent.objects.create(
        registre=registre,
        event_type="SEANCE_PUBLIEE",
        seance_version=version,
        idempotency_key=cle,
        payload={
            "source": "SYGET-INJS",
            "seance_uuid": str(registre.seance_uuid),
            "version": version,
            "event_type": "SEANCE_PUBLIEE",
            "idempotency_key": cle,
            "texte_fictif": "Éléphant",
        },
    )


def _lire(client, acces):
    reponse = client.get("/api/interop/evenements/?non_consommes=1", **acces)
    assert reponse.status_code == 200
    return reponse.json()["evenements"]


@pytest.mark.django_db
def test_sans_curseur_le_pull_repete_le_meme_evenement_jusqua_acquittement(registre, client, acces):
    evt = _evenement(registre)
    premier = _lire(client, acces)
    seconde_lecture = _lire(client, acces)
    assert premier == seconde_lecture and [element["id"] for element in premier] == [evt.pk]
    # L'API ne sait pas si un destinataire a reçu ou stocké l'événement.
    ack = client.post(f"/api/interop/evenements/{evt.pk}/acquitter/", **acces)
    assert ack.status_code == 200
    assert client.post(f"/api/interop/evenements/{evt.pk}/acquitter/", **acces).status_code == 200
    assert _lire(client, acces) == []


@pytest.mark.django_db
def test_acquittement_non_lie_au_lecteur_peut_masquer_un_evenement_pour_un_autre(registre, acces):
    evt = _evenement(registre)
    premier, autre = Client(), Client()
    assert [e["id"] for e in _lire(premier, acces)] == [evt.pk]
    # Le second client n'a même pas besoin d'avoir lu l'événement pour acquitter.
    assert autre.post(f"/api/interop/evenements/{evt.pk}/acquitter/", **acces).status_code == 200
    assert _lire(premier, acces) == []
    evt.refresh_from_db()
    assert evt.consomme_par_pull and evt.statut_livraison == "DELIVERED"


@pytest.mark.django_db
def test_sans_curseur_une_page_non_acquittee_peut_occuper_toute_la_limite(registre, client, acces):
    evts = SyncOutboxEvent.objects.bulk_create(
        [
            SyncOutboxEvent(
                registre=registre,
                event_type="SEANCE_PUBLIEE",
                seance_version=1,
                idempotency_key=f"page-fictive-{numero}",
                payload={"numero": numero},
            )
            for numero in range(301)
        ]
    )
    premiere = _lire(client, acces)
    assert len(premiere) == 300 and [e["id"] for e in premiere] == [e.pk for e in evts[:300]]
    assert _lire(client, acces) == premiere  # une nouvelle page ne progresse pas toute seule
    assert client.post(f"/api/interop/evenements/{evts[0].pk}/acquitter/", **acces).status_code == 200
    apres = _lire(client, acces)
    assert [e["id"] for e in apres] == [e.pk for e in evts[1:]]


@pytest.mark.django_db
def test_reponse_pull_deja_recue_ne_disparait_pas_quand_lacquittement_est_refuse(formation, client, acces):
    suspect = SeancePublicationRegistry.objects.create(formation=formation)
    evt = _evenement(suspect)
    deja_recu = _lire(client, acces)
    assert [element["id"] for element in deja_recu] == [evt.pk]
    avant = SyncOutboxEvent.objects.filter(pk=evt.pk).values().get()
    callback = client.post(
        f"/api/interop/seances/{suspect.seance_uuid}/notifier-pointage/",
        data=json.dumps({"etat_pointage": "CLOTUREE", "nb_pointages": 1}),
        content_type="application/json",
        **acces,
    )
    assert callback.status_code == 409 and callback.json()["mise_en_quarantaine"] is True
    ack = client.post(f"/api/interop/evenements/{evt.pk}/acquitter/", **acces)
    assert ack.status_code == 409 and ack.json()["suspendue_par_quarantaine"] is True
    assert client.get("/api/interop/evenements/?non_consommes=1", **acces).status_code == 409
    assert SyncOutboxEvent.objects.filter(pk=evt.pk).values().get() == avant
    assert deja_recu[0]["idempotency_key"] == evt.idempotency_key  # la réponse fictivement reçue n'est pas révoquée


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_reponse_push_perdue_exige_une_deduplication_du_cote_recepteur(registre, settings):
    evt = _evenement(registre)
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET
    transmissions = []
    boite_fictive = {}  # Hypothèse en mémoire, pas une implémentation de réception durable.

    def transport(_url, body, headers):
        cle = headers["X-Idempotency-Key"]
        assert headers["X-SYGET-Signature"] == "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
        transmissions.append((cle, body))
        if cle in boite_fictive:
            assert boite_fictive[cle] == body
        else:
            boite_fictive[cle] = body
        if len(transmissions) == 1:
            raise TimeoutError("Réponse fictive perdue après réception simulée")
        return 202, ""

    premier = livrer_evenements_outbox_vers_presences_qr(webhook_url=URL, transport=transport)
    evt.refresh_from_db()
    assert premier["failed"] == 1 and evt.statut_livraison == "FAILED" and evt.tentatives == 1
    second = livrer_evenements_outbox_vers_presences_qr(webhook_url=URL, transport=transport)
    evt.refresh_from_db()
    assert second["delivered"] == 1 and evt.statut_livraison == "DELIVERED" and evt.tentatives == 2
    assert len(transmissions) == 2 and transmissions[0] == transmissions[1]
    assert len(boite_fictive) == 1  # cet effet unique dépend entièrement de l'hypothèse du test


class ArretFictif(BaseException):
    """Interruption simulée après l'admission locale, pas un arrêt de processus réel."""


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
@pytest.mark.parametrize("reception_simulee", [False, True])
def test_meme_etat_local_apres_interruption_avec_ou_sans_reception_simulee(registre, settings, reception_simulee):
    evt = _evenement(registre)
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET
    recus = []

    def transport(_url, body, headers):
        if reception_simulee:
            recus.append((headers["X-Idempotency-Key"], body))
        raise ArretFictif()

    with pytest.raises(ArretFictif):
        livrer_evenements_outbox_vers_presences_qr(webhook_url=URL, transport=transport)
    evt.refresh_from_db()
    assert (evt.statut_livraison, evt.tentatives, evt.consomme_par_pull) == ("PENDING", 1, False)
    assert evt.delivered_at is None and evt.code_http_dernier is None
    assert bool(recus) is reception_simulee
