"""Tests locaux de la signature sur octets, du pull et des erreurs de configuration."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import html
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest.mock import Mock

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from apps.formations.models import Formation
from apps.injs_lmd.models import SeancePublicationRegistry, SyncOutboxEvent
from apps.injs_lmd.services.injs_connector import INJSLMDConnectorClient
from apps.injs_lmd.services.sync_presences import (
    InteropConfigurationError,
    _default_http_transport,
    livrer_evenements_outbox_vers_presences_qr,
)
from apps.referentiels.models import TypeFormation

SECRET_TEST = "cle-webhook-privee-uniquement-pour-les-tests"
URL_TEST = "https://presences.example.test/webhook"


@pytest.fixture
def evenement(db):
    type_formation = TypeFormation.objects.create(code="TF-WEBHOOK", libelle="Formation test")
    formation = Formation.objects.create(
        type_formation=type_formation,
        intitule="Formation test",
        date_debut=datetime.date(2027, 1, 1),
        date_fin=datetime.date(2027, 2, 1),
    )
    registre = SeancePublicationRegistry.objects.create(formation=formation, statut="PUBLIEE")
    return SyncOutboxEvent.objects.create(
        registre=registre,
        event_type="SEANCE_PUBLIEE",
        idempotency_key="syget:test:1",
        payload={"z": "Éléphant 🐘", "a": {"z": 2, "a": ["séance", "créée"]}, "id": 42},
    )


@pytest.fixture
def recepteur_local():
    """Serveur éphémère local, uniquement pour constater les octets réellement reçus."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            signature = self.headers.get("X-SYGET-Signature", "")
            correcte = "sha256=" + hmac.new(SECRET_TEST.encode(), body, hashlib.sha256).hexdigest()
            self.server.requetes.append(
                (self.command, self.path, body, signature, self.headers.get("X-Idempotency-Key"))
            )
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/destination")
            else:
                self.send_response(200 if hmac.compare_digest(signature, correcte) else 401)
            self.end_headers()

        def do_GET(self):
            self.server.requetes.append((self.command, self.path, b"", "", ""))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    serveur = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    serveur.requetes = []
    thread = Thread(target=serveur.serve_forever, daemon=True)
    thread.start()
    try:
        yield serveur, f"http://127.0.0.1:{serveur.server_port}"
    finally:
        serveur.shutdown()
        serveur.server_close()
        thread.join(timeout=5)


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_corps_reellement_transmis_signature_alteration_et_reprise(evenement, recepteur_local, settings):
    serveur, url_locale = recepteur_local
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST

    # L'adaptateur conduit le vrai transport HTTP vers le récepteur de test local.
    # En usage normal, la configuration push exige une URL HTTPS.
    def alterer(_url, body, headers):
        return _default_http_transport(url_locale + "/webhook", body + b" ", headers)

    stats = livrer_evenements_outbox_vers_presences_qr(webhook_url=URL_TEST, transport=alterer)
    evenement.refresh_from_db()
    assert (stats["failed"], stats["delivered"]) == (1, 0)
    assert (evenement.statut_livraison, evenement.code_http_dernier, evenement.tentatives) == ("FAILED", 401, 1)
    assert evenement.delivered_at is None
    assert evenement.next_retry_at is not None

    def transmettre(_url, body, headers):
        return _default_http_transport(url_locale + "/webhook", body, headers)

    stats = livrer_evenements_outbox_vers_presences_qr(webhook_url=URL_TEST, transport=transmettre)
    evenement.refresh_from_db()
    assert (stats["delivered"], stats["failed"]) == (1, 0)
    assert (evenement.statut_livraison, evenement.code_http_dernier, evenement.tentatives) == ("DELIVERED", 200, 2)
    assert evenement.next_retry_at is None
    _, chemin, body, signature, cle = serveur.requetes[-1]
    assert chemin == "/webhook"
    assert body == json.dumps(evenement.payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    assert body != json.dumps(evenement.payload, ensure_ascii=False).encode("utf-8")
    assert b"\xc3\x89l\xc3\xa9phant" in body
    assert signature == "sha256=" + hmac.new(SECRET_TEST.encode(), body, hashlib.sha256).hexdigest()
    assert cle == evenement.idempotency_key


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_transport_defaut_recoit_exactement_les_octets_signes(evenement, settings, monkeypatch):
    settings.PRESENCES_QR_WEBHOOK_URL = URL_TEST
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    requetes = []

    class Response:
        status = 204

    class Opener:
        @contextmanager
        def open(self, request, timeout):
            requetes.append((request, timeout))
            yield Response()

    handler_types = []

    def construire_opener(handler):
        handler_types.append(type(handler).__name__)
        return Opener()

    monkeypatch.setattr("urllib.request.build_opener", construire_opener)
    stats = livrer_evenements_outbox_vers_presences_qr()
    assert stats["delivered"] == 1
    request, timeout = requetes[0]
    assert handler_types == ["_RefuserRedirections"]
    assert timeout == 10
    assert request.full_url == URL_TEST
    assert request.method == "POST"
    body = request.data
    assert isinstance(body, bytes)
    assert json.loads(body.decode("utf-8")) == evenement.payload
    assert request.get_header("X-syget-signature") == (
        "sha256=" + hmac.new(SECRET_TEST.encode(), body, hashlib.sha256).hexdigest()
    )
    assert request.get_header("X-idempotency-key") == evenement.idempotency_key


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_redirection_non_suivie_ne_compte_pas_comme_livraison(evenement, recepteur_local, settings):
    serveur, url_locale = recepteur_local
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST

    def vers_redirection(_url, body, headers):
        return _default_http_transport(url_locale + "/redirect", body, headers)

    stats = livrer_evenements_outbox_vers_presences_qr(webhook_url=URL_TEST, transport=vers_redirection)
    evenement.refresh_from_db()
    assert stats["failed"] == 1
    assert (evenement.statut_livraison, evenement.code_http_dernier, evenement.delivered_at) == ("FAILED", 302, None)
    assert [(methode, chemin) for methode, chemin, *_ in serveur.requetes] == [("POST", "/redirect")]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("url", "secret", "message"),
    [
        (URL_TEST, "", "PRESENCES_QR_WEBHOOK_SECRET"),
        (URL_TEST, "   ", "PRESENCES_QR_WEBHOOK_SECRET"),
        (URL_TEST, "syget-injs-presences-secret", "ancien secret public"),
        ("http://presences.example.test/webhook", SECRET_TEST, "URL HTTPS"),
        ("file:///tmp/webhook", SECRET_TEST, "URL HTTPS"),
        ("https://login:password@presences.example.test/webhook", SECRET_TEST, "sans identifiants"),
        ("https://presences.example.test/webhook#fragment", SECRET_TEST, "sans identifiants"),
        ("https://presences.example.test:99999/webhook", SECRET_TEST, "port valide"),
        ("https://presences.example.test:0/webhook", SECRET_TEST, "port valide"),
        ("https://", SECRET_TEST, "URL HTTPS"),
    ],
)
def test_configuration_push_invalide_échoue_sans_toucher_outbox(evenement, settings, url, secret, message):
    settings.PRESENCES_QR_WEBHOOK_SECRET = secret
    transport = Mock()
    with pytest.raises(InteropConfigurationError, match=message) as exc:
        livrer_evenements_outbox_vers_presences_qr(webhook_url=url, transport=transport)
    assert secret not in str(exc.value) or not secret.strip()
    assert "password" not in str(exc.value)
    transport.assert_not_called()
    evenement.refresh_from_db()
    assert (evenement.statut_livraison, evenement.tentatives, evenement.delivered_at) == ("PENDING", 0, None)


@pytest.mark.django_db
def test_mode_pull_sans_secret_reste_disponible_et_acquittable(evenement, settings, client):
    settings.PRESENCES_QR_WEBHOOK_URL = ""
    settings.PRESENCES_QR_WEBHOOK_SECRET = ""
    settings.SYGET_INTEROP_API_TOKEN = "jeton-pull-de-test"
    transport = Mock()
    stats = livrer_evenements_outbox_vers_presences_qr(transport=transport)
    assert stats == {"processed": 0, "delivered": 0, "failed": 0, "skipped_no_url": 1}
    transport.assert_not_called()
    evenement.refresh_from_db()
    assert (evenement.statut_livraison, evenement.tentatives) == ("PENDING", 0)

    assert client.get("/api/interop/evenements/").status_code == 401
    headers = {"HTTP_AUTHORIZATION": "Bearer jeton-pull-de-test"}
    r_flush = client.post("/api/interop/outbox/livrer/", **headers)
    assert r_flush.status_code == 200
    assert r_flush.json() == stats
    r_list = client.get("/api/interop/evenements/?non_consommes=1", **headers)
    assert r_list.status_code == 200
    assert [e["id"] for e in r_list.json()["evenements"]] == [evenement.pk]
    r_ack = client.post(f"/api/interop/evenements/{evenement.pk}/acquitter/", **headers)
    assert r_ack.status_code == 200
    evenement.refresh_from_db()
    assert evenement.consomme_par_pull and evenement.statut_livraison == "DELIVERED"


@pytest.mark.django_db
def test_configuration_incomplete_affichee_sans_secret_dans_api_et_interface(evenement, settings, client):
    settings.PRESENCES_QR_WEBHOOK_URL = URL_TEST
    settings.PRESENCES_QR_WEBHOOK_SECRET = ""
    settings.SYGET_INTEROP_API_TOKEN = "jeton-api-de-test"
    response = client.post("/api/interop/outbox/livrer/", HTTP_AUTHORIZATION="Bearer jeton-api-de-test")
    assert response.status_code == 503
    assert "PRESENCES_QR_WEBHOOK_SECRET" in response.json()["detail"]
    assert URL_TEST not in response.content.decode()
    evenement.refresh_from_db()
    assert (evenement.statut_livraison, evenement.tentatives) == ("PENDING", 0)

    user = get_user_model().objects.create_superuser("admin_webhook", "admin@example.test", "password")
    client.force_login(user)
    response = client.get(reverse("injs_lmd:sync_dashboard"))
    html = response.content.decode()
    assert response.status_code == 200
    assert "Livraison push non configurée" in html
    assert "PRESENCES_QR_WEBHOOK_SECRET" in html
    assert URL_TEST not in html
    response = client.post(reverse("injs_lmd:relancer_outbox_ui"), follow=True)
    assert "Livraison push impossible" in response.content.decode()
    evenement.refresh_from_db()
    assert (evenement.statut_livraison, evenement.tentatives, evenement.delivered_at) == ("PENDING", 0, None)


@pytest.mark.django_db
def test_pull_dans_interface_ne_pretend_pas_que_consommateur_actif(evenement, settings, client):
    settings.PRESENCES_QR_WEBHOOK_URL = ""
    settings.PRESENCES_QR_WEBHOOK_SECRET = ""
    user = get_user_model().objects.create_superuser("admin_pull", "admin@example.test", "password")
    client.force_login(user)
    response = client.post(reverse("injs_lmd:relancer_outbox_ui"), follow=True)
    contenu = html.unescape(response.content.decode())
    assert "Flux pull disponible" in contenu
    assert "n'est pas confirmée" in contenu
    evenement.refresh_from_db()
    assert evenement.statut_livraison == "PENDING"


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_texte_exception_ne_divulgue_ni_secret_ni_corps(evenement, settings):
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST

    def erreur(_url, body, headers):
        raise RuntimeError(f"{SECRET_TEST} {URL_TEST} {body.decode()}")

    stats = livrer_evenements_outbox_vers_presences_qr(webhook_url=URL_TEST, transport=erreur)
    evenement.refresh_from_db()
    assert stats["failed"] == 1
    assert "RuntimeError" in evenement.derniere_erreur
    assert SECRET_TEST not in evenement.derniere_erreur
    assert URL_TEST not in evenement.derniere_erreur
    assert "Éléphant" not in evenement.derniere_erreur
    assert evenement.code_http_dernier is None


@pytest.mark.django_db
def test_jeton_absent_et_unicode_ne_provoquent_pas_authentification_involontaire(settings, client):
    settings.SYGET_INTEROP_API_TOKEN = ""
    assert client.get("/api/interop/evenements/", HTTP_AUTHORIZATION="Bearer nimportequoi").status_code == 401
    settings.SYGET_INTEROP_API_TOKEN = "   "
    assert client.get("/api/interop/evenements/", HTTP_X_INTEROP_TOKEN="   ").status_code == 401
    settings.SYGET_INTEROP_API_TOKEN = "clé-spécifique"
    assert client.get("/api/interop/evenements/", HTTP_AUTHORIZATION="Bearer clé-spécifique").status_code == 200
    assert client.get("/api/interop/evenements/", HTTP_AUTHORIZATION="Bearer mauvais-é").status_code == 401


@pytest.mark.parametrize("configures", [False, True])
def test_settings_lisent_environment_sans_valeurs_secretes_inventees(configures):
    noms = (
        "INJS_LMD_BASE_URL",
        "INJS_LMD_API_TOKEN",
        "SYGET_INTEROP_API_TOKEN",
        "PRESENCES_QR_WEBHOOK_URL",
        "PRESENCES_QR_WEBHOOK_SECRET",
    )
    valeurs = ("https://injs.example.test/", "jeton-injs", "jeton-syget", URL_TEST, SECRET_TEST)
    env = os.environ.copy()
    for nom in noms:
        env.pop(nom, None)
    env.update({"DJANGO_USE_SQLITE": "1", "DJANGO_PRODUCTION": "0"})
    if configures:
        env.update(dict(zip(noms, valeurs)))
    script = (
        "import json; import config.bootstrap_env as b; b.load_env = lambda: None; "
        "import config.settings as s; "
        f"print(json.dumps([getattr(s, n) for n in {noms!r}]))"
    )
    resultat = subprocess.run([sys.executable, "-c", script], env=env, check=True, capture_output=True, text=True)
    assert json.loads(resultat.stdout) == (list(valeurs) if configures else [""] * len(noms))


def test_configuration_connector_et_valeurs_vides_explicites(settings):
    settings.INJS_LMD_BASE_URL = "https://injs.example.test/"
    settings.INJS_LMD_API_TOKEN = "jeton-injs-test"
    client = INJSLMDConnectorClient()
    assert client.base_url == "https://injs.example.test"
    assert client.api_token == "jeton-injs-test"
    vide = INJSLMDConnectorClient(base_url="", api_token="")
    assert (vide.base_url, vide.api_token) == ("", "")


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
@pytest.mark.parametrize("code_invalide", ["pas-un-code", True, None, 99, 600, 65536])
def test_reponse_transport_invalide_compte_une_seule_tentative(evenement, settings, code_invalide):
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    stats = livrer_evenements_outbox_vers_presences_qr(
        webhook_url=URL_TEST,
        transport=lambda url, body, headers: (code_invalide, ""),
    )
    evenement.refresh_from_db()
    assert stats["failed"] == 1
    assert evenement.tentatives == 1
    assert evenement.statut_livraison == "FAILED"
    assert evenement.code_http_dernier is None


@pytest.mark.django_db
def test_dashboard_push_nexpose_ni_secret_ni_url(evenement, settings, client):
    settings.PRESENCES_QR_WEBHOOK_URL = URL_TEST
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    user = get_user_model().objects.create_superuser("admin_push", "admin@example.test", "password")
    client.force_login(user)
    response = client.get(reverse("injs_lmd:sync_dashboard"))
    contenu = response.content.decode()
    assert response.status_code == 200
    assert "Configuration push présente" in contenu
    assert SECRET_TEST not in contenu
    assert URL_TEST not in contenu
    assert evenement.statut_livraison == "PENDING"


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_reponse_http_ne_stocke_pas_le_corps_distant(evenement, settings):
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    stats = livrer_evenements_outbox_vers_presences_qr(
        webhook_url=URL_TEST, transport=lambda url, body, headers: (503, f"{SECRET_TEST} informations sensibles")
    )
    evenement.refresh_from_db()
    assert stats["failed"] == 1
    assert evenement.derniere_erreur == "HTTP 503"
    assert SECRET_TEST not in evenement.derniere_erreur
