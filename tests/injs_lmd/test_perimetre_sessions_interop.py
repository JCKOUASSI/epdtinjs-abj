"""Périmètres de sessions réelles, sur deux formations et deux modules fictifs."""

from __future__ import annotations

import datetime
import json

import pytest
from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import Client
from django.urls import reverse

from apps.formations.models import Formation, FormationModule, ResponsableUnitePedagogique
from apps.groupes.models import Groupe
from apps.injs_lmd.models import (
    FormationProfilLMD,
    InstantaneAttendusSeance,
    SeancePublicationRegistry,
    SyncOutboxEvent,
)
from apps.injs_lmd.services.sync_presences import publier_seance
from apps.referentiels.models import Module
from apps.seances.models import PlanningAuditLog, Seance


@pytest.fixture
def perimetres(formation, module_referentiel, specialite_generale, settings):
    call_command("seed_roles", verbosity=0)
    utilisateurs = {}
    for code, role in (
        ("gestion_a", "GESTIONNAIRE_EDT"),
        ("gestion_b", "GESTIONNAIRE_EDT"),
        ("rup", "RUP_EDT"),
        ("direction", "DIRECTION_EDT"),
        ("admin", "ADMIN_EDT"),
    ):
        # force_login n'a pas besoin de dériver cinq mots de passe par scénario.
        utilisateur = User.objects.create_user(code)
        utilisateur.groups.add(Group.objects.get(name=role))
        utilisateurs[code] = utilisateur
    formation.responsable = utilisateurs["gestion_a"]
    formation.intitule = "Formation Alpha fictive"
    formation.save(update_fields=["responsable", "intitule"])
    autre_formation = Formation.objects.create(
        type_formation=formation.type_formation,
        intitule="Formation Beta fictive",
        responsable=utilisateurs["gestion_b"],
        date_debut=datetime.date(2099, 1, 1),
        date_fin=datetime.date(2099, 12, 31),
    )
    module_referentiel.titre = "Module RUP fictif"
    module_referentiel.save(update_fields=["titre"])
    module_autre = Module.objects.create(titre="Module autre fictif", specialite=specialite_generale)
    ResponsableUnitePedagogique.objects.create(user=utilisateurs["rup"], module=module_referentiel)
    for f, m in ((formation, module_referentiel), (formation, module_autre), (autre_formation, module_autre)):
        FormationModule.objects.create(formation=f, module=m, volume_horaire=8)
    groupe_a = Groupe.objects.create(formation=formation, nom="Groupe Alpha fictif")
    groupe_b = Groupe.objects.create(formation=autre_formation, nom="Groupe Beta fictif")

    def creer_seance(groupe, module, jour):
        return Seance.objects.create(
            groupe=groupe,
            module=module,
            date=datetime.date(2099, 1, jour),
            heure_debut=datetime.time(8),
            heure_fin=datetime.time(10),
            duree_minutes=120,
            site_nom="Site commun fictif",
            batiment_nom="Bâtiment commun fictif",
            salle_nom="Salle commune fictive",
        )

    seances = {
        "a_rup": creer_seance(groupe_a, module_referentiel, 5),
        "a_autre": creer_seance(groupe_a, module_autre, 12),
        "b": creer_seance(groupe_b, module_autre, 5),
        "b_brouillon": creer_seance(groupe_b, module_autre, 19),
    }
    publications = {nom: publier_seance(seance) for nom, seance in seances.items() if nom != "b_brouillon"}
    for nom in ("a_rup", "a_autre", "b"):
        seance = seances[nom]
        PlanningAuditLog.objects.create(groupe=seance.groupe, seance=seance, action="UPDATE", details={"preuve": nom})
    settings.SYGET_INTEROP_API_TOKEN = "jeton-global-fictif"
    settings.PRESENCES_QR_WEBHOOK_URL = ""
    return {
        "users": utilisateurs,
        "formations": {"a": formation, "b": autre_formation},
        "groupes": {"a": groupe_a, "b": groupe_b},
        "modules": {"rup": module_referentiel, "autre": module_autre},
        "seances": seances,
        "publications": publications,
    }


def _client(perimetres, role):
    client = Client()
    client.force_login(perimetres["users"][role])
    return client


def _etat():
    return tuple(
        list(modele.objects.order_by("pk").values())
        for modele in (Seance, SeancePublicationRegistry, SyncOutboxEvent, InstantaneAttendusSeance, FormationProfilLMD)
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "role,attendus", [("rup", {"a_rup"}), ("gestion_a", {"a_rup", "a_autre"}), ("direction", {"a_rup", "a_autre"})]
)
def test_api_planning_limite_seances_et_detail_au_module(role, attendus, perimetres):
    client = _client(perimetres, role)
    f = perimetres["formations"]["a"]
    response = client.get(reverse("api_formation_seances", args=[f.pk]))
    assert response.status_code == 200
    assert {s["id"] for s in response.json()["seances"]} == {perimetres["seances"][x].pk for x in attendus}
    for nom in ("a_rup", "a_autre"):
        response = client.get(reverse("api_seance_detail", args=[perimetres["seances"][nom].pk]))
        assert response.status_code == (200 if nom in attendus else 404)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "route",
    [
        "export",
        "export_pdf",
        "formation_export",
        "formation_export_pdf",
        "formation_export_pdf_zip",
        "formation_export_zip",
    ],
)
def test_export_complet_direct_refuse_pour_rup(route, perimetres):
    client = _client(perimetres, "rup")
    identifiant = perimetres["formations"]["a"].pk if route.startswith("formation_") else perimetres["groupes"]["a"].pk
    assert client.get(reverse(f"seances:{route}", args=[identifiant])).status_code == 403


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["publier_seance", "publier_groupe", "depublier", "qualification"])
def test_interface_ne_modifie_pas_une_formation_hors_perimetre(operation, perimetres):
    client = _client(perimetres, "gestion_a")
    registre_b, _ = perimetres["publications"]["b"]
    routes = {
        "publier_seance": ("injs_lmd:publier_seance_ui", perimetres["seances"]["b_brouillon"].pk),
        "publier_groupe": ("injs_lmd:publier_groupe_ui", perimetres["groupes"]["b"].pk),
        "depublier": ("injs_lmd:depublier_seance_ui", registre_b.seance_uuid),
        "qualification": ("injs_lmd:formation_qualification_lmd", perimetres["formations"]["b"].pk),
    }
    route, identifiant = routes[operation]
    avant = _etat()
    response = client.post(reverse(route, args=[identifiant]))
    assert response.status_code == 404
    assert _etat() == avant


@pytest.mark.django_db
@pytest.mark.parametrize("base", ["/api/interop", "/injs-lmd/api"])
@pytest.mark.parametrize("operation", ["publier_seance", "publier_groupe", "depublier", "notifier"])
def test_api_interop_ne_modifie_pas_une_formation_hors_perimetre(base, operation, perimetres):
    client = _client(perimetres, "gestion_a")
    registre_b, _ = perimetres["publications"]["b"]
    paths = {
        "publier_seance": f"seances/syget/{perimetres['seances']['b_brouillon'].pk}/publier/",
        "publier_groupe": f"groupes/{perimetres['groupes']['b'].pk}/publier/",
        "depublier": f"seances/{registre_b.seance_uuid}/depublier/",
        "notifier": f"seances/{registre_b.seance_uuid}/notifier-pointage/",
    }
    avant = _etat()
    response = client.post(
        f"{base}/{paths[operation]}",
        data=json.dumps({"etat_pointage": "OUVERTE_EN_COURS", "nb_pointages": 0}),
        content_type="application/json",
    )
    assert response.status_code == 404
    assert _etat() == avant


@pytest.mark.django_db
@pytest.mark.parametrize("base", ["/api/interop", "/injs-lmd/api"])
@pytest.mark.parametrize(
    "role,noms", [("gestion_a", {"a_rup", "a_autre"}), ("rup", {"a_rup"}), ("direction", {"a_rup", "a_autre", "b"})]
)
def test_api_interop_session_lit_uniquement_son_perimetre(base, role, noms, perimetres):
    client = _client(perimetres, role)
    response = client.get(f"{base}/seances/")
    assert response.status_code == 200
    uuids = {str(perimetres["publications"][nom][0].seance_uuid) for nom in noms}
    assert {s["seance_uuid"] for s in response.json()["seances"]} == uuids
    for nom, (registre, _) in perimetres["publications"].items():
        for suffixe in ("", "etudiants-attendus/"):
            response = client.get(f"{base}/seances/{registre.seance_uuid}/{suffixe}")
            assert response.status_code == (200 if nom in noms else 404)


@pytest.mark.django_db
@pytest.mark.parametrize("base", ["/api/interop", "/injs-lmd/api"])
def test_jeton_service_conserve_perimetre_global_meme_avec_session_limitee(base, perimetres):
    client = _client(perimetres, "gestion_a")
    response = client.get(f"{base}/seances/", HTTP_AUTHORIZATION="Bearer jeton-global-fictif")
    assert response.status_code == 200
    assert response.json()["count"] == 3
    event = perimetres["publications"]["b"][1]
    response = client.post(f"{base}/evenements/{event.pk}/acquitter/", HTTP_AUTHORIZATION="Bearer jeton-global-fictif")
    assert response.status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["gestion_a", "rup"])
def test_tableau_interop_et_audit_sessions_ne_revelent_pas_autres_seances(role, perimetres):
    client = _client(perimetres, role)
    attendus = {"a_rup", "a_autre"} if role == "gestion_a" else {"a_rup"}
    response = client.get(reverse("injs_lmd:sync_dashboard"))
    assert response.status_code == 200
    assert {r.seance_id for r in response.context["registres"]} == {perimetres["seances"][n].pk for n in attendus}
    assert response.context["nb_publiees"] == len(attendus)
    audit = client.get(reverse("seances:audit_list"))
    assert audit.status_code == 200
    assert {log.seance_id for log in audit.context["logs"]} == {perimetres["seances"][n].pk for n in attendus}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "role,noms",
    [("gestion_a", {"a_rup", "a_autre"}), ("rup", {"a_rup"}), ("direction", {"a_rup", "a_autre", "b", "b_brouillon"})],
)
def test_rapport_chevauchements_sans_filtre_respecte_perimetre(role, noms, perimetres):
    client = _client(perimetres, role)
    response = client.get(reverse("seances:chevauchements"))
    assert response.status_code == 200
    report = response.context["report"]
    assert sum(r.nb_seances for r in report.formations) == len(noms)
    assert {r.formation_id for r in report.formations} == {perimetres["seances"][n].groupe.formation_id for n in noms}


@pytest.mark.django_db
def test_rapport_chevauchements_selection_hors_perimetre_ne_redevient_pas_global(perimetres):
    client = _client(perimetres, "gestion_a")
    response = client.get(reverse("seances:chevauchements"), {"formation": perimetres["formations"]["b"].pk})
    assert response.status_code == 200
    assert response.context["report"].formations == []


@pytest.mark.django_db
@pytest.mark.parametrize("base", ["/api/interop", "/injs-lmd/api"])
@pytest.mark.parametrize("operation", ["flux", "acquitter", "livrer"])
def test_outbox_globale_ne_peut_pas_etre_manipulee_par_session_limitee(base, operation, perimetres):
    client = _client(perimetres, "gestion_a")
    evenement = perimetres["publications"]["b"][1]
    paths = {"flux": "evenements/", "acquitter": f"evenements/{evenement.pk}/acquitter/", "livrer": "outbox/livrer/"}
    avant = _etat()
    response = (
        client.get(f"{base}/{paths[operation]}") if operation == "flux" else client.post(f"{base}/{paths[operation]}")
    )
    assert response.status_code == 403
    assert _etat() == avant


@pytest.mark.django_db
def test_relance_outbox_ui_globale_refuse_session_limitee(perimetres, monkeypatch):
    from apps.injs_lmd import views

    client = _client(perimetres, "gestion_a")
    appels = []
    monkeypatch.setattr(views, "livrer_evenements_outbox_vers_presences_qr", lambda: appels.append(True))
    avant = _etat()
    assert client.post(reverse("injs_lmd:relancer_outbox_ui")).status_code == 403
    assert appels == [] and _etat() == avant


@pytest.mark.django_db
def test_mutualisation_hors_perimetre_masque_la_photo_et_refuse_les_ecritures(perimetres):
    client = _client(perimetres, "gestion_a")
    seance = perimetres["seances"]["a_rup"]
    registre, _ = perimetres["publications"]["a_rup"]
    registre.groupes_mutualises.add(perimetres["groupes"]["b"])
    avant = _etat()

    response = client.get("/api/interop/seances/")
    assert response.status_code == 200
    assert {s["seance_uuid"] for s in response.json()["seances"]} == {
        str(perimetres["publications"]["a_autre"][0].seance_uuid)
    }
    for suffixe in ("", "etudiants-attendus/"):
        assert client.get(f"/api/interop/seances/{registre.seance_uuid}/{suffixe}").status_code == 404
    dashboard = client.get(reverse("injs_lmd:sync_dashboard"))
    assert registre.pk not in {r.pk for r in dashboard.context["registres"]}

    requetes = [
        ("post", f"/api/interop/seances/syget/{seance.pk}/publier/", {}),
        ("post", f"/api/interop/groupes/{seance.groupe_id}/publier/", {}),
        ("post", f"/api/interop/seances/{registre.seance_uuid}/depublier/", {}),
        (
            "post",
            f"/api/interop/seances/{registre.seance_uuid}/notifier-pointage/",
            {"data": json.dumps({"etat_pointage": "OUVERTE_EN_COURS"}), "content_type": "application/json"},
        ),
        (
            "patch",
            reverse("api_seance_detail", args=[seance.pk]),
            {"data": '{"heure_fin": "11:00"}', "content_type": "application/json"},
        ),
        ("post", reverse("injs_lmd:publier_seance_ui", args=[seance.pk]), {}),
        ("post", reverse("injs_lmd:publier_groupe_ui", args=[seance.groupe_id]), {}),
        ("post", reverse("injs_lmd:depublier_seance_ui", args=[registre.seance_uuid]), {}),
        ("post", reverse("seances:delete", args=[seance.pk]), {}),
        ("post", reverse("seances:preview", args=[seance.groupe_id]), {"data": {"mode": "generate"}}),
        (
            "post",
            reverse("seances:update", args=[seance.pk]),
            {"data": {"module": seance.module_id, "date": "2099-01-05", "heure_debut": "08:00", "heure_fin": "11:00"}},
        ),
    ]
    for methode, path, kwargs in requetes:
        response = getattr(client, methode)(path, **kwargs)
        assert response.status_code == 404, (methode, path, response.status_code)
        assert _etat() == avant
    # Le jeton inter-applicatif conserve son accès global, indépendamment de la session.
    assert (
        client.get(
            f"/api/interop/seances/{registre.seance_uuid}/", HTTP_AUTHORIZATION="Bearer jeton-global-fictif"
        ).status_code
        == 200
    )


@pytest.mark.django_db
def test_photo_cloturee_ne_revele_pas_un_ancien_groupe_hors_perimetre(perimetres):
    from apps.injs_lmd.services.sync_presences import notifier_etat_pointage_depuis_presences_qr

    registre, _ = perimetres["publications"]["a_rup"]
    groupe_etranger = perimetres["groupes"]["b"]
    registre.groupes_mutualises.add(groupe_etranger)
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=0)
    # Le gestionnaire M2M protège la clôture ; simuler ici une ancienne écriture
    # directe hors protocole sur la table de liaison, sans désactiver ce garde-fou.
    SeancePublicationRegistry.groupes_mutualises.through.objects.filter(
        seancepublicationregistry_id=registre.pk, groupe_id=groupe_etranger.pk
    ).delete()
    client = _client(perimetres, "gestion_a")
    for suffixe in ("", "etudiants-attendus/"):
        assert client.get(f"/api/interop/seances/{registre.seance_uuid}/{suffixe}").status_code == 404
    response = client.get("/api/interop/seances/")
    assert response.status_code == 200
    assert str(registre.seance_uuid) not in {s["seance_uuid"] for s in response.json()["seances"]}
    service = client.get(
        f"/api/interop/seances/{registre.seance_uuid}/", HTTP_AUTHORIZATION="Bearer jeton-global-fictif"
    )
    assert service.status_code == 200
    assert groupe_etranger.pk in {g["syget_groupe_id"] for g in service.json()["groupes"]}


@pytest.mark.django_db
def test_photo_cloturee_ancien_module_hors_perimetre_rup_est_masquee(perimetres):
    from apps.injs_lmd.services.sync_presences import notifier_etat_pointage_depuis_presences_qr

    registre, _ = perimetres["publications"]["a_autre"]
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=0)
    module_rup = perimetres["modules"]["rup"]
    # Simuler des données devenues incohérentes sans réécrire la photo historique.
    Seance.objects.filter(pk=registre.seance_id).update(module=module_rup)
    SeancePublicationRegistry.objects.filter(pk=registre.pk).update(module=module_rup)
    client = _client(perimetres, "rup")
    assert client.get(f"/api/interop/seances/{registre.seance_uuid}/").status_code == 404
    assert client.get(f"/api/interop/seances/{registre.seance_uuid}/etudiants-attendus/").status_code == 404
    service = client.get(
        f"/api/interop/seances/{registre.seance_uuid}/", HTTP_AUTHORIZATION="Bearer jeton-global-fictif"
    )
    assert service.status_code == 200
    assert service.json()["contexte_academique"]["module"]["syget_id"] == perimetres["modules"]["autre"].pk


@pytest.mark.django_db
def test_photo_ne_revele_pas_identifiant_de_groupe_parent_hors_perimetre(perimetres):
    from apps.injs_lmd.models import GroupeProfilLMD

    registre, _ = perimetres["publications"]["a_rup"]
    GroupeProfilLMD.objects.create(groupe=perimetres["groupes"]["a"], groupe_parent=perimetres["groupes"]["b"])
    client = _client(perimetres, "gestion_a")
    assert client.get(f"/api/interop/seances/{registre.seance_uuid}/").status_code == 404
    assert client.get(f"/api/interop/seances/{registre.seance_uuid}/etudiants-attendus/").status_code == 404


@pytest.mark.django_db
def test_cumul_gestionnaire_rup_lit_le_module_etranger_sans_modifier_sa_formation(perimetres):
    utilisateur = perimetres["users"]["gestion_a"]
    utilisateur.groups.add(Group.objects.get(name="RUP_EDT"))
    ResponsableUnitePedagogique.objects.create(user=utilisateur, module=perimetres["modules"]["rup"])
    formation_b = perimetres["formations"]["b"]
    groupe_b = perimetres["groupes"]["b"]
    FormationModule.objects.create(formation=formation_b, module=perimetres["modules"]["rup"], volume_horaire=8)
    seance_b_rup = Seance.objects.create(
        groupe=groupe_b,
        module=perimetres["modules"]["rup"],
        date=datetime.date(2099, 1, 26),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    registre, _ = publier_seance(seance_b_rup)
    client = _client(perimetres, "gestion_a")
    response = client.get(reverse("api_formation_seances", args=[formation_b.pk]))
    assert response.status_code == 200
    assert {s["id"] for s in response.json()["seances"]} == {seance_b_rup.pk}
    assert client.get(f"/api/interop/seances/{registre.seance_uuid}/").status_code == 200
    avant = _etat()
    response = client.patch(
        reverse("api_seance_detail", args=[seance_b_rup.pk]),
        data='{"heure_fin": "11:00"}',
        content_type="application/json",
    )
    assert response.status_code == 404
    assert client.post(f"/api/interop/groupes/{groupe_b.pk}/publier/").status_code == 404
    preview = client.get(reverse("seances:preview", args=[groupe_b.pk]))
    assert preview.status_code == 200 and preview.context["perimetre_partiel"]
    assert b"Publier vers Pr" not in preview.content
    assert _etat() == avant


@pytest.mark.django_db
def test_gestionnaire_peut_toujours_publier_sa_propre_seance(perimetres):
    client = _client(perimetres, "gestion_a")
    groupe = perimetres["groupes"]["a"]
    module = perimetres["modules"]["rup"]
    seance = Seance.objects.create(
        groupe=groupe,
        module=module,
        date=datetime.date(2099, 1, 26),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    response = client.post(f"/api/interop/seances/syget/{seance.pk}/publier/")
    assert response.status_code == 200
    registre = SeancePublicationRegistry.objects.get(seance=seance)
    assert registre.statut == "PUBLIEE" and registre.published_by == perimetres["users"]["gestion_a"]
    assert client.get(f"/api/interop/seances/{registre.seance_uuid}/").status_code == 200
    assert client.post(f"/api/interop/seances/{registre.seance_uuid}/depublier/").status_code == 200


@pytest.mark.django_db
def test_gestionnaire_peut_publier_et_rejouer_le_lot_de_son_groupe(perimetres):
    groupe = perimetres["groupes"]["a"]
    nouvelle = Seance.objects.create(
        groupe=groupe,
        module=perimetres["modules"]["rup"],
        date=datetime.date(2099, 1, 26),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    client = _client(perimetres, "gestion_a")
    url = f"/api/interop/groupes/{groupe.pk}/publier/"
    premier = client.post(url)
    assert premier.status_code == 200
    assert premier.json()["nb_evenements"] == 3
    registre = SeancePublicationRegistry.objects.get(seance=nouvelle)
    assert registre.statut == "PUBLIEE"
    etat_apres = _etat()
    second = client.post(url)
    assert second.status_code == 200
    assert second.json() == premier.json()
    assert _etat() == etat_apres


@pytest.mark.django_db
def test_refus_du_controle_apres_verrouillage_annule_tout_le_lot(perimetres):
    from django.http import Http404

    from apps.injs_lmd.services.sync_presences import publier_planning_groupe

    groupe = perimetres["groupes"]["a"]
    nouvelle = Seance.objects.create(
        groupe=groupe,
        module=perimetres["modules"]["rup"],
        date=datetime.date(2099, 1, 26),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    avant = _etat()

    def refuser(ids):
        assert set(ids) == {perimetres["seances"]["a_rup"].pk, perimetres["seances"]["a_autre"].pk, nouvelle.pk}
        raise Http404

    with pytest.raises(Http404):
        publier_planning_groupe(groupe, verifier_acces=refuser)
    assert _etat() == avant


@pytest.mark.django_db
@pytest.mark.parametrize("anomalie", ["photo_corrompue", "quarantaine"])
def test_erreur_de_lecture_ne_revele_pas_identifiant_historique_non_verifie(perimetres, anomalie):
    from django.utils import timezone

    from apps.injs_lmd.services.sync_presences import notifier_etat_pointage_depuis_presences_qr

    registre, _ = perimetres["publications"]["a_rup"]
    groupe_etranger = perimetres["groupes"]["b"]
    registre.groupes_mutualises.add(groupe_etranger)
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
    # Les données anormales sont fictives et créées hors protocole : le garde
    # normal du gestionnaire M2M ne permet pas d'altérer une clôture.
    SeancePublicationRegistry.groupes_mutualises.through.objects.filter(
        seancepublicationregistry_id=registre.pk, groupe_id=groupe_etranger.pk
    ).delete()
    if anomalie == "photo_corrompue":
        cloture = registre.evenements_sync.get(event_type="SEANCE_CLOTUREE")
        cloture.payload["programmation"] = {}
        cloture.save(update_fields=["payload"])
    else:
        SeancePublicationRegistry.objects.filter(pk=registre.pk).update(quarantaine_pointage_at=timezone.now())

    client = _client(perimetres, "gestion_a")
    identifiant = str(registre.seance_uuid)
    for suffixe in ("", "etudiants-attendus/"):
        response = client.get(f"/api/interop/seances/{identifiant}/{suffixe}")
        assert response.status_code == 404
        assert identifiant not in response.content.decode()
        globale = client.get(
            f"/api/interop/seances/{identifiant}/{suffixe}",
            HTTP_AUTHORIZATION="Bearer jeton-global-fictif",
        )
        assert globale.status_code == 409 and globale.json()["seance_uuid"] == identifiant
    response = client.get("/api/interop/seances/")
    assert response.status_code == 409
    assert response.json() == {"detail": "Lecture interop impossible ; vérification nécessaire."}
    globale = client.get("/api/interop/seances/", HTTP_AUTHORIZATION="Bearer jeton-global-fictif")
    assert globale.status_code == 409 and globale.json()["seance_uuid"] == identifiant


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["publier_seance", "publier_groupe", "depublier", "notifier"])
def test_jeton_global_peut_muter_une_formation_etrangere_malgre_session_limitee(perimetres, operation):
    client = _client(perimetres, "gestion_a")
    registre, _ = perimetres["publications"]["b"]
    paths = {
        "publier_seance": f"seances/syget/{perimetres['seances']['b_brouillon'].pk}/publier/",
        "publier_groupe": f"groupes/{perimetres['groupes']['b'].pk}/publier/",
        "depublier": f"seances/{registre.seance_uuid}/depublier/",
        "notifier": f"seances/{registre.seance_uuid}/notifier-pointage/",
    }
    response = client.post(
        f"/api/interop/{paths[operation]}",
        data=json.dumps({"etat_pointage": "OUVERTE_EN_COURS", "nb_pointages": 0}),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer jeton-global-fictif",
    )
    assert response.status_code == 200, response.content


@pytest.mark.django_db
def test_module_a_supprimer_doit_appartenir_a_la_formation_de_l_url(perimetres):
    formation_a = perimetres["formations"]["a"]
    formation_b = perimetres["formations"]["b"]
    module_etranger = FormationModule.objects.get(formation=formation_b, module=perimetres["modules"]["autre"])
    client = _client(perimetres, "gestion_a")
    response = client.post(reverse("formations:module_delete", args=[formation_a.pk, module_etranger.pk]))
    assert response.status_code == 404
    assert FormationModule.objects.filter(pk=module_etranger.pk, formation=formation_b).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("cible", ["etrangere", "autorisee"])
def test_creation_groupes_homologues_exige_acces_aux_deux_formations(perimetres, cible):
    formations = perimetres["formations"]
    formation_cible, source = (
        (formations["b"], formations["a"]) if cible == "etrangere" else (formations["a"], formations["b"])
    )
    client = _client(perimetres, "gestion_a")
    groupes_avant = list(Groupe.objects.order_by("pk").values())
    response = client.post(
        reverse("groupes:assurer_homologues", args=[formation_cible.pk]), {"source_formation": source.pk}
    )
    assert response.status_code == 404
    assert list(Groupe.objects.order_by("pk").values()) == groupes_avant


@pytest.mark.django_db
@pytest.mark.parametrize("methode", ["get", "post"])
def test_membres_ne_consultent_pas_une_source_etrangere(perimetres, methode):
    from apps.auditeurs.models import Auditeur
    from apps.groupes.models import GroupeAuditeur

    auditeur = Auditeur.objects.create(nom="Nom étranger fictif", prenom="Secret", matricule="SRC-ETRANGER")
    GroupeAuditeur.objects.create(groupe=perimetres["groupes"]["b"], auditeur=auditeur)
    client = _client(perimetres, "gestion_a")
    url = reverse("groupes:membre_add", args=[perimetres["groupes"]["a"].pk])
    data = {"source_formation": perimetres["formations"]["b"].pk, "auditeur_ids": [auditeur.pk]}
    avant = list(GroupeAuditeur.objects.order_by("pk").values())
    response = getattr(client, methode)(url, data)
    assert response.status_code == 404
    assert b"Nom \xc3\xa9tranger fictif" not in response.content
    assert list(GroupeAuditeur.objects.order_by("pk").values()) == avant


@pytest.mark.django_db
def test_copie_inscriptions_refuse_source_etrangere_avant_toute_ecriture(perimetres):
    from apps.auditeurs.models import Auditeur
    from apps.formations.models import Inscription
    from apps.groupes.models import GroupeAuditeur

    auditeur = Auditeur.objects.create(nom="Source fictive", prenom="Secret", matricule="INS-ETRANGER")
    GroupeAuditeur.objects.create(groupe=perimetres["groupes"]["b"], auditeur=auditeur)
    client = _client(perimetres, "gestion_a")
    cible = perimetres["formations"]["a"]
    avant = (list(Inscription.objects.order_by("pk").values()), list(Groupe.objects.order_by("pk").values()))
    response = client.post(
        reverse("formations:inscription_copier", args=[cible.pk]),
        {"source_formation": perimetres["formations"]["b"].pk, "auditeur_ids": [auditeur.pk]},
    )
    assert response.status_code == 404
    assert (list(Inscription.objects.order_by("pk").values()), list(Groupe.objects.order_by("pk").values())) == avant


@pytest.mark.django_db
@pytest.mark.parametrize(
    "codename,url_name,donnees",
    [
        ("add_groupe", "groupes:create", {"nom": "Groupe RUP interdit", "max_auditeurs": 20}),
        ("change_groupe", "groupes:normaliser_noms", {}),
        ("change_seance", "groupes:regenerer_planning", {}),
    ],
)
def test_rup_ne_mute_pas_toute_la_formation_meme_avec_la_permission(perimetres, codename, url_name, donnees):
    from django.contrib.auth.models import Permission

    from apps.seances.models import Seance

    rup = perimetres["users"]["rup"]
    rup.user_permissions.add(Permission.objects.get(codename=codename))
    formation = perimetres["formations"]["a"]
    groupes_avant = list(Groupe.objects.order_by("pk").values())
    seances_avant = list(Seance.objects.order_by("pk").values("pk", "date", "heure_debut"))
    client = _client(perimetres, "rup")
    response = client.post(reverse(url_name, args=[formation.pk]), donnees)
    assert response.status_code == 403
    assert list(Groupe.objects.order_by("pk").values()) == groupes_avant
    assert list(Seance.objects.order_by("pk").values("pk", "date", "heure_debut")) == seances_avant


@pytest.mark.django_db
def test_rup_ne_modifie_pas_les_parametres_de_planification_de_la_formation(perimetres):
    from django.contrib.auth.models import Permission

    rup = perimetres["users"]["rup"]
    rup.user_permissions.add(Permission.objects.get(codename="change_parametregeneral"))
    formation = perimetres["formations"]["a"]
    client = _client(perimetres, "rup")
    response = client.post(
        reverse("parametrage:parametres_formation_update"),
        {"formation_id": formation.pk, "jours_semaine": ["0", "1"]},
    )
    assert response.status_code == 403
