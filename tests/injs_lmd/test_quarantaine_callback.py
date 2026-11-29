"""Quarantaine locale des callbacks contradictoires, sur données fictives."""

import datetime
import json
from io import StringIO

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import transaction
from django.db.models.deletion import ProtectedError
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.groupes.models import Groupe
from apps.injs_lmd.models import (
    InstantaneAttendusSeance,
    NotificationPointageEnQuarantaine,
    SeancePublicationRegistry,
    SyncOutboxEvent,
)
from apps.injs_lmd.services.sync_presences import (
    CallbackEnQuarantaine,
    LectureInteropConflit,
    SeanceVerrouilleeError,
    annuler_ou_supprimer_seance,
    construire_payload_synchronisation,
    depublier_seance,
    enregistrer_modification_seance,
    notifier_etat_pointage_depuis_presences_qr,
    preparer_regeneration_groupe,
    publier_seance,
    resoudre_auditeurs_attendus,
    synchroniser_snapshot_registre,
    verifier_seance_modifiable,
)
from apps.seances.models import Seance


@pytest.fixture
def brouillon(formation, module_referentiel):
    groupe = Groupe.objects.create(formation=formation, nom="QUARANTAINE-GROUPE-FICTIF")
    seance = Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        date=datetime.date(2099, 1, 5),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    return seance, synchroniser_snapshot_registre(seance)


@pytest.fixture
def acces(settings):
    settings.SYGET_INTEROP_API_TOKEN = "jeton-quarantaine-fictif"
    return {"HTTP_AUTHORIZATION": "Bearer jeton-quarantaine-fictif"}


def _poster(client, registre, payload, acces):
    return client.post(
        f"/api/interop/seances/{registre.seance_uuid}/notifier-pointage/",
        data=json.dumps(payload),
        content_type="application/json",
        **acces,
    )


def _valeurs_hors_quarantaine(registre):
    valeurs = SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get()
    valeurs.pop("quarantaine_pointage_at")
    valeurs.pop("updated_at")
    return valeurs


@pytest.mark.django_db
@pytest.mark.parametrize(
    "etat,nombre", [("AUCUN", 0), ("AUCUN", 1), ("OUVERTE_EN_COURS", 0), ("DEJA_POINTEE", 3), ("CLOTUREE", 0)]
)
def test_signal_sur_brouillon_meme_vide_est_en_quarantaine(brouillon, client, acces, etat, nombre):
    seance, registre = brouillon
    avant = _valeurs_hors_quarantaine(registre)
    response = _poster(client, registre, {"etat_pointage": etat, "nb_pointages": nombre}, acces)
    assert response.status_code == 409
    assert response.json()["mise_en_quarantaine"] is True and response.json()["resume_enregistre"] is True
    registre.refresh_from_db()
    assert registre.est_verrouillee_par_pointage and registre.quarantaine_pointage_at is not None
    assert _valeurs_hors_quarantaine(registre) == avant
    assert Seance.objects.filter(pk=seance.pk).exists()
    assert not registre.evenements_sync.exists() and not registre.instantanes_attendus.exists()
    signal = registre.notifications_pointage_quarantaine.get()
    assert (signal.etat_pointage, signal.nb_pointages, signal.motif) == (etat, nombre, "REGISTRE_JAMAIS_PUBLIE")
    assert signal.recu_at is not None


@pytest.mark.django_db
@pytest.mark.parametrize(
    "trace",
    [
        "payload",
        "payload_malforme",
        "evenement",
        "evenement_cloture",
        "photo_publication",
        "photo_debut",
        "photo_cloture",
        "origine",
        "reprogrammation",
        "statut",
        "etat",
        "compteur",
        "version",
        "metadonnees",
        "motif",
    ],
)
def test_brouillon_avec_traces_ne_perd_aucune_donnee_preexistante(brouillon, client, acces, trace):
    _, registre = brouillon
    if trace in {"payload", "payload_malforme"}:
        registre.dernier_payload = {"ancien": ["fictif"]} if trace == "payload" else ["ancien", "fictif"]
        registre.save(update_fields=["dernier_payload"])
    elif trace in {"evenement", "evenement_cloture"}:
        SyncOutboxEvent.objects.create(
            registre=registre,
            event_type="SEANCE_CLOTUREE" if trace == "evenement_cloture" else "SEANCE_PUBLIEE",
            seance_version=1,
            idempotency_key="trace-quarantaine-fictive",
            payload={"ne_pas_ecraser": ["fictif"]},
        )
    elif trace.startswith("photo_"):
        motif = {"photo_publication": "PUBLICATION", "photo_debut": "DEBUT_POINTAGE", "photo_cloture": "CLOTURE"}[trace]
        InstantaneAttendusSeance.objects.create(
            registre=registre, version_seance=1, motif=motif, effectif=0, attendus_json=[]
        )
    elif trace == "origine":
        registre.seance_origine = SeancePublicationRegistry.objects.create(formation=registre.formation)
        registre.save(update_fields=["seance_origine"])
    elif trace == "reprogrammation":
        SeancePublicationRegistry.objects.create(formation=registre.formation, seance_origine=registre)
    else:
        champ, valeur = {
            "statut": ("statut", "CLOTUREE"),
            "etat": ("etat_pointage", "NON_RECONNU"),
            "compteur": ("nb_pointages_signales", 4),
            "version": ("version", 7),
            "metadonnees": ("published_at", datetime.datetime(2099, 1, 1, tzinfo=datetime.timezone.utc)),
            "motif": ("motif_annulation", "ancien motif fictif"),
        }[trace]
        setattr(registre, champ, valeur)
        registre.save(update_fields=[champ])

    avant = _valeurs_hors_quarantaine(registre)
    photos = list(registre.instantanes_attendus.order_by("pk").values())
    evenements = list(registre.evenements_sync.order_by("pk").values())
    reprogrammations = list(registre.reprogrammations.order_by("pk").values())
    response = _poster(client, registre, {"etat_pointage": "CLOTUREE", "nb_pointages": 2}, acces)
    assert response.status_code == 409 and response.json()["resume_enregistre"] is True
    registre.refresh_from_db()
    assert registre.est_verrouillee_par_pointage
    assert _valeurs_hors_quarantaine(registre) == avant
    assert list(registre.instantanes_attendus.order_by("pk").values()) == photos
    assert list(registre.evenements_sync.order_by("pk").values()) == evenements
    assert list(registre.reprogrammations.order_by("pk").values()) == reprogrammations
    assert registre.notifications_pointage_quarantaine.count() == 1


@pytest.mark.django_db
def test_rejeux_dedupliques_et_signaux_distincts_conserves_sans_modifier_letat(brouillon, client, acces):
    _, registre = brouillon
    avant = _valeurs_hors_quarantaine(registre)
    url_payload = {"etat_pointage": "OUVERTE_EN_COURS", "nb_pointages": 0}
    assert _poster(client, registre, url_payload, acces).status_code == 409
    registre.refresh_from_db()
    date_quarantaine, date_modification = registre.quarantaine_pointage_at, registre.updated_at
    premier = registre.notifications_pointage_quarantaine.get()
    for payload in [url_payload, {"etat_pointage": "OUVERTE_EN_COURS", "nb_pointages": "0"}, url_payload]:
        assert _poster(client, registre, payload, acces).status_code == 409
    registre.refresh_from_db()
    premier.refresh_from_db()
    assert (registre.quarantaine_pointage_at, registre.updated_at) == (date_quarantaine, date_modification)
    assert registre.notifications_pointage_quarantaine.count() == 1
    assert premier.motif == "REGISTRE_JAMAIS_PUBLIE"

    for payload in [
        {"etat_pointage": "DEJA_POINTEE", "nb_pointages": 2},
        {"etat_pointage": "CLOTUREE", "nb_pointages": 2},
        {"etat_pointage": "AUCUN", "nb_pointages": 0},
        {"etat_pointage": "CLOTUREE", "nb_pointages": 2},
    ]:
        assert _poster(client, registre, payload, acces).status_code == 409
    assert _valeurs_hors_quarantaine(registre) == avant
    assert list(
        registre.notifications_pointage_quarantaine.order_by("pk").values_list("etat_pointage", "nb_pointages")
    ) == [("OUVERTE_EN_COURS", 0), ("DEJA_POINTEE", 2), ("CLOTUREE", 2), ("AUCUN", 0)]


@pytest.mark.django_db
@pytest.mark.parametrize("payload", [{"etat_pointage": "INVALIDE"}, {"etat_pointage": "CLOTUREE", "nb_pointages": -1}])
def test_signal_invalide_ou_non_autorise_ne_met_pas_en_quarantaine(brouillon, client, acces, payload):
    _, registre = brouillon
    avant = _valeurs_hors_quarantaine(registre)
    assert _poster(client, registre, {"etat_pointage": "CLOTUREE"}, {}).status_code == 401
    assert _poster(client, registre, payload, acces).status_code == 400
    registre.refresh_from_db()
    assert not registre.est_verrouillee_par_pointage and registre.quarantaine_pointage_at is None
    assert _valeurs_hors_quarantaine(registre) == avant
    assert not registre.notifications_pointage_quarantaine.exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "operation", ["verifier", "modifier", "supprimer", "depublier", "synchroniser", "publier", "regenerer"]
)
def test_quarantaine_bloque_les_services_de_cycle_de_vie(brouillon, operation):
    seance, registre = brouillon
    resultat = notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
    assert isinstance(resultat, CallbackEnQuarantaine)
    with pytest.raises((SeanceVerrouilleeError, LectureInteropConflit)), transaction.atomic():
        if operation == "verifier":
            verifier_seance_modifiable(registre, confirmer_seance_proche=True)
        elif operation == "modifier":
            enregistrer_modification_seance(seance)
        elif operation == "supprimer":
            annuler_ou_supprimer_seance(seance)
        elif operation == "depublier":
            depublier_seance(registre)
        elif operation == "synchroniser":
            synchroniser_snapshot_registre(seance)
        elif operation == "publier":
            publier_seance(seance)
        else:
            preparer_regeneration_groupe(seance.groupe_id)
    registre.refresh_from_db()
    assert registre.est_verrouillee_par_pointage and registre.seance_id == seance.pk
    assert not registre.instantanes_attendus.exists() and not registre.evenements_sync.exists()
    assert registre.notifications_pointage_quarantaine.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    "operation", ["ajout", "retrait", "clear", "ajout_inverse", "retrait_inverse", "clear_inverse"]
)
def test_quarantaine_bloque_mutualisation_directe_et_inverse(brouillon, operation):
    _, registre = brouillon
    groupe = Groupe.objects.create(formation=registre.formation, nom="QUARANTAINE-MUTUALISE-FICTIF")
    registre.groupes_mutualises.add(groupe)
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="OUVERTE_EN_COURS")
    with pytest.raises(ValidationError), transaction.atomic():
        if operation == "ajout":
            autre = Groupe.objects.create(formation=registre.formation, nom="QUARANTAINE-AUTRE-FICTIF")
            registre.groupes_mutualises.add(autre)
        elif operation == "retrait":
            registre.groupes_mutualises.remove(groupe)
        elif operation == "clear":
            registre.groupes_mutualises.clear()
        elif operation == "ajout_inverse":
            autre = Groupe.objects.create(formation=registre.formation, nom="QUARANTAINE-AUTRE-FICTIF")
            autre.registres_seances_mutualisees.add(registre)
        elif operation == "retrait_inverse":
            groupe.registres_seances_mutualisees.remove(registre)
        else:
            groupe.registres_seances_mutualisees.clear()
    assert list(registre.groupes_mutualises.values_list("pk", flat=True)) == [groupe.pk]


@pytest.mark.django_db
def test_quarantaine_bloque_patch_publications_lectures_et_est_visible(brouillon, client, admin_client, acces):
    seance, registre = brouillon
    assert _poster(client, registre, {"etat_pointage": "CLOTUREE"}, acces).status_code == 409
    patch = admin_client.patch(
        reverse("api_seance_detail", kwargs={"pk": seance.pk}),
        data=json.dumps({"heure_fin": "11:00"}),
        content_type="application/json",
    )
    assert patch.status_code == 409
    for url in [
        f"/api/interop/seances/syget/{seance.pk}/publier/",
        f"/api/interop/groupes/{seance.groupe_id}/publier/",
    ]:
        assert client.post(url, **acces).status_code == 409
    base = f"/api/interop/seances/{registre.seance_uuid}/"
    for url in [base, base + "etudiants-attendus/", "/api/interop/seances/?statut=BROUILLON"]:
        response = client.get(url, **acces)
        assert response.status_code == 409 and response.json()["seance_uuid"] == str(registre.seance_uuid)
    # La liste normale exclut les brouillons, même en quarantaine : l'audit et
    # le tableau de bord sont nécessaires pour les retrouver.
    assert client.get("/api/interop/seances/", **acces).json()["count"] == 0
    registre.refresh_from_db()
    with pytest.raises(LectureInteropConflit):
        resoudre_auditeurs_attendus(registre)
    with pytest.raises(LectureInteropConflit):
        construire_payload_synchronisation(registre, event_type="SNAPSHOT")
    dashboard = admin_client.get(reverse("injs_lmd:sync_dashboard"))
    assert dashboard.status_code == 200
    assert dashboard.context["nb_quarantaines"] == dashboard.context["nb_verrouillees"] == 1
    assert "Quarantaine — vérification nécessaire" in dashboard.content.decode()
    seance.refresh_from_db()
    assert seance.heure_fin == datetime.time(10)


@pytest.mark.django_db
def test_le_verrou_reste_prioritaire_meme_si_le_drapeau_de_publication_change_hors_protocole(brouillon):
    seance, registre = brouillon
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
    SeancePublicationRegistry.objects.filter(pk=registre.pk).update(
        est_publiee_au_moins_une_fois=True, statut="PUBLIEE"
    )
    second = notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="DEJA_POINTEE")
    assert isinstance(second, CallbackEnQuarantaine)
    registre.refresh_from_db()
    assert registre.est_verrouillee_par_pointage and registre.etat_pointage == "AUCUN"
    assert registre.notifications_pointage_quarantaine.count() == 2
    with pytest.raises(LectureInteropConflit):
        publier_seance(seance)


@pytest.mark.django_db
def test_echec_ecriture_notification_annule_aussi_le_verrou(brouillon, monkeypatch):
    _, registre = brouillon
    registre.dernier_payload = {"conserve": "fictif"}
    registre.save(update_fields=["dernier_payload"])
    avant = _valeurs_hors_quarantaine(registre)

    def panne(*_args, **_kwargs):
        raise RuntimeError("panne d'écriture fictive")

    monkeypatch.setattr(NotificationPointageEnQuarantaine.objects, "get_or_create", panne)
    with pytest.raises(RuntimeError, match="panne d'écriture fictive"):
        notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
    registre.refresh_from_db()
    assert registre.quarantaine_pointage_at is None and not registre.est_verrouillee_par_pointage
    assert _valeurs_hors_quarantaine(registre) == avant
    assert not registre.notifications_pointage_quarantaine.exists()


@pytest.mark.django_db
def test_rollback_exterieur_annule_trace_et_protection_ensemble(brouillon):
    _, registre = brouillon
    with pytest.raises(RuntimeError, match="rollback fictif"):
        with transaction.atomic():
            resultat = notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
            assert isinstance(resultat, CallbackEnQuarantaine)
            assert SeancePublicationRegistry.objects.get(pk=registre.pk).est_verrouillee_par_pointage
            assert registre.notifications_pointage_quarantaine.count() == 1
            raise RuntimeError("rollback fictif")
    registre.refresh_from_db()
    assert registre.quarantaine_pointage_at is None and not registre.est_verrouillee_par_pointage
    assert not registre.notifications_pointage_quarantaine.exists()


@pytest.mark.django_db
def test_audit_et_admin_conservent_la_trace_et_la_protection(brouillon, admin_client):
    from django.db import connection

    _, registre = brouillon
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
    notification = registre.notifications_pointage_quarantaine.get()
    avant = list(NotificationPointageEnQuarantaine.objects.values())
    sortie = StringIO()
    with CaptureQueriesContext(connection) as requetes, pytest.raises(CommandError, match="incohérences interop"):
        call_command("auditer_historiques_interop", stdout=sortie)
    assert "CALLBACK_POINTAGE_EN_QUARANTAINE" in sortie.getvalue()
    assert not any(q["sql"].lstrip().upper().startswith(("INSERT ", "UPDATE ", "DELETE ")) for q in requetes)
    assert list(NotificationPointageEnQuarantaine.objects.values()) == avant
    with pytest.raises(ProtectedError), transaction.atomic():
        registre.delete()
    for nom, pk in [("notificationpointageenquarantaine", notification.pk), ("seancepublicationregistry", registre.pk)]:
        url = reverse(f"admin:injs_lmd_{nom}_change", args=[pk])
        response = admin_client.get(url)
        assert response.status_code == 200 and not response.context["has_change_permission"]
        assert admin_client.post(url, {"_save": "Enregistrer"}).status_code == 403


@pytest.mark.django_db
@pytest.mark.parametrize(
    "anomalie", ["etat", "statut", "photo_debut", "photo_cloture", "evenement_cloture", "debut_manquant"]
)
def test_signal_sur_historique_publie_incoherent_est_protege_sans_ecrasement(brouillon, client, acces, anomalie):
    seance, _ = brouillon
    registre = SeancePublicationRegistry.objects.get(seance=seance)
    # Construire une publication réelle pour avoir une trace et un payload cohérents.
    registre, _ = publier_seance(seance)
    if anomalie == "etat":
        SeancePublicationRegistry.objects.filter(pk=registre.pk).update(etat_pointage="INCONNU")
    elif anomalie == "statut":
        SeancePublicationRegistry.objects.filter(pk=registre.pk).update(statut="INCONNU")
    elif anomalie in {"photo_debut", "photo_cloture"}:
        InstantaneAttendusSeance.objects.create(
            registre=registre,
            version_seance=registre.version,
            motif="DEBUT_POINTAGE" if anomalie == "photo_debut" else "CLOTURE",
            effectif=0,
            attendus_json=[],
        )
    elif anomalie == "evenement_cloture":
        SyncOutboxEvent.objects.create(
            registre=registre,
            event_type="SEANCE_CLOTUREE",
            seance_version=2,
            idempotency_key="cloture-orpheline-fictive",
            payload={"ancien": "fictif"},
        )
    else:
        notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="OUVERTE_EN_COURS")
        registre.instantanes_attendus.get(motif="DEBUT_POINTAGE").delete()
    registre.refresh_from_db()
    avant = _valeurs_hors_quarantaine(registre)
    photos = list(registre.instantanes_attendus.order_by("pk").values())
    evenements = list(registre.evenements_sync.order_by("pk").values())
    response = _poster(client, registre, {"etat_pointage": "CLOTUREE", "nb_pointages": 5}, acces)
    assert response.status_code == 409 and response.json()["resume_enregistre"] is True
    registre.refresh_from_db()
    assert registre.est_verrouillee_par_pointage
    assert _valeurs_hors_quarantaine(registre) == avant
    assert list(registre.instantanes_attendus.order_by("pk").values()) == photos
    assert list(registre.evenements_sync.order_by("pk").values()) == evenements
    assert registre.notifications_pointage_quarantaine.count() == 1
    for url in [
        f"/api/interop/seances/{registre.seance_uuid}/",
        f"/api/interop/seances/{registre.seance_uuid}/etudiants-attendus/",
        "/api/interop/seances/?statut=TOUS",
    ]:
        response = client.get(url, **acces)
        assert response.status_code == 409


@pytest.mark.django_db
def test_echec_nouveau_signal_nefface_pas_une_quarantaine_deja_commise(brouillon, monkeypatch):
    _, registre = brouillon
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="OUVERTE_EN_COURS")
    registre.refresh_from_db()
    date_initiale = registre.quarantaine_pointage_at
    ancienne = list(registre.notifications_pointage_quarantaine.values())

    def panne(*_args, **_kwargs):
        raise RuntimeError("panne d'écriture fictive")

    monkeypatch.setattr(NotificationPointageEnQuarantaine.objects, "get_or_create", panne)
    with pytest.raises(RuntimeError, match="panne d'écriture fictive"):
        notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=2)
    registre.refresh_from_db()
    assert registre.quarantaine_pointage_at == date_initiale and registre.est_verrouillee_par_pointage
    assert list(registre.notifications_pointage_quarantaine.values()) == ancienne


@pytest.mark.django_db
@pytest.mark.parametrize(
    "corruption,code",
    [("sans_signal", "QUARANTAINE_SANS_NOTIFICATION"), ("sans_verrou", "NOTIFICATION_QUARANTAINE_SANS_VERROU")],
)
def test_audit_repere_les_traces_de_quarantaine_incoherentes_sans_reparer(brouillon, corruption, code):
    _, registre = brouillon
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
    if corruption == "sans_signal":
        registre.notifications_pointage_quarantaine.all().delete()
    else:
        SeancePublicationRegistry.objects.filter(pk=registre.pk).update(quarantaine_pointage_at=None)
    avant = (list(SeancePublicationRegistry.objects.values()), list(NotificationPointageEnQuarantaine.objects.values()))
    sortie = StringIO()
    with pytest.raises(CommandError, match="incohérences interop"):
        call_command("auditer_historiques_interop", stdout=sortie)
    assert code in sortie.getvalue()
    assert avant == (
        list(SeancePublicationRegistry.objects.values()),
        list(NotificationPointageEnQuarantaine.objects.values()),
    )


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_outbox_preexistante_est_suspendue_par_la_quarantaine(brouillon, client, acces, settings):
    """Un ancien événement ne doit être ni fourni, ni envoyé, ni modifié."""
    from apps.injs_lmd.services.sync_presences import livrer_evenements_outbox_vers_presences_qr

    _, registre = brouillon
    evenement = SyncOutboxEvent.objects.create(
        registre=registre,
        event_type="SEANCE_PUBLIEE",
        seance_version=1,
        idempotency_key="outbox-quarantaine-fictive",
        payload={"ancien": "fictif"},
    )
    assert _poster(client, registre, {"etat_pointage": "CLOTUREE"}, acces).status_code == 409
    response = client.get("/api/interop/evenements/", **acces)
    assert response.status_code == 409
    assert response.json()["barriere_quarantaine"]["evenement_id"] == evenement.pk
    assert "evenements" not in response.json()
    settings.PRESENCES_QR_WEBHOOK_SECRET = "secret-quarantaine-fictif"
    transmissions = []

    def transport(_url, corps, _entetes):
        transmissions.append(json.loads(corps))
        return 202, ""

    bilan = livrer_evenements_outbox_vers_presences_qr(
        webhook_url="https://example.invalid/webhook", transport=transport
    )
    assert bilan["processed"] == bilan["delivered"] == 0 and transmissions == []
    assert bilan["suspendue_par_quarantaine"] and bilan["barriere_quarantaine"]["evenement_id"] == evenement.pk
    evenement.refresh_from_db()
    assert evenement.statut_livraison == "PENDING" and evenement.payload == {"ancien": "fictif"}
    assert evenement.tentatives == 0 and not evenement.consomme_par_pull


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_migration_quarantaine_preserve_registre_evenement_et_photographie_preexistants(brouillon):
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    _, registre = brouillon
    registre.dernier_payload = {"avant_migration": "fictif"}
    registre.save(update_fields=["dernier_payload"])
    evenement = SyncOutboxEvent.objects.create(
        registre=registre,
        event_type="SEANCE_PUBLIEE",
        seance_version=1,
        idempotency_key="migration-quarantaine-fictive",
        payload={"evenement": "fictif"},
    )
    photo = InstantaneAttendusSeance.objects.create(
        registre=registre, version_seance=1, motif="PUBLICATION", effectif=0, attendus_json=[]
    )
    try:
        MigrationExecutor(connection).migrate([("injs_lmd", "0003_proteger_parents_registre")])
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        registre.refresh_from_db()
        evenement.refresh_from_db()
        photo.refresh_from_db()
        assert registre.dernier_payload == {"avant_migration": "fictif"} and registre.quarantaine_pointage_at is None
        assert evenement.payload == {"evenement": "fictif"} and photo.attendus_json == []
        assert not registre.notifications_pointage_quarantaine.exists()
        resultat = notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
        assert isinstance(resultat, CallbackEnQuarantaine)
        registre.refresh_from_db()
        assert registre.dernier_payload == {"avant_migration": "fictif"} and registre.est_verrouillee_par_pointage
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["synchroniser", "publier", "regenerer", "callback"])
def test_brouillon_deja_publie_est_traite_comme_contradictoire(brouillon, client, acces, operation):
    seance, registre = brouillon
    SeancePublicationRegistry.objects.filter(pk=registre.pk).update(
        est_publiee_au_moins_une_fois=True, dernier_payload={"trace": "fictive"}
    )
    evenement = SyncOutboxEvent.objects.create(
        registre=registre,
        event_type="SEANCE_PUBLIEE",
        seance_version=1,
        idempotency_key="brouillon-deja-publie-fictif",
        payload={"ancien": "fictif"},
    )
    avant = _valeurs_hors_quarantaine(registre)
    if operation == "callback":
        reponse = _poster(client, registre, {"etat_pointage": "CLOTUREE"}, acces)
        assert reponse.status_code == 409 and reponse.json()["resume_enregistre"] is True
        assert registre.notifications_pointage_quarantaine.get().motif == "BROUILLON_DEJA_PUBLIE"
    else:
        with pytest.raises(LectureInteropConflit), transaction.atomic():
            if operation == "synchroniser":
                synchroniser_snapshot_registre(seance)
            elif operation == "publier":
                publier_seance(seance)
            else:
                preparer_regeneration_groupe(seance.groupe_id)
    assert _valeurs_hors_quarantaine(registre) == avant
    evenement.refresh_from_db()
    assert evenement.payload == {"ancien": "fictif"}
    sortie = StringIO()
    with pytest.raises(CommandError, match="incohérences interop"):
        call_command("auditer_historiques_interop", stdout=sortie)
    assert "BROUILLON_DEJA_PUBLIE" in sortie.getvalue()


@pytest.fixture
def notification_sans_horodatage(brouillon, request):
    """Simule une donnée contradictoire ; un callback normal écrit les deux atomiquement."""
    seance, registre = brouillon
    if getattr(request, "param", "brouillon") == "publiee":
        registre, _ = publier_seance(seance)
    notification = NotificationPointageEnQuarantaine.objects.create(
        registre=registre,
        etat_pointage="DEJA_POINTEE",
        nb_pointages=1,
        motif="ANOMALIE_FICTIVE",
    )
    assert registre.quarantaine_pointage_at is None
    return seance, registre, notification


@pytest.mark.django_db
@pytest.mark.parametrize("notification_sans_horodatage", ["brouillon", "publiee"], indirect=True)
@pytest.mark.parametrize(
    "operation",
    [
        "verifier",
        "modifier",
        "supprimer",
        "depublier",
        "synchroniser",
        "publier",
        "regenerer",
        "mutualiser",
        "mutualiser_inverse",
    ],
)
def test_notification_sans_date_protege_le_cycle_de_vie(notification_sans_horodatage, operation):
    seance, registre, _ = notification_sans_horodatage
    groupe = Groupe.objects.create(formation=registre.formation, nom="SIGNAL-ORPHELIN-FICTIF")
    avant = SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get()
    photos = list(registre.instantanes_attendus.order_by("pk").values())
    evenements = list(registre.evenements_sync.order_by("pk").values())
    notifications = list(registre.notifications_pointage_quarantaine.order_by("pk").values())
    with pytest.raises((SeanceVerrouilleeError, LectureInteropConflit, ValidationError)), transaction.atomic():
        if operation == "verifier":
            verifier_seance_modifiable(registre, confirmer_seance_proche=True)
        elif operation == "modifier":
            enregistrer_modification_seance(seance, confirmer_seance_proche=True)
        elif operation == "supprimer":
            annuler_ou_supprimer_seance(seance, confirmer_seance_proche=True)
        elif operation == "depublier":
            depublier_seance(registre, confirmer_seance_proche=True)
        elif operation == "synchroniser":
            synchroniser_snapshot_registre(seance)
        elif operation == "publier":
            publier_seance(seance)
        elif operation == "regenerer":
            preparer_regeneration_groupe(seance.groupe_id)
        elif operation == "mutualiser":
            registre.groupes_mutualises.add(groupe)
        else:
            groupe.registres_seances_mutualisees.add(registre)
    registre.refresh_from_db()
    assert registre.est_verrouillee_par_pointage
    assert SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get() == avant
    assert Seance.objects.filter(pk=seance.pk).exists()
    assert list(registre.instantanes_attendus.order_by("pk").values()) == photos
    assert list(registre.evenements_sync.order_by("pk").values()) == evenements
    assert list(registre.notifications_pointage_quarantaine.order_by("pk").values()) == notifications
    assert not registre.groupes_mutualises.filter(pk=groupe.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("notification_sans_horodatage", ["brouillon", "publiee"], indirect=True)
def test_notification_sans_date_est_signalee_en_lecture_et_au_tableau_de_bord(
    notification_sans_horodatage, client, admin_client, acces
):
    _, registre, _ = notification_sans_horodatage
    for suffixe in ("", "etudiants-attendus/"):
        response = client.get(f"/api/interop/seances/{registre.seance_uuid}/{suffixe}", **acces)
        assert response.status_code == 409
    if registre.statut == "PUBLIEE":
        assert client.get("/api/interop/seances/", **acces).status_code == 409
    page = admin_client.get(reverse("injs_lmd:sync_dashboard"))
    assert page.status_code == 200
    assert page.context["nb_quarantaines"] == page.context["nb_verrouillees"] == 1
    assert "Quarantaine — vérification nécessaire" in page.content.decode()
    registre.refresh_from_db()
    assert registre.quarantaine_pointage_at is None


@pytest.mark.django_db
@pytest.mark.parametrize("notification_sans_horodatage", ["brouillon", "publiee"], indirect=True)
def test_callback_sur_notification_sans_date_ne_repare_ni_napplique_la_transition(
    notification_sans_horodatage, client, acces
):
    _, registre, notification = notification_sans_horodatage
    avant = SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get()
    photos = list(registre.instantanes_attendus.order_by("pk").values())
    evenements = list(registre.evenements_sync.order_by("pk").values())
    trace = NotificationPointageEnQuarantaine.objects.filter(pk=notification.pk).values().get()
    rejeu = _poster(client, registre, {"etat_pointage": "DEJA_POINTEE", "nb_pointages": 1}, acces)
    assert rejeu.status_code == 409 and rejeu.json()["resume_enregistre"] is True
    assert list(registre.notifications_pointage_quarantaine.values()) == [trace]
    response = _poster(client, registre, {"etat_pointage": "CLOTUREE", "nb_pointages": 2}, acces)
    assert response.status_code == 409 and response.json()["resume_enregistre"] is True
    assert SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get() == avant
    assert list(registre.instantanes_attendus.order_by("pk").values()) == photos
    assert list(registre.evenements_sync.order_by("pk").values()) == evenements
    assert NotificationPointageEnQuarantaine.objects.filter(pk=notification.pk).values().get() == trace
    assert set(registre.notifications_pointage_quarantaine.values_list("etat_pointage", "nb_pointages")) == {
        ("DEJA_POINTEE", 1),
        ("CLOTUREE", 2),
    }
    sortie = StringIO()
    with pytest.raises(CommandError, match="incohérences interop"):
        call_command("auditer_historiques_interop", stdout=sortie)
    assert "NOTIFICATION_QUARANTAINE_SANS_VERROU" in sortie.getvalue()


@pytest.mark.django_db
@pytest.mark.parametrize("notification_sans_horodatage", ["brouillon", "publiee"], indirect=True)
def test_notification_sans_date_bloque_patch_sans_modifier_la_seance(notification_sans_horodatage, admin_client):
    seance, registre, _ = notification_sans_horodatage
    heure_initiale = seance.heure_fin
    response = admin_client.patch(
        reverse("api_seance_detail", kwargs={"pk": seance.pk}),
        data=json.dumps({"heure_fin": "11:00"}),
        content_type="application/json",
    )
    assert response.status_code == 409
    seance.refresh_from_db()
    assert seance.heure_fin == heure_initiale
    registre.refresh_from_db()
    assert registre.quarantaine_pointage_at is None and registre.est_verrouillee_par_pointage


@pytest.mark.django_db
@pytest.mark.parametrize("lecture", ["liste", "detail", "attendus"])
@pytest.mark.parametrize("cloturee", [False, True])
def test_lecture_refuse_notification_sans_date_arrivee_pendant_la_construction(
    brouillon, client, acces, monkeypatch, lecture, cloturee
):
    from apps.injs_lmd.services import sync_presences

    seance, _ = brouillon
    registre, _ = publier_seance(seance)
    if cloturee:
        notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
        cible = "_snapshot_depuis_evenement_cloture"
    else:
        cible = "resoudre_auditeurs_attendus"
    originale = getattr(sync_presences, cible)
    injections = []

    def intercaler(*args, **kwargs):
        resultat = originale(*args, **kwargs)
        NotificationPointageEnQuarantaine.objects.create(
            registre=registre, etat_pointage="DEJA_POINTEE", nb_pointages=1, motif="ANOMALIE_FICTIVE"
        )
        injections.append(True)
        return resultat

    monkeypatch.setattr(sync_presences, cible, intercaler)
    url = {
        "liste": "/api/interop/seances/",
        "detail": f"/api/interop/seances/{registre.seance_uuid}/",
        "attendus": f"/api/interop/seances/{registre.seance_uuid}/etudiants-attendus/",
    }[lecture]
    response = client.get(url, **acces)
    assert injections == [True]
    assert response.status_code == 409
    assert "attendus" not in response.json() and "seances" not in response.json()
    registre.refresh_from_db()
    assert registre.quarantaine_pointage_at is None and registre.notifications_pointage_quarantaine.count() == 1


@pytest.mark.django_db
def test_controle_de_notification_ne_fait_pas_confiance_au_prefetch_perime(brouillon):
    _, registre = brouillon
    perime = SeancePublicationRegistry.objects.prefetch_related("notifications_pointage_quarantaine").get(
        pk=registre.pk
    )
    assert list(perime.notifications_pointage_quarantaine.all()) == []
    NotificationPointageEnQuarantaine.objects.create(
        registre=registre, etat_pointage="DEJA_POINTEE", nb_pointages=1, motif="ANOMALIE_FICTIVE"
    )
    # La relation préchargée reste vide, mais les gardes doivent relire la base.
    assert list(perime.notifications_pointage_quarantaine.all()) == []
    assert perime.est_en_quarantaine and perime.est_verrouillee_par_pointage


@pytest.mark.django_db
@pytest.mark.parametrize("etat", ["OUVERTE_EN_COURS", "CLOTUREE"])
def test_audit_signale_notification_sans_date_meme_sur_historique_protege(brouillon, etat):
    from django.db import connection

    seance, _ = brouillon
    registre, _ = publier_seance(seance)
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage=etat)
    NotificationPointageEnQuarantaine.objects.create(
        registre=registre, etat_pointage="DEJA_POINTEE", nb_pointages=1, motif="ANOMALIE_FICTIVE"
    )
    avant = list(NotificationPointageEnQuarantaine.objects.values())
    sortie = StringIO()
    with CaptureQueriesContext(connection) as requetes, pytest.raises(CommandError, match="incohérences interop"):
        call_command("auditer_historiques_interop", stdout=sortie)
    assert "NOTIFICATION_QUARANTAINE_SANS_VERROU" in sortie.getvalue()
    assert not any(q["sql"].lstrip().upper().startswith(("INSERT ", "UPDATE ", "DELETE ")) for q in requetes)
    assert list(NotificationPointageEnQuarantaine.objects.values()) == avant


@pytest.mark.django_db
@pytest.mark.parametrize("etat", ["OUVERTE_EN_COURS", "CLOTUREE"])
def test_audit_signale_quarantaine_apparue_entre_lectures_sans_planter(brouillon, monkeypatch, etat):
    from apps.injs_lmd.management.commands import auditer_historiques_interop as audit

    seance, _ = brouillon
    registre, _ = publier_seance(seance)
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage=etat)
    originale = audit.resoudre_auditeurs_attendus
    injections = []

    def intercaler(reg):
        NotificationPointageEnQuarantaine.objects.create(
            registre=reg, etat_pointage="DEJA_POINTEE", nb_pointages=1, motif="ANOMALIE_FICTIVE"
        )
        injections.append(True)
        return originale(reg)

    monkeypatch.setattr(audit, "resoudre_auditeurs_attendus", intercaler)
    sortie = StringIO()
    with pytest.raises(CommandError, match="incohérences interop"):
        call_command("auditer_historiques_interop", stdout=sortie)
    assert injections == [True]
    assert "QUARANTAINE_APPARUE_PENDANT_AUDIT" in sortie.getvalue()
    registre.refresh_from_db()
    assert registre.quarantaine_pointage_at is None


@pytest.mark.django_db
@pytest.mark.parametrize("notification_sans_horodatage", ["brouillon", "publiee"], indirect=True)
def test_rollback_dun_callback_sur_notification_sans_date_preserve_le_signal_preexistant(notification_sans_horodatage):
    _, registre, notification = notification_sans_horodatage
    avant = SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get()
    with pytest.raises(RuntimeError, match="rollback fictif"), transaction.atomic():
        resultat = notifier_etat_pointage_depuis_presences_qr(
            str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=2
        )
        assert isinstance(resultat, CallbackEnQuarantaine)
        assert registre.notifications_pointage_quarantaine.count() == 2
        raise RuntimeError("rollback fictif")
    registre.refresh_from_db()
    assert SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get() == avant
    assert list(registre.notifications_pointage_quarantaine.values_list("pk", flat=True)) == [notification.pk]
    assert registre.est_verrouillee_par_pointage


@pytest.mark.django_db
def test_dashboard_compte_les_signaux_sans_multiplier_les_registres_ou_les_requetes(formation, admin_client):
    from django.db import connection

    registres = [SeancePublicationRegistry.objects.create(formation=formation) for _ in range(12)]
    for nombre in (1, 2):
        NotificationPointageEnQuarantaine.objects.create(
            registre=registres[0], etat_pointage="DEJA_POINTEE", nb_pointages=nombre, motif="ANOMALIE_FICTIVE"
        )
    with CaptureQueriesContext(connection) as requetes:
        page = admin_client.get(reverse("injs_lmd:sync_dashboard"))
    assert page.status_code == 200
    assert page.context["nb_quarantaines"] == page.context["nb_verrouillees"] == 1
    table = NotificationPointageEnQuarantaine._meta.db_table
    # Barrière, deux compteurs et liste annotée ; pas une requête par registre.
    assert sum(table in q["sql"] for q in requetes) == 4


@pytest.mark.django_db
@pytest.mark.parametrize("emplacement", ["origine", "cible"])
def test_reprogrammation_refuse_notification_sans_date_sur_origine_ou_cible(brouillon, emplacement):
    from apps.injs_lmd.services.sync_presences import reprogrammer_seance_annulee

    seance, cible = brouillon
    origine = SeancePublicationRegistry.objects.create(
        formation=cible.formation, statut="ANNULEE", est_publiee_au_moins_une_fois=True
    )
    suspect = origine if emplacement == "origine" else cible
    NotificationPointageEnQuarantaine.objects.create(
        registre=suspect, etat_pointage="DEJA_POINTEE", nb_pointages=1, motif="ANOMALIE_FICTIVE"
    )
    valeurs_avant = list(
        SeancePublicationRegistry.objects.filter(pk__in=[origine.pk, cible.pk]).order_by("pk").values()
    )
    with pytest.raises(ValidationError), transaction.atomic():
        reprogrammer_seance_annulee(origine, seance)
    assert list(SeancePublicationRegistry.objects.filter(pk__in=[origine.pk, cible.pk]).order_by("pk").values()) == (
        valeurs_avant
    )
    assert not SyncOutboxEvent.objects.filter(registre_id__in=[origine.pk, cible.pk]).exists()
    assert suspect.est_en_quarantaine and suspect.quarantaine_pointage_at is None


@pytest.fixture
def registre_date_sans_notification(brouillon, request):
    """Anomalie fictive : une date de quarantaine, mais aucune notification."""
    seance, registre = brouillon
    if getattr(request, "param", "brouillon") == "publiee":
        registre, _ = publier_seance(seance)
    date_fictive = datetime.datetime(2025, 1, 1, tzinfo=datetime.timezone.utc)
    SeancePublicationRegistry.objects.filter(pk=registre.pk).update(quarantaine_pointage_at=date_fictive)
    registre.refresh_from_db()
    assert registre.quarantaine_pointage_at == date_fictive
    assert not registre.notifications_pointage_quarantaine.exists()
    return seance, registre


def _codes_audit_pour_registre(registre):
    sortie = StringIO()
    with pytest.raises(CommandError, match="incohérences interop"):
        call_command("auditer_historiques_interop", stdout=sortie)
    rapport = json.loads(sortie.getvalue())
    return next(item["anomalies"] for item in rapport["details"] if item["seance_uuid"] == str(registre.seance_uuid))


@pytest.mark.django_db
@pytest.mark.parametrize("registre_date_sans_notification", ["brouillon", "publiee"], indirect=True)
def test_callback_conserve_lobservation_de_notification_initialement_absente(
    registre_date_sans_notification, client, acces
):
    seance, registre = registre_date_sans_notification
    codes_avant = _codes_audit_pour_registre(registre)
    assert "QUARANTAINE_SANS_NOTIFICATION" in codes_avant
    assert "QUARANTAINE_SANS_NOTIFICATION_OBSERVEE" not in codes_avant
    avant = SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get()
    seance_avant = Seance.objects.filter(pk=seance.pk).values().get()
    photos = list(registre.instantanes_attendus.order_by("pk").values())
    evenements = list(registre.evenements_sync.order_by("pk").values())

    payload = {"etat_pointage": "CLOTUREE", "nb_pointages": 2}
    response = _poster(client, registre, payload, acces)
    assert response.status_code == 409 and response.json()["resume_enregistre"] is True
    notification = registre.notifications_pointage_quarantaine.get()
    assert (notification.etat_pointage, notification.nb_pointages) == ("CLOTUREE", 2)
    assert notification.motif == "QUARANTAINE_SANS_NOTIFICATION"
    assert notification.recu_at is not None  # date du nouveau signal, pas de celui qui manque
    premiere_trace = NotificationPointageEnQuarantaine.objects.filter(pk=notification.pk).values().get()
    for _ in range(2):
        assert _poster(client, registre, payload, acces).status_code == 409
    assert _poster(client, registre, {"etat_pointage": "AUCUN", "nb_pointages": 0}, acces).status_code == 409
    assert registre.notifications_pointage_quarantaine.count() == 2
    assert NotificationPointageEnQuarantaine.objects.filter(pk=notification.pk).values().get() == premiere_trace
    assert (
        registre.notifications_pointage_quarantaine.exclude(pk=notification.pk).get().motif == "QUARANTAINE_EXISTANTE"
    )

    codes_apres = _codes_audit_pour_registre(registre)
    assert "CALLBACK_POINTAGE_EN_QUARANTAINE" in codes_apres
    assert "QUARANTAINE_SANS_NOTIFICATION_OBSERVEE" in codes_apres
    assert "QUARANTAINE_SANS_NOTIFICATION" not in codes_apres
    assert SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get() == avant
    assert Seance.objects.filter(pk=seance.pk).values().get() == seance_avant
    assert list(registre.instantanes_attendus.order_by("pk").values()) == photos
    assert list(registre.evenements_sync.order_by("pk").values()) == evenements
    assert registre.est_verrouillee_par_pointage


@pytest.mark.django_db
def test_absence_de_notification_ne_peut_pas_etre_inventee_sur_quarantaine_coherente(brouillon):
    _, registre = brouillon
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="OUVERTE_EN_COURS")
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=2)
    codes = _codes_audit_pour_registre(registre)
    assert "QUARANTAINE_SANS_NOTIFICATION" not in codes
    assert "QUARANTAINE_SANS_NOTIFICATION_OBSERVEE" not in codes
    assert not registre.notifications_pointage_quarantaine.filter(motif="QUARANTAINE_SANS_NOTIFICATION").exists()


@pytest.mark.django_db
def test_observation_survit_si_date_manquante_et_ne_modifie_pas_les_traces(registre_date_sans_notification):
    _, registre = registre_date_sans_notification
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=2)
    trace = list(registre.notifications_pointage_quarantaine.values())
    SeancePublicationRegistry.objects.filter(pk=registre.pk).update(quarantaine_pointage_at=None)
    registre.refresh_from_db()
    codes = _codes_audit_pour_registre(registre)
    assert "NOTIFICATION_QUARANTAINE_SANS_VERROU" in codes
    assert "QUARANTAINE_SANS_NOTIFICATION_OBSERVEE" in codes
    resultat = notifier_etat_pointage_depuis_presences_qr(
        str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=2
    )
    assert isinstance(resultat, CallbackEnQuarantaine)
    registre.refresh_from_db()
    assert registre.quarantaine_pointage_at is None and registre.est_verrouillee_par_pointage
    assert list(registre.notifications_pointage_quarantaine.values()) == trace
    assert "QUARANTAINE_SANS_NOTIFICATION_OBSERVEE" in _codes_audit_pour_registre(registre)


@pytest.mark.django_db
@pytest.mark.parametrize("mode", ["rollback", "echec_ecriture"])
def test_observation_sans_notification_est_atomique_avec_le_nouveau_signal(
    registre_date_sans_notification, monkeypatch, mode
):
    _, registre = registre_date_sans_notification
    avant = SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get()
    if mode == "echec_ecriture":

        def panne(*_args, **_kwargs):
            raise RuntimeError("panne fictive")

        monkeypatch.setattr(NotificationPointageEnQuarantaine.objects, "get_or_create", panne)
        with pytest.raises(RuntimeError, match="panne fictive"):
            notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
    else:
        with pytest.raises(RuntimeError, match="rollback fictif"), transaction.atomic():
            resultat = notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
            assert isinstance(resultat, CallbackEnQuarantaine)
            assert registre.notifications_pointage_quarantaine.get().motif == "QUARANTAINE_SANS_NOTIFICATION"
            raise RuntimeError("rollback fictif")
    assert SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get() == avant
    assert not registre.notifications_pointage_quarantaine.exists()
    codes = _codes_audit_pour_registre(registre)
    assert "QUARANTAINE_SANS_NOTIFICATION" in codes
    assert "QUARANTAINE_SANS_NOTIFICATION_OBSERVEE" not in codes


@pytest.mark.django_db
@pytest.mark.parametrize("payload", [{"etat_pointage": "INVALIDE"}, {"etat_pointage": "CLOTUREE", "nb_pointages": -1}])
def test_signal_invalide_ou_non_autorise_ne_cree_pas_observation(
    registre_date_sans_notification, client, acces, payload
):
    _, registre = registre_date_sans_notification
    avant = SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get()
    assert _poster(client, registre, {"etat_pointage": "CLOTUREE"}, {}).status_code == 401
    assert _poster(client, registre, payload, acces).status_code == 400
    assert not registre.notifications_pointage_quarantaine.exists()
    assert SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get() == avant
    assert "QUARANTAINE_SANS_NOTIFICATION" in _codes_audit_pour_registre(registre)


@pytest.mark.django_db
def test_audit_de_lobservation_reste_en_lecture_seule(registre_date_sans_notification):
    from django.db import connection

    _, registre = registre_date_sans_notification
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=2)
    avant = (list(SeancePublicationRegistry.objects.values()), list(NotificationPointageEnQuarantaine.objects.values()))
    with CaptureQueriesContext(connection) as requetes:
        codes = _codes_audit_pour_registre(registre)
    assert "QUARANTAINE_SANS_NOTIFICATION_OBSERVEE" in codes
    assert not any(q["sql"].lstrip().upper().startswith(("INSERT ", "UPDATE ", "DELETE ")) for q in requetes)
    assert avant == (
        list(SeancePublicationRegistry.objects.values()),
        list(NotificationPointageEnQuarantaine.objects.values()),
    )


@pytest.mark.django_db
def test_aucune_inference_retroactive_si_seul_un_signal_ancien_est_visible(registre_date_sans_notification):
    _, registre = registre_date_sans_notification
    # Simuler une notification écrite par une ancienne version qui n'a pas
    # enregistré l'observation : l'absence passée est devenue indétectable.
    NotificationPointageEnQuarantaine.objects.create(
        registre=registre, etat_pointage="CLOTUREE", nb_pointages=2, motif="QUARANTAINE_EXISTANTE"
    )
    codes = _codes_audit_pour_registre(registre)
    assert "QUARANTAINE_SANS_NOTIFICATION" not in codes
    assert "QUARANTAINE_SANS_NOTIFICATION_OBSERVEE" not in codes
    assert "CALLBACK_POINTAGE_EN_QUARANTAINE" in codes
    resultat = notifier_etat_pointage_depuis_presences_qr(
        str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=2
    )
    assert isinstance(resultat, CallbackEnQuarantaine)
    assert registre.notifications_pointage_quarantaine.count() == 1
    assert registre.notifications_pointage_quarantaine.get().motif == "QUARANTAINE_EXISTANTE"
    assert "QUARANTAINE_SANS_NOTIFICATION_OBSERVEE" not in _codes_audit_pour_registre(registre)


@pytest.mark.django_db
@pytest.mark.parametrize("registre_date_sans_notification", ["publiee"], indirect=True)
def test_outbox_reste_suspendue_avant_et_apres_lobservation(registre_date_sans_notification, client, acces):
    _, registre = registre_date_sans_notification
    evenement = registre.evenements_sync.get(event_type="SEANCE_PUBLIEE")
    avant = SyncOutboxEvent.objects.filter(pk=evenement.pk).values().get()
    for etape in ("avant", "apres"):
        if etape == "apres":
            resultat = notifier_etat_pointage_depuis_presences_qr(
                str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=2
            )
            assert isinstance(resultat, CallbackEnQuarantaine)
        response = client.get("/api/interop/evenements/", **acces)
        assert response.status_code == 409
        assert response.json()["barriere_quarantaine"]["evenement_id"] == evenement.pk
        assert client.post(f"/api/interop/evenements/{evenement.pk}/acquitter/", **acces).status_code == 409
    assert SyncOutboxEvent.objects.filter(pk=evenement.pk).values().get() == avant
    assert "QUARANTAINE_SANS_NOTIFICATION_OBSERVEE" in _codes_audit_pour_registre(registre)


@pytest.mark.django_db
def test_suppression_directe_du_signal_marque_perd_lobservation(registre_date_sans_notification):
    """Limite caractérisée : le marqueur n'est pas un journal indépendant inviolable."""
    _, registre = registre_date_sans_notification
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE", nb_pointages=2)
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="DEJA_POINTEE", nb_pointages=3)
    assert "QUARANTAINE_SANS_NOTIFICATION_OBSERVEE" in _codes_audit_pour_registre(registre)
    # Écriture directe hors protocole : aucune route d'application ne propose
    # cette suppression. La seconde notification et le verrou restent présents.
    NotificationPointageEnQuarantaine.objects.filter(registre=registre, motif="QUARANTAINE_SANS_NOTIFICATION").delete()
    registre.refresh_from_db()
    codes = _codes_audit_pour_registre(registre)
    assert "CALLBACK_POINTAGE_EN_QUARANTAINE" in codes
    assert "QUARANTAINE_SANS_NOTIFICATION_OBSERVEE" not in codes
    assert "QUARANTAINE_SANS_NOTIFICATION" not in codes
    assert registre.est_verrouillee_par_pointage and registre.notifications_pointage_quarantaine.count() == 1
