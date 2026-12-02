"""Caractérisation locale des limites actuelles de l'Outbox, pas des garanties cibles.

Ces tests n'effectuent aucune requête réseau. Ils devront évoluer avec une
éventuelle politique de livraison revue et convenue avec le destinataire.
"""

from __future__ import annotations

import datetime

import pytest
from django.utils import timezone

from apps.formations.models import Formation
from apps.injs_lmd.models import SeancePublicationRegistry, SyncOutboxEvent
from apps.injs_lmd.services.sync_presences import livrer_evenements_outbox_vers_presences_qr
from apps.referentiels.models import TypeFormation

SECRET_TEST = "secret-fictif-pour-caracterisation"
URL_TEST = "https://example.invalid/webhook"


@pytest.fixture
def evenement(db):
    type_formation = TypeFormation.objects.create(code="TF-OUTBOX", libelle="Formation fictive")
    formation = Formation.objects.create(
        type_formation=type_formation,
        intitule="Formation fictive",
        date_debut=datetime.date(2035, 1, 1),
        date_fin=datetime.date(2035, 12, 31),
    )
    registre = SeancePublicationRegistry.objects.create(formation=formation, statut="PUBLIEE")
    return SyncOutboxEvent.objects.create(
        registre=registre,
        event_type="SEANCE_PUBLIEE",
        seance_version=1,
        idempotency_key="syget:fictif:v1:SEANCE_PUBLIEE",
        payload={"version": 1},
    )


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_echec_suivi_dun_evenement_delivre_et_relance_avant_next_retry(evenement, settings):
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    suivant = SyncOutboxEvent.objects.create(
        registre=evenement.registre,
        event_type="SEANCE_MODIFIEE",
        seance_version=2,
        idempotency_key="syget:fictif:v2:SEANCE_MODIFIEE",
        payload={"version": 2},
    )
    transmissions = []

    def envoi(_url, _body, headers):
        cle = headers["X-Idempotency-Key"]
        transmissions.append(cle)
        return (503 if cle == evenement.idempotency_key else 202), ""

    bilan = livrer_evenements_outbox_vers_presences_qr(webhook_url=URL_TEST, transport=envoi)
    evenement.refresh_from_db()
    suivant.refresh_from_db()
    assert transmissions == [evenement.idempotency_key, suivant.idempotency_key]
    assert (bilan["failed"], bilan["delivered"]) == (1, 1)
    assert (evenement.statut_livraison, suivant.statut_livraison) == ("FAILED", "DELIVERED")
    assert evenement.next_retry_at > timezone.now()

    # La sélection actuelle ne consulte pas next_retry_at : un nouvel appel
    # retente immédiatement, même si le délai affiché n'est pas écoulé.
    relances = []

    def reprise(_url, _body, headers):
        relances.append(headers["X-Idempotency-Key"])
        return 204, ""

    bilan = livrer_evenements_outbox_vers_presences_qr(webhook_url=URL_TEST, transport=reprise)
    assert relances == [evenement.idempotency_key]
    assert (bilan["delivered"], bilan["failed"]) == (1, 0)


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_livraisons_entrelacees_peuvent_redelivrer_sans_retrograder_le_statut(evenement, settings):
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    transmissions = []

    def autre_livreur(_url, _body, headers):
        transmissions.append(("interieur", headers["X-Idempotency-Key"]))
        return 202, ""

    def premier_livreur(_url, _body, headers):
        transmissions.append(("exterieur", headers["X-Idempotency-Key"]))
        # Entrelacement déterministe : le premier envoi n'a pas encore sauvegardé
        # son statut. Ce n'est pas un test de concurrence PostgreSQL.
        interieur = livrer_evenements_outbox_vers_presences_qr(webhook_url=URL_TEST, transport=autre_livreur)
        assert interieur["delivered"] == 1
        return 503, ""

    exterieur = livrer_evenements_outbox_vers_presences_qr(webhook_url=URL_TEST, transport=premier_livreur)
    evenement.refresh_from_db()
    assert transmissions == [
        ("exterieur", evenement.idempotency_key),
        ("interieur", evenement.idempotency_key),
    ]
    assert exterieur["failed"] == 1  # résultat HTTP de cette tentative, pas l'état final de l'événement
    assert evenement.statut_livraison == "DELIVERED"
    assert evenement.tentatives == 2
    assert evenement.code_http_dernier == 202
    assert evenement.delivered_at is not None
    assert evenement.next_retry_at is None


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_acquittement_pull_pendant_un_push_en_echec_nest_pas_ecrase(evenement, settings, client):
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    settings.SYGET_INTEROP_API_TOKEN = "jeton-fictif-pull"

    def acquitter_puis_echouer(*_args):
        response = client.post(
            f"/api/interop/evenements/{evenement.pk}/acquitter/",
            HTTP_AUTHORIZATION="Bearer jeton-fictif-pull",
        )
        assert response.status_code == 200
        return 503, ""

    bilan = livrer_evenements_outbox_vers_presences_qr(webhook_url=URL_TEST, transport=acquitter_puis_echouer)
    evenement.refresh_from_db()
    assert bilan["failed"] == 1
    assert evenement.consomme_par_pull is True
    assert evenement.statut_livraison == "DELIVERED"
    assert evenement.tentatives == 1
    assert evenement.delivered_at is not None
    assert evenement.next_retry_at is None


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_acquittement_pull_apres_echec_efface_la_relance_et_preserve_la_premiere_date(evenement, settings, client):
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    settings.SYGET_INTEROP_API_TOKEN = "jeton-fictif-pull"
    auth = {"HTTP_AUTHORIZATION": "Bearer jeton-fictif-pull"}
    bilan = livrer_evenements_outbox_vers_presences_qr(webhook_url=URL_TEST, transport=lambda *_args: (503, ""))
    evenement.refresh_from_db()
    assert bilan["failed"] == 1 and evenement.next_retry_at is not None
    chemin = f"/api/interop/evenements/{evenement.pk}/acquitter/"
    assert client.post(chemin, **auth).status_code == 200
    evenement.refresh_from_db()
    premiere_date = evenement.delivered_at
    assert premiere_date is not None
    assert evenement.next_retry_at is None
    assert evenement.statut_livraison == "DELIVERED" and evenement.consomme_par_pull
    # Le dernier résultat HTTP reste une information historique sur le push.
    assert evenement.code_http_dernier == 503 and evenement.derniere_erreur == "HTTP 503"
    assert client.post(chemin, **auth).status_code == 200
    evenement.refresh_from_db()
    assert evenement.delivered_at == premiere_date
    assert client.post("/api/interop/evenements/999999999/acquitter/", **auth).status_code == 404


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_compteur_de_tentatives_sature_sans_debordement(evenement, settings):
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    evenement.tentatives = 32767
    evenement.save(update_fields=["tentatives"])
    bilan = livrer_evenements_outbox_vers_presences_qr(webhook_url=URL_TEST, transport=lambda *_args: (202, ""))
    evenement.refresh_from_db()
    assert bilan["delivered"] == 1
    assert evenement.tentatives == 32767
    assert evenement.statut_livraison == "DELIVERED"


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_push_et_acquittement_pull_partagent_le_statut_de_livraison(evenement, settings, client):
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    settings.SYGET_INTEROP_API_TOKEN = "jeton-fictif-pull"
    auth = {"HTTP_AUTHORIZATION": "Bearer jeton-fictif-pull"}
    assert (
        livrer_evenements_outbox_vers_presences_qr(webhook_url=URL_TEST, transport=lambda *_args: (202, ""))[
            "delivered"
        ]
        == 1
    )
    evenement.refresh_from_db()
    assert evenement.statut_livraison == "DELIVERED" and not evenement.consomme_par_pull
    liste = client.get("/api/interop/evenements/?non_consommes=1", **auth)
    assert [item["id"] for item in liste.json()["evenements"]] == [evenement.pk]

    suivant = SyncOutboxEvent.objects.create(
        registre=evenement.registre,
        event_type="SEANCE_MODIFIEE",
        seance_version=2,
        idempotency_key="syget:fictif:v2:SEANCE_MODIFIEE",
        payload={"version": 2},
    )
    assert client.post(f"/api/interop/evenements/{suivant.pk}/acquitter/", **auth).status_code == 200
    suivant.refresh_from_db()
    assert suivant.consomme_par_pull and suivant.statut_livraison == "DELIVERED"
    bilan = livrer_evenements_outbox_vers_presences_qr(webhook_url=URL_TEST, transport=lambda *_args: (202, ""))
    assert bilan["processed"] == 0
