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


@pytest.mark.django_db
def test_outbox_preexistante_nest_pas_suspendue_par_la_quarantaine(brouillon, client, acces, settings):
    """Limite caractérisée : ni le pull ni le push n'excluent l'ancien événement."""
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
    assert response.status_code == 200
    assert [item["id"] for item in response.json()["evenements"]] == [evenement.pk]
    settings.PRESENCES_QR_WEBHOOK_SECRET = "secret-quarantaine-fictif"
    transmissions = []

    def transport(_url, corps, _entetes):
        transmissions.append(json.loads(corps))
        return 202, ""

    bilan = livrer_evenements_outbox_vers_presences_qr(
        webhook_url="https://example.invalid/webhook", transport=transport
    )
    assert bilan["delivered"] == 1 and transmissions == [{"ancien": "fictif"}]
    evenement.refresh_from_db()
    assert evenement.statut_livraison == "DELIVERED" and evenement.payload == {"ancien": "fictif"}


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
