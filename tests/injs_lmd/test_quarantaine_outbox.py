"""Barrière conservatrice Outbox : tests sur événements et transport fictifs."""

from __future__ import annotations

import json
from html import unescape

import pytest

from apps.injs_lmd.models import SeancePublicationRegistry, SyncOutboxEvent
from apps.injs_lmd.services.sync_presences import (
    livrer_evenements_outbox_vers_presences_qr,
    notifier_etat_pointage_depuis_presences_qr,
)

URL_TEST = "https://example.invalid/webhook"
SECRET_TEST = "secret-outbox-fictif"
JETON_TEST = "jeton-outbox-fictif"


@pytest.fixture
def acces(settings):
    settings.SYGET_INTEROP_API_TOKEN = JETON_TEST
    return {"HTTP_AUTHORIZATION": f"Bearer {JETON_TEST}"}


@pytest.fixture
def file_outbox(formation):
    avant = SeancePublicationRegistry.objects.create(
        formation=formation, statut="PUBLIEE", est_publiee_au_moins_une_fois=True
    )
    suspect = SeancePublicationRegistry.objects.create(formation=formation)
    apres = SeancePublicationRegistry.objects.create(
        formation=formation, statut="PUBLIEE", est_publiee_au_moins_une_fois=True
    )
    evenements = [
        SyncOutboxEvent.objects.create(
            registre=registre,
            event_type="SEANCE_PUBLIEE",
            seance_version=1,
            idempotency_key=f"outbox-quarantaine-fictive-{nom}",
            payload={"nom": nom},
        )
        for nom, registre in [("avant", avant), ("suspect", suspect), ("apres", apres)]
    ]
    notifier_etat_pointage_depuis_presences_qr(str(suspect.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=2)
    return suspect, evenements


def _barriere(suspect, evenement):
    return {"evenement_id": evenement.pk, "seance_uuid": str(suspect.seance_uuid)}


def _snapshot(evenement):
    return SyncOutboxEvent.objects.filter(pk=evenement.pk).values().get()


@pytest.mark.django_db
def test_pull_ne_sautera_pas_evenement_en_quarantaine_ni_ceux_apres(file_outbox, client, acces):
    suspect, (avant, bloque, apres) = file_outbox
    page = client.get("/api/interop/evenements/", **acces)
    assert page.status_code == 200
    assert [e["id"] for e in page.json()["evenements"]] == [avant.pk]
    assert page.json()["barriere_quarantaine"] == _barriere(suspect, bloque)

    for curseur in (avant.pk, bloque.pk, apres.pk, apres.pk + 100):
        conflit = client.get(f"/api/interop/evenements/?apres={curseur}", **acces)
        assert conflit.status_code == 409
        assert conflit.json()["barriere_quarantaine"] == _barriere(suspect, bloque)
        assert "evenements" not in conflit.json()


@pytest.mark.django_db
def test_acquittement_ne_traverse_pas_la_barriere_meme_pour_un_evenement_deja_consomme(file_outbox, client, acces):
    suspect, (avant, bloque, apres) = file_outbox
    # Un événement déjà consommé avant la quarantaine doit rester une barrière :
    # aucun statut ne garantit ce qu'un récepteur a réellement appliqué.
    SyncOutboxEvent.objects.filter(pk=bloque.pk).update(consomme_par_pull=True, statut_livraison="DELIVERED")
    anciens = [_snapshot(e) for e in (bloque, apres)]
    assert client.post(f"/api/interop/evenements/{avant.pk}/acquitter/", **acces).status_code == 200
    for evenement in (bloque, apres):
        conflit = client.post(f"/api/interop/evenements/{evenement.pk}/acquitter/", **acces)
        assert conflit.status_code == 409
        assert conflit.json()["barriere_quarantaine"] == _barriere(suspect, bloque)
    assert [_snapshot(e) for e in (bloque, apres)] == anciens
    conflit = client.get(f"/api/interop/evenements/?apres={avant.pk}&non_consommes=1", **acces)
    assert conflit.status_code == 409
    assert conflit.json()["barriere_quarantaine"] == _barriere(suspect, bloque)


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
@pytest.mark.parametrize("code", [202, 503])
def test_push_ne_franchit_pas_la_barriere_et_rapporte_le_bilan_partiel(file_outbox, settings, code):
    suspect, (avant, bloque, apres) = file_outbox
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    traces = [_snapshot(e) for e in (bloque, apres)]
    transmissions = []

    def transport(_url, body, _headers):
        transmissions.append(json.loads(body))
        return code, ""

    bilan = livrer_evenements_outbox_vers_presences_qr(webhook_url=URL_TEST, transport=transport)
    assert transmissions == [{"nom": "avant"}]
    assert bilan["processed"] == 1
    assert bilan["delivered"] == (code == 202)
    assert bilan["failed"] == (code == 503)
    assert bilan["suspendue_par_quarantaine"] is True
    assert bilan["barriere_quarantaine"] == _barriere(suspect, bloque)
    assert [_snapshot(e) for e in (bloque, apres)] == traces
    avant.refresh_from_db()
    assert avant.tentatives == 1


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_api_et_interface_signalent_une_relance_partielle(file_outbox, settings, client, admin_client, monkeypatch):
    from django.urls import reverse

    from apps.injs_lmd.services import sync_presences

    suspect, (avant, bloque, apres) = file_outbox
    settings.PRESENCES_QR_WEBHOOK_URL = URL_TEST
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    settings.SYGET_INTEROP_API_TOKEN = JETON_TEST
    transmissions = []

    def transport(_url, body, _headers):
        transmissions.append(json.loads(body))
        return 202, ""

    monkeypatch.setattr(sync_presences, "_default_http_transport", transport)
    response = client.post("/api/interop/outbox/livrer/", HTTP_AUTHORIZATION=f"Bearer {JETON_TEST}")
    assert response.status_code == 409
    assert response.json()["barriere_quarantaine"] == _barriere(suspect, bloque)
    assert response.json()["processed"] == response.json()["delivered"] == 1
    assert transmissions == [{"nom": "avant"}]
    avant.refresh_from_db()
    bloque.refresh_from_db()
    apres.refresh_from_db()
    assert (avant.statut_livraison, bloque.statut_livraison, apres.statut_livraison) == (
        "DELIVERED",
        "PENDING",
        "PENDING",
    )
    dashboard = admin_client.get(reverse("injs_lmd:sync_dashboard"))
    assert dashboard.status_code == 200
    assert f"Outbox suspendue à partir de l'événement #{bloque.pk}" in dashboard.content.decode()
    assert str(suspect.seance_uuid) in dashboard.content.decode()
    relance = admin_client.post(reverse("injs_lmd:relancer_outbox_ui"), follow=True)
    assert relance.status_code == 200
    assert f"Outbox suspendue à l'événement #{bloque.pk}" in unescape(relance.content.decode())
    assert transmissions == [{"nom": "avant"}]


@pytest.mark.django_db
def test_sans_url_la_barriere_est_signalee_sans_mutation(file_outbox, client, acces, settings):
    suspect, evenements = file_outbox
    _, bloque, _ = evenements
    settings.PRESENCES_QR_WEBHOOK_URL = ""
    settings.PRESENCES_QR_WEBHOOK_SECRET = ""
    avant = [_snapshot(e) for e in evenements]
    response = client.post("/api/interop/outbox/livrer/", **acces)
    assert response.status_code == 409
    assert response.json()["skipped_no_url"] == len(evenements)
    assert response.json()["barriere_quarantaine"] == _barriere(suspect, bloque)
    assert [_snapshot(e) for e in evenements] == avant


@pytest.mark.django_db
def test_notification_orpheline_sans_date_reste_une_barriere(file_outbox, client, acces):
    suspect, (avant, bloque, _) = file_outbox
    SeancePublicationRegistry.objects.filter(pk=suspect.pk).update(quarantaine_pointage_at=None)
    assert suspect.notifications_pointage_quarantaine.exists()
    page = client.get("/api/interop/evenements/", **acces)
    assert page.status_code == 200
    assert [e["id"] for e in page.json()["evenements"]] == [avant.pk]
    assert page.json()["barriere_quarantaine"] == _barriere(suspect, bloque)
    assert client.post(f"/api/interop/evenements/{bloque.pk}/acquitter/", **acces).status_code == 409


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_quarantaine_sans_evenement_ne_masque_pas_les_autres_registres(formation, settings, client, acces):
    suspect = SeancePublicationRegistry.objects.create(formation=formation)
    autre = SeancePublicationRegistry.objects.create(
        formation=formation, statut="PUBLIEE", est_publiee_au_moins_une_fois=True
    )
    evenement = SyncOutboxEvent.objects.create(
        registre=autre,
        event_type="SEANCE_PUBLIEE",
        idempotency_key="autre-evenement-fictif",
        payload={"autre": "fictif"},
    )
    notifier_etat_pointage_depuis_presences_qr(str(suspect.seance_uuid), etat_pointage="CLOTUREE")
    page = client.get("/api/interop/evenements/", **acces)
    assert page.status_code == 200 and [e["id"] for e in page.json()["evenements"]] == [evenement.pk]
    assert "barriere_quarantaine" not in page.json()
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    transmissions = []

    def transport(_url, body, _headers):
        transmissions.append(json.loads(body))
        return 202, ""

    bilan = livrer_evenements_outbox_vers_presences_qr(webhook_url=URL_TEST, transport=transport)
    assert bilan["delivered"] == 1 and transmissions == [{"autre": "fictif"}]
    assert "suspendue_par_quarantaine" not in bilan


@pytest.mark.django_db
def test_lecture_recontrole_la_barriere_apres_construction(formation, settings, client, acces, monkeypatch):
    from apps.injs_lmd import api_views

    suspect = SeancePublicationRegistry.objects.create(formation=formation)
    evenement = SyncOutboxEvent.objects.create(
        registre=suspect,
        event_type="SEANCE_PUBLIEE",
        idempotency_key="evenement-quarantaine-intercalee-fictif",
        payload={"avant": "fictif"},
    )
    originale = api_views.premiere_barriere_quarantaine_outbox
    appels = 0

    def intercaler_quarantaine():
        nonlocal appels
        appels += 1
        if appels == 2:
            notifier_etat_pointage_depuis_presences_qr(str(suspect.seance_uuid), etat_pointage="CLOTUREE")
        return originale()

    monkeypatch.setattr(api_views, "premiere_barriere_quarantaine_outbox", intercaler_quarantaine)
    response = client.get("/api/interop/evenements/", **acces)
    assert appels == 2 and response.status_code == 409
    assert response.json()["barriere_quarantaine"] == _barriere(suspect, evenement)
    assert "evenements" not in response.json()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_une_quarantaine_survenant_en_cours_de_lot_arrete_les_tentatives_suivantes(file_outbox, settings):
    from apps.injs_lmd.models import NotificationPointageEnQuarantaine

    suspect, (avant, bloque, apres) = file_outbox
    # Préparation du scénario : la protection apparaît pendant le premier
    # transport, pas avant la sélection du lot. Ce n'est pas une levée produit.
    NotificationPointageEnQuarantaine.objects.filter(registre=suspect).delete()
    SeancePublicationRegistry.objects.filter(pk=suspect.pk).update(quarantaine_pointage_at=None)
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    transmissions = []

    def transport(_url, body, _headers):
        transmissions.append(json.loads(body))
        notifier_etat_pointage_depuis_presences_qr(str(suspect.seance_uuid), etat_pointage="CLOTUREE")
        return 202, ""

    bilan = livrer_evenements_outbox_vers_presences_qr(webhook_url=URL_TEST, transport=transport)
    assert transmissions == [{"nom": "avant"}]
    assert bilan["processed"] == bilan["delivered"] == 1
    assert bilan["suspendue_par_quarantaine"] is True
    assert bilan["barriere_quarantaine"] == _barriere(suspect, bloque)
    bloque.refresh_from_db()
    apres.refresh_from_db()
    assert bloque.tentatives == apres.tentatives == 0


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_refus_push_dans_transaction_avant_toute_tentative(file_outbox, settings, client, acces):
    from django.db import connection, transaction

    from apps.injs_lmd.services.sync_presences import InteropTransactionLivraisonError

    _, evenements = file_outbox
    settings.PRESENCES_QR_WEBHOOK_URL = URL_TEST
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    avant = [_snapshot(e) for e in evenements]
    transmissions = []
    assert connection.get_autocommit()
    with transaction.atomic():
        with pytest.raises(InteropTransactionLivraisonError, match="transaction englobante"):
            livrer_evenements_outbox_vers_presences_qr(
                webhook_url=URL_TEST, transport=lambda *_: transmissions.append("envoi")
            )
        response = client.post("/api/interop/outbox/livrer/", **acces)
        assert response.status_code == 409 and "transaction englobante" in response.json()["detail"]
    assert transmissions == [] and [_snapshot(e) for e in evenements] == avant


@pytest.mark.django_db
def test_barriere_au_dela_de_la_premiere_page_ne_cache_pas_le_prefixe(formation, client, acces):
    bon = SeancePublicationRegistry.objects.create(
        formation=formation, statut="PUBLIEE", est_publiee_au_moins_une_fois=True
    )
    suspect = SeancePublicationRegistry.objects.create(formation=formation)
    SyncOutboxEvent.objects.bulk_create(
        [
            SyncOutboxEvent(
                registre=bon,
                event_type="SEANCE_PUBLIEE",
                idempotency_key=f"avant-barriere-fictive-{i}",
                payload={"rang": i},
            )
            for i in range(302)
        ]
    )
    bloque = SyncOutboxEvent.objects.create(
        registre=suspect, event_type="SEANCE_PUBLIEE", idempotency_key="barriere-page-fictive", payload={}
    )
    notifier_etat_pointage_depuis_presences_qr(str(suspect.seance_uuid), etat_pointage="CLOTUREE")
    premier = client.get("/api/interop/evenements/", **acces)
    assert premier.status_code == 200 and premier.json()["count"] == 300
    assert premier.json()["barriere_quarantaine"] == _barriere(suspect, bloque)
    curseur = premier.json()["evenements"][-1]["id"]
    second = client.get(f"/api/interop/evenements/?apres={curseur}", **acces)
    assert second.status_code == 200 and second.json()["count"] == 2
    assert second.json()["barriere_quarantaine"] == _barriere(suspect, bloque)
    dernier = second.json()["evenements"][-1]["id"]
    assert dernier < bloque.pk
    assert client.get(f"/api/interop/evenements/?apres={dernier}", **acces).status_code == 409


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
@pytest.mark.parametrize("route", ["api", "interface"])
def test_routes_de_relance_hors_transaction_meme_si_atomic_requests_est_active(
    file_outbox, settings, client, admin_client, monkeypatch, route
):
    from django.db import connection
    from django.urls import reverse

    from apps.injs_lmd.services import sync_presences

    _, (avant, bloque, _) = file_outbox
    settings.PRESENCES_QR_WEBHOOK_URL = URL_TEST
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    settings.SYGET_INTEROP_API_TOKEN = JETON_TEST
    monkeypatch.setitem(connection.settings_dict, "ATOMIC_REQUESTS", True)
    transmissions = []

    def transport(_url, body, _headers):
        assert connection.get_autocommit() and not connection.in_atomic_block
        transmissions.append(json.loads(body))
        return 202, ""

    monkeypatch.setattr(sync_presences, "_default_http_transport", transport)
    if route == "api":
        response = client.post("/api/interop/outbox/livrer/", HTTP_AUTHORIZATION=f"Bearer {JETON_TEST}")
        assert response.status_code == 409 and response.json()["barriere_quarantaine"]["evenement_id"] == bloque.pk
    else:
        response = admin_client.post(reverse("injs_lmd:relancer_outbox_ui"), follow=True)
        assert response.status_code == 200
        assert f"Outbox suspendue à l'événement #{bloque.pk}" in unescape(response.content.decode())
    assert transmissions == [{"nom": "avant"}]
    avant.refresh_from_db()
    assert avant.statut_livraison == "DELIVERED"


@pytest.mark.django_db
def test_la_premiere_de_plusieurs_quarantaines_et_un_verrou_sans_notification_restent_bloquants(
    file_outbox, client, acces
):
    from apps.injs_lmd.models import NotificationPointageEnQuarantaine

    suspect, (avant, bloque, apres) = file_outbox
    NotificationPointageEnQuarantaine.objects.filter(registre=suspect).delete()
    suspect.refresh_from_db()
    assert suspect.quarantaine_pointage_at is not None
    # Le second cas exerce une quarantaine de brouillon, pas un registre
    # prétendument actif avec événement courant incohérent (suspension globale).
    SeancePublicationRegistry.objects.filter(pk=apres.registre_id).update(
        statut="BROUILLON", est_publiee_au_moins_une_fois=False
    )
    notifier_etat_pointage_depuis_presences_qr(str(apres.registre.seance_uuid), etat_pointage="CLOTUREE")
    page = client.get("/api/interop/evenements/?non_consommes=1", **acces)
    assert page.status_code == 200 and [e["id"] for e in page.json()["evenements"]] == [avant.pk]
    assert page.json()["barriere_quarantaine"] == _barriere(suspect, bloque)
    conflit = client.get(f"/api/interop/evenements/?apres={apres.pk}&non_consommes=1", **acces)
    assert conflit.status_code == 409 and conflit.json()["barriere_quarantaine"] == _barriere(suspect, bloque)


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_barriere_deja_livree_reste_bloquante_pour_le_push(file_outbox, settings):
    suspect, (avant, bloque, apres) = file_outbox
    SyncOutboxEvent.objects.filter(pk__in=[avant.pk, bloque.pk]).update(
        statut_livraison="DELIVERED", consomme_par_pull=True
    )
    trace = _snapshot(apres)
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    transmissions = []
    bilan = livrer_evenements_outbox_vers_presences_qr(
        webhook_url=URL_TEST, transport=lambda *_: transmissions.append("envoi")
    )
    assert transmissions == [] and bilan["processed"] == 0
    assert bilan["barriere_quarantaine"] == _barriere(suspect, bloque)
    assert bilan["suspendue_par_quarantaine"] is True and _snapshot(apres) == trace


@pytest.mark.django_db
@pytest.mark.parametrize("curseur", ["abc", "-1", "²", "１２", "9" * 5000, "9223372036854775808"])
def test_curseur_invalide_est_refuse_sans_relire_le_flux(file_outbox, client, acces, curseur):
    _, evenements = file_outbox
    avant = [_snapshot(e) for e in evenements]
    response = client.get("/api/interop/evenements/", {"apres": curseur}, **acces)
    assert response.status_code == 400 and "Curseur" in response.json()["detail"]
    assert [_snapshot(e) for e in evenements] == avant


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_bilan_signale_barriere_meme_si_limite_atteinte_avant_le_point_bloquant(formation, settings):
    bon = SeancePublicationRegistry.objects.create(
        formation=formation, statut="PUBLIEE", est_publiee_au_moins_une_fois=True
    )
    suspect = SeancePublicationRegistry.objects.create(formation=formation)
    premiers = [
        SyncOutboxEvent.objects.create(
            registre=bon,
            event_type="SEANCE_PUBLIEE",
            idempotency_key=f"prefixe-limite-fictif-{i}",
            payload={"rang": i},
        )
        for i in range(3)
    ]
    bloque = SyncOutboxEvent.objects.create(
        registre=suspect, event_type="SEANCE_PUBLIEE", idempotency_key="barriere-limite-fictive", payload={}
    )
    notifier_etat_pointage_depuis_presences_qr(str(suspect.seance_uuid), etat_pointage="CLOTUREE")
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    transmis = []

    def transport(_url, body, _headers):
        transmis.append(json.loads(body))
        return 202, ""

    bilan = livrer_evenements_outbox_vers_presences_qr(webhook_url=URL_TEST, transport=transport, limit=1)
    assert transmis == [{"rang": 0}]
    assert bilan["processed"] == 1 and bilan["suspendue_par_quarantaine"] is True
    assert bilan["barriere_quarantaine"] == _barriere(suspect, bloque)
    for evenement in premiers[1:]:
        evenement.refresh_from_db()
        assert evenement.statut_livraison == "PENDING" and evenement.tentatives == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "curseur,statut",
    [
        ("", 200),
        ("   ", 200),
        ("0", 200),
        (" 0000 ", 200),
        ("\u00a00000\u00a0", 200),
        ("9223372036854775807", 409),
    ],
)
def test_curseur_valide_ou_vide_garde_la_barriere(file_outbox, client, acces, curseur, statut):
    suspect, (_, bloque, _) = file_outbox
    response = client.get("/api/interop/evenements/", {"apres": curseur}, **acces)
    assert response.status_code == statut
    assert response.json()["barriere_quarantaine"] == _barriere(suspect, bloque)
