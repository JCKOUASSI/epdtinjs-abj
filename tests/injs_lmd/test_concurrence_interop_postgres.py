"""Courses ciblées sur un PostgreSQL jetable ; aucun transport réseau réel.

Ces essais ne sont activés qu'avec tests.settings_postgres_jetable. Les lignes
utilisées sont créées et nettoyées sur des connexions distinctes en autocommit,
car la fixture standard db encapsule le fil principal dans une transaction.
"""

from __future__ import annotations

import datetime
import json
import os
import queue
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError
from django.db import close_old_connections, connection, connections, transaction
from django.test import Client
from django.urls import reverse

from apps.formations.models import Formation, FormationModule
from apps.groupes.models import Groupe
from apps.injs_lmd.models import InstantaneAttendusSeance, SeancePublicationRegistry, SyncOutboxEvent
from apps.injs_lmd.services import sync_presences
from apps.injs_lmd.services.sync_presences import (
    SeanceVerrouilleeError,
    annuler_ou_supprimer_seance,
    depublier_seance,
    enregistrer_modification_seance,
    livrer_evenements_outbox_vers_presences_qr,
    notifier_etat_pointage_depuis_presences_qr,
    preparer_regeneration_groupe,
    publier_planning_groupe,
    publier_seance,
    reconcilier_registres_apres_regeneration,
    reprogrammer_seance_annulee,
)
from apps.referentiels.models import Module, Specialite, TypeFormation
from apps.seances.models import PlanningAuditLog, Seance

URL_TEST = "https://example.invalid/webhook"
SECRET_TEST = "secret-fictif-pour-tests-postgres"


def _dans_fil(fonction):
    close_old_connections()
    try:
        # Chaque livreur doit avoir sa propre connexion, sans transaction Django
        # englobante, afin que les écritures soient visibles par les autres fils.
        assert connection.vendor == "postgresql" and connection.get_autocommit()
        return fonction()
    finally:
        connections.close_all()


def _seul_fil(fonction):
    with ThreadPoolExecutor(max_workers=1) as executeur:
        return executeur.submit(_dans_fil, fonction).result(timeout=30)


def _attendre_blocage(pid, bloqueur):
    """Observer le serveur dédié ; une simple simultanéité ne prouve pas le verrou."""
    date_limite = time.monotonic() + 3
    while time.monotonic() < date_limite:
        with connection.cursor() as curseur:
            curseur.execute("SELECT pg_blocking_pids(%s)", [pid])
            if bloqueur in curseur.fetchone()[0]:
                return True
        threading.Event().wait(0.02)
    return False


@pytest.fixture
def evenement_commis(db):
    if (
        os.environ.get("DJANGO_SETTINGS_MODULE") != "tests.settings_postgres_jetable"
        or connection.vendor != "postgresql"
    ):
        pytest.skip("Essai réservé au PostgreSQL local explicitement jetable.")
    with connection.cursor() as curseur:
        curseur.execute("SHOW transaction_isolation")
        assert curseur.fetchone()[0] == "read committed"

    def creer():
        with transaction.atomic():
            token = uuid.uuid4().hex
            type_formation = TypeFormation.objects.create(code="T" + token[:12], libelle="Test PostgreSQL fictif")
            formation = Formation.objects.create(
                type_formation=type_formation,
                intitule="Test PostgreSQL fictif",
                date_debut=datetime.date(2035, 1, 1),
                date_fin=datetime.date(2035, 12, 31),
            )
            registre = SeancePublicationRegistry.objects.create(formation=formation, statut="PUBLIEE")
            evenement = SyncOutboxEvent.objects.create(
                registre=registre,
                event_type="SEANCE_PUBLIEE",
                seance_version=1,
                idempotency_key="syget:fictif:" + token,
                payload={"version": 1},
            )
            return evenement.pk, evenement.idempotency_key, formation.pk, type_formation.pk

    evenement_id, cle, formation_id, type_id = _seul_fil(creer)
    try:
        # Le test ne doit pas expédier même fictivement un autre événement présent.
        assert list(SyncOutboxEvent.objects.values_list("pk", flat=True)) == [evenement_id]
        yield evenement_id, cle
    finally:

        def nettoyer():
            with transaction.atomic():
                Formation.objects.filter(pk=formation_id).delete()
                TypeFormation.objects.filter(pk=type_id).delete()

        _seul_fil(nettoyer)


@pytest.fixture
def seance_publiee_commise(evenement_commis):
    evenement_id, _ = evenement_commis

    def creer():
        with transaction.atomic():
            registre = SyncOutboxEvent.objects.select_related("registre__formation").get(pk=evenement_id).registre
            token = uuid.uuid4().hex
            module = Module.objects.create(
                titre="Module fictif " + token, specialite=Specialite.objects.get(code="GENERAL")
            )
            FormationModule.objects.create(
                formation=registre.formation,
                module=module,
                volume_horaire=8,
                date_debut=registre.formation.date_debut,
                date_fin=registre.formation.date_fin,
            )
            groupe = Groupe.objects.create(formation=registre.formation, nom="Groupe fictif " + token)
            seance = Seance.objects.create(
                groupe=groupe,
                module=module,
                date=datetime.date(2035, 1, 5),
                heure_debut=datetime.time(8),
                heure_fin=datetime.time(10),
                duree_minutes=120,
            )
            registre.seance = seance
            registre.groupe_principal = groupe
            registre.module = module
            registre.est_publiee_au_moins_une_fois = True
            registre.save(update_fields=["seance", "groupe_principal", "module", "est_publiee_au_moins_une_fois"])
            return seance.pk, module.pk, groupe.pk, registre.formation_id, registre.pk, str(registre.seance_uuid)

    seance_id, module_id, groupe_id, formation_id, registre_id, identifiant = _seul_fil(creer)
    try:
        yield seance_id, module_id, registre_id, identifiant
    finally:

        def nettoyer():
            with transaction.atomic():
                # Uniquement ces données fictives du cluster jetable : retirer le
                # registre avant la séance évite le garde-fou de suppression.
                SeancePublicationRegistry.objects.filter(pk=registre_id).delete()
                Seance.objects.filter(pk=seance_id).delete()
                Groupe.objects.filter(pk=groupe_id).delete()
                FormationModule.objects.filter(formation_id=formation_id, module_id=module_id).delete()
                Module.objects.filter(pk=module_id).delete()

        _seul_fil(nettoyer)


@pytest.mark.django_db
@pytest.mark.parametrize("premier_reussit", [True, False])
@pytest.mark.parametrize("tentatives_initiales", [0, 32766])
def test_deux_livreurs_concurrents_preservent_delivered_et_le_compteur(
    evenement_commis, settings, premier_reussit, tentatives_initiales
):
    evenement_id, cle = evenement_commis
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=evenement_id).update(tentatives=tentatives_initiales))
    barrier = threading.Barrier(2, timeout=8)
    premier_termine = threading.Event()
    transmissions = []
    verrou = threading.Lock()

    def livrer(premier):
        def transport(_url, _body, entetes):
            with verrou:
                transmissions.append(entetes["X-Idempotency-Key"])
            barrier.wait()
            # Le second transport ne répond qu'après la mise à jour de statut
            # du premier appel, tout en ayant déjà incrémenté sa tentative.
            if not premier and not premier_termine.wait(timeout=8):
                raise TimeoutError("Le premier livreur n'a pas terminé.")
            return (202 if premier == premier_reussit else 503), ""

        try:
            return _dans_fil(
                lambda: livrer_evenements_outbox_vers_presences_qr(webhook_url=URL_TEST, transport=transport)
            )
        finally:
            if premier:
                premier_termine.set()

    with ThreadPoolExecutor(max_workers=2) as executeur:
        premier = executeur.submit(livrer, True)
        second = executeur.submit(livrer, False)
        bilans = [premier.result(timeout=30), second.result(timeout=30)]

    assert transmissions == [cle, cle]  # l'absence de revendication permet toujours deux envois
    assert sum(bilan["processed"] for bilan in bilans) == 2
    assert sum(bilan["delivered"] for bilan in bilans) == 1
    assert sum(bilan["failed"] for bilan in bilans) == 1
    evenement = SyncOutboxEvent.objects.get(pk=evenement_id)
    assert evenement.tentatives == min(32767, tentatives_initiales + 2)
    assert evenement.statut_livraison == "DELIVERED"
    assert evenement.code_http_dernier == 202
    assert evenement.delivered_at is not None and evenement.next_retry_at is None


@pytest.mark.django_db
def test_acquittement_pull_concurrent_ne_peut_pas_etre_retrograde_par_un_push(evenement_commis, settings):
    evenement_id, _ = evenement_commis
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    settings.SYGET_INTEROP_API_TOKEN = "jeton-fictif-postgres"
    entree_transport = threading.Event()
    pull_termine = threading.Event()

    def transport(_url, _body, _entetes):
        entree_transport.set()
        if not pull_termine.wait(timeout=8):
            raise TimeoutError("L'acquittement pull n'a pas terminé.")
        return 503, ""

    def push():
        return _dans_fil(lambda: livrer_evenements_outbox_vers_presences_qr(webhook_url=URL_TEST, transport=transport))

    def pull():
        try:
            if not entree_transport.wait(timeout=8):
                raise TimeoutError("Le push n'a pas démarré.")
            return _dans_fil(
                lambda: Client()
                .post(
                    f"/api/interop/evenements/{evenement_id}/acquitter/",
                    HTTP_AUTHORIZATION="Bearer jeton-fictif-postgres",
                )
                .status_code
            )
        finally:
            pull_termine.set()

    with ThreadPoolExecutor(max_workers=2) as executeur:
        resultat_push = executeur.submit(push)
        resultat_pull = executeur.submit(pull)
        assert resultat_pull.result(timeout=30) == 200
        assert resultat_push.result(timeout=30)["failed"] == 1

    evenement = SyncOutboxEvent.objects.get(pk=evenement_id)
    assert evenement.tentatives == 1
    assert evenement.consomme_par_pull and evenement.statut_livraison == "DELIVERED"
    assert evenement.delivered_at is not None and evenement.next_retry_at is None
    assert evenement.code_http_dernier is None


@pytest.mark.django_db
def test_deux_clotures_concurrentes_sont_serialisees_par_le_verrou_postgres(evenement_commis, monkeypatch):
    evenement_id, _ = evenement_commis
    registre = SyncOutboxEvent.objects.select_related("registre").get(pk=evenement_id).registre
    identifiant = str(registre.seance_uuid)
    premier_dans_transaction = threading.Event()
    second_demande_verrou = threading.Event()
    liberer_premier = threading.Event()
    pid_premier = queue.Queue(maxsize=1)
    pid_second = queue.Queue(maxsize=1)
    emettre_original = sync_presences._emettre_evenement_outbox

    def emettre_apres_observation(*args, **kwargs):
        # La première transaction détient déjà select_for_update sur le registre.
        premier_dans_transaction.set()
        if not liberer_premier.wait(timeout=8):
            raise TimeoutError("Le test n'a pas libéré la première transaction.")
        return emettre_original(*args, **kwargs)

    monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", emettre_apres_observation)

    def premier():
        def notifier():
            pid_premier.put(connection.connection.get_backend_pid())
            return notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE", nb_pointages=2)

        return _dans_fil(notifier)

    def second():
        def notifier():
            pid_second.put(connection.connection.get_backend_pid())

            def signaler_requete(execute, sql, params, many, contexte):
                if "FOR UPDATE" in sql.upper() and "injs_lmd_seancepublicationregistry" in sql.lower():
                    second_demande_verrou.set()
                return execute(sql, params, many, contexte)

            with connection.execute_wrapper(signaler_requete):
                return notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE", nb_pointages=5)

        return _dans_fil(notifier)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        avenir_premier = executeur.submit(premier)
        try:
            assert premier_dans_transaction.wait(timeout=8)
            pid_bloquant = pid_premier.get(timeout=8)
            avenir_second = executeur.submit(second)
            pid = pid_second.get(timeout=8)
            assert second_demande_verrou.wait(timeout=8)
            assert _attendre_blocage(pid, pid_bloquant), "La deuxième transaction n'attend pas le verrou observé."
        finally:
            liberer_premier.set()
        avenir_premier.result(timeout=30)
        avenir_second.result(timeout=30)

    registre.refresh_from_db()
    assert (registre.statut, registre.etat_pointage, registre.version, registre.nb_pointages_signales) == (
        "CLOTUREE",
        "CLOTUREE",
        2,
        5,
    )
    assert InstantaneAttendusSeance.objects.filter(registre=registre, motif="CLOTURE").count() == 1
    assert SyncOutboxEvent.objects.filter(registre=registre, event_type="SEANCE_CLOTUREE").count() == 1


@pytest.mark.django_db
def test_depublication_concurrente_attend_cloture_et_refuse_de_la_contredire(evenement_commis, monkeypatch):
    evenement_id, _ = evenement_commis
    registre = SyncOutboxEvent.objects.select_related("registre").get(pk=evenement_id).registre
    identifiant = str(registre.seance_uuid)
    cloture_en_cours = threading.Event()
    liberer_cloture = threading.Event()
    pid_cloture = queue.Queue(maxsize=1)
    pid_depublication = queue.Queue(maxsize=1)
    emettre_original = sync_presences._emettre_evenement_outbox

    def suspendre_cloture(registre, event_type):
        if event_type == "SEANCE_CLOTUREE":
            cloture_en_cours.set()
            if not liberer_cloture.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la clôture.")
        return emettre_original(registre, event_type)

    monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", suspendre_cloture)

    def cloturer():
        def notifier():
            pid_cloture.put(connection.connection.get_backend_pid())
            return notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE", nb_pointages=1)

        return _dans_fil(notifier)

    def depublier():
        def executer():
            objet = SeancePublicationRegistry.objects.get(pk=registre.pk)
            pid_depublication.put(connection.connection.get_backend_pid())
            try:
                depublier_seance(objet)
            except SeanceVerrouilleeError:
                return "refusee"
            return "acceptee"

        return _dans_fil(executer)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        avenir_cloture = executeur.submit(cloturer)
        try:
            assert cloture_en_cours.wait(timeout=8)
            bloqueur = pid_cloture.get(timeout=8)
            avenir_depublication = executeur.submit(depublier)
            bloque = pid_depublication.get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "La dépublication n'attend pas la transaction de clôture."
        finally:
            liberer_cloture.set()
        avenir_cloture.result(timeout=30)
        assert avenir_depublication.result(timeout=30) == "refusee"

    registre.refresh_from_db()
    assert (registre.statut, registre.etat_pointage, registre.version) == ("CLOTUREE", "CLOTUREE", 2)
    assert InstantaneAttendusSeance.objects.filter(registre=registre, motif="CLOTURE").count() == 1
    assert SyncOutboxEvent.objects.filter(registre=registre, event_type="SEANCE_CLOTUREE").count() == 1
    assert not SyncOutboxEvent.objects.filter(registre=registre, event_type="SEANCE_DEPUBLIEE").exists()


@pytest.mark.django_db
@pytest.mark.parametrize("portee", ["seance", "groupe"])
def test_republication_concurrente_refuse_une_cloture_obtenue_en_premier(seance_publiee_commise, monkeypatch, portee):
    seance_id, _, registre_id, identifiant = seance_publiee_commise
    cloture_en_cours = threading.Event()
    liberer_cloture = threading.Event()
    pid_cloture = queue.Queue(maxsize=1)
    pid_publication = queue.Queue(maxsize=1)
    emettre_original = sync_presences._emettre_evenement_outbox

    def suspendre_cloture(registre, event_type):
        if event_type == "SEANCE_CLOTUREE":
            cloture_en_cours.set()
            if not liberer_cloture.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la clôture.")
        return emettre_original(registre, event_type)

    monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", suspendre_cloture)

    def cloturer():
        def notifier():
            pid_cloture.put(connection.connection.get_backend_pid())
            return notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE", nb_pointages=1)

        return _dans_fil(notifier)

    def publier():
        def executer():
            seance = Seance.objects.get(pk=seance_id)
            pid_publication.put(connection.connection.get_backend_pid())
            try:
                if portee == "groupe":
                    publier_planning_groupe(seance.groupe)
                else:
                    publier_seance(seance)
            except SeanceVerrouilleeError:
                return "refusee"
            return "acceptee"

        return _dans_fil(executer)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        avenir_cloture = executeur.submit(cloturer)
        try:
            assert cloture_en_cours.wait(timeout=8)
            bloqueur = pid_cloture.get(timeout=8)
            avenir_publication = executeur.submit(publier)
            bloque = pid_publication.get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "La publication n'attend pas le verrou de clôture."
        finally:
            liberer_cloture.set()
        avenir_cloture.result(timeout=30)
        assert avenir_publication.result(timeout=30) == "refusee"

    registre = SeancePublicationRegistry.objects.get(pk=registre_id)
    assert (registre.statut, registre.etat_pointage, registre.version) == ("CLOTUREE", "CLOTUREE", 2)
    assert InstantaneAttendusSeance.objects.filter(registre=registre, motif="CLOTURE").count() == 1
    assert SyncOutboxEvent.objects.filter(registre=registre, event_type="SEANCE_CLOTUREE").count() == 1


@pytest.mark.django_db
def test_annulation_concurrente_refuse_une_cloture_obtenue_en_premier(seance_publiee_commise, monkeypatch):
    seance_id, _, registre_id, identifiant = seance_publiee_commise
    cloture_en_cours = threading.Event()
    liberer_cloture = threading.Event()
    pid_cloture = queue.Queue(maxsize=1)
    pid_annulation = queue.Queue(maxsize=1)
    emettre_original = sync_presences._emettre_evenement_outbox

    def suspendre_cloture(registre, event_type):
        if event_type == "SEANCE_CLOTUREE":
            cloture_en_cours.set()
            if not liberer_cloture.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la clôture.")
        return emettre_original(registre, event_type)

    monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", suspendre_cloture)

    def cloturer():
        def notifier():
            pid_cloture.put(connection.connection.get_backend_pid())
            return notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE", nb_pointages=1)

        return _dans_fil(notifier)

    def annuler():
        def executer():
            seance = Seance.objects.get(pk=seance_id)
            pid_annulation.put(connection.connection.get_backend_pid())
            try:
                annuler_ou_supprimer_seance(seance)
            except SeanceVerrouilleeError:
                return "refusee"
            return "acceptee"

        return _dans_fil(executer)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        avenir_cloture = executeur.submit(cloturer)
        try:
            assert cloture_en_cours.wait(timeout=8)
            bloqueur = pid_cloture.get(timeout=8)
            avenir_annulation = executeur.submit(annuler)
            bloque = pid_annulation.get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "L'annulation n'attend pas le verrou de clôture."
        finally:
            liberer_cloture.set()
        avenir_cloture.result(timeout=30)
        assert avenir_annulation.result(timeout=30) == "refusee"

    registre = SeancePublicationRegistry.objects.get(pk=registre_id)
    assert (registre.statut, registre.etat_pointage, registre.version) == ("CLOTUREE", "CLOTUREE", 2)
    assert Seance.objects.filter(pk=seance_id).exists()
    assert not SyncOutboxEvent.objects.filter(registre=registre, event_type="SEANCE_ANNULEE").exists()


@pytest.mark.django_db
def test_modification_http_concurrente_ne_sauvegarde_pas_apres_cloture(seance_publiee_commise, monkeypatch):
    seance_id, module_id, registre_id, identifiant = seance_publiee_commise
    cloture_en_cours = threading.Event()
    liberer_cloture = threading.Event()
    pid_cloture = queue.Queue(maxsize=1)
    pid_modification = queue.Queue(maxsize=1)
    cle_session = queue.Queue(maxsize=1)
    emettre_original = sync_presences._emettre_evenement_outbox
    user_id = _seul_fil(lambda: get_user_model().objects.create_superuser("u" + uuid.uuid4().hex, password="fictif").pk)

    def suspendre_cloture(registre, event_type):
        if event_type == "SEANCE_CLOTUREE":
            cloture_en_cours.set()
            if not liberer_cloture.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la clôture.")
        return emettre_original(registre, event_type)

    monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", suspendre_cloture)

    def cloturer():
        def notifier():
            pid_cloture.put(connection.connection.get_backend_pid())
            return notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE", nb_pointages=1)

        return _dans_fil(notifier)

    def modifier():
        def requete():
            client = Client()
            client.force_login(get_user_model().objects.get(pk=user_id))
            cle_session.put(client.session.session_key)
            pid_modification.put(connection.connection.get_backend_pid())
            return client.post(
                reverse("seances:update", kwargs={"pk": seance_id}),
                {"module": module_id, "date": "2035-01-05", "heure_debut": "13:00", "heure_fin": "17:00"},
            ).status_code

        return _dans_fil(requete)

    try:
        with ThreadPoolExecutor(max_workers=2) as executeur:
            avenir_cloture = executeur.submit(cloturer)
            try:
                assert cloture_en_cours.wait(timeout=8)
                bloqueur = pid_cloture.get(timeout=8)
                avenir_modification = executeur.submit(modifier)
                bloque = pid_modification.get(timeout=8)
                assert _attendre_blocage(bloque, bloqueur), "La modification HTTP n'attend pas le verrou de clôture."
            finally:
                liberer_cloture.set()
            avenir_cloture.result(timeout=30)
            assert avenir_modification.result(timeout=30) == 302

        seance = Seance.objects.get(pk=seance_id)
        registre = SeancePublicationRegistry.objects.get(pk=registre_id)
        assert (seance.heure_debut, seance.heure_fin, seance.duree_minutes) == (
            datetime.time(8),
            datetime.time(10),
            120,
        )
        assert (registre.statut, registre.etat_pointage, registre.version) == ("CLOTUREE", "CLOTUREE", 2)
        assert not SyncOutboxEvent.objects.filter(registre=registre, event_type="SEANCE_MODIFIEE").exists()
        assert not PlanningAuditLog.objects.filter(seance_id=seance_id, action="UPDATE").exists()
    finally:

        def nettoyer_utilisateur_et_session():
            if not cle_session.empty():
                Session.objects.filter(session_key=cle_session.get_nowait()).delete()
            get_user_model().objects.filter(pk=user_id).delete()

        _seul_fil(nettoyer_utilisateur_et_session)


@pytest.mark.django_db
def test_cloture_concurrente_apres_modification_voit_la_nouvelle_version(seance_publiee_commise, monkeypatch):
    seance_id, module_id, registre_id, identifiant = seance_publiee_commise
    modification_en_cours = threading.Event()
    liberer_modification = threading.Event()
    pid_modification = queue.Queue(maxsize=1)
    pid_cloture = queue.Queue(maxsize=1)
    cle_session = queue.Queue(maxsize=1)
    enregistrer_original = sync_presences.enregistrer_modification_seance
    user_id = _seul_fil(lambda: get_user_model().objects.create_superuser("u" + uuid.uuid4().hex, password="fictif").pk)

    def suspendre_modification(*args, **kwargs):
        modification_en_cours.set()
        if not liberer_modification.wait(timeout=8):
            raise TimeoutError("Le test n'a pas libéré la modification.")
        return enregistrer_original(*args, **kwargs)

    monkeypatch.setattr(sync_presences, "enregistrer_modification_seance", suspendre_modification)

    def modifier():
        def requete():
            client = Client()
            client.force_login(get_user_model().objects.get(pk=user_id))
            cle_session.put(client.session.session_key)
            pid_modification.put(connection.connection.get_backend_pid())
            return client.post(
                reverse("seances:update", kwargs={"pk": seance_id}),
                {"module": module_id, "date": "2035-01-05", "heure_debut": "13:00", "heure_fin": "17:00"},
            ).status_code

        return _dans_fil(requete)

    def cloturer():
        def notifier():
            pid_cloture.put(connection.connection.get_backend_pid())
            return notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE", nb_pointages=1)

        return _dans_fil(notifier)

    try:
        with ThreadPoolExecutor(max_workers=2) as executeur:
            avenir_modification = executeur.submit(modifier)
            try:
                assert modification_en_cours.wait(timeout=8)
                bloqueur = pid_modification.get(timeout=8)
                avenir_cloture = executeur.submit(cloturer)
                bloque = pid_cloture.get(timeout=8)
                assert _attendre_blocage(bloque, bloqueur), "La clôture n'attend pas le verrou de modification."
            finally:
                liberer_modification.set()
            assert avenir_modification.result(timeout=30) == 302
            avenir_cloture.result(timeout=30)

        seance = Seance.objects.get(pk=seance_id)
        registre = SeancePublicationRegistry.objects.get(pk=registre_id)
        assert (seance.heure_debut, seance.heure_fin, seance.duree_minutes) == (
            datetime.time(13),
            datetime.time(17),
            240,
        )
        assert (registre.statut, registre.etat_pointage, registre.version) == ("CLOTUREE", "CLOTUREE", 3)
        modification = SyncOutboxEvent.objects.get(registre=registre, event_type="SEANCE_MODIFIEE")
        cloture = SyncOutboxEvent.objects.get(registre=registre, event_type="SEANCE_CLOTUREE")
        assert (modification.seance_version, cloture.seance_version) == (2, 3)
        assert modification.payload["programmation"]["heure_debut"] == "13:00"
        assert cloture.payload["programmation"]["heure_debut"] == "13:00"
        audit = PlanningAuditLog.objects.get(seance_id=seance_id, action="UPDATE")
        assert (audit.details["avant"]["heure_debut"], audit.details["apres"]["heure_debut"]) == (
            "08:00:00",
            "13:00:00",
        )
    finally:

        def nettoyer_utilisateur_et_session():
            if not cle_session.empty():
                Session.objects.filter(session_key=cle_session.get_nowait()).delete()
            get_user_model().objects.filter(pk=user_id).delete()

        _seul_fil(nettoyer_utilisateur_et_session)


@pytest.mark.django_db
def test_regeneration_attend_cloture_et_conserve_la_seance_verrouillee(seance_publiee_commise, monkeypatch):
    """Simule la préparation et la réconciliation dans une seule transaction."""
    seance_id, module_id, registre_id, identifiant = seance_publiee_commise
    cloture_en_cours = threading.Event()
    liberer_cloture = threading.Event()
    pid_cloture = queue.Queue(maxsize=1)
    pid_regeneration = queue.Queue(maxsize=1)
    emettre_original = sync_presences._emettre_evenement_outbox

    def suspendre_cloture(registre, event_type):
        if event_type == "SEANCE_CLOTUREE":
            cloture_en_cours.set()
            if not liberer_cloture.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la clôture.")
        return emettre_original(registre, event_type)

    monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", suspendre_cloture)

    def cloturer():
        def notifier():
            pid_cloture.put(connection.connection.get_backend_pid())
            return notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE", nb_pointages=1)

        return _dans_fil(notifier)

    def regenerer():
        def executer():
            groupe_id = Seance.objects.get(pk=seance_id).groupe_id
            pid_regeneration.put(connection.connection.get_backend_pid())
            with transaction.atomic():
                sanctuarisees, registres = preparer_regeneration_groupe(groupe_id)
                if not sanctuarisees:
                    nouvelle = Seance.objects.create(
                        groupe_id=groupe_id,
                        module_id=module_id,
                        date=datetime.date(2035, 1, 5),
                        heure_debut=datetime.time(9),
                        heure_fin=datetime.time(11),
                        duree_minutes=120,
                    )
                    reconcilier_registres_apres_regeneration(groupe_id, [nouvelle], registres)
                return [s.pk for s in sanctuarisees]

        return _dans_fil(executer)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        avenir_cloture = executeur.submit(cloturer)
        try:
            assert cloture_en_cours.wait(timeout=8)
            bloqueur = pid_cloture.get(timeout=8)
            avenir_regeneration = executeur.submit(regenerer)
            bloque = pid_regeneration.get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "La régénération n'attend pas le verrou de clôture."
        finally:
            liberer_cloture.set()
        avenir_cloture.result(timeout=30)
        assert avenir_regeneration.result(timeout=30) == [seance_id]

    registre = SeancePublicationRegistry.objects.get(pk=registre_id)
    assert (registre.seance_id, registre.statut, registre.etat_pointage, registre.version) == (
        seance_id,
        "CLOTUREE",
        "CLOTUREE",
        2,
    )
    assert Seance.objects.filter(pk=seance_id).exists()
    assert InstantaneAttendusSeance.objects.filter(registre=registre, motif="CLOTURE").count() == 1
    assert SyncOutboxEvent.objects.filter(registre=registre, event_type="SEANCE_CLOTUREE").count() == 1
    assert not SyncOutboxEvent.objects.filter(registre=registre, event_type="SEANCE_MODIFIEE").exists()


@pytest.mark.django_db
def test_cloture_attend_regeneration_et_voit_la_nouvelle_seance(seance_publiee_commise):
    """Ordre inverse : le verrou subsiste jusqu'au commit de réconciliation."""
    seance_id, module_id, registre_id, identifiant = seance_publiee_commise
    regeneration_en_cours = threading.Event()
    liberer_regeneration = threading.Event()
    pid_regeneration = queue.Queue(maxsize=1)
    pid_cloture = queue.Queue(maxsize=1)

    def regenerer():
        def executer():
            groupe_id = Seance.objects.get(pk=seance_id).groupe_id
            pid_regeneration.put(connection.connection.get_backend_pid())
            with transaction.atomic():
                sanctuarisees, registres = preparer_regeneration_groupe(groupe_id)
                assert not sanctuarisees
                nouvelle = Seance.objects.create(
                    groupe_id=groupe_id,
                    module_id=module_id,
                    date=datetime.date(2035, 1, 5),
                    heure_debut=datetime.time(9),
                    heure_fin=datetime.time(11),
                    duree_minutes=120,
                )
                reconcilier_registres_apres_regeneration(groupe_id, [nouvelle], registres)
                regeneration_en_cours.set()
                if not liberer_regeneration.wait(timeout=8):
                    raise TimeoutError("Le test n'a pas libéré la régénération.")
                return nouvelle.pk

        return _dans_fil(executer)

    def cloturer():
        def notifier():
            pid_cloture.put(connection.connection.get_backend_pid())
            return notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE", nb_pointages=1)

        return _dans_fil(notifier)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        avenir_regeneration = executeur.submit(regenerer)
        try:
            assert regeneration_en_cours.wait(timeout=8)
            bloqueur = pid_regeneration.get(timeout=8)
            avenir_cloture = executeur.submit(cloturer)
            bloque = pid_cloture.get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "La clôture n'attend pas la transaction de régénération."
        finally:
            liberer_regeneration.set()
        nouvelle_id = avenir_regeneration.result(timeout=30)
        avenir_cloture.result(timeout=30)

    registre = SeancePublicationRegistry.objects.get(pk=registre_id)
    assert (registre.seance_id, registre.statut, registre.etat_pointage, registre.version) == (
        nouvelle_id,
        "CLOTUREE",
        "CLOTUREE",
        3,
    )
    modification = SyncOutboxEvent.objects.get(registre=registre, event_type="SEANCE_MODIFIEE")
    cloture = SyncOutboxEvent.objects.get(registre=registre, event_type="SEANCE_CLOTUREE")
    assert (modification.seance_version, cloture.seance_version) == (2, 3)
    assert cloture.payload["seance_syget_id"] == nouvelle_id
    assert cloture.payload["programmation"]["heure_debut"] == "09:00"


@pytest.mark.django_db
def test_regeneration_relit_la_seance_modifiee_pendant_l_attente(seance_publiee_commise):
    seance_id, module_id, registre_id, _ = seance_publiee_commise
    modification_en_cours = threading.Event()
    liberer_modification = threading.Event()
    pid_modification = queue.Queue(maxsize=1)
    pid_regeneration = queue.Queue(maxsize=1)

    def modifier():
        def executer():
            pid_modification.put(connection.connection.get_backend_pid())
            with transaction.atomic():
                registre = SeancePublicationRegistry.objects.select_for_update().get(pk=registre_id)
                seance = Seance.objects.get(pk=seance_id)
                avant = sync_presences._empreinte_metier_seance(seance, registre)
                seance.heure_debut, seance.heure_fin = datetime.time(13), datetime.time(17)
                seance.duree_minutes = 240
                seance.save(update_fields=["heure_debut", "heure_fin", "duree_minutes"])
                enregistrer_modification_seance(seance, empreinte_avant=avant)
                modification_en_cours.set()
                if not liberer_modification.wait(timeout=8):
                    raise TimeoutError("Le test n'a pas libéré la modification.")

        return _dans_fil(executer)

    def regenerer():
        def executer():
            groupe_id = Seance.objects.get(pk=seance_id).groupe_id
            pid_regeneration.put(connection.connection.get_backend_pid())
            with transaction.atomic():
                sanctuarisees, registres = preparer_regeneration_groupe(groupe_id)
                assert not sanctuarisees
                nouvelle = Seance.objects.create(
                    groupe_id=groupe_id,
                    module_id=module_id,
                    date=datetime.date(2035, 1, 5),
                    heure_debut=datetime.time(8),
                    heure_fin=datetime.time(10),
                    duree_minutes=120,
                )
                reconcilier_registres_apres_regeneration(groupe_id, [nouvelle], registres)
                return nouvelle.pk

        return _dans_fil(executer)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        avenir_modification = executeur.submit(modifier)
        try:
            assert modification_en_cours.wait(timeout=8)
            bloqueur = pid_modification.get(timeout=8)
            avenir_regeneration = executeur.submit(regenerer)
            bloque = pid_regeneration.get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "La régénération n'attend pas la modification."
        finally:
            liberer_modification.set()
        avenir_modification.result(timeout=30)
        nouvelle_id = avenir_regeneration.result(timeout=30)

    registre = SeancePublicationRegistry.objects.get(pk=registre_id)
    assert (registre.seance_id, registre.statut, registre.version) == (nouvelle_id, "MODIFIEE", 3)
    modifications = list(
        SyncOutboxEvent.objects.filter(registre=registre, event_type="SEANCE_MODIFIEE").order_by("seance_version")
    )
    assert [(e.seance_version, e.payload["programmation"]["heure_debut"]) for e in modifications] == [
        (2, "13:00"),
        (3, "08:00"),
    ]


@pytest.mark.django_db
def test_reprogrammation_concurrente_ne_retrograde_pas_la_cloture(seance_publiee_commise, monkeypatch):
    seance_id, _, registre_id, identifiant = seance_publiee_commise
    formation_id = SeancePublicationRegistry.objects.get(pk=registre_id).formation_id
    origine_id = _seul_fil(
        lambda: SeancePublicationRegistry.objects.create(
            formation_id=formation_id, statut="ANNULEE", est_publiee_au_moins_une_fois=True
        ).pk
    )
    cloture_en_cours = threading.Event()
    liberer_cloture = threading.Event()
    pid_cloture = queue.Queue(maxsize=1)
    pid_reprogrammation = queue.Queue(maxsize=1)
    emettre_original = sync_presences._emettre_evenement_outbox

    def suspendre_cloture(registre, event_type):
        if event_type == "SEANCE_CLOTUREE":
            cloture_en_cours.set()
            if not liberer_cloture.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la clôture.")
        return emettre_original(registre, event_type)

    monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", suspendre_cloture)

    def cloturer():
        def notifier():
            pid_cloture.put(connection.connection.get_backend_pid())
            return notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE", nb_pointages=1)

        return _dans_fil(notifier)

    def reprogrammer():
        def executer():
            origine = SeancePublicationRegistry.objects.get(pk=origine_id)
            cible = Seance.objects.get(pk=seance_id)
            pid_reprogrammation.put(connection.connection.get_backend_pid())
            try:
                reprogrammer_seance_annulee(origine, cible)
            except ValidationError:
                return "refusee"
            return "acceptee"

        return _dans_fil(executer)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        avenir_cloture = executeur.submit(cloturer)
        try:
            assert cloture_en_cours.wait(timeout=8)
            bloqueur = pid_cloture.get(timeout=8)
            avenir_reprogrammation = executeur.submit(reprogrammer)
            bloque = pid_reprogrammation.get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "La reprogrammation n'attend pas le verrou de clôture."
        finally:
            liberer_cloture.set()
        avenir_cloture.result(timeout=30)
        assert avenir_reprogrammation.result(timeout=30) == "refusee"

    registre = SeancePublicationRegistry.objects.get(pk=registre_id)
    assert (registre.statut, registre.etat_pointage, registre.version, registre.seance_origine_id) == (
        "CLOTUREE",
        "CLOTUREE",
        2,
        None,
    )
    assert InstantaneAttendusSeance.objects.filter(registre=registre, motif="CLOTURE").count() == 1
    assert not SyncOutboxEvent.objects.filter(registre=registre, event_type="SEANCE_REPROGRAMMEE").exists()


@pytest.mark.django_db
def test_deux_premieres_publications_reutilisent_le_meme_registre(seance_publiee_commise, monkeypatch):
    """La ligne de séance existe avant la première création de registre."""
    seance_id, module_id, _, _ = seance_publiee_commise

    def creer_cible():
        groupe_id = Seance.objects.get(pk=seance_id).groupe_id
        return Seance.objects.create(
            groupe_id=groupe_id,
            module_id=module_id,
            date=datetime.date(2035, 1, 6),
            heure_debut=datetime.time(8),
            heure_fin=datetime.time(10),
            duree_minutes=120,
        ).pk

    cible_id = _seul_fil(creer_cible)
    publication_en_cours = threading.Event()
    liberer_publication = threading.Event()
    pid_premier = queue.Queue(maxsize=1)
    pid_second = queue.Queue(maxsize=1)
    emettre_original = sync_presences._emettre_evenement_outbox

    def suspendre_publication(registre, event_type):
        if registre.seance_id == cible_id and event_type == "SEANCE_PUBLIEE":
            publication_en_cours.set()
            if not liberer_publication.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la première publication.")
        return emettre_original(registre, event_type)

    monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", suspendre_publication)

    def publier(file_pid):
        def executer():
            cible = Seance.objects.get(pk=cible_id)
            file_pid.put(connection.connection.get_backend_pid())
            registre, evenement = publier_seance(cible)
            return registre.pk, evenement.pk

        return _dans_fil(executer)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        avenir_premier = executeur.submit(publier, pid_premier)
        try:
            assert publication_en_cours.wait(timeout=8)
            bloqueur = pid_premier.get(timeout=8)
            avenir_second = executeur.submit(publier, pid_second)
            bloque = pid_second.get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "La seconde publication n'attend pas la première."
        finally:
            liberer_publication.set()
        premier = avenir_premier.result(timeout=30)
        second = avenir_second.result(timeout=30)

    assert premier == second
    assert SeancePublicationRegistry.objects.filter(seance_id=cible_id).count() == 1
    assert SyncOutboxEvent.objects.filter(registre_id=premier[0], event_type="SEANCE_PUBLIEE").count() == 1
    assert InstantaneAttendusSeance.objects.filter(registre_id=premier[0], motif="PUBLICATION").count() == 1


@pytest.mark.django_db
def test_publications_concurrentes_de_seances_distinctes_attribuent_des_cles_distinctes(
    seance_publiee_commise, monkeypatch
):
    seance_id, module_id, _, _ = seance_publiee_commise

    def creer_cibles():
        groupe_id = Seance.objects.get(pk=seance_id).groupe_id
        return [
            Seance.objects.create(
                groupe_id=groupe_id,
                module_id=module_id,
                date=datetime.date(2035, 1, jour),
                heure_debut=datetime.time(8),
                heure_fin=datetime.time(10),
                duree_minutes=120,
            ).pk
            for jour in (6, 7)
        ]

    cible_1, cible_2 = _seul_fil(creer_cibles)
    premiere_cle_calculee = threading.Event()
    liberer_premier = threading.Event()
    pid_premier = queue.Queue(maxsize=1)
    pid_second = queue.Queue(maxsize=1)
    calculer_original = sync_presences._cle_logique_disponible

    def suspendre_calcul(seance, rang):
        cle = calculer_original(seance, rang)
        if seance.pk == cible_1:
            premiere_cle_calculee.set()
            if not liberer_premier.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré le premier calcul de clé.")
        return cle

    monkeypatch.setattr(sync_presences, "_cle_logique_disponible", suspendre_calcul)

    def publier(cible_id, file_pid):
        def executer():
            cible = Seance.objects.get(pk=cible_id)
            file_pid.put(connection.connection.get_backend_pid())
            registre, evenement = publier_seance(cible)
            return registre.pk, evenement.pk

        return _dans_fil(executer)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        avenir_premier = executeur.submit(publier, cible_1, pid_premier)
        try:
            assert premiere_cle_calculee.wait(timeout=8)
            bloqueur = pid_premier.get(timeout=8)
            avenir_second = executeur.submit(publier, cible_2, pid_second)
            bloque = pid_second.get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "Le second choix de clé n'attend pas le premier."
        finally:
            liberer_premier.set()
        premier = avenir_premier.result(timeout=30)
        second = avenir_second.result(timeout=30)

    cles = list(
        SeancePublicationRegistry.objects.filter(pk__in=[premier[0], second[0]]).values_list("cle_logique", flat=True)
    )
    assert len(cles) == 2 and len(set(cles)) == 2
    assert SyncOutboxEvent.objects.filter(pk__in=[premier[1], second[1]], event_type="SEANCE_PUBLIEE").count() == 2


@pytest.mark.django_db
def test_publication_groupe_et_publication_individuelle_sans_interblocage(seance_publiee_commise, monkeypatch):
    """Une publication du groupe et celle d'une séance absente partagent les verrous."""
    seance_id, module_id, _, _ = seance_publiee_commise

    def creer_cibles():
        groupe_id = Seance.objects.get(pk=seance_id).groupe_id
        cibles = [
            Seance.objects.create(
                groupe_id=groupe_id,
                module_id=module_id,
                date=datetime.date(2035, 1, jour),
                heure_debut=datetime.time(8),
                heure_fin=datetime.time(10),
                duree_minutes=120,
            ).pk
            for jour in (6, 7)
        ]
        return groupe_id, *cibles

    groupe_id, cible_1, cible_2 = _seul_fil(creer_cibles)
    premier_calcul = threading.Event()
    liberer_groupe = threading.Event()
    pid_groupe = queue.Queue(maxsize=1)
    pid_individuel = queue.Queue(maxsize=1)
    calculer_original = sync_presences._cle_logique_disponible

    def suspendre_calcul(seance, rang):
        cle = calculer_original(seance, rang)
        if seance.pk == cible_1:
            premier_calcul.set()
            if not liberer_groupe.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la publication du groupe.")
        return cle

    monkeypatch.setattr(sync_presences, "_cle_logique_disponible", suspendre_calcul)

    def publier_groupe():
        def executer():
            groupe = Groupe.objects.get(pk=groupe_id)
            pid_groupe.put(connection.connection.get_backend_pid())
            return [evt.pk for evt in publier_planning_groupe(groupe)]

        return _dans_fil(executer)

    def publier_individuellement():
        def executer():
            cible = Seance.objects.get(pk=cible_2)
            pid_individuel.put(connection.connection.get_backend_pid())
            registre, evenement = publier_seance(cible)
            return registre.pk, evenement.pk

        return _dans_fil(executer)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        avenir_groupe = executeur.submit(publier_groupe)
        try:
            assert premier_calcul.wait(timeout=8)
            bloqueur = pid_groupe.get(timeout=8)
            avenir_individuel = executeur.submit(publier_individuellement)
            bloque = pid_individuel.get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "La publication individuelle n'attend pas le groupe."
        finally:
            liberer_groupe.set()
        evenements_groupe = avenir_groupe.result(timeout=30)
        registre_id, evenement_id = avenir_individuel.result(timeout=30)

    assert evenement_id in evenements_groupe
    assert SeancePublicationRegistry.objects.filter(seance_id=cible_2).count() == 1
    assert SyncOutboxEvent.objects.filter(registre_id=registre_id, event_type="SEANCE_PUBLIEE").count() == 1
    cles = list(
        SeancePublicationRegistry.objects.filter(seance_id__in=[cible_1, cible_2]).values_list("cle_logique", flat=True)
    )
    assert len(cles) == 2 and len(set(cles)) == 2


def _administrateur_temporaire():
    return _seul_fil(lambda: get_user_model().objects.create_superuser("u" + uuid.uuid4().hex, password="fictif").pk)


def _nettoyer_administrateur_temporaire(user_id, cle_session):
    def nettoyer():
        if not cle_session.empty():
            Session.objects.filter(session_key=cle_session.get_nowait()).delete()
        get_user_model().objects.filter(pk=user_id).delete()

    _seul_fil(nettoyer)


def _patch_api_dans_fil(user_id, cle_session, pid, seance_id):
    def requete():
        client = Client()
        client.force_login(get_user_model().objects.get(pk=user_id))
        cle_session.put(client.session.session_key)
        pid.put(connection.connection.get_backend_pid())
        return client.patch(
            reverse("api_seance_detail", kwargs={"pk": seance_id}),
            data=json.dumps({"heure_fin": "11:00"}),
            content_type="application/json",
        ).status_code

    return _dans_fil(requete)


@pytest.mark.django_db
@pytest.mark.parametrize("premiere_operation", ["cloture", "patch"])
def test_patch_api_et_cloture_sont_serialises(seance_publiee_commise, monkeypatch, premiere_operation):
    seance_id, _, registre_id, identifiant = seance_publiee_commise
    premier_en_cours = threading.Event()
    liberer_premier = threading.Event()
    pid_patch = queue.Queue(maxsize=1)
    pid_cloture = queue.Queue(maxsize=1)
    cle_session = queue.Queue(maxsize=1)
    user_id = _administrateur_temporaire()
    emettre_original = sync_presences._emettre_evenement_outbox
    enregistrer_original = sync_presences.enregistrer_modification_seance

    def suspendre_cloture(registre, event_type):
        if event_type == "SEANCE_CLOTUREE":
            premier_en_cours.set()
            if not liberer_premier.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la clôture.")
        return emettre_original(registre, event_type)

    def suspendre_patch(*args, **kwargs):
        premier_en_cours.set()
        if not liberer_premier.wait(timeout=8):
            raise TimeoutError("Le test n'a pas libéré le PATCH.")
        return enregistrer_original(*args, **kwargs)

    if premiere_operation == "cloture":
        monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", suspendre_cloture)
    else:
        monkeypatch.setattr(sync_presences, "enregistrer_modification_seance", suspendre_patch)

    def patcher():
        return _patch_api_dans_fil(user_id, cle_session, pid_patch, seance_id)

    def cloturer():
        def notifier():
            pid_cloture.put(connection.connection.get_backend_pid())
            return notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE", nb_pointages=1)

        return _dans_fil(notifier)

    try:
        with ThreadPoolExecutor(max_workers=2) as executeur:
            premiere = executeur.submit(cloturer if premiere_operation == "cloture" else patcher)
            try:
                assert premier_en_cours.wait(timeout=8)
                bloqueur = (pid_cloture if premiere_operation == "cloture" else pid_patch).get(timeout=8)
                seconde = executeur.submit(patcher if premiere_operation == "cloture" else cloturer)
                bloque = (pid_patch if premiere_operation == "cloture" else pid_cloture).get(timeout=8)
                assert _attendre_blocage(bloque, bloqueur), "La seconde opération n'attend pas le verrou."
            finally:
                liberer_premier.set()
            premier_resultat = premiere.result(timeout=30)
            second_resultat = seconde.result(timeout=30)

        seance = Seance.objects.get(pk=seance_id)
        registre = SeancePublicationRegistry.objects.get(pk=registre_id)
        assert (registre.statut, registre.etat_pointage) == ("CLOTUREE", "CLOTUREE")
        if premiere_operation == "cloture":
            assert second_resultat == 409
            assert seance.heure_fin == datetime.time(10) and registre.version == 2
            assert not SyncOutboxEvent.objects.filter(registre=registre, event_type="SEANCE_MODIFIEE").exists()
        else:
            assert premier_resultat == 200
            assert seance.heure_fin == datetime.time(11) and registre.version == 3
            modification = SyncOutboxEvent.objects.get(registre=registre, event_type="SEANCE_MODIFIEE")
            cloture = SyncOutboxEvent.objects.get(registre=registre, event_type="SEANCE_CLOTUREE")
            assert (modification.seance_version, cloture.seance_version) == (2, 3)
            assert cloture.payload["programmation"]["heure_fin"] == "11:00"
    finally:
        _nettoyer_administrateur_temporaire(user_id, cle_session)


@pytest.mark.django_db
@pytest.mark.parametrize("premiere_operation", ["publication", "patch"])
def test_patch_api_et_premiere_publication_sont_serialises(seance_publiee_commise, monkeypatch, premiere_operation):
    from config.api_views import SeanceDetailAPIView

    seance_id, _, registre_id, _ = seance_publiee_commise
    _seul_fil(lambda: SeancePublicationRegistry.objects.filter(pk=registre_id).delete())
    premier_en_cours = threading.Event()
    liberer_premier = threading.Event()
    pid_patch = queue.Queue(maxsize=1)
    pid_publication = queue.Queue(maxsize=1)
    cle_session = queue.Queue(maxsize=1)
    user_id = _administrateur_temporaire()
    emettre_original = sync_presences._emettre_evenement_outbox
    appliquer_original = SeanceDetailAPIView._appliquer_patch

    def suspendre_publication(registre, event_type):
        if event_type == "SEANCE_PUBLIEE":
            premier_en_cours.set()
            if not liberer_premier.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la publication.")
        return emettre_original(registre, event_type)

    def suspendre_patch(self, seance, registre, empreinte_avant, raw):
        assert registre is None
        premier_en_cours.set()
        if not liberer_premier.wait(timeout=8):
            raise TimeoutError("Le test n'a pas libéré le PATCH.")
        return appliquer_original(self, seance, registre, empreinte_avant, raw)

    if premiere_operation == "publication":
        monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", suspendre_publication)
    else:
        monkeypatch.setattr(SeanceDetailAPIView, "_appliquer_patch", suspendre_patch)

    def patcher():
        return _patch_api_dans_fil(user_id, cle_session, pid_patch, seance_id)

    def publier():
        def operation():
            seance = Seance.objects.get(pk=seance_id)
            pid_publication.put(connection.connection.get_backend_pid())
            return publier_seance(seance)

        return _dans_fil(operation)

    try:
        with ThreadPoolExecutor(max_workers=2) as executeur:
            premiere = executeur.submit(publier if premiere_operation == "publication" else patcher)
            try:
                assert premier_en_cours.wait(timeout=8)
                bloqueur = (pid_publication if premiere_operation == "publication" else pid_patch).get(timeout=8)
                seconde = executeur.submit(patcher if premiere_operation == "publication" else publier)
                bloque = (pid_patch if premiere_operation == "publication" else pid_publication).get(timeout=8)
                assert _attendre_blocage(bloque, bloqueur), "La seconde opération n'attend pas le verrou de séance."
            finally:
                liberer_premier.set()
            premier_resultat = premiere.result(timeout=30)
            second_resultat = seconde.result(timeout=30)

        assert (second_resultat if premiere_operation == "publication" else premier_resultat) == 200
        seance = Seance.objects.get(pk=seance_id)
        registre = SeancePublicationRegistry.objects.get(seance_id=seance_id)
        assert seance.heure_fin == datetime.time(11) and registre.snapshot_heure_fin == datetime.time(11)
        if premiere_operation == "publication":
            assert registre.version == 2
            modification = SyncOutboxEvent.objects.get(registre=registre, event_type="SEANCE_MODIFIEE")
            assert modification.payload["programmation"]["heure_fin"] == "11:00"
        else:
            assert registre.version == 1
            evenement = SyncOutboxEvent.objects.get(registre=registre, event_type="SEANCE_PUBLIEE")
            assert evenement.payload["programmation"]["heure_fin"] == "11:00"
            assert not SyncOutboxEvent.objects.filter(registre=registre, event_type="SEANCE_MODIFIEE").exists()
    finally:
        _nettoyer_administrateur_temporaire(user_id, cle_session)


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["modification", "suppression", "suppression_lot"])
def test_admin_refuse_publication_commise_pendant_operation(seance_publiee_commise, monkeypatch, operation):
    seance_id, module_id, registre_id, _ = seance_publiee_commise
    _seul_fil(lambda: SeancePublicationRegistry.objects.filter(pk=registre_id).delete())
    publication_en_cours = threading.Event()
    liberer_publication = threading.Event()
    pid_publication = queue.Queue(maxsize=1)
    pid_admin = queue.Queue(maxsize=1)
    cle_session = queue.Queue(maxsize=1)
    user_id = _administrateur_temporaire()
    emettre_original = sync_presences._emettre_evenement_outbox

    def suspendre_publication(registre, event_type):
        if event_type == "SEANCE_PUBLIEE":
            publication_en_cours.set()
            if not liberer_publication.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la publication.")
        return emettre_original(registre, event_type)

    monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", suspendre_publication)

    def publier():
        def operation():
            seance = Seance.objects.get(pk=seance_id)
            pid_publication.put(connection.connection.get_backend_pid())
            return publier_seance(seance)

        return _dans_fil(operation)

    def modifier_admin():
        def requete():
            client = Client()
            client.force_login(get_user_model().objects.get(pk=user_id))
            cle_session.put(client.session.session_key)
            pid_admin.put(connection.connection.get_backend_pid())
            if operation == "suppression":
                return client.post(
                    reverse("admin:seances_seance_delete", args=[seance_id]), {"post": "yes"}
                ).status_code
            if operation == "suppression_lot":
                return client.post(
                    reverse("admin:seances_seance_changelist"),
                    {"action": "delete_selected", "_selected_action": [str(seance_id)], "post": "yes"},
                ).status_code
            return client.post(
                reverse("admin:seances_seance_change", args=[seance_id]),
                {
                    "groupe": Seance.objects.get(pk=seance_id).groupe_id,
                    "module": module_id,
                    "date": "2035-01-05",
                    "heure_debut": "08:00:00",
                    "heure_fin": "11:00:00",
                    "duree_minutes": "180",
                    "_save": "Enregistrer",
                },
            ).status_code

        return _dans_fil(requete)

    try:
        with ThreadPoolExecutor(max_workers=2) as executeur:
            publication = executeur.submit(publier)
            try:
                assert publication_en_cours.wait(timeout=8)
                bloqueur = pid_publication.get(timeout=8)
                modification = executeur.submit(modifier_admin)
                bloque = pid_admin.get(timeout=8)
                assert _attendre_blocage(bloque, bloqueur), "L'admin n'attend pas le verrou de la publication."
            finally:
                liberer_publication.set()
            publication.result(timeout=30)
            assert modification.result(timeout=30) == 403

        seance = Seance.objects.get(pk=seance_id)
        registre = SeancePublicationRegistry.objects.get(seance_id=seance_id)
        assert seance.heure_fin == datetime.time(10) and registre.snapshot_heure_fin == datetime.time(10)
        assert registre.version == 1 and registre.evenements_sync.count() == 1
        from django.contrib.admin.models import LogEntry

        assert not LogEntry.objects.filter(user_id=user_id, object_id=str(seance_id)).exists()
    finally:
        _nettoyer_administrateur_temporaire(user_id, cle_session)
