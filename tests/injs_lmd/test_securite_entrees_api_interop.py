"""Régressions des entrées et de la protection CSRF des API interop locales."""

from __future__ import annotations

import datetime
import json
import re

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client

from apps.formations.models import Formation
from apps.groupes.models import Groupe
from apps.injs_lmd.models import (
    InstantaneAttendusSeance,
    NotificationPointageEnQuarantaine,
    SeancePublicationRegistry,
    SyncOutboxEvent,
)
from apps.injs_lmd.services.sync_presences import publier_seance
from apps.seances.models import Seance

JETON = "jeton-fictif-api-interop"
BASES = ["/api/interop", "/injs-lmd/api"]
OPERATIONS = ["acquitter", "notifier", "publier", "depublier", "publier_groupe", "livrer"]


@pytest.fixture
def environnement(formation, module_referentiel, settings):
    settings.SYGET_INTEROP_API_TOKEN = JETON
    settings.PRESENCES_QR_WEBHOOK_URL = ""
    groupe = Groupe.objects.create(formation=formation, nom="Groupe API fictif")

    def creer_seance(groupe, jour):
        return Seance.objects.create(
            groupe=groupe,
            module=module_referentiel,
            date=datetime.date(2099, 1, jour),
            heure_debut=datetime.time(8),
            heure_fin=datetime.time(10),
            duree_minutes=120,
        )

    seance = creer_seance(groupe, 5)
    publiee = creer_seance(groupe, 12)
    registre, evenement = publier_seance(publiee)
    autre_formation = Formation.objects.create(
        type_formation=formation.type_formation,
        intitule="Autre formation fictive",
        date_debut=datetime.date(2099, 1, 1),
        date_fin=datetime.date(2099, 12, 31),
    )
    autre_groupe = Groupe.objects.create(formation=autre_formation, nom="Autre groupe API fictif")
    autre_registre, _ = publier_seance(creer_seance(autre_groupe, 19))
    return {
        "groupe": groupe,
        "seance": seance,
        "registre": registre,
        "evenement": evenement,
        "autre_registre": autre_registre,
    }


@pytest.fixture
def session_autorisee(db):
    user = get_user_model().objects.create_superuser("admin_api_fictif", "api@example.invalid", "password")
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    return client


def _route(base, operation, environnement):
    registre = environnement["registre"]
    chemins = {
        "acquitter": f"evenements/{environnement['evenement'].pk}/acquitter/",
        "notifier": f"seances/{registre.seance_uuid}/notifier-pointage/",
        "publier": f"seances/syget/{environnement['seance'].pk}/publier/",
        "depublier": f"seances/{registre.seance_uuid}/depublier/",
        "publier_groupe": f"groupes/{environnement['groupe'].pk}/publier/",
        "livrer": "outbox/livrer/",
    }
    return f"{base}/{chemins[operation]}"


def _etat_interop():
    return tuple(
        list(modele.objects.order_by("pk").values())
        for modele in (
            SeancePublicationRegistry,
            InstantaneAttendusSeance,
            SyncOutboxEvent,
            NotificationPointageEnQuarantaine,
        )
    )


def _jeton_csrf(client):
    response = client.get("/login/")
    assert response.status_code == 200
    jeton = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', response.content.decode())
    assert jeton is not None
    return jeton.group(1)


def _post(client, path, **headers):
    # Un corps text/plain peut être envoyé par un formulaire ou fetch depuis un
    # autre site. Le callback accepte actuellement un objet JSON sous ce type.
    return client.post(
        path,
        data=json.dumps({"etat_pointage": "CLOTUREE", "nb_pointages": 1}),
        content_type="text/plain",
        **headers,
    )


@pytest.mark.django_db
@pytest.mark.parametrize("base", BASES)
@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize("cas_csrf", ["absent", "invalide", "origine_etrangere"])
def test_session_sans_csrf_valide_ne_peut_pas_ecrire(base, operation, cas_csrf, environnement, session_autorisee):
    token = _jeton_csrf(session_autorisee)
    headers = {}
    if cas_csrf == "invalide":
        headers["HTTP_X_CSRFTOKEN"] = "invalide"
    elif cas_csrf == "origine_etrangere":
        headers.update(HTTP_X_CSRFTOKEN=token, HTTP_ORIGIN="https://attaque.example.invalid")
    avant = _etat_interop()
    response = _post(session_autorisee, _route(base, operation, environnement), **headers)
    assert response.status_code == 403
    assert "CSRF" in response.json()["detail"]
    assert _etat_interop() == avant


@pytest.mark.django_db
@pytest.mark.parametrize("base", BASES)
@pytest.mark.parametrize("operation", OPERATIONS)
def test_session_avec_csrf_valide_peut_ecrire(base, operation, environnement, session_autorisee):
    token = _jeton_csrf(session_autorisee)
    response = _post(
        session_autorisee,
        _route(base, operation, environnement),
        HTTP_X_CSRFTOKEN=token,
        HTTP_ORIGIN="http://testserver",
    )
    assert response.status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize("base", BASES)
@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize("en_tete", ["HTTP_AUTHORIZATION", "HTTP_X_INTEROP_TOKEN"])
def test_jeton_service_valide_fonctionne_sans_csrf(base, operation, en_tete, environnement):
    client = Client(enforce_csrf_checks=True)
    valeur = f"Bearer {JETON}" if en_tete == "HTTP_AUTHORIZATION" else JETON
    response = _post(client, _route(base, operation, environnement), **{en_tete: valeur})
    assert response.status_code == 200


@pytest.mark.django_db
def test_session_ne_peut_pas_contourner_csrf_avec_un_mauvais_jeton(environnement, session_autorisee):
    avant = _etat_interop()
    response = _post(
        session_autorisee,
        _route(BASES[0], "acquitter", environnement),
        HTTP_AUTHORIZATION="Bearer mauvais-jeton",
    )
    assert response.status_code == 403
    assert _etat_interop() == avant


@pytest.mark.django_db
def test_session_avec_mauvais_jeton_et_csrf_valide_reste_autorisee(environnement, session_autorisee):
    token = _jeton_csrf(session_autorisee)
    response = _post(
        session_autorisee,
        _route(BASES[0], "acquitter", environnement),
        HTTP_AUTHORIZATION="Bearer mauvais-jeton",
        HTTP_X_CSRFTOKEN=token,
    )
    assert response.status_code == 200


@pytest.mark.django_db
def test_jeton_service_reste_autorise_avec_une_session_sans_permission(environnement):
    utilisateur = get_user_model().objects.create_user("session_sans_droits", password="password")
    client = Client(enforce_csrf_checks=True)
    client.force_login(utilisateur)
    response = _post(client, _route(BASES[0], "acquitter", environnement), HTTP_AUTHORIZATION=f"Bearer {JETON}")
    assert response.status_code == 200


@pytest.mark.django_db
def test_sans_authentification_ou_permission_ecriture_refusee_avant_csrf(environnement):
    client = Client(enforce_csrf_checks=True)
    path = _route(BASES[0], "acquitter", environnement)
    avant = _etat_interop()
    assert _post(client, path).status_code == 401
    utilisateur = get_user_model().objects.create_user("session_sans_droits", password="password")
    client.force_login(utilisateur)
    response = _post(client, path)
    assert response.status_code == 403
    assert response.json()["detail"] == "Permission insuffisante."
    assert _etat_interop() == avant


@pytest.mark.django_db
def test_session_peut_lire_sans_csrf(environnement, session_autorisee):
    response = session_autorisee.get(f"{BASES[0]}/seances/")
    assert response.status_code == 200
    assert response.json()["count"] == 2


@pytest.mark.django_db
@pytest.mark.parametrize("base", BASES)
@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize("methode", ["PUT", "PATCH", "DELETE"])
def test_methodes_non_sures_non_prises_en_charge_ne_contournent_pas_csrf(
    base, operation, methode, environnement, session_autorisee
):
    path = _route(base, operation, environnement)
    token = _jeton_csrf(session_autorisee)
    avant = _etat_interop()

    def requete(**headers):
        return session_autorisee.generic(methode, path, data=b"{}", content_type="application/json", **headers)

    assert requete().status_code == 403
    assert requete(HTTP_X_CSRFTOKEN=token).status_code == 405
    assert requete(HTTP_AUTHORIZATION=f"Bearer {JETON}").status_code == 405
    assert _etat_interop() == avant


@pytest.mark.django_db
@pytest.mark.parametrize("base", BASES)
@pytest.mark.parametrize("operation", OPERATIONS)
def test_options_reste_sans_csrf_et_sans_mutation(base, operation, environnement, session_autorisee):
    avant = _etat_interop()
    response = session_autorisee.options(_route(base, operation, environnement))
    assert response.status_code == 200
    assert _etat_interop() == avant


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_relance_session_csrf_reste_hors_atomic_requests(environnement, session_autorisee, settings, monkeypatch):
    from apps.injs_lmd.services import sync_presences

    token = _jeton_csrf(session_autorisee)
    settings.PRESENCES_QR_WEBHOOK_URL = "https://presence.example.invalid/webhook"
    settings.PRESENCES_QR_WEBHOOK_SECRET = "secret-fictif"
    monkeypatch.setitem(connection.settings_dict, "ATOMIC_REQUESTS", True)
    transmissions = []

    def transport(_url, _body, headers):
        assert connection.get_autocommit() and not connection.in_atomic_block
        transmissions.append(headers["X-Idempotency-Key"])
        return 202, ""

    monkeypatch.setattr(sync_presences, "_default_http_transport", transport)
    response = _post(session_autorisee, _route(BASES[0], "livrer", environnement), HTTP_X_CSRFTOKEN=token)
    assert response.status_code == 200
    assert response.json()["delivered"] == 2
    assert len(transmissions) == 2


@pytest.mark.django_db
def test_rejet_csrf_de_lapi_reste_json_meme_si_le_site_redirige_sur_echec(environnement, session_autorisee, settings):
    settings.CSRF_FAILURE_VIEW = "config.views.csrf_failure_redirect"
    response = _post(session_autorisee, _route(BASES[0], "acquitter", environnement))
    assert response.status_code == 403
    assert "CSRF" in response.json()["detail"]


@pytest.mark.django_db
@pytest.mark.parametrize("base", BASES)
@pytest.mark.parametrize(
    "date",
    ["invalide", "2099-02-29", "2099-13-01", "0000-01-01", "2099-04-31", "2099-01-01T12:00:00"],
)
def test_date_invalide_rejetee_sans_liste(base, date, environnement, client):
    response = client.get(f"{base}/seances/", {"date": date}, HTTP_AUTHORIZATION=f"Bearer {JETON}")
    assert response.status_code == 400
    assert "date" in response.json()["detail"].lower()
    assert "seances" not in response.json()


@pytest.mark.django_db
@pytest.mark.parametrize("base", BASES)
@pytest.mark.parametrize(
    "formation_id",
    ["abc", "-1", "²", "١", "12.0", "9223372036854775808", "0" * 20, "9" * 100, "9" * 5000],
)
def test_formation_id_invalide_rejete_sans_retourner_toutes_les_formations(base, formation_id, environnement, client):
    response = client.get(f"{base}/seances/", {"formation_id": formation_id}, HTTP_AUTHORIZATION=f"Bearer {JETON}")
    assert response.status_code == 400
    assert "formation_id" in response.json()["detail"]
    assert "seances" not in response.json()


@pytest.mark.django_db
@pytest.mark.parametrize("base", BASES)
def test_filtres_valides_ou_vides_preservent_la_selection(base, environnement, client):
    headers = {"HTTP_AUTHORIZATION": f"Bearer {JETON}"}
    url = f"{base}/seances/"
    registre = environnement["registre"]
    autre = environnement["autre_registre"]

    def uuids(**params):
        response = client.get(url, params, **headers)
        assert response.status_code == 200
        return {item["seance_uuid"] for item in response.json()["seances"]}

    assert uuids() == {str(registre.seance_uuid), str(autre.seance_uuid)}
    assert uuids(date=" ", formation_id=" ") == uuids()
    assert uuids(date="2099-01-12") == {str(registre.seance_uuid)}
    assert uuids(date="20990112") == {str(registre.seance_uuid)}  # format déjà admis par Django
    assert uuids(formation_id=f" 00{registre.formation_id} ") == {str(registre.seance_uuid)}
    assert uuids(date="2099-01-19", formation_id=str(registre.formation_id)) == set()
    assert uuids(formation_id="0") == set()
    assert uuids(formation_id="9223372036854775807") == set()


@pytest.mark.django_db
@pytest.mark.parametrize("base", BASES)
@pytest.mark.parametrize("operation", ["acquitter", "publier", "publier_groupe"])
@pytest.mark.parametrize("identifiant", ["9223372036854775808", "9" * 100])
def test_identifiant_de_route_hors_plage_ne_declenche_pas_erreur_serveur(base, operation, identifiant, environnement):
    chemins = {
        "acquitter": f"evenements/{identifiant}/acquitter/",
        "publier": f"seances/syget/{identifiant}/publier/",
        "publier_groupe": f"groupes/{identifiant}/publier/",
    }
    avant = _etat_interop()
    client = Client(enforce_csrf_checks=True)
    response = _post(client, f"{base}/{chemins[operation]}", HTTP_AUTHORIZATION=f"Bearer {JETON}")
    assert response.status_code == 404
    assert _etat_interop() == avant
