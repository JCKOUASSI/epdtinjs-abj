"""Courses ciblées sur un PostgreSQL jetable ; aucun transport réseau réel.

Ces essais ne sont activés qu'avec tests.settings_postgres_jetable. Les lignes
utilisées sont créées et nettoyées sur des connexions distinctes en autocommit,
car la fixture standard db encapsule le fil principal dans une transaction.
"""

from __future__ import annotations

import datetime
import importlib
import json
import os
import queue
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, OperationalError, close_old_connections, connection, connections, transaction
from django.db.models.deletion import ProtectedError
from django.test import Client
from django.urls import reverse

from apps.auditeurs.models import Auditeur
from apps.formations import views as formation_views
from apps.formations.models import AffectationFormateurGroupe, Formateur, Formation, FormationModule, Inscription
from apps.formations.repositories import FormationRepository
from apps.formations.views import _appliquer_formateur_aux_seances
from apps.groupes.models import Groupe, GroupeAuditeur
from apps.groupes.repositories import ConfigGroupeRepository, GroupeRepository, JourCoursRepository
from apps.groupes.services import GroupeService
from apps.injs_lmd import api_views as interop_api
from apps.injs_lmd import signals as interop_signals
from apps.injs_lmd.models import (
    InstantaneAttendusSeance,
    NotificationPointageEnQuarantaine,
    SeancePublicationRegistry,
    SyncOutboxEvent,
)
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
from apps.parametrage.models import Batiment, Salle, Site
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
            registre = SeancePublicationRegistry.objects.create(
                formation=formation, statut="PUBLIEE", est_publiee_au_moins_une_fois=True
            )
            # Le registre de livraison est détaché d'une séance, mais il doit
            # posséder un événement courant cohérent pour les tests qui le font
            # aussi progresser par callback ou dépublication.
            evenement = sync_presences._emettre_evenement_outbox(registre, "SEANCE_PUBLIEE")
            return evenement.pk, evenement.idempotency_key, formation.pk, type_formation.pk

    evenement_id, cle, formation_id, type_id = _seul_fil(creer)
    try:
        # Le test ne doit pas expédier même fictivement un autre événement présent.
        assert list(SyncOutboxEvent.objects.values_list("pk", flat=True)) == [evenement_id]
        yield evenement_id, cle
    finally:

        def nettoyer():
            with transaction.atomic():
                # Cette formation et tous ses registres ont été créés uniquement
                # pour ce test, dans le cluster jetable. La protection normale
                # des parents exige de retirer explicitement ces données fictives.
                NotificationPointageEnQuarantaine.objects.filter(registre__formation_id=formation_id).delete()
                SeancePublicationRegistry.objects.filter(formation_id=formation_id).delete()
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
                # Uniquement cette formation fictive du cluster jetable. Les
                # scénarios de première publication peuvent remplacer le registre
                # initial : retirer tous ceux créés pour ce test avant le parent.
                NotificationPointageEnQuarantaine.objects.filter(registre__formation_id=formation_id).delete()
                SeancePublicationRegistry.objects.filter(formation_id=formation_id).delete()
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
    synchroniser_original = sync_presences.synchroniser_snapshot_registre
    synchronisations = []

    def suspendre_publication(registre, event_type):
        if registre.seance_id == cible_id and event_type == "SEANCE_PUBLIEE":
            publication_en_cours.set()
            if not liberer_publication.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la première publication.")
        return emettre_original(registre, event_type)

    def surveiller_synchronisation(seance, **kwargs):
        if seance.pk == cible_id:
            synchronisations.append(threading.get_ident())
        return synchroniser_original(seance, **kwargs)

    monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", suspendre_publication)
    monkeypatch.setattr(sync_presences, "synchroniser_snapshot_registre", surveiller_synchronisation)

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
    # Après l'attente du parent, le second appel a vu le registre publié et n'a
    # pas resynchronisé ce qui était déjà un rejeu.
    assert len(synchronisations) == 1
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
    seance_id, module_id, registre_initial_id, _ = seance_publiee_commise

    def preparer_premiere_publication_coherente():
        # La fixture générique de livraison utilise volontairement une clé et un
        # payload simplifiés. Ce test exerce un vrai rejeu lors du lot : repartir
        # de son brouillon fictif et faire émettre l'événement par le service.
        with transaction.atomic():
            SyncOutboxEvent.objects.filter(registre_id=registre_initial_id).delete()
            SeancePublicationRegistry.objects.filter(pk=registre_initial_id).update(
                statut="BROUILLON", est_publiee_au_moins_une_fois=False, dernier_payload={}
            )
            publier_seance(Seance.objects.get(pk=seance_id))

    _seul_fil(preparer_premiere_publication_coherente)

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
            if not premier_calcul.wait(timeout=8):
                # Faire remonter une erreur du premier fil plutôt que masquer
                # son diagnostic derrière un simple timeout de synchronisation.
                avenir_groupe.result(timeout=1)
                pytest.fail("La publication du groupe n'a pas atteint le calcul attendu.")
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


def _creer_formateur_commis():
    token = uuid.uuid4().hex
    return _seul_fil(
        lambda: Formateur.objects.create(numero="TEST-" + token[:20], nom="Concurrent", prenom="Fictif").pk
    )


def _nettoyer_formateur_fictif(formateur_id, seance_id):
    def nettoyer():
        with transaction.atomic():
            # Uniquement le registre et le formateur créés dans ce scénario.
            SeancePublicationRegistry.objects.filter(seance_id=seance_id).delete()
            Formateur.objects.filter(pk=formateur_id).delete()

    _seul_fil(nettoyer)


@pytest.mark.django_db
@pytest.mark.parametrize("premiere_operation", ["cloture", "affectation"])
def test_affectation_rup_et_cloture_sont_serialisees(seance_publiee_commise, monkeypatch, premiere_operation):
    seance_id, module_id, registre_id, identifiant = seance_publiee_commise
    groupe_id = Seance.objects.get(pk=seance_id).groupe_id
    formateur_id = _creer_formateur_commis()
    premier_en_cours = threading.Event()
    liberer_premier = threading.Event()
    pid_cloture = queue.Queue(maxsize=1)
    pid_affectation = queue.Queue(maxsize=1)
    emettre_original = sync_presences._emettre_evenement_outbox
    type_a_suspendre = "SEANCE_CLOTUREE" if premiere_operation == "cloture" else "SEANCE_MODIFIEE"

    def suspendre(registre, event_type):
        if event_type == type_a_suspendre:
            premier_en_cours.set()
            if not liberer_premier.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la première opération.")
        return emettre_original(registre, event_type)

    monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", suspendre)

    def cloturer():
        def operation():
            connection.ensure_connection()
            pid_cloture.put(connection.connection.get_backend_pid())
            notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE", nb_pointages=1)
            return "cloturee"

        return _dans_fil(operation)

    def affecter():
        def operation():
            connection.ensure_connection()
            pid_affectation.put(connection.connection.get_backend_pid())
            try:
                _appliquer_formateur_aux_seances(groupe_id, module_id, Formateur.objects.get(pk=formateur_id))
                return "modifiee"
            except ValidationError:
                return "refusee"

        return _dans_fil(operation)

    try:
        with ThreadPoolExecutor(max_workers=2) as executeur:
            premiere = executeur.submit(cloturer if premiere_operation == "cloture" else affecter)
            try:
                assert premier_en_cours.wait(timeout=8)
                bloqueur = (pid_cloture if premiere_operation == "cloture" else pid_affectation).get(timeout=8)
                seconde = executeur.submit(affecter if premiere_operation == "cloture" else cloturer)
                bloque = (pid_affectation if premiere_operation == "cloture" else pid_cloture).get(timeout=8)
                assert _attendre_blocage(bloque, bloqueur), "La seconde opération n'attend pas le verrou."
            finally:
                liberer_premier.set()
            premier_resultat = premiere.result(timeout=30)
            second_resultat = seconde.result(timeout=30)

        seance = Seance.objects.get(pk=seance_id)
        registre = SeancePublicationRegistry.objects.get(pk=registre_id)
        assert registre.statut == "CLOTUREE" and registre.etat_pointage == "CLOTUREE"
        if premiere_operation == "cloture":
            assert (premier_resultat, second_resultat) == ("cloturee", "refusee")
            assert seance.formateur_referentiel_id is None and registre.version == 2
            assert not registre.evenements_sync.filter(event_type="SEANCE_MODIFIEE").exists()
        else:
            assert (premier_resultat, second_resultat) == ("modifiee", "cloturee")
            assert seance.formateur_referentiel_id == formateur_id and registre.version == 3
            modification = registre.evenements_sync.get(event_type="SEANCE_MODIFIEE")
            cloture = registre.evenements_sync.get(event_type="SEANCE_CLOTUREE")
            assert (modification.seance_version, cloture.seance_version) == (2, 3)
            assert cloture.payload["enseignant"]["syget_formateur_id"] == formateur_id
    finally:
        _nettoyer_formateur_fictif(formateur_id, seance_id)


@pytest.mark.django_db
@pytest.mark.parametrize("premiere_operation", ["publication", "affectation"])
def test_affectation_rup_et_premiere_publication_sont_serialisees(
    seance_publiee_commise, monkeypatch, premiere_operation
):
    seance_id, module_id, registre_id, _ = seance_publiee_commise
    groupe_id = Seance.objects.get(pk=seance_id).groupe_id
    _seul_fil(lambda: SeancePublicationRegistry.objects.filter(pk=registre_id).delete())
    formateur_id = _creer_formateur_commis()
    premier_en_cours = threading.Event()
    liberer_premier = threading.Event()
    pid_publication = queue.Queue(maxsize=1)
    pid_affectation = queue.Queue(maxsize=1)
    emettre_original = sync_presences._emettre_evenement_outbox
    verifier_original = sync_presences.verifier_seance_modifiable

    def suspendre_publication(registre, event_type):
        if event_type == "SEANCE_PUBLIEE":
            premier_en_cours.set()
            if not liberer_premier.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la publication.")
        return emettre_original(registre, event_type)

    def suspendre_affectation(seance_ou_registre, **kwargs):
        if isinstance(seance_ou_registre, Seance) and seance_ou_registre.pk == seance_id:
            premier_en_cours.set()
            if not liberer_premier.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré l'affectation.")
        return verifier_original(seance_ou_registre, **kwargs)

    if premiere_operation == "publication":
        monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", suspendre_publication)
    else:
        monkeypatch.setattr(sync_presences, "verifier_seance_modifiable", suspendre_affectation)

    def publier():
        def operation():
            connection.ensure_connection()
            pid_publication.put(connection.connection.get_backend_pid())
            publier_seance(Seance.objects.get(pk=seance_id))
            return "publiee"

        return _dans_fil(operation)

    def affecter():
        def operation():
            connection.ensure_connection()
            pid_affectation.put(connection.connection.get_backend_pid())
            try:
                _appliquer_formateur_aux_seances(groupe_id, module_id, Formateur.objects.get(pk=formateur_id))
                return "modifiee"
            except ValidationError:
                return "refusee"

        return _dans_fil(operation)

    try:
        with ThreadPoolExecutor(max_workers=2) as executeur:
            premiere = executeur.submit(publier if premiere_operation == "publication" else affecter)
            try:
                assert premier_en_cours.wait(timeout=8)
                bloqueur = (pid_publication if premiere_operation == "publication" else pid_affectation).get(timeout=8)
                seconde = executeur.submit(affecter if premiere_operation == "publication" else publier)
                bloque = (pid_affectation if premiere_operation == "publication" else pid_publication).get(timeout=8)
                assert _attendre_blocage(bloque, bloqueur), "La seconde opération n'attend pas le verrou de séance."
            finally:
                liberer_premier.set()
            premier_resultat = premiere.result(timeout=30)
            second_resultat = seconde.result(timeout=30)

        seance = Seance.objects.get(pk=seance_id)
        registre = SeancePublicationRegistry.objects.get(seance_id=seance_id)
        evenement = registre.evenements_sync.get(event_type="SEANCE_PUBLIEE")
        assert registre.version == 1 and registre.evenements_sync.count() == 1
        if premiere_operation == "publication":
            assert (premier_resultat, second_resultat) == ("publiee", "refusee")
            assert seance.formateur_referentiel_id is None
            assert evenement.payload["enseignant"]["syget_formateur_id"] is None
        else:
            assert (premier_resultat, second_resultat) == ("modifiee", "publiee")
            assert seance.formateur_referentiel_id == formateur_id
            assert evenement.payload["enseignant"]["syget_formateur_id"] == formateur_id
    finally:
        _nettoyer_formateur_fictif(formateur_id, seance_id)


@pytest.fixture
def inscription_pour_reset_commise(seance_publiee_commise):
    """Assurer qu'un reset crée réellement un groupe, sans fuite vers les autres essais."""
    seance_id, module_id, _, _ = seance_publiee_commise

    def creer():
        with transaction.atomic():
            seance = Seance.objects.select_related("groupe__formation").get(pk=seance_id)
            formation = seance.groupe.formation
            fm = FormationModule.objects.get(formation=formation, module_id=module_id)
            auditeur = Auditeur.objects.create(
                matricule="RESET-" + uuid.uuid4().hex[:20], nom="Reset", prenom="Fictif", grade="A3"
            )
            Inscription.objects.create(formation=formation, formation_module=fm, auditeur=auditeur)
            return auditeur.pk

    auditeur_id = _seul_fil(creer)
    try:
        yield auditeur_id
    finally:
        _seul_fil(lambda: Auditeur.objects.filter(pk=auditeur_id).delete())


@pytest.mark.django_db
@pytest.mark.parametrize("parent", ["seance", "groupe", "formation", "reset", "reset_vide"])
@pytest.mark.parametrize("premiere_operation", ["publication", "suppression"])
def test_suppression_parent_et_premiere_publication_sont_serialisees(
    seance_publiee_commise, monkeypatch, request, parent, premiere_operation
):
    seance_id, module_id, registre_id, _ = seance_publiee_commise
    seance_initiale = Seance.objects.select_related("groupe").get(pk=seance_id)
    groupe_id, formation_id = seance_initiale.groupe_id, seance_initiale.groupe.formation_id
    auditeur_id = request.getfixturevalue("inscription_pour_reset_commise") if parent == "reset" else None
    _seul_fil(lambda: SeancePublicationRegistry.objects.filter(pk=registre_id).delete())
    premier_en_cours = threading.Event()
    liberer_premier = threading.Event()
    pid_publication = queue.Queue(maxsize=1)
    pid_suppression = queue.Queue(maxsize=1)
    emettre_original = sync_presences._emettre_evenement_outbox
    verifier_groupe_original = interop_signals._verifier_groupe_avant_suppression
    verifier_seance_original = interop_signals._verifier_seance_avant_suppression

    def suspendre_publication(registre, event_type):
        if event_type == "SEANCE_PUBLIEE":
            premier_en_cours.set()
            if not liberer_premier.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la publication.")
        return emettre_original(registre, event_type)

    def suspendre_suppression_groupe(groupe, using):
        verifier_groupe_original(groupe, using)
        if groupe.pk == groupe_id:
            premier_en_cours.set()
            if not liberer_premier.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la suppression.")

    def suspendre_suppression_seance(seance, using):
        verifier_seance_original(seance, using)
        if seance.pk == seance_id:
            premier_en_cours.set()
            if not liberer_premier.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la suppression.")

    if premiere_operation == "publication":
        monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", suspendre_publication)
    elif parent == "seance":
        monkeypatch.setattr(interop_signals, "_verifier_seance_avant_suppression", suspendre_suppression_seance)
    else:
        monkeypatch.setattr(interop_signals, "_verifier_groupe_avant_suppression", suspendre_suppression_groupe)

    def publier():
        def operation():
            connection.ensure_connection()
            pid_publication.put(connection.connection.get_backend_pid())
            try:
                publier_seance(Seance.objects.get(pk=seance_id))
                return "publiee"
            except ValidationError:
                return "refusee"

        return _dans_fil(operation)

    def supprimer():
        def operation():
            connection.ensure_connection()
            pid_suppression.put(connection.connection.get_backend_pid())
            try:
                if parent == "seance":
                    Seance.objects.filter(pk=seance_id).delete()
                elif parent == "groupe":
                    Groupe.objects.filter(pk=groupe_id).delete()
                elif parent == "formation":
                    FormationRepository().delete(formation_id)
                else:
                    nb_crees = GroupeService(
                        GroupeRepository(), ConfigGroupeRepository(), JourCoursRepository()
                    ).generer_automatiquement_par_grade(formation_id, reset=True)
                    return "supprimee" if nb_crees else "aucun_groupe"
                return "supprimee"
            except (PermissionDenied, ProtectedError, ValidationError):
                return "refusee"

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        premiere = executeur.submit(publier if premiere_operation == "publication" else supprimer)
        try:
            assert premier_en_cours.wait(timeout=8)
            bloqueur = (pid_publication if premiere_operation == "publication" else pid_suppression).get(timeout=8)
            seconde = executeur.submit(supprimer if premiere_operation == "publication" else publier)
            bloque = (pid_suppression if premiere_operation == "publication" else pid_publication).get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "La seconde opération n'attend pas le verrou de séance."
        finally:
            liberer_premier.set()
        premier_resultat = premiere.result(timeout=30)
        second_resultat = seconde.result(timeout=30)

    if premiere_operation == "publication":
        assert (premier_resultat, second_resultat) == ("publiee", "refusee")
        assert Groupe.objects.filter(pk=groupe_id).exists() and Seance.objects.filter(pk=seance_id).exists()
        assert FormationModule.objects.filter(formation_id=formation_id, module_id=module_id).exists()
        registre = SeancePublicationRegistry.objects.get(seance_id=seance_id)
        assert registre.statut == "PUBLIEE" and registre.evenements_sync.count() == 1
    elif parent == "reset_vide":
        # Le premier reset tient les verrous, mais annule sa suppression faute
        # d'inscription ; après l'attente, la publication peut donc réussir.
        assert (premier_resultat, second_resultat) == ("aucun_groupe", "publiee")
        assert Groupe.objects.filter(pk=groupe_id).exists() and Seance.objects.filter(pk=seance_id).exists()
        registre = SeancePublicationRegistry.objects.get(seance_id=seance_id)
        assert registre.statut == "PUBLIEE" and registre.evenements_sync.count() == 1
    else:
        assert (premier_resultat, second_resultat) == ("supprimee", "refusee")
        assert Groupe.objects.filter(pk=groupe_id).exists() == (parent == "seance")
        assert not Seance.objects.filter(pk=seance_id).exists()
        assert not SeancePublicationRegistry.objects.filter(seance_id=seance_id).exists()
        assert not SyncOutboxEvent.objects.exists()
        if parent == "reset":
            assert GroupeAuditeur.objects.filter(groupe__formation_id=formation_id, auditeur_id=auditeur_id).exists()


def _creer_references_pour_seance_commise(seance_id, *, lier_formateur):
    def creer():
        with transaction.atomic():
            token = uuid.uuid4().hex[:16]
            site = Site.objects.create(nom="Site fictif " + token)
            batiment = Batiment.objects.create(site=site, nom="Bâtiment fictif " + token)
            salle = Salle.objects.create(batiment=batiment, nom="Salle fictive " + token)
            formateur = Formateur.objects.create(numero="F-" + token, nom="Concurrent", prenom="Fictif")
            Seance.objects.filter(pk=seance_id).update(
                salle_id=salle.pk,
                salle_nom=salle.nom,
                site_nom="ANCIEN SITE",
                batiment_nom="ANCIEN BATIMENT",
                formateur_numero=formateur.numero,
                formateur_referentiel_id=formateur.pk if lier_formateur else None,
            )
            return site.pk, batiment.pk, salle.pk, formateur.pk

    return _seul_fil(creer)


def _nettoyer_references_fictives(seance_id, references):
    site_id, _batiment_id, _salle_id, formateur_id = references

    def nettoyer():
        with transaction.atomic():
            # Seulement les objets et le registre de cette séance fictive.
            SeancePublicationRegistry.objects.filter(seance_id=seance_id).delete()
            Site.objects.filter(pk=site_id).delete()
            Formateur.objects.filter(pk=formateur_id).delete()

    _seul_fil(nettoyer)


@pytest.mark.django_db
@pytest.mark.parametrize("parent", ["salle", "batiment", "site", "formateur"])
@pytest.mark.parametrize("premiere_operation", ["publication", "suppression"])
def test_suppression_reference_et_premiere_publication_sont_serialisees(
    seance_publiee_commise, monkeypatch, parent, premiere_operation
):
    seance_id, _, registre_id, _ = seance_publiee_commise
    references = _creer_references_pour_seance_commise(seance_id, lier_formateur=True)
    site_id, batiment_id, salle_id, formateur_id = references
    _seul_fil(lambda: SeancePublicationRegistry.objects.filter(pk=registre_id).delete())
    cible_model, cible_id = {
        "salle": (Salle, salle_id),
        "batiment": (Batiment, batiment_id),
        "site": (Site, site_id),
        "formateur": (Formateur, formateur_id),
    }[parent]
    premier_en_cours = threading.Event()
    liberer_premier = threading.Event()
    pid_publication = queue.Queue(maxsize=1)
    pid_suppression = queue.Queue(maxsize=1)
    emettre_original = sync_presences._emettre_evenement_outbox
    verifier_reference_original = interop_signals._verifier_reference_avant_suppression

    def suspendre_publication(registre, event_type):
        if event_type == "SEANCE_PUBLIEE":
            premier_en_cours.set()
            if not liberer_premier.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la publication.")
        return emettre_original(registre, event_type)

    def suspendre_suppression(instance, using, champ, snapshot):
        verifier_reference_original(instance, using, champ, snapshot)
        attendu = formateur_id if parent == "formateur" else salle_id
        if instance.pk == attendu:
            premier_en_cours.set()
            if not liberer_premier.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la suppression.")

    if premiere_operation == "publication":
        monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", suspendre_publication)
    else:
        monkeypatch.setattr(interop_signals, "_verifier_reference_avant_suppression", suspendre_suppression)

    def publier():
        def operation():
            connection.ensure_connection()
            pid_publication.put(connection.connection.get_backend_pid())
            publier_seance(Seance.objects.get(pk=seance_id))
            return "publiee"

        return _dans_fil(operation)

    def supprimer():
        def operation():
            connection.ensure_connection()
            pid_suppression.put(connection.connection.get_backend_pid())
            try:
                cible_model.objects.filter(pk=cible_id).delete()
                return "supprimee"
            except PermissionDenied:
                return "refusee"

        return _dans_fil(operation)

    try:
        with ThreadPoolExecutor(max_workers=2) as executeur:
            premiere = executeur.submit(publier if premiere_operation == "publication" else supprimer)
            try:
                assert premier_en_cours.wait(timeout=8)
                bloqueur = (pid_publication if premiere_operation == "publication" else pid_suppression).get(timeout=8)
                seconde = executeur.submit(supprimer if premiere_operation == "publication" else publier)
                bloque = (pid_suppression if premiere_operation == "publication" else pid_publication).get(timeout=8)
                assert _attendre_blocage(bloque, bloqueur), "La seconde opération n'attend pas le verrou de séance."
            finally:
                liberer_premier.set()
            premier_resultat = premiere.result(timeout=30)
            second_resultat = seconde.result(timeout=30)

        seance = Seance.objects.get(pk=seance_id)
        registre = SeancePublicationRegistry.objects.get(seance_id=seance_id)
        evenement = registre.evenements_sync.get(event_type="SEANCE_PUBLIEE")
        if premiere_operation == "publication":
            assert (premier_resultat, second_resultat) == ("publiee", "refusee")
            assert cible_model.objects.filter(pk=cible_id).exists()
            assert seance.salle_id == salle_id and seance.formateur_referentiel_id == formateur_id
            assert evenement.payload["salle"]["syget_salle_id"] == salle_id
            assert evenement.payload["enseignant"]["syget_formateur_id"] == formateur_id
        else:
            assert (premier_resultat, second_resultat) == ("supprimee", "publiee")
            assert not cible_model.objects.filter(pk=cible_id).exists()
            if parent == "formateur":
                assert seance.formateur_referentiel_id is None and registre.snapshot_formateur_id is None
                assert evenement.payload["enseignant"]["syget_formateur_id"] is None
            else:
                assert seance.salle_id is None and registre.snapshot_salle_id is None
                assert evenement.payload["salle"]["syget_salle_id"] is None
    finally:
        _nettoyer_references_fictives(seance_id, references)


@pytest.mark.django_db
@pytest.mark.parametrize("premiere_operation", ["liaison", "suppression"])
def test_suppression_groupe_et_ajout_mutualise_concurrents_preservent_une_liaison_commise(
    seance_publiee_commise, monkeypatch, premiere_operation
):
    """Sonde une liaison M2M fictive, sans prétendre qu'elle émet un événement interop."""
    seance_id, _, registre_id, _ = seance_publiee_commise
    formation_id = Seance.objects.get(pk=seance_id).groupe.formation_id
    groupe_id = _seul_fil(
        lambda: Groupe.objects.create(formation_id=formation_id, nom="Mutualisé fictif " + uuid.uuid4().hex).pk
    )
    premier_en_cours = threading.Event()
    liberer_premier = threading.Event()
    pid_liaison = queue.Queue(maxsize=1)
    pid_suppression = queue.Queue(maxsize=1)
    verifier_original = interop_signals._verifier_groupe_avant_suppression

    def suspendre_suppression(instance, using):
        verifier_original(instance, using)
        if instance.pk == groupe_id:
            premier_en_cours.set()
            if not liberer_premier.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la suppression.")

    if premiere_operation == "suppression":
        monkeypatch.setattr(interop_signals, "_verifier_groupe_avant_suppression", suspendre_suppression)

    def lier():
        def operation():
            connection.ensure_connection()
            pid_liaison.put(connection.connection.get_backend_pid())
            try:
                with transaction.atomic():
                    registre = SeancePublicationRegistry.objects.get(pk=registre_id)
                    registre.groupes_mutualises.add(groupe_id)
                    # Forcer la vérification FK différée pour observer le verrou
                    # de la ligne groupe, avant de laisser l'autre fil avancer.
                    with connection.cursor() as curseur:
                        curseur.execute("SET CONSTRAINTS ALL IMMEDIATE")
                    if premiere_operation == "liaison":
                        premier_en_cours.set()
                        if not liberer_premier.wait(timeout=8):
                            raise TimeoutError("Le test n'a pas libéré la liaison.")
                return "liee"
            except IntegrityError:
                return "refusee"

        return _dans_fil(operation)

    def supprimer():
        def operation():
            connection.ensure_connection()
            pid_suppression.put(connection.connection.get_backend_pid())
            try:
                Groupe.objects.filter(pk=groupe_id).delete()
                return "supprimee"
            except PermissionDenied:
                return "refusee"

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        premiere = executeur.submit(lier if premiere_operation == "liaison" else supprimer)
        try:
            assert premier_en_cours.wait(timeout=8)
            bloqueur = (pid_liaison if premiere_operation == "liaison" else pid_suppression).get(timeout=8)
            seconde = executeur.submit(supprimer if premiere_operation == "liaison" else lier)
            bloque = (pid_suppression if premiere_operation == "liaison" else pid_liaison).get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "La seconde opération n'attend pas le verrou du groupe."
        finally:
            liberer_premier.set()
        premier_resultat = premiere.result(timeout=30)
        second_resultat = seconde.result(timeout=30)

    registre = SeancePublicationRegistry.objects.get(pk=registre_id)
    if premiere_operation == "liaison":
        assert (premier_resultat, second_resultat) == ("liee", "refusee")
        assert (
            Groupe.objects.filter(pk=groupe_id).exists() and registre.groupes_mutualises.filter(pk=groupe_id).exists()
        )
    else:
        assert (premier_resultat, second_resultat) == ("supprimee", "refusee")
        assert not Groupe.objects.filter(pk=groupe_id).exists() and not registre.groupes_mutualises.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("commande", ["resync_seances_lieux", "resync_seances_formateurs"])
@pytest.mark.parametrize("premiere_operation", ["cloture", "resynchronisation"])
def test_resynchronisation_et_cloture_sont_serialisees(
    seance_publiee_commise, monkeypatch, commande, premiere_operation
):
    seance_id, _, registre_id, identifiant = seance_publiee_commise
    references = _creer_references_pour_seance_commise(seance_id, lier_formateur=False)
    site_id, _, _, formateur_id = references
    formation_id = Seance.objects.get(pk=seance_id).groupe.formation_id
    premier_en_cours = threading.Event()
    liberer_premier = threading.Event()
    pid_cloture = queue.Queue(maxsize=1)
    pid_resync = queue.Queue(maxsize=1)
    emettre_original = sync_presences._emettre_evenement_outbox
    type_a_suspendre = "SEANCE_CLOTUREE" if premiere_operation == "cloture" else "SEANCE_MODIFIEE"

    def suspendre(registre, event_type):
        if event_type == type_a_suspendre:
            premier_en_cours.set()
            if not liberer_premier.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la première opération.")
        return emettre_original(registre, event_type)

    monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", suspendre)

    def cloturer():
        def operation():
            connection.ensure_connection()
            pid_cloture.put(connection.connection.get_backend_pid())
            notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE", nb_pointages=1)
            return "cloturee"

        return _dans_fil(operation)

    def resynchroniser():
        def operation():
            connection.ensure_connection()
            pid_resync.put(connection.connection.get_backend_pid())
            try:
                call_command(commande, formation_id=formation_id, stdout=StringIO())
                return "modifiee"
            except CommandError:
                return "refusee"

        return _dans_fil(operation)

    try:
        with ThreadPoolExecutor(max_workers=2) as executeur:
            premiere = executeur.submit(cloturer if premiere_operation == "cloture" else resynchroniser)
            try:
                assert premier_en_cours.wait(timeout=8)
                bloqueur = (pid_cloture if premiere_operation == "cloture" else pid_resync).get(timeout=8)
                seconde = executeur.submit(resynchroniser if premiere_operation == "cloture" else cloturer)
                bloque = (pid_resync if premiere_operation == "cloture" else pid_cloture).get(timeout=8)
                assert _attendre_blocage(bloque, bloqueur), "La seconde opération n'attend pas le verrou du registre."
            finally:
                liberer_premier.set()
            premier_resultat = premiere.result(timeout=30)
            second_resultat = seconde.result(timeout=30)

        seance = Seance.objects.get(pk=seance_id)
        registre = SeancePublicationRegistry.objects.get(pk=registre_id)
        assert registre.statut == "CLOTUREE"
        if premiere_operation == "cloture":
            assert (premier_resultat, second_resultat) == ("cloturee", "refusee")
            assert seance.site_nom == "ANCIEN SITE" and seance.formateur_referentiel_id is None
            assert registre.version == 2 and not registre.evenements_sync.filter(event_type="SEANCE_MODIFIEE").exists()
        else:
            assert (premier_resultat, second_resultat) == ("modifiee", "cloturee")
            modification = registre.evenements_sync.get(event_type="SEANCE_MODIFIEE")
            cloture = registre.evenements_sync.get(event_type="SEANCE_CLOTUREE")
            assert registre.version == 3 and (modification.seance_version, cloture.seance_version) == (2, 3)
            if commande.endswith("lieux"):
                assert seance.site_nom == Site.objects.get(pk=site_id).nom
                assert cloture.payload["salle"]["site_nom"] == seance.site_nom
            else:
                assert seance.formateur_referentiel_id == formateur_id
                assert cloture.payload["enseignant"]["syget_formateur_id"] == formateur_id
    finally:
        _nettoyer_references_fictives(seance_id, references)


@pytest.mark.django_db
@pytest.mark.parametrize("commande", ["resync_seances_lieux", "resync_seances_formateurs"])
@pytest.mark.parametrize("premiere_operation", ["publication", "resynchronisation"])
def test_resynchronisation_et_premiere_publication_sont_serialisees(
    seance_publiee_commise, monkeypatch, commande, premiere_operation
):
    seance_id, _, registre_id, _ = seance_publiee_commise
    references = _creer_references_pour_seance_commise(seance_id, lier_formateur=False)
    site_id, _, _, formateur_id = references
    formation_id = Seance.objects.get(pk=seance_id).groupe.formation_id
    _seul_fil(lambda: SeancePublicationRegistry.objects.filter(pk=registre_id).delete())
    premier_en_cours = threading.Event()
    liberer_premier = threading.Event()
    pid_publication = queue.Queue(maxsize=1)
    pid_resync = queue.Queue(maxsize=1)
    emettre_original = sync_presences._emettre_evenement_outbox
    module_commande = importlib.import_module("config.management.commands." + commande)
    verrouiller_original = module_commande.verrouiller_selection

    def suspendre_publication(registre, event_type):
        if event_type == "SEANCE_PUBLIEE":
            premier_en_cours.set()
            if not liberer_premier.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la publication.")
        return emettre_original(registre, event_type)

    def suspendre_selection(selection):
        resultat = verrouiller_original(selection)
        premier_en_cours.set()
        if not liberer_premier.wait(timeout=8):
            raise TimeoutError("Le test n'a pas libéré la resynchronisation.")
        return resultat

    if premiere_operation == "publication":
        monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", suspendre_publication)
    else:
        monkeypatch.setattr(module_commande, "verrouiller_selection", suspendre_selection)

    def publier():
        def operation():
            connection.ensure_connection()
            pid_publication.put(connection.connection.get_backend_pid())
            publier_seance(Seance.objects.get(pk=seance_id))
            return "publiee"

        return _dans_fil(operation)

    def resynchroniser():
        def operation():
            connection.ensure_connection()
            pid_resync.put(connection.connection.get_backend_pid())
            try:
                call_command(commande, formation_id=formation_id, stdout=StringIO())
                return "modifiee"
            except CommandError:
                return "refusee"

        return _dans_fil(operation)

    try:
        with ThreadPoolExecutor(max_workers=2) as executeur:
            premiere = executeur.submit(publier if premiere_operation == "publication" else resynchroniser)
            try:
                assert premier_en_cours.wait(timeout=8)
                bloqueur = (pid_publication if premiere_operation == "publication" else pid_resync).get(timeout=8)
                seconde = executeur.submit(resynchroniser if premiere_operation == "publication" else publier)
                bloque = (pid_resync if premiere_operation == "publication" else pid_publication).get(timeout=8)
                assert _attendre_blocage(bloque, bloqueur), "La seconde opération n'attend pas le verrou de séance."
            finally:
                liberer_premier.set()
            premier_resultat = premiere.result(timeout=30)
            second_resultat = seconde.result(timeout=30)

        seance = Seance.objects.get(pk=seance_id)
        registre = SeancePublicationRegistry.objects.get(seance_id=seance_id)
        evenement = registre.evenements_sync.get(event_type="SEANCE_PUBLIEE")
        assert registre.version == 1 and registre.evenements_sync.count() == 1
        if premiere_operation == "publication":
            assert (premier_resultat, second_resultat) == ("publiee", "refusee")
            assert seance.site_nom == "ANCIEN SITE" and seance.formateur_referentiel_id is None
            assert evenement.payload["salle"]["site_nom"] == "ANCIEN SITE"
            assert evenement.payload["enseignant"]["syget_formateur_id"] is None
        else:
            assert (premier_resultat, second_resultat) == ("modifiee", "publiee")
            if commande.endswith("lieux"):
                assert seance.site_nom == Site.objects.get(pk=site_id).nom
                assert evenement.payload["salle"]["site_nom"] == seance.site_nom
            else:
                assert seance.formateur_referentiel_id == formateur_id
                assert evenement.payload["enseignant"]["syget_formateur_id"] == formateur_id
    finally:
        _nettoyer_references_fictives(seance_id, references)


@pytest.mark.django_db
@pytest.mark.parametrize("retirer", [False, True])
def test_affectation_rup_et_suppression_formateur_evitent_le_cycle_de_verrous(
    seance_publiee_commise, monkeypatch, retirer
):
    """L'affectation et le collecteur ne doivent pas se verrouiller en ordre inverse."""
    seance_id, module_id, registre_id, _ = seance_publiee_commise
    seance = Seance.objects.select_related("groupe").get(pk=seance_id)
    groupe_id, formation_id = seance.groupe_id, seance.groupe.formation_id
    ancien_id, nouveau_id = _creer_formateur_commis(), _creer_formateur_commis()
    user_id = _administrateur_temporaire()
    cle_session = queue.Queue(maxsize=1)
    pid_rup = queue.Queue(maxsize=1)
    pid_suppression = queue.Queue(maxsize=1)
    rup_commence = threading.Event()
    suppression_verrouillee = threading.Event()
    liberer_suppression = threading.Event()
    appliquer_original = formation_views._appliquer_formateur_aux_seances
    verifier_original = interop_signals._verifier_reference_avant_suppression

    def preparer():
        with transaction.atomic():
            SeancePublicationRegistry.objects.filter(pk=registre_id).delete()
            Seance.objects.filter(pk=seance_id).update(formateur_referentiel_id=ancien_id)
            AffectationFormateurGroupe.objects.create(groupe_id=groupe_id, module_id=module_id, formateur_id=ancien_id)

    _seul_fil(preparer)

    def suspendre_rup(*args, **kwargs):
        rup_commence.set()
        if not suppression_verrouillee.wait(timeout=8):
            raise TimeoutError("Le test n'a pas verrouillé la suppression.")
        return appliquer_original(*args, **kwargs)

    def suspendre_suppression(instance, using, champ, snapshot):
        verifier_original(instance, using, champ, snapshot)
        if isinstance(instance, Formateur) and instance.pk == ancien_id:
            suppression_verrouillee.set()
            if not liberer_suppression.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la suppression.")

    monkeypatch.setattr(formation_views, "_appliquer_formateur_aux_seances", suspendre_rup)
    monkeypatch.setattr(interop_signals, "_verifier_reference_avant_suppression", suspendre_suppression)

    def affecter():
        def operation():
            client = Client()
            client.force_login(get_user_model().objects.get(pk=user_id))
            cle_session.put(client.session.session_key)
            pid_rup.put(connection.connection.get_backend_pid())
            try:
                return client.post(
                    reverse(
                        "formations:rup_affectation",
                        kwargs={"formation_pk": formation_id, "groupe_pk": groupe_id, "module_pk": module_id},
                    ),
                    {"formateur_id": "" if retirer else nouveau_id},
                ).status_code
            except OperationalError:
                return "erreur-base"

        return _dans_fil(operation)

    def supprimer():
        def operation():
            connection.ensure_connection()
            pid_suppression.put(connection.connection.get_backend_pid())
            try:
                Formateur.objects.filter(pk=ancien_id).delete()
                return "supprime"
            except OperationalError:
                return "erreur-base"

        return _dans_fil(operation)

    try:
        with ThreadPoolExecutor(max_workers=2) as executeur:
            resultat_rup = executeur.submit(affecter)
            try:
                assert rup_commence.wait(timeout=8)
                pid_affectation = pid_rup.get(timeout=8)
                resultat_suppression = executeur.submit(supprimer)
                pid_effacement = pid_suppression.get(timeout=8)
                assert suppression_verrouillee.wait(timeout=8)
                assert _attendre_blocage(pid_affectation, pid_effacement), "L'affectation n'attend pas la séance."
            finally:
                liberer_suppression.set()
            issue_rup = resultat_rup.result(timeout=30)
            issue_suppression = resultat_suppression.result(timeout=30)

        assert (issue_rup, issue_suppression) == (302, "supprime")
        affectation = AffectationFormateurGroupe.objects.filter(groupe_id=groupe_id, module_id=module_id)
        if retirer:
            assert Seance.objects.get(pk=seance_id).formateur_referentiel_id is None
            assert not affectation.exists()
        else:
            assert Seance.objects.get(pk=seance_id).formateur_referentiel_id == nouveau_id
            assert affectation.get().formateur_id == nouveau_id
        assert not Formateur.objects.filter(pk=ancien_id).exists()
    finally:

        def nettoyer():
            with transaction.atomic():
                SeancePublicationRegistry.objects.filter(seance_id=seance_id).delete()
                AffectationFormateurGroupe.objects.filter(groupe_id=groupe_id, module_id=module_id).delete()
                Formateur.objects.filter(pk__in=[ancien_id, nouveau_id]).delete()

        _seul_fil(nettoyer)
        _nettoyer_administrateur_temporaire(user_id, cle_session)


@pytest.mark.django_db
@pytest.mark.parametrize("retirer", [False, True])
def test_affectation_rup_commise_puis_suppression_recontrole_la_reference(seance_publiee_commise, monkeypatch, retirer):
    seance_id, module_id, registre_id, _ = seance_publiee_commise
    seance = Seance.objects.select_related("groupe").get(pk=seance_id)
    groupe_id, formation_id = seance.groupe_id, seance.groupe.formation_id
    ancien_id, nouveau_id = _creer_formateur_commis(), _creer_formateur_commis()
    user_id = _administrateur_temporaire()
    cle_session = queue.Queue(maxsize=1)
    pid_rup = queue.Queue(maxsize=1)
    pid_suppression = queue.Queue(maxsize=1)
    rup_verrouille = threading.Event()
    liberer_rup = threading.Event()
    appliquer_original = formation_views._appliquer_formateur_aux_seances

    def preparer():
        with transaction.atomic():
            SeancePublicationRegistry.objects.filter(pk=registre_id).delete()
            Seance.objects.filter(pk=seance_id).update(formateur_referentiel_id=ancien_id)
            AffectationFormateurGroupe.objects.create(groupe_id=groupe_id, module_id=module_id, formateur_id=ancien_id)

    _seul_fil(preparer)

    def suspendre_rup(*args, **kwargs):
        resultat = appliquer_original(*args, **kwargs)
        rup_verrouille.set()
        if not liberer_rup.wait(timeout=8):
            raise TimeoutError("Le test n'a pas libéré l'affectation.")
        return resultat

    monkeypatch.setattr(formation_views, "_appliquer_formateur_aux_seances", suspendre_rup)

    def affecter():
        def operation():
            client = Client()
            client.force_login(get_user_model().objects.get(pk=user_id))
            cle_session.put(client.session.session_key)
            pid_rup.put(connection.connection.get_backend_pid())
            return client.post(
                reverse(
                    "formations:rup_affectation",
                    kwargs={"formation_pk": formation_id, "groupe_pk": groupe_id, "module_pk": module_id},
                ),
                {"formateur_id": "" if retirer else nouveau_id},
            ).status_code

        return _dans_fil(operation)

    def supprimer():
        def operation():
            connection.ensure_connection()
            pid_suppression.put(connection.connection.get_backend_pid())
            try:
                Formateur.objects.filter(pk=ancien_id).delete()
                return "supprime"
            except PermissionDenied:
                return "refuse"

        return _dans_fil(operation)

    try:
        with ThreadPoolExecutor(max_workers=2) as executeur:
            resultat_rup = executeur.submit(affecter)
            try:
                assert rup_verrouille.wait(timeout=8)
                bloqueur = pid_rup.get(timeout=8)
                resultat_suppression = executeur.submit(supprimer)
                bloque = pid_suppression.get(timeout=8)
                assert _attendre_blocage(bloque, bloqueur), "La suppression n'attend pas le verrou de séance."
            finally:
                liberer_rup.set()
            assert resultat_rup.result(timeout=30) == 302
            assert resultat_suppression.result(timeout=30) == "refuse"

        assert Formateur.objects.filter(pk=ancien_id).exists()  # refus prudent ; une reprise pourra le supprimer
        affectation = AffectationFormateurGroupe.objects.filter(groupe_id=groupe_id, module_id=module_id)
        if retirer:
            assert Seance.objects.get(pk=seance_id).formateur_referentiel_id is None
            assert not affectation.exists()
        else:
            assert Seance.objects.get(pk=seance_id).formateur_referentiel_id == nouveau_id
            assert affectation.get().formateur_id == nouveau_id
    finally:

        def nettoyer():
            with transaction.atomic():
                SeancePublicationRegistry.objects.filter(seance_id=seance_id).delete()
                AffectationFormateurGroupe.objects.filter(groupe_id=groupe_id, module_id=module_id).delete()
                Formateur.objects.filter(pk__in=[ancien_id, nouveau_id]).delete()

        _seul_fil(nettoyer)
        _nettoyer_administrateur_temporaire(user_id, cle_session)


@pytest.mark.django_db
@pytest.mark.parametrize("route", ["detail", "liste", "attendus"])
@pytest.mark.parametrize("moment", ["avant_construction", "pendant_construction"])
def test_lecture_interop_et_cloture_concurrentes_reprennent_le_payload_de_cloture(
    seance_publiee_commise, settings, monkeypatch, route, moment
):
    """La clôture est commise après la sélection HTTP mais avant sa réponse."""
    seance_id, _module_id, registre_id, identifiant = seance_publiee_commise
    groupe_id = Seance.objects.get(pk=seance_id).groupe_id
    settings.SYGET_INTEROP_API_TOKEN = "jeton-concurrence-fictif"
    lecture_suspendue = threading.Event()
    liberer_lecture = threading.Event()
    identifiant_fil = {}

    def suspendre():
        lecture_suspendue.set()
        if not liberer_lecture.wait(timeout=8):
            raise TimeoutError("Le test n'a pas libéré la lecture interop.")

    if moment == "avant_construction":
        nom_fonction = "lire_attendus_interop" if route == "attendus" else "construire_payload_synchronisation"
        original = getattr(interop_api, nom_fonction)

        def intercepter(*args, **kwargs):
            suspendre()
            return original(*args, **kwargs)

        monkeypatch.setattr(interop_api, nom_fonction, intercepter)
    else:
        original_resoudre = sync_presences.resoudre_auditeurs_attendus

        def intercepter_resolveur(registre):
            if threading.get_ident() == identifiant_fil.get("lecture"):
                suspendre()
            return original_resoudre(registre)

        monkeypatch.setattr(sync_presences, "resoudre_auditeurs_attendus", intercepter_resolveur)

    def lire():
        def requete():
            identifiant_fil["lecture"] = threading.get_ident()
            base = f"/api/interop/seances/{identifiant}/"
            url = {"detail": base, "liste": "/api/interop/seances/", "attendus": base + "etudiants-attendus/"}[route]
            reponse = Client().get(url, HTTP_AUTHORIZATION="Bearer jeton-concurrence-fictif")
            return reponse.status_code, reponse.json()

        return _dans_fil(requete)

    def cloturer_puis_modifier_reference():
        notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE", nb_pointages=1)
        payload = SyncOutboxEvent.objects.get(registre_id=registre_id, event_type="SEANCE_CLOTUREE").payload
        Groupe.objects.filter(pk=groupe_id).update(nom="NOM-APRES-CLOTURE-FICTIF")
        return payload

    with ThreadPoolExecutor(max_workers=1) as executeur:
        avenir = executeur.submit(lire)
        try:
            assert lecture_suspendue.wait(timeout=8)
            payload_cloture = _seul_fil(cloturer_puis_modifier_reference)
        finally:
            liberer_lecture.set()
        statut, reponse = avenir.result(timeout=30)

    attendu = dict(payload_cloture)
    attendu["event_type"] = "SNAPSHOT"
    attendu["idempotency_key"] = f"syget:{identifiant}:v{payload_cloture['version']}:SNAPSHOT"
    assert statut == 200 and attendu["groupes"][0]["nom"] != "NOM-APRES-CLOTURE-FICTIF"
    if route == "liste":
        assert reponse == {"count": 1, "seances": [attendu]}
    elif route == "detail":
        assert reponse == attendu
    else:
        assert reponse == {
            "seance_uuid": identifiant,
            "statut": "CLOTUREE",
            "version": 2,
            "effectif": payload_cloture["attendus"]["effectif"],
            "etudiants_attendus": payload_cloture["attendus"]["liste"],
        }


@pytest.mark.django_db
def test_premiers_callbacks_concurrents_creent_une_seule_photo(seance_publiee_commise, monkeypatch):
    """Les callbacks participants se sérialisent sur le registre, pas sur les inscriptions."""
    seance_id, _module_id, registre_id, identifiant = seance_publiee_commise
    groupe_id = Seance.objects.get(pk=seance_id).groupe_id
    jeton = uuid.uuid4().hex[:18]

    def creer_auditeurs():
        premier = Auditeur.objects.create(matricule="AV" + jeton, nom="Premier", prenom="Fictif")
        second = Auditeur.objects.create(matricule="AP" + jeton, nom="Second", prenom="Fictif")
        GroupeAuditeur.objects.create(groupe_id=groupe_id, auditeur=premier)
        return premier.pk, second.pk

    premier_id, second_id = _seul_fil(creer_auditeurs)
    photo_ecrite = threading.Event()
    liberer_premier = threading.Event()
    pid_premier = queue.Queue(maxsize=1)
    pid_second = queue.Queue(maxsize=1)
    creer_original = InstantaneAttendusSeance.objects.create

    def creer_et_suspendre(**kwargs):
        photo = creer_original(**kwargs)
        if kwargs.get("motif") == "DEBUT_POINTAGE" and not photo_ecrite.is_set():
            photo_ecrite.set()
            if not liberer_premier.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré le premier callback.")
        return photo

    monkeypatch.setattr(InstantaneAttendusSeance.objects, "create", creer_et_suspendre)

    def premier_callback():
        def operation():
            pid_premier.put(connection.connection.get_backend_pid())
            return notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="OUVERTE_EN_COURS")

        return _dans_fil(operation)

    def second_callback():
        def operation():
            pid_second.put(connection.connection.get_backend_pid())
            return notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="DEJA_POINTEE", nb_pointages=2)

        return _dans_fil(operation)

    try:
        with ThreadPoolExecutor(max_workers=2) as executeur:
            premier = executeur.submit(premier_callback)
            try:
                assert photo_ecrite.wait(timeout=8)
                bloqueur = pid_premier.get(timeout=8)

                # Les appartenances ne prennent pas le verrou du registre. Leur
                # modification après la photo est autorisée pour les autres séances.
                def changer_membres():
                    GroupeAuditeur.objects.filter(groupe_id=groupe_id, auditeur_id=premier_id).delete()
                    GroupeAuditeur.objects.create(groupe_id=groupe_id, auditeur_id=second_id)

                _seul_fil(changer_membres)
                second = executeur.submit(second_callback)
                bloque = pid_second.get(timeout=8)
                assert _attendre_blocage(bloque, bloqueur), "Le second callback n'attend pas le registre."
            finally:
                liberer_premier.set()
            premier.result(timeout=30)
            second.result(timeout=30)

        registre = SeancePublicationRegistry.objects.get(pk=registre_id)
        photos = list(registre.instantanes_attendus.filter(motif="DEBUT_POINTAGE"))
        assert len(photos) == 1 and photos[0].version_seance == 1
        assert [item["syget_auditeur_id"] for item in photos[0].attendus_json] == [premier_id]
        assert (registre.etat_pointage, registre.nb_pointages_signales) == ("DEJA_POINTEE", 2)
        _seul_fil(
            lambda: notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE", nb_pointages=2)
        )
        evenement = registre.evenements_sync.get(event_type="SEANCE_CLOTUREE")
        assert evenement.payload["attendus"]["liste"] == photos[0].attendus_json
    finally:
        _seul_fil(lambda: Auditeur.objects.filter(pk__in=[premier_id, second_id]).delete())


@pytest.mark.django_db
@pytest.mark.parametrize("route", ["detail", "liste", "attendus"])
@pytest.mark.parametrize("moment", ["avant_construction", "apres_resolution"])
@pytest.mark.parametrize("etat,nombre", [("OUVERTE_EN_COURS", 0), ("AUCUN", 1)])
def test_lecture_concurrente_avec_premier_signal_ne_sert_pas_les_attendus_apres_coup(
    seance_publiee_commise, settings, monkeypatch, route, moment, etat, nombre
):
    seance_id, _module_id, registre_id, identifiant = seance_publiee_commise
    groupe_id = Seance.objects.get(pk=seance_id).groupe_id
    settings.SYGET_INTEROP_API_TOKEN = "jeton-pointage-concurrent-fictif"
    lecture_suspendue = threading.Event()
    liberer_lecture = threading.Event()
    identifiant_fil = {}
    auditeur_id = None

    def suspendre():
        lecture_suspendue.set()
        if not liberer_lecture.wait(timeout=8):
            raise TimeoutError("Le test n'a pas libéré la lecture.")

    if moment == "avant_construction":
        nom_fonction = "lire_attendus_interop" if route == "attendus" else "construire_payload_synchronisation"
        original = getattr(interop_api, nom_fonction)

        def intercepter(*args, **kwargs):
            suspendre()
            return original(*args, **kwargs)

        monkeypatch.setattr(interop_api, nom_fonction, intercepter)
    else:
        original_resoudre = sync_presences.resoudre_auditeurs_attendus

        def intercepter_resolveur(registre):
            resultat = original_resoudre(registre)
            if threading.get_ident() == identifiant_fil.get("lecture"):
                suspendre()
            return resultat

        monkeypatch.setattr(sync_presences, "resoudre_auditeurs_attendus", intercepter_resolveur)

    def lire():
        def requete():
            identifiant_fil["lecture"] = threading.get_ident()
            base = f"/api/interop/seances/{identifiant}/"
            url = {"detail": base, "liste": "/api/interop/seances/", "attendus": base + "etudiants-attendus/"}[route]
            reponse = Client().get(url, HTTP_AUTHORIZATION="Bearer jeton-pointage-concurrent-fictif")
            return reponse.status_code, reponse.json()

        return _dans_fil(requete)

    try:
        with ThreadPoolExecutor(max_workers=1) as executeur:
            avenir = executeur.submit(lire)
            try:
                assert lecture_suspendue.wait(timeout=8)
                _seul_fil(
                    lambda: notifier_etat_pointage_depuis_presences_qr(
                        identifiant, etat_pointage=etat, nb_pointages=nombre
                    )
                )

                def ajouter_apres_photo():
                    auditeur = Auditeur.objects.create(
                        matricule="PG" + uuid.uuid4().hex[:18], nom="Apres", prenom="Fictif"
                    )
                    GroupeAuditeur.objects.create(groupe_id=groupe_id, auditeur=auditeur)
                    return auditeur.pk

                auditeur_id = _seul_fil(ajouter_apres_photo)
            finally:
                liberer_lecture.set()
            statut, reponse = avenir.result(timeout=30)

        photo = InstantaneAttendusSeance.objects.get(registre_id=registre_id, motif="DEBUT_POINTAGE")
        assert photo.attendus_json == []
        if moment == "avant_construction":
            assert statut == 200
            if route == "liste":
                assert reponse["seances"][0]["attendus"]["liste"] == []
            elif route == "detail":
                assert reponse["attendus"]["liste"] == []
            else:
                assert reponse["etudiants_attendus"] == []
        else:
            # Un état AUCUN avec compteur désormais positif est lui aussi détecté.
            assert statut == 409 and reponse["seance_uuid"] == identifiant
            assert "recommencez" in reponse["detail"].lower()
    finally:
        if auditeur_id is not None:
            _seul_fil(lambda: Auditeur.objects.filter(pk=auditeur_id).delete())


@pytest.mark.django_db
@pytest.mark.parametrize("ouverture_en_premier", [True, False])
@pytest.mark.parametrize("inverse", [True, False])
def test_ouverture_et_mutualisation_m2m_se_serialisent_sur_le_registre(
    seance_publiee_commise, monkeypatch, ouverture_en_premier, inverse
):
    _seance_id, _module_id, registre_id, identifiant = seance_publiee_commise
    formation_id = SeancePublicationRegistry.objects.get(pk=registre_id).formation_id

    def creer_groupe():
        token = uuid.uuid4().hex[:18]
        groupe = Groupe.objects.create(formation_id=formation_id, nom="MUTUALISE-PG-" + token)
        auditeur = Auditeur.objects.create(matricule="MT" + token, nom="Fictif", prenom="Mutualise")
        GroupeAuditeur.objects.create(groupe=groupe, auditeur=auditeur)
        return groupe.pk, auditeur.pk

    groupe_id, auditeur_id = _seul_fil(creer_groupe)
    premier_tient_verrou = threading.Event()
    liberer_premier = threading.Event()
    pid_premier = queue.Queue(maxsize=1)
    pid_second = queue.Queue(maxsize=1)
    creer_original = InstantaneAttendusSeance.objects.create

    if ouverture_en_premier:

        def suspendre_ouverture(**kwargs):
            photo = creer_original(**kwargs)
            if kwargs.get("motif") == "DEBUT_POINTAGE":
                premier_tient_verrou.set()
                if not liberer_premier.wait(timeout=8):
                    raise TimeoutError("Le test n'a pas libéré l'ouverture.")
            return photo

        monkeypatch.setattr(InstantaneAttendusSeance.objects, "create", suspendre_ouverture)

    def ouverture(premiere):
        def operation():
            (pid_premier if premiere else pid_second).put(connection.connection.get_backend_pid())
            notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="OUVERTE_EN_COURS")
            return "ouverte"

        return _dans_fil(operation)

    def mutualisation(premiere):
        def operation():
            (pid_premier if premiere else pid_second).put(connection.connection.get_backend_pid())
            try:
                with transaction.atomic():
                    registre = SeancePublicationRegistry.objects.get(pk=registre_id)
                    groupe = Groupe.objects.get(pk=groupe_id)
                    if inverse:
                        groupe.registres_seances_mutualisees.add(registre)
                    else:
                        registre.groupes_mutualises.add(groupe)
                    if premiere:
                        premier_tient_verrou.set()
                        if not liberer_premier.wait(timeout=8):
                            raise TimeoutError("Le test n'a pas libéré la mutualisation.")
            except ValidationError:
                return "refusee"
            return "modifiee"

        return _dans_fil(operation)

    try:
        with ThreadPoolExecutor(max_workers=2) as executeur:
            premier = executeur.submit(ouverture if ouverture_en_premier else mutualisation, True)
            try:
                assert premier_tient_verrou.wait(timeout=8)
                bloqueur = pid_premier.get(timeout=8)
                second = executeur.submit(mutualisation if ouverture_en_premier else ouverture, False)
                bloque = pid_second.get(timeout=8)
                assert _attendre_blocage(bloque, bloqueur), "La seconde opération n'attend pas le registre."
            finally:
                liberer_premier.set()
            assert premier.result(timeout=30) == ("ouverte" if ouverture_en_premier else "modifiee")
            assert second.result(timeout=30) == ("refusee" if ouverture_en_premier else "ouverte")

        registre = SeancePublicationRegistry.objects.get(pk=registre_id)
        photo = registre.instantanes_attendus.get(motif="DEBUT_POINTAGE")
        assert registre.groupes_mutualises.filter(pk=groupe_id).exists() is (not ouverture_en_premier)
        assert [item["syget_auditeur_id"] for item in photo.attendus_json] == (
            [] if ouverture_en_premier else [auditeur_id]
        )
    finally:
        _seul_fil(lambda: Auditeur.objects.filter(pk=auditeur_id).delete())


def _preparer_brouillon_commis(registre_id, *, avec_trace):
    """Créer un brouillon fictif commis, sans jamais toucher à une base existante."""

    def modifier():
        with transaction.atomic():
            if not avec_trace:
                SyncOutboxEvent.objects.filter(registre_id=registre_id).delete()
            SeancePublicationRegistry.objects.filter(pk=registre_id).update(
                statut="BROUILLON",
                etat_pointage="AUCUN",
                nb_pointages_signales=0,
                est_publiee_au_moins_une_fois=False,
                dernier_payload={"ancien": "fictif"} if avec_trace else {},
            )

    _seul_fil(modifier)


@pytest.mark.django_db
@pytest.mark.parametrize("rejeu_identique", [True, False])
def test_callbacks_quarantaine_concurrents_serialisent_et_conservent_les_signaux(
    seance_publiee_commise, rejeu_identique
):
    _seance_id, _module_id, registre_id, identifiant = seance_publiee_commise
    evenements_avant = list(SyncOutboxEvent.objects.filter(registre_id=registre_id).values_list("payload", flat=True))
    _preparer_brouillon_commis(registre_id, avec_trace=True)
    premier_dans_transaction = threading.Event()
    liberer = threading.Event()
    pids = [queue.Queue(maxsize=1), queue.Queue(maxsize=1)]

    def premier():
        def operation():
            with transaction.atomic():
                pids[0].put(connection.connection.get_backend_pid())
                resultat = notifier_etat_pointage_depuis_presences_qr(
                    identifiant, etat_pointage="CLOTUREE", nb_pointages=2
                )
                premier_dans_transaction.set()
                if not liberer.wait(timeout=8):
                    raise TimeoutError("Le test n'a pas libéré la quarantaine.")
                return resultat

        return _dans_fil(operation)

    def second():
        def operation():
            pids[1].put(connection.connection.get_backend_pid())
            return notifier_etat_pointage_depuis_presences_qr(
                identifiant, etat_pointage="CLOTUREE" if rejeu_identique else "DEJA_POINTEE", nb_pointages=2
            )

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        premier_resultat = executeur.submit(premier)
        try:
            assert premier_dans_transaction.wait(timeout=8)
            bloqueur = pids[0].get(timeout=8)
            second_resultat = executeur.submit(second)
            bloque = pids[1].get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "Le second callback n'attend pas le registre."
        finally:
            liberer.set()
        assert isinstance(premier_resultat.result(timeout=30), sync_presences.CallbackEnQuarantaine)
        assert isinstance(second_resultat.result(timeout=30), sync_presences.CallbackEnQuarantaine)

    registre = SeancePublicationRegistry.objects.get(pk=registre_id)
    assert registre.est_verrouillee_par_pointage
    assert (registre.statut, registre.etat_pointage, registre.version) == ("BROUILLON", "AUCUN", 1)
    assert registre.dernier_payload == {"ancien": "fictif"}
    assert list(registre.evenements_sync.values_list("payload", flat=True)) == evenements_avant
    assert not registre.instantanes_attendus.exists()
    signaux = list(
        registre.notifications_pointage_quarantaine.order_by("pk").values_list("etat_pointage", "nb_pointages")
    )
    assert signaux == ([("CLOTUREE", 2)] if rejeu_identique else [("CLOTUREE", 2), ("DEJA_POINTEE", 2)])


@pytest.mark.django_db
@pytest.mark.parametrize(
    "operation", ["publication", "suppression", "modification", "regeneration", "m2m", "m2m_inverse"]
)
def test_operation_attend_quarantaine_du_brouillon_et_refuse_de_le_modifier(seance_publiee_commise, operation):
    seance_id, _module_id, registre_id, identifiant = seance_publiee_commise
    _preparer_brouillon_commis(registre_id, avec_trace=False)
    protection_ecrite = threading.Event()
    liberer = threading.Event()
    pids = [queue.Queue(maxsize=1), queue.Queue(maxsize=1)]

    def callback():
        def notifier():
            with transaction.atomic():
                pids[0].put(connection.connection.get_backend_pid())
                resultat = notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE")
                protection_ecrite.set()
                if not liberer.wait(timeout=8):
                    raise TimeoutError("Le test n'a pas libéré le callback.")
                return resultat

        return _dans_fil(notifier)

    def mutation():
        def modifier():
            pids[1].put(connection.connection.get_backend_pid())
            seance = Seance.objects.get(pk=seance_id)
            try:
                with transaction.atomic():
                    if operation == "publication":
                        publier_seance(seance)
                    elif operation == "suppression":
                        annuler_ou_supprimer_seance(seance)
                    elif operation == "modification":
                        enregistrer_modification_seance(seance)
                    elif operation == "regeneration":
                        preparer_regeneration_groupe(seance.groupe_id)
                    elif operation == "m2m":
                        SeancePublicationRegistry.objects.get(pk=registre_id).groupes_mutualises.add(seance.groupe)
                    else:
                        seance.groupe.registres_seances_mutualisees.add(
                            SeancePublicationRegistry.objects.get(pk=registre_id)
                        )
            except (sync_presences.LectureInteropConflit, ValidationError):
                return "refusee"
            return "modifiee"

        return _dans_fil(modifier)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        premier = executeur.submit(callback)
        try:
            assert protection_ecrite.wait(timeout=8)
            bloqueur = pids[0].get(timeout=8)
            second = executeur.submit(mutation)
            bloque = pids[1].get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "La mutation n'attend pas le verrou du registre."
        finally:
            liberer.set()
        assert isinstance(premier.result(timeout=30), sync_presences.CallbackEnQuarantaine)
        assert second.result(timeout=30) == "refusee"

    registre = SeancePublicationRegistry.objects.get(pk=registre_id)
    assert registre.est_verrouillee_par_pointage and registre.seance_id == seance_id
    assert registre.notifications_pointage_quarantaine.count() == 1
    assert not registre.evenements_sync.exists() and not registre.instantanes_attendus.exists()
    assert not registre.groupes_mutualises.exists()


@pytest.mark.django_db
def test_publication_commise_avant_callback_sur_brouillon_permet_la_cloture_normale(seance_publiee_commise):
    seance_id, _module_id, registre_id, identifiant = seance_publiee_commise
    _preparer_brouillon_commis(registre_id, avec_trace=False)
    publication_ecrite = threading.Event()
    liberer = threading.Event()
    pids = [queue.Queue(maxsize=1), queue.Queue(maxsize=1)]

    def publication():
        def operation():
            with transaction.atomic():
                pids[0].put(connection.connection.get_backend_pid())
                publier_seance(Seance.objects.get(pk=seance_id))
                publication_ecrite.set()
                if not liberer.wait(timeout=8):
                    raise TimeoutError("Le test n'a pas libéré la publication.")

        return _dans_fil(operation)

    def callback():
        def operation():
            pids[1].put(connection.connection.get_backend_pid())
            return notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE", nb_pointages=2)

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        premier = executeur.submit(publication)
        try:
            assert publication_ecrite.wait(timeout=8)
            bloqueur = pids[0].get(timeout=8)
            second = executeur.submit(callback)
            bloque = pids[1].get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "Le callback n'attend pas la publication."
        finally:
            liberer.set()
        premier.result(timeout=30)
        assert not isinstance(second.result(timeout=30), sync_presences.CallbackEnQuarantaine)

    registre = SeancePublicationRegistry.objects.get(pk=registre_id)
    assert (registre.statut, registre.etat_pointage, registre.version) == ("CLOTUREE", "CLOTUREE", 2)
    assert registre.quarantaine_pointage_at is None and not registre.notifications_pointage_quarantaine.exists()
    assert registre.evenements_sync.count() == 2 and registre.instantanes_attendus.filter(motif="CLOTURE").count() == 1


@pytest.mark.django_db
def test_suppression_commise_avant_callback_rend_lidentite_introuvable(seance_publiee_commise):
    """Limite : un callback tardif ne peut pas protéger une séance déjà supprimée."""
    seance_id, _module_id, registre_id, identifiant = seance_publiee_commise
    _preparer_brouillon_commis(registre_id, avec_trace=False)
    suppression_effectuee = threading.Event()
    liberer = threading.Event()
    pids = [queue.Queue(maxsize=1), queue.Queue(maxsize=1)]

    def suppression():
        def operation():
            with transaction.atomic():
                pids[0].put(connection.connection.get_backend_pid())
                annuler_ou_supprimer_seance(Seance.objects.get(pk=seance_id))
                suppression_effectuee.set()
                if not liberer.wait(timeout=8):
                    raise TimeoutError("Le test n'a pas libéré la suppression.")

        return _dans_fil(operation)

    def callback():
        def operation():
            pids[1].put(connection.connection.get_backend_pid())
            try:
                notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE")
            except SeancePublicationRegistry.DoesNotExist:
                return "introuvable"
            return "accepte"

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        premier = executeur.submit(suppression)
        try:
            assert suppression_effectuee.wait(timeout=8)
            bloqueur = pids[0].get(timeout=8)
            second = executeur.submit(callback)
            bloque = pids[1].get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "Le callback n'attend pas la suppression."
        finally:
            liberer.set()
        premier.result(timeout=30)
        assert second.result(timeout=30) == "introuvable"
    assert not SeancePublicationRegistry.objects.filter(pk=registre_id).exists()
    assert not Seance.objects.filter(pk=seance_id).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("route", ["detail", "liste", "attendus"])
@pytest.mark.parametrize("moment", ["avant_construction", "apres_resolution", "cloture"])
def test_lecture_concurrente_avec_quarantaine_refuse_un_etat_perime(
    seance_publiee_commise, settings, monkeypatch, route, moment
):
    _seance_id, _module_id, registre_id, identifiant = seance_publiee_commise
    settings.SYGET_INTEROP_API_TOKEN = "jeton-quarantaine-concurrent-fictif"
    if moment == "cloture":
        _seul_fil(lambda: notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE"))
    # Historique volontairement contradictoire : statut publié ou clôturé,
    # mais registre déclaré jamais publié. Le callback va le mettre en quarantaine.
    _seul_fil(
        lambda: SeancePublicationRegistry.objects.filter(pk=registre_id).update(est_publiee_au_moins_une_fois=False)
    )
    lecture_suspendue = threading.Event()
    liberer = threading.Event()
    fil_lecture = {}

    def suspendre():
        lecture_suspendue.set()
        if not liberer.wait(timeout=8):
            raise TimeoutError("Le test n'a pas libéré la lecture.")

    if moment == "avant_construction":
        nom = "lire_attendus_interop" if route == "attendus" else "construire_payload_synchronisation"
        original = getattr(interop_api, nom)

        def intercepter(*args, **kwargs):
            suspendre()
            return original(*args, **kwargs)

        monkeypatch.setattr(interop_api, nom, intercepter)
    else:
        nom = "_snapshot_depuis_evenement_cloture" if moment == "cloture" else "resoudre_auditeurs_attendus"
        original = getattr(sync_presences, nom)

        def intercepter(registre):
            resultat = original(registre)
            if threading.get_ident() == fil_lecture.get("id"):
                suspendre()
            return resultat

        monkeypatch.setattr(sync_presences, nom, intercepter)

    def lire():
        def requete():
            fil_lecture["id"] = threading.get_ident()
            base = f"/api/interop/seances/{identifiant}/"
            url = {"detail": base, "liste": "/api/interop/seances/", "attendus": base + "etudiants-attendus/"}[route]
            response = Client().get(url, HTTP_AUTHORIZATION="Bearer jeton-quarantaine-concurrent-fictif")
            return response.status_code, response.json()

        return _dans_fil(requete)

    with ThreadPoolExecutor(max_workers=1) as executeur:
        avenir = executeur.submit(lire)
        try:
            assert lecture_suspendue.wait(timeout=8)
            resultat = _seul_fil(
                lambda: notifier_etat_pointage_depuis_presences_qr(
                    identifiant, etat_pointage="CLOTUREE", nb_pointages=3
                )
            )
            assert isinstance(resultat, sync_presences.CallbackEnQuarantaine)
        finally:
            liberer.set()
        code, reponse = avenir.result(timeout=30)
    assert code == 409 and reponse["seance_uuid"] == identifiant
    assert "quarantaine" in reponse["detail"].lower()


@pytest.mark.django_db
def test_rollback_de_quarantaine_attendue_nest_pas_prise_pour_une_protection_commise(seance_publiee_commise):
    """Le résultat interne n'est durable qu'au commit externe, même en concurrence."""
    seance_id, _module_id, registre_id, identifiant = seance_publiee_commise
    _preparer_brouillon_commis(registre_id, avec_trace=False)
    protection_ecrite = threading.Event()
    liberer = threading.Event()
    pids = [queue.Queue(maxsize=1), queue.Queue(maxsize=1)]

    def callback_annule():
        def operation():
            try:
                with transaction.atomic():
                    pids[0].put(connection.connection.get_backend_pid())
                    resultat = notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE")
                    assert isinstance(resultat, sync_presences.CallbackEnQuarantaine)
                    protection_ecrite.set()
                    if not liberer.wait(timeout=8):
                        raise TimeoutError("Le test n'a pas libéré la transaction.")
                    raise RuntimeError("rollback fictif")
            except RuntimeError:
                return "annule"

        return _dans_fil(operation)

    def publication():
        def operation():
            pids[1].put(connection.connection.get_backend_pid())
            publier_seance(Seance.objects.get(pk=seance_id))
            return "publiee"

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        premier = executeur.submit(callback_annule)
        try:
            assert protection_ecrite.wait(timeout=8)
            bloqueur = pids[0].get(timeout=8)
            second = executeur.submit(publication)
            bloque = pids[1].get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "La publication n'attend pas la transaction."
        finally:
            liberer.set()
        assert premier.result(timeout=30) == "annule"
        assert second.result(timeout=30) == "publiee"
    registre = SeancePublicationRegistry.objects.get(pk=registre_id)
    assert registre.statut == "PUBLIEE" and registre.quarantaine_pointage_at is None
    assert not registre.notifications_pointage_quarantaine.exists()
    assert registre.evenements_sync.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("inverse", [False, True])
def test_mutualisation_commise_avant_quarantaine_est_preservee(seance_publiee_commise, inverse):
    seance_id, _module_id, registre_id, identifiant = seance_publiee_commise
    _preparer_brouillon_commis(registre_id, avec_trace=False)
    mutualisation_ecrite = threading.Event()
    liberer = threading.Event()
    pids = [queue.Queue(maxsize=1), queue.Queue(maxsize=1)]

    def mutualisation():
        def operation():
            with transaction.atomic():
                pids[0].put(connection.connection.get_backend_pid())
                registre = SeancePublicationRegistry.objects.get(pk=registre_id)
                groupe = Seance.objects.get(pk=seance_id).groupe
                if inverse:
                    groupe.registres_seances_mutualisees.add(registre)
                else:
                    registre.groupes_mutualises.add(groupe)
                mutualisation_ecrite.set()
                if not liberer.wait(timeout=8):
                    raise TimeoutError("Le test n'a pas libéré la mutualisation.")
                return groupe.pk

        return _dans_fil(operation)

    def callback():
        def operation():
            pids[1].put(connection.connection.get_backend_pid())
            return notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="OUVERTE_EN_COURS")

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        premier = executeur.submit(mutualisation)
        try:
            assert mutualisation_ecrite.wait(timeout=8)
            bloqueur = pids[0].get(timeout=8)
            second = executeur.submit(callback)
            bloque = pids[1].get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "Le callback n'attend pas la mutualisation."
        finally:
            liberer.set()
        groupe_id = premier.result(timeout=30)
        assert isinstance(second.result(timeout=30), sync_presences.CallbackEnQuarantaine)
    registre = SeancePublicationRegistry.objects.get(pk=registre_id)
    assert registre.est_verrouillee_par_pointage and registre.groupes_mutualises.filter(pk=groupe_id).exists()
    assert not registre.evenements_sync.exists() and not registre.instantanes_attendus.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["push", "acquittement"])
@pytest.mark.parametrize("commit", [True, False])
def test_outbox_attend_callback_sur_son_registre_avant_dautoriser_la_tentative(
    seance_publiee_commise, settings, operation, commit
):
    """La décision attend le commit ou le rollback de la quarantaine du registre."""
    _seance_id, _module_id, registre_id, identifiant = seance_publiee_commise
    _preparer_brouillon_commis(registre_id, avec_trace=True)
    evenement_initial = SyncOutboxEvent.objects.get(registre_id=registre_id)
    evenement_id, payload_initial = evenement_initial.pk, evenement_initial.payload
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    settings.SYGET_INTEROP_API_TOKEN = "jeton-outbox-postgres-fictif"
    callback_suspendu = threading.Event()
    liberer = threading.Event()
    pids = [queue.Queue(maxsize=1), queue.Queue(maxsize=1)]
    transmissions = []

    def callback():
        def operation_callback():
            try:
                with transaction.atomic():
                    pids[0].put(connection.connection.get_backend_pid())
                    resultat = notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE")
                    assert isinstance(resultat, sync_presences.CallbackEnQuarantaine)
                    callback_suspendu.set()
                    if not liberer.wait(timeout=8):
                        raise TimeoutError("Le test n'a pas libéré le callback.")
                    if not commit:
                        raise RuntimeError("rollback fictif")
            except RuntimeError as exc:
                assert not commit and str(exc) == "rollback fictif"
                return "rollback"
            return "commit"

        return _dans_fil(operation_callback)

    def operation_outbox():
        def appeler():
            pids[1].put(connection.connection.get_backend_pid())
            if operation == "acquittement":
                response = Client().post(
                    f"/api/interop/evenements/{evenement_id}/acquitter/",
                    HTTP_AUTHORIZATION="Bearer jeton-outbox-postgres-fictif",
                )
                return response.status_code, response.json()

            def transport(_url, body, _headers):
                assert connection.get_autocommit() and not connection.in_atomic_block
                transmissions.append(json.loads(body))
                return 202, ""

            return livrer_evenements_outbox_vers_presences_qr(webhook_url=URL_TEST, transport=transport)

        return _dans_fil(appeler)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        premier = executeur.submit(callback)
        try:
            assert callback_suspendu.wait(timeout=8)
            bloqueur = pids[0].get(timeout=8)
            second = executeur.submit(operation_outbox)
            bloque = pids[1].get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "L'opération Outbox n'attend pas le registre."
        finally:
            liberer.set()
        assert premier.result(timeout=30) == ("commit" if commit else "rollback")
        resultat = second.result(timeout=30)

    evenement = SyncOutboxEvent.objects.get(pk=evenement_id)
    if commit:
        assert evenement.statut_livraison == "PENDING" and evenement.tentatives == 0
        assert not evenement.consomme_par_pull and transmissions == []
        if operation == "push":
            assert resultat["suspendue_par_quarantaine"] is True and resultat["processed"] == 0
        else:
            assert resultat[0] == 409 and resultat[1]["suspendue_par_quarantaine"] is True
    else:
        assert evenement.statut_livraison == "DELIVERED"
        if operation == "push":
            assert resultat["delivered"] == 1 and transmissions == [payload_initial]
            assert evenement.tentatives == 1 and not evenement.consomme_par_pull
        else:
            assert resultat[0] == 200 and evenement.consomme_par_pull
            assert evenement.tentatives == 0 and transmissions == []


@pytest.mark.django_db
def test_acquittement_commis_avant_quarantaine_nest_pas_retracte(seance_publiee_commise, settings):
    _seance_id, _module_id, registre_id, identifiant = seance_publiee_commise
    _preparer_brouillon_commis(registre_id, avec_trace=True)
    evenement_id = SyncOutboxEvent.objects.get(registre_id=registre_id).pk
    settings.SYGET_INTEROP_API_TOKEN = "jeton-outbox-postgres-fictif"
    acquittement_ecrit = threading.Event()
    liberer = threading.Event()
    pids = [queue.Queue(maxsize=1), queue.Queue(maxsize=1)]

    def acquitter():
        def operation():
            with transaction.atomic():
                pids[0].put(connection.connection.get_backend_pid())
                response = Client().post(
                    f"/api/interop/evenements/{evenement_id}/acquitter/",
                    HTTP_AUTHORIZATION="Bearer jeton-outbox-postgres-fictif",
                )
                acquittement_ecrit.set()
                if not liberer.wait(timeout=8):
                    raise TimeoutError("Le test n'a pas libéré l'acquittement.")
                return response.status_code

        return _dans_fil(operation)

    def callback():
        def operation():
            pids[1].put(connection.connection.get_backend_pid())
            return notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE")

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        premier = executeur.submit(acquitter)
        try:
            assert acquittement_ecrit.wait(timeout=8)
            bloqueur = pids[0].get(timeout=8)
            second = executeur.submit(callback)
            bloque = pids[1].get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "Le callback n'attend pas l'acquittement."
        finally:
            liberer.set()
        assert premier.result(timeout=30) == 200
        assert isinstance(second.result(timeout=30), sync_presences.CallbackEnQuarantaine)
    evenement = SyncOutboxEvent.objects.get(pk=evenement_id)
    assert evenement.consomme_par_pull and evenement.statut_livraison == "DELIVERED"
    assert evenement.registre.quarantaine_pointage_at is not None


@pytest.mark.django_db
@pytest.mark.parametrize("moment", ["avant_premiere_lecture", "avant_recontrole"])
def test_pull_refuse_une_quarantaine_commise_pendant_la_construction(
    seance_publiee_commise, settings, monkeypatch, moment
):
    _seance_id, _module_id, registre_id, identifiant = seance_publiee_commise
    _preparer_brouillon_commis(registre_id, avec_trace=True)
    evenement_id = SyncOutboxEvent.objects.get(registre_id=registre_id).pk
    settings.SYGET_INTEROP_API_TOKEN = "jeton-outbox-postgres-fictif"
    lecture_suspendue = threading.Event()
    liberer = threading.Event()
    originale = interop_api.premiere_barriere_quarantaine_outbox
    appels = 0

    def barriere_intercalee():
        nonlocal appels
        appels += 1
        if (appels == 1 and moment == "avant_premiere_lecture") or (appels == 2 and moment == "avant_recontrole"):
            lecture_suspendue.set()
            if not liberer.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la lecture.")
        return originale()

    monkeypatch.setattr(interop_api, "premiere_barriere_quarantaine_outbox", barriere_intercalee)

    def lire():
        def operation():
            response = Client().get(
                "/api/interop/evenements/", HTTP_AUTHORIZATION="Bearer jeton-outbox-postgres-fictif"
            )
            return response.status_code, response.json()

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=1) as executeur:
        avenir = executeur.submit(lire)
        try:
            assert lecture_suspendue.wait(timeout=8)
            resultat = _seul_fil(
                lambda: notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE")
            )
            assert isinstance(resultat, sync_presences.CallbackEnQuarantaine)
        finally:
            liberer.set()
        code, contenu = avenir.result(timeout=30)
    assert code == 409 and "evenements" not in contenu
    assert contenu["barriere_quarantaine"] == {"evenement_id": evenement_id, "seance_uuid": identifiant}


@pytest.mark.django_db
@pytest.mark.parametrize("pause", ["avant_transport", "dans_transport"])
def test_tentative_admise_avant_quarantaine_peut_etre_envoyee_apres_son_commit(
    seance_publiee_commise, settings, monkeypatch, pause
):
    """Limite : une admission déjà donnée n'est pas une révocation distante."""
    _seance_id, _module_id, registre_id, identifiant = seance_publiee_commise
    _preparer_brouillon_commis(registre_id, avec_trace=True)
    evenement_initial = SyncOutboxEvent.objects.get(registre_id=registre_id)
    evenement_id, payload_initial = evenement_initial.pk, evenement_initial.payload
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    operation_suspendue = threading.Event()
    liberer = threading.Event()
    transmissions = []
    original_refresh = SyncOutboxEvent.refresh_from_db

    def refresh_suspendu(instance, *args, **kwargs):
        result = original_refresh(instance, *args, **kwargs)
        if pause == "avant_transport" and instance.pk == evenement_id and kwargs.get("fields") == ["tentatives"]:
            assert connection.get_autocommit() and not connection.in_atomic_block
            operation_suspendue.set()
            if not liberer.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré l'admission.")
        return result

    monkeypatch.setattr(SyncOutboxEvent, "refresh_from_db", refresh_suspendu)

    def transport(_url, body, _headers):
        assert connection.get_autocommit() and not connection.in_atomic_block
        transmissions.append(json.loads(body))
        if pause == "dans_transport":
            operation_suspendue.set()
            if not liberer.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré le transport.")
        return 202, ""

    def push():
        return _dans_fil(lambda: livrer_evenements_outbox_vers_presences_qr(webhook_url=URL_TEST, transport=transport))

    with ThreadPoolExecutor(max_workers=1) as executeur:
        avenir = executeur.submit(push)
        try:
            assert operation_suspendue.wait(timeout=8)
            # Le registre ne doit pas rester verrouillé pendant le transport ni
            # l'attente avant celui-ci : le callback doit pouvoir se commettre.
            resultat = _seul_fil(
                lambda: notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE")
            )
            assert isinstance(resultat, sync_presences.CallbackEnQuarantaine)
        finally:
            liberer.set()
        bilan = avenir.result(timeout=30)
    assert transmissions == [payload_initial]
    assert bilan["processed"] == bilan["delivered"] == 1
    assert bilan["suspendue_par_quarantaine"] is True
    evenement = SyncOutboxEvent.objects.get(pk=evenement_id)
    assert evenement.registre.quarantaine_pointage_at is not None
    assert evenement.statut_livraison == "DELIVERED" and evenement.tentatives == 1


@pytest.mark.django_db
def test_curseur_par_id_peut_manquer_un_evenement_commis_plus_tard(evenement_commis, settings):
    """Limite existante : l'ordre des séquences ne garantit pas celui des commits."""
    evenement_initial, _ = evenement_commis
    registre_id = SyncOutboxEvent.objects.get(pk=evenement_initial).registre_id
    settings.SYGET_INTEROP_API_TOKEN = "jeton-outbox-postgres-fictif"
    evenement_non_commis = threading.Event()
    liberer = threading.Event()
    ids = queue.Queue(maxsize=1)

    def transaction_lente():
        def operation():
            with transaction.atomic():
                evt = SyncOutboxEvent.objects.create(
                    registre_id=registre_id,
                    event_type="SEANCE_MODIFIEE",
                    seance_version=2,
                    idempotency_key="commit-tardif-" + uuid.uuid4().hex,
                    payload={"transaction": "lente"},
                )
                ids.put(evt.pk)
                evenement_non_commis.set()
                if not liberer.wait(timeout=8):
                    raise TimeoutError("Le test n'a pas libéré la transaction lente.")
                return evt.pk

        return _dans_fil(operation)

    def creer_commis():
        return SyncOutboxEvent.objects.create(
            registre_id=registre_id,
            event_type="SEANCE_MODIFIEE",
            seance_version=3,
            idempotency_key="commit-rapide-" + uuid.uuid4().hex,
            payload={"transaction": "rapide"},
        ).pk

    def lire(url):
        response = Client().get(url, HTTP_AUTHORIZATION="Bearer jeton-outbox-postgres-fictif")
        return response.status_code, response.json()

    with ThreadPoolExecutor(max_workers=1) as executeur:
        avenir = executeur.submit(transaction_lente)
        try:
            assert evenement_non_commis.wait(timeout=8)
            lent_id = ids.get(timeout=8)
            rapide_id = _seul_fil(creer_commis)
            assert evenement_initial < lent_id < rapide_id
            code, contenu = _seul_fil(lambda: lire(f"/api/interop/evenements/?apres={evenement_initial}"))
            assert code == 200 and [e["id"] for e in contenu["evenements"]] == [rapide_id]
        finally:
            liberer.set()
        assert avenir.result(timeout=30) == lent_id
    code, apres = _seul_fil(lambda: lire(f"/api/interop/evenements/?apres={rapide_id}"))
    assert code == 200 and apres["evenements"] == []
    # Sans ce curseur, une relecture retrouve l'événement tardivement commis ;
    # il faut encore définir le protocole de déduplication et de reprise.
    code, relecture = _seul_fil(lambda: lire("/api/interop/evenements/?non_consommes=1"))
    assert code == 200 and lent_id in [e["id"] for e in relecture["evenements"]]


@pytest.mark.django_db
def test_reponse_pull_deja_autorisee_ne_peut_pas_etre_retractee(seance_publiee_commise, settings, monkeypatch):
    """La quarantaine après le contrôle final n'annule pas la réponse en vol."""
    _seance_id, _module_id, registre_id, identifiant = seance_publiee_commise
    _preparer_brouillon_commis(registre_id, avec_trace=True)
    evenement_id = SyncOutboxEvent.objects.get(registre_id=registre_id).pk
    settings.SYGET_INTEROP_API_TOKEN = "jeton-outbox-postgres-fictif"
    resultat_deja_lu = threading.Event()
    liberer = threading.Event()
    originale = interop_api.premiere_barriere_quarantaine_outbox
    appels = 0

    def resultat_suspendu():
        nonlocal appels
        appels += 1
        resultat = originale()
        if appels == 2:
            assert resultat is None
            resultat_deja_lu.set()
            if not liberer.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la réponse pull.")
        return resultat

    monkeypatch.setattr(interop_api, "premiere_barriere_quarantaine_outbox", resultat_suspendu)

    def lire():
        def operation():
            reponse = Client().get("/api/interop/evenements/", HTTP_AUTHORIZATION="Bearer jeton-outbox-postgres-fictif")
            return reponse.status_code, reponse.json()

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=1) as executeur:
        avenir = executeur.submit(lire)
        try:
            assert resultat_deja_lu.wait(timeout=8)
            resultat = _seul_fil(
                lambda: notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE")
            )
            assert isinstance(resultat, sync_presences.CallbackEnQuarantaine)
        finally:
            liberer.set()
        code, contenu = avenir.result(timeout=30)
    assert code == 200 and [e["id"] for e in contenu["evenements"]] == [evenement_id]
    assert SeancePublicationRegistry.objects.get(pk=registre_id).quarantaine_pointage_at is not None


@pytest.mark.django_db
def test_acquittement_autre_registre_en_vol_peut_suivre_une_nouvelle_barriere(
    seance_publiee_commise, settings, monkeypatch
):
    """Le verrou par registre ne sérialise pas une nouvelle barrière d'un autre registre."""
    _seance_id, _module_id, registre_id, identifiant = seance_publiee_commise
    _preparer_brouillon_commis(registre_id, avec_trace=True)
    evenement_bloquant = SyncOutboxEvent.objects.get(registre_id=registre_id)
    formation_id = evenement_bloquant.registre.formation_id
    settings.SYGET_INTEROP_API_TOKEN = "jeton-outbox-postgres-fictif"

    def creer_autre():
        autre = SeancePublicationRegistry.objects.create(
            formation_id=formation_id, statut="PUBLIEE", est_publiee_au_moins_une_fois=True
        )
        return SyncOutboxEvent.objects.create(
            registre=autre,
            event_type="SEANCE_PUBLIEE",
            idempotency_key="acquittement-concurrent-autre-" + uuid.uuid4().hex,
            payload={"autre": "fictif"},
        ).pk

    evenement_autre = _seul_fil(creer_autre)
    assert evenement_autre > evenement_bloquant.pk
    resultat_deja_lu = threading.Event()
    liberer = threading.Event()
    originale = interop_api.premiere_barriere_quarantaine_outbox

    def resultat_suspendu():
        resultat = originale()
        assert resultat is None
        resultat_deja_lu.set()
        if not liberer.wait(timeout=8):
            raise TimeoutError("Le test n'a pas libéré l'acquittement.")
        return resultat

    monkeypatch.setattr(interop_api, "premiere_barriere_quarantaine_outbox", resultat_suspendu)

    def acquitter():
        def operation():
            response = Client().post(
                f"/api/interop/evenements/{evenement_autre}/acquitter/",
                HTTP_AUTHORIZATION="Bearer jeton-outbox-postgres-fictif",
            )
            return response.status_code

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=1) as executeur:
        avenir = executeur.submit(acquitter)
        try:
            assert resultat_deja_lu.wait(timeout=8)
            resultat = _seul_fil(
                lambda: notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE")
            )
            assert isinstance(resultat, sync_presences.CallbackEnQuarantaine)
        finally:
            liberer.set()
        assert avenir.result(timeout=30) == 200
    evenement = SyncOutboxEvent.objects.get(pk=evenement_autre)
    assert evenement.consomme_par_pull and evenement.statut_livraison == "DELIVERED"
    assert SeancePublicationRegistry.objects.get(pk=registre_id).quarantaine_pointage_at is not None


@pytest.mark.django_db
def test_curseur_peut_manquer_une_cloture_service_commise_apres_une_autre(seance_publiee_commise, settings):
    """Même trou reproduit avec deux vrais callbacks de clôture sur deux séances."""
    _seance_id, module_id, registre_id, identifiant_lent = seance_publiee_commise
    formation_id = SeancePublicationRegistry.objects.get(pk=registre_id).formation_id
    settings.SYGET_INTEROP_API_TOKEN = "jeton-outbox-postgres-fictif"

    def creer_seconde_seance():
        groupe = Groupe.objects.create(formation_id=formation_id, nom="CURSEUR-" + uuid.uuid4().hex)
        seance = Seance.objects.create(
            groupe=groupe,
            module_id=module_id,
            date=datetime.date(2035, 1, 6),
            heure_debut=datetime.time(8),
            heure_fin=datetime.time(10),
            duree_minutes=120,
        )
        registre, publication = publier_seance(seance)
        return groupe.pk, seance.pk, registre.pk, str(registre.seance_uuid), publication.pk

    groupe_id, seance_id, autre_registre_id, identifiant_rapide, avant_id = _seul_fil(creer_seconde_seance)
    lente_pret = threading.Event()
    liberer = threading.Event()
    ids = queue.Queue(maxsize=1)

    def cloture_lente():
        def operation():
            with transaction.atomic():
                notifier_etat_pointage_depuis_presences_qr(identifiant_lent, etat_pointage="CLOTUREE")
                evenement = SyncOutboxEvent.objects.get(registre_id=registre_id, event_type="SEANCE_CLOTUREE")
                ids.put(evenement.pk)
                lente_pret.set()
                if not liberer.wait(timeout=8):
                    raise TimeoutError("Le test n'a pas libéré la clôture lente.")
                return evenement.pk

        return _dans_fil(operation)

    def cloture_rapide():
        notifier_etat_pointage_depuis_presences_qr(identifiant_rapide, etat_pointage="CLOTUREE")
        return SyncOutboxEvent.objects.get(registre_id=autre_registre_id, event_type="SEANCE_CLOTUREE").pk

    def lire(url):
        response = Client().get(url, HTTP_AUTHORIZATION="Bearer jeton-outbox-postgres-fictif")
        return response.status_code, response.json()

    try:
        with ThreadPoolExecutor(max_workers=1) as executeur:
            avenir = executeur.submit(cloture_lente)
            try:
                assert lente_pret.wait(timeout=8)
                lent_id = ids.get(timeout=8)
                rapide_id = _seul_fil(cloture_rapide)
                assert avant_id < lent_id < rapide_id
                code, contenu = _seul_fil(lambda: lire(f"/api/interop/evenements/?apres={avant_id}"))
                assert code == 200 and [e["id"] for e in contenu["evenements"]] == [rapide_id]
            finally:
                liberer.set()
            assert avenir.result(timeout=30) == lent_id
        code, suite = _seul_fil(lambda: lire(f"/api/interop/evenements/?apres={rapide_id}"))
        assert code == 200 and suite["evenements"] == []
        assert SyncOutboxEvent.objects.filter(pk=lent_id, registre_id=registre_id).exists()
    finally:

        def nettoyer():
            with transaction.atomic():
                NotificationPointageEnQuarantaine.objects.filter(registre_id=autre_registre_id).delete()
                SeancePublicationRegistry.objects.filter(pk=autre_registre_id).delete()
                Seance.objects.filter(pk=seance_id).delete()
                Groupe.objects.filter(pk=groupe_id).delete()

        _seul_fil(nettoyer)


@pytest.mark.django_db
@pytest.mark.parametrize("commit", [True, False])
def test_notification_sans_date_reste_protectrice_apres_callback_concurrent(seance_publiee_commise, commit):
    """Un nouveau callback attend sous verrou sans reconstituer l'horodatage absent."""
    _seance_id, _module_id, registre_id, identifiant = seance_publiee_commise

    def signal_preexistant():
        NotificationPointageEnQuarantaine.objects.create(
            registre_id=registre_id, etat_pointage="DEJA_POINTEE", nb_pointages=1, motif="ANOMALIE_FICTIVE"
        )
        return SeancePublicationRegistry.objects.filter(pk=registre_id).values().get()

    avant = _seul_fil(signal_preexistant)
    callback_suspendu = threading.Event()
    liberer = threading.Event()
    pids = [queue.Queue(maxsize=1), queue.Queue(maxsize=1)]

    def callback():
        def operation():
            try:
                with transaction.atomic():
                    pids[0].put(connection.connection.get_backend_pid())
                    resultat = notifier_etat_pointage_depuis_presences_qr(
                        identifiant, etat_pointage="CLOTUREE", nb_pointages=2
                    )
                    assert isinstance(resultat, sync_presences.CallbackEnQuarantaine)
                    callback_suspendu.set()
                    if not liberer.wait(timeout=8):
                        raise TimeoutError("Le test n'a pas libéré le callback.")
                    if not commit:
                        raise RuntimeError("rollback fictif")
            except RuntimeError as exc:
                assert not commit and str(exc) == "rollback fictif"
                return "rollback"
            return "commit"

        return _dans_fil(operation)

    def depublier():
        def operation():
            pids[1].put(connection.connection.get_backend_pid())
            try:
                depublier_seance(SeancePublicationRegistry.objects.get(pk=registre_id), confirmer_seance_proche=True)
            except SeanceVerrouilleeError:
                return "refuse"
            return "autorise"

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        premier = executeur.submit(callback)
        try:
            assert callback_suspendu.wait(timeout=8)
            bloqueur = pids[0].get(timeout=8)
            second = executeur.submit(depublier)
            bloque = pids[1].get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "La dépublication n'attend pas le verrou du registre."
        finally:
            liberer.set()
        assert premier.result(timeout=30) == ("commit" if commit else "rollback")
        assert second.result(timeout=30) == "refuse"

    registre = SeancePublicationRegistry.objects.get(pk=registre_id)
    assert SeancePublicationRegistry.objects.filter(pk=registre_id).values().get() == avant
    assert registre.est_en_quarantaine and registre.quarantaine_pointage_at is None
    signaux = set(registre.notifications_pointage_quarantaine.values_list("etat_pointage", "nb_pointages"))
    assert signaux == ({("DEJA_POINTEE", 1), ("CLOTUREE", 2)} if commit else {("DEJA_POINTEE", 1)})


@pytest.mark.django_db
@pytest.mark.parametrize("premier_commit", [True, False])
@pytest.mark.parametrize("rejeu_identique", [True, False])
def test_callbacks_concurrents_preservent_lobservation_de_notification_initialement_absente(
    seance_publiee_commise, premier_commit, rejeu_identique
):
    """Le premier commit visible porte l'observation ; un rollback ne la fabrique pas."""
    from apps.injs_lmd.management.commands.auditer_historiques_interop import _conflits

    _seance_id, _module_id, registre_id, identifiant = seance_publiee_commise
    date_fictive = datetime.datetime(2025, 1, 1, tzinfo=datetime.timezone.utc)
    evenements_avant = list(SyncOutboxEvent.objects.filter(registre_id=registre_id).values_list("payload", flat=True))

    def preparer():
        SeancePublicationRegistry.objects.filter(pk=registre_id).update(quarantaine_pointage_at=date_fictive)
        assert not NotificationPointageEnQuarantaine.objects.filter(registre_id=registre_id).exists()
        return SeancePublicationRegistry.objects.filter(pk=registre_id).values().get()

    avant = _seul_fil(preparer)
    pret = threading.Event()
    liberer = threading.Event()
    pids = [queue.Queue(maxsize=1), queue.Queue(maxsize=1)]

    def premier():
        def operation():
            try:
                with transaction.atomic():
                    pids[0].put(connection.connection.get_backend_pid())
                    resultat = notifier_etat_pointage_depuis_presences_qr(
                        identifiant, etat_pointage="CLOTUREE", nb_pointages=2
                    )
                    assert isinstance(resultat, sync_presences.CallbackEnQuarantaine)
                    trace = NotificationPointageEnQuarantaine.objects.get(registre_id=registre_id)
                    assert trace.motif == "QUARANTAINE_SANS_NOTIFICATION"
                    pret.set()
                    if not liberer.wait(timeout=8):
                        raise TimeoutError("Le test n'a pas libéré le callback.")
                    if not premier_commit:
                        raise RuntimeError("rollback fictif")
            except RuntimeError as exc:
                assert not premier_commit and str(exc) == "rollback fictif"
                return "rollback"
            return "commit"

        return _dans_fil(operation)

    def second():
        def operation():
            pids[1].put(connection.connection.get_backend_pid())
            return notifier_etat_pointage_depuis_presences_qr(
                identifiant,
                etat_pointage="CLOTUREE" if rejeu_identique else "DEJA_POINTEE",
                nb_pointages=2 if rejeu_identique else 3,
            )

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        premier_resultat = executeur.submit(premier)
        try:
            assert pret.wait(timeout=8)
            bloqueur = pids[0].get(timeout=8)
            second_resultat = executeur.submit(second)
            bloque = pids[1].get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "Le second callback n'attend pas le registre."
        finally:
            liberer.set()
        assert premier_resultat.result(timeout=30) == ("commit" if premier_commit else "rollback")
        assert isinstance(second_resultat.result(timeout=30), sync_presences.CallbackEnQuarantaine)

    registre = SeancePublicationRegistry.objects.get(pk=registre_id)
    assert SeancePublicationRegistry.objects.filter(pk=registre_id).values().get() == avant
    signaux = list(
        registre.notifications_pointage_quarantaine.order_by("pk").values_list("etat_pointage", "nb_pointages", "motif")
    )
    marqueur = "QUARANTAINE_SANS_NOTIFICATION"
    if premier_commit and not rejeu_identique:
        attendu = [("CLOTUREE", 2, marqueur), ("DEJA_POINTEE", 3, "QUARANTAINE_EXISTANTE")]
    elif premier_commit or rejeu_identique:
        attendu = [("CLOTUREE", 2, marqueur)]
    else:
        attendu = [("DEJA_POINTEE", 3, marqueur)]
    assert signaux == attendu
    codes = _conflits(registre)
    assert "QUARANTAINE_SANS_NOTIFICATION_OBSERVEE" in codes
    assert "QUARANTAINE_SANS_NOTIFICATION" not in codes
    assert registre.est_verrouillee_par_pointage
    assert list(registre.evenements_sync.values_list("payload", flat=True)) == evenements_avant


@pytest.mark.django_db
@pytest.mark.parametrize("commit_lent", [True, False])
def test_relecture_non_consommes_sans_curseur_retrouve_un_commit_tardif_sous_hypotheses(
    seance_publiee_commise, settings, commit_lent
):
    """Deux vrais callbacks : un simple scan ne prouve ni ordre ni application distante."""
    _seance_id, module_id, registre_id, identifiant_lent = seance_publiee_commise
    formation_id = SeancePublicationRegistry.objects.get(pk=registre_id).formation_id
    initial_id = SyncOutboxEvent.objects.get(registre_id=registre_id).pk
    settings.SYGET_INTEROP_API_TOKEN = "jeton-relecture-fictif"
    headers = {"HTTP_AUTHORIZATION": "Bearer jeton-relecture-fictif"}

    def preparer():
        groupe = Groupe.objects.create(formation_id=formation_id, nom="RELECTURE-" + uuid.uuid4().hex)
        seance = Seance.objects.create(
            groupe=groupe,
            module_id=module_id,
            date=datetime.date(2035, 1, 6),
            heure_debut=datetime.time(8),
            heure_fin=datetime.time(10),
            duree_minutes=120,
        )
        registre, publication = publier_seance(seance)
        client = Client()
        # Ces deux événements fictifs servent uniquement à vider le préfixe du scénario.
        for pk in (initial_id, publication.pk):
            assert client.post(f"/api/interop/evenements/{pk}/acquitter/", **headers).status_code == 200
        return groupe.pk, seance.pk, registre.pk, str(registre.seance_uuid), publication.pk

    groupe_id, seance_id, autre_registre_id, identifiant_rapide, publication_id = _seul_fil(preparer)
    lente_pret = threading.Event()
    liberer = threading.Event()
    ids = queue.Queue(maxsize=1)

    def cloture_lente():
        def operation():
            try:
                with transaction.atomic():
                    notifier_etat_pointage_depuis_presences_qr(identifiant_lent, etat_pointage="CLOTUREE")
                    evenement = SyncOutboxEvent.objects.get(registre_id=registre_id, event_type="SEANCE_CLOTUREE")
                    ids.put(evenement.pk)
                    lente_pret.set()
                    if not liberer.wait(timeout=8):
                        raise TimeoutError("Le test n'a pas libéré le callback lent.")
                    if not commit_lent:
                        raise RuntimeError("rollback fictif")
                    return evenement.pk
            except RuntimeError as exc:
                assert not commit_lent and str(exc) == "rollback fictif"
                return None

        return _dans_fil(operation)

    def cloture_rapide():
        notifier_etat_pointage_depuis_presences_qr(identifiant_rapide, etat_pointage="CLOTUREE")
        return SyncOutboxEvent.objects.get(registre_id=autre_registre_id, event_type="SEANCE_CLOTUREE").pk

    def lire(query):
        response = Client().get(f"/api/interop/evenements/?{query}", **headers)
        assert response.status_code == 200
        return [event["id"] for event in response.json()["evenements"]]

    try:
        with ThreadPoolExecutor(max_workers=1) as executeur:
            avenir = executeur.submit(cloture_lente)
            try:
                assert lente_pret.wait(timeout=8)
                lent_id = ids.get(timeout=8)
                rapide_id = _seul_fil(cloture_rapide)
                assert publication_id < lent_id < rapide_id
                assert _seul_fil(lambda: lire("non_consommes=1")) == [rapide_id]
                assert _seul_fil(lambda: lire("non_consommes=1")) == [rapide_id]  # pas de revendication
                ack = _seul_fil(lambda: Client().post(f"/api/interop/evenements/{rapide_id}/acquitter/", **headers))
                assert ack.status_code == 200
            finally:
                liberer.set()
            assert avenir.result(timeout=30) == (lent_id if commit_lent else None)
        # Même avec le filtre non_consommes, un curseur déjà avancé manque l'ID inférieur.
        assert _seul_fil(lambda: lire(f"non_consommes=1&apres={rapide_id}")) == []
        attendu = [lent_id] if commit_lent else []
        assert _seul_fil(lambda: lire("non_consommes=1")) == attendu
        if commit_lent:
            lent = SyncOutboxEvent.objects.get(pk=lent_id)
            assert not lent.consomme_par_pull and lent.statut_livraison == "PENDING"
    finally:

        def nettoyer():
            with transaction.atomic():
                NotificationPointageEnQuarantaine.objects.filter(registre_id=autre_registre_id).delete()
                SeancePublicationRegistry.objects.filter(pk=autre_registre_id).delete()
                Seance.objects.filter(pk=seance_id).delete()
                Groupe.objects.filter(pk=groupe_id).delete()

        _seul_fil(nettoyer)


@pytest.mark.django_db
def test_inventaire_outbox_annonce_ses_lectures_non_instantanees(evenement_commis, monkeypatch):
    """Une insertion commise entre les deux requêtes peut figurer seulement dans l'échantillon."""
    from django.db.models import QuerySet

    evenement_initial, _ = evenement_commis
    registre_id = SyncOutboxEvent.objects.get(pk=evenement_initial).registre_id
    premier_compte_lu = threading.Event()
    liberer = threading.Event()
    aggregate_original = QuerySet.aggregate

    def aggregate_suspendu(queryset, *args, **kwargs):
        resultat = aggregate_original(queryset, *args, **kwargs)
        if queryset.model is SyncOutboxEvent:
            premier_compte_lu.set()
            if not liberer.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré l'inventaire.")
        return resultat

    monkeypatch.setattr(QuerySet, "aggregate", aggregate_suspendu)

    def inventorier():
        def operation():
            sortie = StringIO()
            call_command("inventorier_outbox_interop", database="default", max_affiches=5, stdout=sortie)
            return json.loads(sortie.getvalue())

        return _dans_fil(operation)

    def ajouter():
        return SyncOutboxEvent.objects.create(
            registre_id=registre_id,
            event_type="SEANCE_MODIFIEE",
            seance_version=2,
            idempotency_key="inventaire-intercale-" + uuid.uuid4().hex,
            payload={"donnee": "fictive"},
        ).pk

    with ThreadPoolExecutor(max_workers=1) as executeur:
        avenir = executeur.submit(inventorier)
        try:
            assert premier_compte_lu.wait(timeout=8)
            intercale = _seul_fil(ajouter)
        finally:
            liberer.set()
        rapport = avenir.result(timeout=30)
    assert rapport["lecture_non_instantanee"] is True
    assert rapport["comptes"]["evenements"] == 1
    assert [ligne["id"] for ligne in rapport["details"]] == [evenement_initial, intercale]


@pytest.mark.django_db
def test_inventaire_outbox_fonctionne_en_transaction_postgresql_read_only(evenement_commis):
    """La commande ne requiert aucune écriture pour lire les deux jeux de résultats."""
    evenement_initial, _ = evenement_commis

    def operation():
        with transaction.atomic():
            with connection.cursor() as curseur:
                curseur.execute("SET TRANSACTION READ ONLY")
            sortie = StringIO()
            call_command("inventorier_outbox_interop", database="default", max_affiches=5, stdout=sortie)
            return json.loads(sortie.getvalue())

    rapport = _seul_fil(operation)
    assert rapport["comptes"]["evenements"] == 1
    assert [item["id"] for item in rapport["details"]] == [evenement_initial]
    assert rapport["observabilite"]["reception_distante"] == "INCONNUE"


@pytest.mark.django_db
def test_examen_cles_outbox_en_transaction_postgresql_read_only(evenement_commis):
    """La recherche d'une clé incohérente ne nécessite aucune écriture."""
    evenement_initial, _ = evenement_commis
    registre_id = SyncOutboxEvent.objects.get(pk=evenement_initial).registre_id
    suspect_id = _seul_fil(
        lambda: SyncOutboxEvent.objects.create(
            registre_id=registre_id,
            event_type="SEANCE_MODIFIEE",
            seance_version=1,
            idempotency_key="cle-differente-fictive-" + uuid.uuid4().hex,
            payload={"contenu": "ne doit pas sortir"},
        ).pk
    )

    def operation():
        with transaction.atomic():
            with connection.cursor() as curseur:
                curseur.execute("SET TRANSACTION READ ONLY")
            sortie = StringIO()
            with pytest.raises(CommandError, match="incohérences"):
                call_command("examiner_cles_outbox_interop", database="default", max_affiches=5, stdout=sortie)
            return json.loads(sortie.getvalue()), sortie.getvalue()

    rapport, sortie = _seul_fil(operation)
    assert rapport["evenements_examines"] == rapport["cles_verifiees"] == 2
    assert rapport["details"] == [{"evenement_id": suspect_id, "anomalies": ["CLE_NON_CONFORME_AUX_METADONNEES"]}]
    assert rapport["exhaustivite_garantie"] is False and "ne doit pas sortir" not in sortie


@pytest.mark.django_db
def test_examen_cles_outbox_peut_manquer_un_id_commis_apres_le_passage(evenement_commis):
    """La pagination d'examen n'est pas une frontière de commit ni un inventaire exhaustif."""
    evenement_initial, _ = evenement_commis
    registre = SyncOutboxEvent.objects.get(pk=evenement_initial).registre
    registre_id, registre_uuid = registre.pk, registre.seance_uuid
    lent_en_attente = threading.Event()
    liberer = threading.Event()
    identifiants = queue.Queue(maxsize=1)

    def transaction_lente():
        def operation():
            with transaction.atomic():
                evt = SyncOutboxEvent.objects.create(
                    registre_id=registre_id,
                    event_type="SEANCE_ANNULEE",
                    seance_version=1,
                    idempotency_key="cle-tardive-fictive-" + uuid.uuid4().hex,
                )
                identifiants.put(evt.pk)
                lent_en_attente.set()
                if not liberer.wait(timeout=8):
                    raise TimeoutError("Le test n'a pas libéré la transaction lente.")
                return evt.pk

        return _dans_fil(operation)

    def creer_rapide():
        return SyncOutboxEvent.objects.create(
            registre_id=registre_id,
            event_type="SEANCE_MODIFIEE",
            seance_version=1,
            idempotency_key=f"syget:{registre_uuid}:v1:SEANCE_MODIFIEE",
        ).pk

    def examiner(*, apres_id=None, anomalie=False):
        sortie = StringIO()
        if anomalie:
            with pytest.raises(CommandError, match="incohérences"):
                call_command("examiner_cles_outbox_interop", database="default", max_affiches=5, stdout=sortie)
        else:
            call_command(
                "examiner_cles_outbox_interop", database="default", apres_id=apres_id, max_affiches=5, stdout=sortie
            )
        return json.loads(sortie.getvalue())

    with ThreadPoolExecutor(max_workers=1) as executeur:
        avenir = executeur.submit(transaction_lente)
        try:
            assert lent_en_attente.wait(timeout=8)
            lent_id = identifiants.get(timeout=8)
            rapide_id = _seul_fil(creer_rapide)
            assert evenement_initial < lent_id < rapide_id
            premier = _seul_fil(lambda: examiner(apres_id=evenement_initial))
            assert premier["evenements_examines"] == 1 and premier["dernier_id_examine"] == rapide_id
            assert premier["evenements_en_anomalie"] == 0 and premier["autres_lignes_visibles"] is False
        finally:
            liberer.set()
        assert avenir.result(timeout=30) == lent_id

    suivant = _seul_fil(lambda: examiner(apres_id=rapide_id))
    assert suivant["evenements_examines"] == 0 and suivant["exhaustivite_garantie"] is False
    reprise_depuis_le_debut = _seul_fil(lambda: examiner(anomalie=True))
    assert reprise_depuis_le_debut["evenements_examines"] == 3
    assert reprise_depuis_le_debut["details"] == [
        {"evenement_id": lent_id, "anomalies": ["CLE_NON_CONFORME_AUX_METADONNEES"]}
    ]


@pytest.mark.django_db
def test_collision_de_cle_intercalee_apres_lecture_annule_cloture_et_met_en_quarantaine(
    seance_publiee_commise, monkeypatch
):
    """Une insertion directe étrangère gagne une clé après le premier SELECT du callback.

    La collision est construite artificiellement : cet essai ne démontre pas
    qu'elle soit atteignable par les services normaux. PostgreSQL, ses connexions
    et les lignes utilisées sont ceux du cluster jetable exclusivement.
    """
    from django.db.models import QuerySet

    seance_id, _, registre_id, identifiant = seance_publiee_commise
    registre = _seul_fil(lambda: SeancePublicationRegistry.objects.get(pk=registre_id))
    autre_id = _seul_fil(lambda: SeancePublicationRegistry.objects.create(formation_id=registre.formation_id).pk)
    cle = f"syget:{identifiant}:v{registre.version + 1}:SEANCE_CLOTUREE"
    etat_initial = _seul_fil(lambda: SeancePublicationRegistry.objects.filter(pk=registre_id).values().get())
    photos_initiales = _seul_fil(
        lambda: list(InstantaneAttendusSeance.objects.filter(registre_id=registre_id).values())
    )
    evenements_initiaux = _seul_fil(lambda: list(SyncOutboxEvent.objects.order_by("pk").values()))
    initial_seance = _seul_fil(lambda: Seance.objects.filter(pk=seance_id).values().get())

    avant_insertion = threading.Event()
    continuer = threading.Event()
    conflit_unique_vu = threading.Event()
    ecritures_provisoires = queue.Queue(maxsize=1)
    fil_local = threading.local()
    create_original = QuerySet.create

    def create_suspendu(queryset, **kwargs):
        if (
            getattr(fil_local, "callback", False)
            and queryset.model is SyncOutboxEvent
            and kwargs.get("idempotency_key") == cle
        ):
            # get_or_create vient de manquer la clé. Les écritures ci-dessous
            # sont visibles sur cette connexion, mais ne sont pas encore commises.
            provisoire = SeancePublicationRegistry.objects.get(pk=registre_id)
            ecritures_provisoires.put(
                (
                    provisoire.statut,
                    provisoire.etat_pointage,
                    provisoire.version,
                    provisoire.nb_pointages_signales,
                    InstantaneAttendusSeance.objects.filter(registre_id=registre_id, motif="CLOTURE").count(),
                )
            )
            avant_insertion.set()
            if not continuer.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré l'émission.")
            try:
                return create_original(queryset, **kwargs)
            except IntegrityError:
                conflit_unique_vu.set()
                raise
        return create_original(queryset, **kwargs)

    monkeypatch.setattr(QuerySet, "create", create_suspendu)

    def callback():
        def operation():
            fil_local.callback = True
            try:
                return notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE", nb_pointages=5)
            finally:
                fil_local.callback = False

        return _dans_fil(operation)

    def inserer_collision():
        return SyncOutboxEvent.objects.create(
            registre_id=autre_id,
            event_type="SEANCE_MODIFIEE",
            seance_version=registre.version + 1,
            idempotency_key=cle,
            payload={"donnee_fictive": "ne pas remplacer"},
        ).pk

    with ThreadPoolExecutor(max_workers=1) as executeur:
        avenir = executeur.submit(callback)
        try:
            assert avant_insertion.wait(timeout=8)
            assert ecritures_provisoires.get(timeout=8) == ("CLOTUREE", "CLOTUREE", registre.version + 1, 5, 1)
            assert not _seul_fil(lambda: SyncOutboxEvent.objects.filter(idempotency_key=cle).exists())
            collision_id = _seul_fil(inserer_collision)
            ligne_collision = _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=collision_id).values().get())
        finally:
            continuer.set()
        resultat = avenir.result(timeout=30)

    assert conflit_unique_vu.is_set()  # pas seulement une collision visible avant la première lecture
    assert isinstance(resultat, sync_presences.CallbackEnQuarantaine)
    apres = _seul_fil(lambda: SeancePublicationRegistry.objects.filter(pk=registre_id).values().get())
    assert apres.pop("quarantaine_pointage_at") is not None
    etat_initial.pop("quarantaine_pointage_at")
    apres.pop("updated_at")
    etat_initial.pop("updated_at")
    assert apres == etat_initial
    assert _seul_fil(lambda: Seance.objects.filter(pk=seance_id).values().get()) == initial_seance
    assert _seul_fil(lambda: list(InstantaneAttendusSeance.objects.filter(registre_id=registre_id).values())) == (
        photos_initiales
    )
    assert _seul_fil(lambda: list(SyncOutboxEvent.objects.order_by("pk").values())) == [
        *evenements_initiaux,
        ligne_collision,
    ]
    signal = _seul_fil(lambda: NotificationPointageEnQuarantaine.objects.get(registre_id=registre_id))
    assert (signal.etat_pointage, signal.nb_pointages, signal.motif) == ("CLOTUREE", 5, "CLE_OUTBOX_DEJA_UTILISEE")
    assert _seul_fil(lambda: sync_presences.premiere_barriere_quarantaine_outbox().evenement_id) == (
        evenements_initiaux[0]["id"]
    )
    assert isinstance(
        _seul_fil(
            lambda: notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE", nb_pointages=5)
        ),
        sync_presences.CallbackEnQuarantaine,
    )
    assert _seul_fil(lambda: NotificationPointageEnQuarantaine.objects.filter(registre_id=registre_id).count()) == 1


@pytest.mark.django_db
@pytest.mark.parametrize("commit_quarantaine", [True, False])
def test_collision_conserve_le_verrou_jusquau_commit_ou_rollback(seance_publiee_commise, commit_quarantaine):
    """La dépublication attend même après le rollback du point de sauvegarde."""
    _seance_id, _module_id, registre_id, identifiant = seance_publiee_commise
    registre = _seul_fil(lambda: SeancePublicationRegistry.objects.get(pk=registre_id))

    def creer_collision():
        autre = SeancePublicationRegistry.objects.create(formation_id=registre.formation_id)
        return SyncOutboxEvent.objects.create(
            registre=autre,
            event_type="SEANCE_MODIFIEE",
            seance_version=registre.version + 1,
            idempotency_key=f"syget:{identifiant}:v{registre.version + 1}:SEANCE_CLOTUREE",
            payload={"donnee_fictive": "a conserver"},
        ).pk

    collision_id = _seul_fil(creer_collision)
    avant_collision = _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=collision_id).values().get())
    notification_ecrite = threading.Event()
    liberer = threading.Event()
    pids = [queue.Queue(maxsize=1), queue.Queue(maxsize=1)]

    def callback():
        def operation():
            try:
                with transaction.atomic():
                    pids[0].put(connection.connection.get_backend_pid())
                    resultat = notifier_etat_pointage_depuis_presences_qr(
                        identifiant, etat_pointage="CLOTUREE", nb_pointages=5
                    )
                    assert isinstance(resultat, sync_presences.CallbackEnQuarantaine)
                    notification_ecrite.set()
                    if not liberer.wait(timeout=8):
                        raise TimeoutError("Le test n'a pas libéré le callback.")
                    if not commit_quarantaine:
                        raise RuntimeError("rollback fictif")
            except RuntimeError as exc:
                assert not commit_quarantaine and str(exc) == "rollback fictif"
                return "rollback"
            return "commit"

        return _dans_fil(operation)

    def depublier():
        def operation():
            pids[1].put(connection.connection.get_backend_pid())
            try:
                depublier_seance(SeancePublicationRegistry.objects.get(pk=registre_id), confirmer_seance_proche=True)
            except SeanceVerrouilleeError:
                return "refuse"
            return "autorise"

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        premier = executeur.submit(callback)
        try:
            assert notification_ecrite.wait(timeout=8)
            bloqueur = pids[0].get(timeout=8)
            second = executeur.submit(depublier)
            bloque = pids[1].get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "La dépublication n'attend pas le verrou conservé."
        finally:
            liberer.set()
        assert premier.result(timeout=30) == ("commit" if commit_quarantaine else "rollback")
        assert second.result(timeout=30) == ("refuse" if commit_quarantaine else "autorise")

    apres = _seul_fil(lambda: SeancePublicationRegistry.objects.get(pk=registre_id))
    assert apres.est_en_quarantaine is commit_quarantaine
    assert _seul_fil(lambda: NotificationPointageEnQuarantaine.objects.filter(registre_id=registre_id).count()) == int(
        commit_quarantaine
    )
    assert (apres.statut, apres.etat_pointage, apres.version) == (
        ("PUBLIEE", "AUCUN", registre.version) if commit_quarantaine else ("DEPUBLIEE", "AUCUN", registre.version + 1)
    )
    assert _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=collision_id).values().get()) == avant_collision
    assert not _seul_fil(
        lambda: InstantaneAttendusSeance.objects.filter(registre_id=registre_id, motif="CLOTURE").exists()
    )


@pytest.mark.django_db
def test_acquittement_deja_admis_peut_suivre_une_suspension_globale_pour_collision(
    seance_publiee_commise, settings, monkeypatch
):
    """Le verrou d'un registre étranger ne sérialise pas le callback de la cible."""
    _seance_id, _module_id, registre_id, identifiant = seance_publiee_commise
    registre = _seul_fil(lambda: SeancePublicationRegistry.objects.get(pk=registre_id))
    settings.SYGET_INTEROP_API_TOKEN = "jeton-collision-postgres-fictif"

    def creer_collision():
        autre = SeancePublicationRegistry.objects.create(formation_id=registre.formation_id)
        return SyncOutboxEvent.objects.create(
            registre=autre,
            event_type="SEANCE_MODIFIEE",
            seance_version=registre.version + 1,
            idempotency_key=f"syget:{identifiant}:v{registre.version + 1}:SEANCE_CLOTUREE",
            payload={"donnee_fictive": "a conserver"},
        ).pk

    collision_id = _seul_fil(creer_collision)
    barriere_lue = threading.Event()
    liberer = threading.Event()
    originale = interop_api.premiere_barriere_quarantaine_outbox

    def barriere_suspendue():
        resultat = originale()
        assert resultat is None
        barriere_lue.set()
        if not liberer.wait(timeout=8):
            raise TimeoutError("Le test n'a pas libéré l'acquittement.")
        return resultat

    monkeypatch.setattr(interop_api, "premiere_barriere_quarantaine_outbox", barriere_suspendue)

    def acquitter():
        def operation():
            response = Client().post(
                f"/api/interop/evenements/{collision_id}/acquitter/",
                HTTP_AUTHORIZATION="Bearer jeton-collision-postgres-fictif",
            )
            return response.status_code

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=1) as executeur:
        avenir = executeur.submit(acquitter)
        try:
            assert barriere_lue.wait(timeout=8)
            resultat = _seul_fil(
                lambda: notifier_etat_pointage_depuis_presences_qr(
                    identifiant, etat_pointage="CLOTUREE", nb_pointages=5
                )
            )
            assert isinstance(resultat, sync_presences.CallbackEnQuarantaine)
            barriere = _seul_fil(sync_presences.premiere_barriere_quarantaine_outbox)
            assert barriere.suspension_globale_collision_cle and barriere.seance_uuid == identifiant
        finally:
            liberer.set()
        assert avenir.result(timeout=30) == 200
    collision = _seul_fil(lambda: SyncOutboxEvent.objects.get(pk=collision_id))
    assert collision.consomme_par_pull and collision.statut_livraison == "DELIVERED"
    assert collision.payload == {"donnee_fictive": "a conserver"}
    assert _seul_fil(lambda: SeancePublicationRegistry.objects.get(pk=registre_id).est_en_quarantaine)


def _creer_publication_rejeu_commise(seance_id, module_id):
    """Construire une vraie publication fictive, distincte de la fixture de livraison simplifiée."""

    def creer():
        seance = Seance.objects.get(pk=seance_id)
        cible = Seance.objects.create(
            groupe_id=seance.groupe_id,
            module_id=module_id,
            date=datetime.date(2035, 1, 9),
            heure_debut=datetime.time(8),
            heure_fin=datetime.time(10),
            duree_minutes=120,
            salle_nom="Salle initiale fictive",
        )
        registre, evenement = publier_seance(cible)
        return cible.pk, registre.pk, evenement.pk

    return _seul_fil(creer)


@pytest.mark.django_db
@pytest.mark.parametrize("premiere_operation", ["rejeu", "modification"])
def test_rejeu_et_modification_partagent_le_verrou_et_le_resultat_de_levenement(
    seance_publiee_commise, premiere_operation
):
    seance_id, module_id, _registre_id, _identifiant = seance_publiee_commise
    cible_id, registre_id, publication_id = _creer_publication_rejeu_commise(seance_id, module_id)
    premier_termine = threading.Event()
    liberer = threading.Event()
    pids = {nom: queue.Queue(maxsize=1) for nom in ("rejeu", "modification")}

    def rejouer():
        def operation():
            with transaction.atomic():
                pids["rejeu"].put(connection.connection.get_backend_pid())
                registre, evenement = publier_seance(Seance.objects.get(pk=cible_id))
                if premiere_operation == "rejeu":
                    premier_termine.set()
                    if not liberer.wait(timeout=8):
                        raise TimeoutError("Le test n'a pas libéré le rejeu.")
                return registre.version, evenement.pk

        return _dans_fil(operation)

    def modifier():
        def operation():
            with transaction.atomic():
                pids["modification"].put(connection.connection.get_backend_pid())
                SeancePublicationRegistry.objects.select_for_update().get(pk=registre_id)
                cible = Seance.objects.get(pk=cible_id)
                cible.salle_nom = "Salle modifiée fictive"
                cible.save(update_fields=["salle_nom"])
                evenement = enregistrer_modification_seance(cible, confirmer_seance_proche=True)
                if premiere_operation == "modification":
                    premier_termine.set()
                    if not liberer.wait(timeout=8):
                        raise TimeoutError("Le test n'a pas libéré la modification.")
                return evenement.pk

        return _dans_fil(operation)

    fonctions = {"rejeu": rejouer, "modification": modifier}
    seconde_operation = "modification" if premiere_operation == "rejeu" else "rejeu"
    with ThreadPoolExecutor(max_workers=2) as executeur:
        premier = executeur.submit(fonctions[premiere_operation])
        try:
            assert premier_termine.wait(timeout=8)
            bloqueur = pids[premiere_operation].get(timeout=8)
            second = executeur.submit(fonctions[seconde_operation])
            bloque = pids[seconde_operation].get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "La seconde opération n'attend pas le registre."
        finally:
            liberer.set()
        resultat_premier = premier.result(timeout=30)
        resultat_second = second.result(timeout=30)

    resultat_rejeu = resultat_premier if premiere_operation == "rejeu" else resultat_second
    modification_id = resultat_second if premiere_operation == "rejeu" else resultat_premier
    assert resultat_rejeu == ((1, publication_id) if premiere_operation == "rejeu" else (2, modification_id))
    registre = _seul_fil(lambda: SeancePublicationRegistry.objects.get(pk=registre_id))
    assert (registre.statut, registre.version) == ("MODIFIEE", 2)
    assert _seul_fil(lambda: list(registre.evenements_sync.values_list("pk", flat=True))) == [
        publication_id,
        modification_id,
    ]


@pytest.mark.django_db
def test_ecriture_directe_peut_alterer_evenement_apres_validation_du_rejeu(seance_publiee_commise, monkeypatch):
    """Une écriture hors protocole ne prend pas forcément le verrou du registre."""
    seance_id, module_id, _registre_id, _identifiant = seance_publiee_commise
    cible_id, registre_id, evenement_id = _creer_publication_rejeu_commise(seance_id, module_id)
    validation_terminee = threading.Event()
    liberer = threading.Event()
    originale = sync_presences._evenement_rejeu_publication

    def intercaler(registre):
        evenement = originale(registre)
        if registre.pk == registre_id:
            validation_terminee.set()
            if not liberer.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré le rejeu.")
        return evenement

    monkeypatch.setattr(sync_presences, "_evenement_rejeu_publication", intercaler)

    def rejouer():
        def operation():
            _registre, evenement = publier_seance(Seance.objects.get(pk=cible_id))
            return evenement.pk, evenement.payload

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=1) as executeur:
        avenir = executeur.submit(rejouer)
        try:
            assert validation_terminee.wait(timeout=8)
            nombre = _seul_fil(
                lambda: SyncOutboxEvent.objects.filter(pk=evenement_id).update(payload={"alteration_directe": True})
            )
            assert nombre == 1
        finally:
            liberer.set()
        identifiant, ancienne_charge = avenir.result(timeout=30)

    assert identifiant == evenement_id and ancienne_charge["event_type"] == "SEANCE_PUBLIEE"
    assert _seul_fil(lambda: SyncOutboxEvent.objects.get(pk=evenement_id).payload) == {"alteration_directe": True}

    def nouveau_rejeu():
        try:
            publier_seance(Seance.objects.get(pk=cible_id))
        except sync_presences.HistoriquePublicationIncoherent:
            return "refuse"
        return "accepte"

    assert _seul_fil(nouveau_rejeu) == "refuse"
    assert not _seul_fil(lambda: SeancePublicationRegistry.objects.get(pk=registre_id).est_en_quarantaine)


@pytest.mark.django_db
def test_audit_rejeu_en_lecture_seule_peut_observer_deux_versions(seance_publiee_commise, monkeypatch):
    """Le rapport n'a pas d'instantané global ; une transition normale peut s'intercaler."""
    from apps.injs_lmd.management.commands import auditer_historiques_interop as audit

    seance_id, module_id, _registre_id, _identifiant = seance_publiee_commise
    cible_id, registre_id, _evenement_id = _creer_publication_rejeu_commise(seance_id, module_id)
    registre_lu = threading.Event()
    liberer = threading.Event()
    originale = audit._evenement_rejeu_publication

    def intercaler(registre):
        if registre.pk == registre_id and not registre_lu.is_set():
            assert registre.version == 1
            registre_lu.set()
            if not liberer.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré l'audit.")
        return originale(registre)

    monkeypatch.setattr(audit, "_evenement_rejeu_publication", intercaler)

    def auditer():
        def operation():
            sortie = StringIO()
            with transaction.atomic():
                with connection.cursor() as curseur:
                    curseur.execute("SET TRANSACTION READ ONLY")
                try:
                    call_command("auditer_historiques_interop", database="default", stdout=sortie)
                except CommandError:
                    pass
            return json.loads(sortie.getvalue())

        return _dans_fil(operation)

    def modifier():
        with transaction.atomic():
            SeancePublicationRegistry.objects.select_for_update().get(pk=registre_id)
            cible = Seance.objects.get(pk=cible_id)
            cible.salle_nom = "Salle modifiée entre les lectures"
            cible.save(update_fields=["salle_nom"])
            return enregistrer_modification_seance(cible, confirmer_seance_proche=True).pk

    with ThreadPoolExecutor(max_workers=1) as executeur:
        avenir = executeur.submit(auditer)
        try:
            assert registre_lu.wait(timeout=8)
            modification_id = _seul_fil(modifier)
        finally:
            liberer.set()
        rapport = avenir.result(timeout=30)

    identifiant = str(_seul_fil(lambda: SeancePublicationRegistry.objects.get(pk=registre_id).seance_uuid))
    ligne = next(item for item in rapport["details"] if item["seance_uuid"] == identifiant)
    assert "EVENEMENT_REJEU_PUBLICATION_INDISPONIBLE_OU_INCOHERENT" in ligne["anomalies"]
    assert _seul_fil(lambda: audit._conflits(SeancePublicationRegistry.objects.get(pk=registre_id))) == []
    assert _seul_fil(lambda: SyncOutboxEvent.objects.get(pk=modification_id).seance_version) == 2


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["synchroniser", "modifier", "depublier", "regenerer", "callback"])
@pytest.mark.parametrize("suppression_commise", [True, False])
def test_transition_attend_la_suppression_ou_rollback_du_courant_sous_verrou(
    seance_publiee_commise, operation, suppression_commise
):
    """Un écrivain participant verrouille le registre avant l'altération fictive."""
    seance_id, module_id, registre_existant_id, _identifiant = seance_publiee_commise
    # La fixture de livraison n'a pas de clé logique ; lui en donner une distincte
    # évite une collision de rang avant même l'exercice de la garde Outbox.
    _seul_fil(
        lambda: SeancePublicationRegistry.objects.filter(pk=registre_existant_id).update(
            cle_logique=f"cle-de-livraison-fictive-{registre_existant_id}"
        )
    )
    cible_id, registre_id, publication_id = _creer_publication_rejeu_commise(seance_id, module_id)
    avant_registre = _seul_fil(lambda: SeancePublicationRegistry.objects.filter(pk=registre_id).values().get())
    avant_cible = _seul_fil(lambda: Seance.objects.filter(pk=cible_id).values().get())
    suppression_prete = threading.Event()
    liberer = threading.Event()
    pids = [queue.Queue(maxsize=1), queue.Queue(maxsize=1)]

    def supprimer_evenement():
        def operation_suppression():
            try:
                with transaction.atomic():
                    pids[0].put(connection.connection.get_backend_pid())
                    SeancePublicationRegistry.objects.select_for_update().get(pk=registre_id)
                    SyncOutboxEvent.objects.filter(pk=publication_id).delete()
                    suppression_prete.set()
                    if not liberer.wait(timeout=8):
                        raise TimeoutError("Le test n'a pas libéré la suppression fictive.")
                    if not suppression_commise:
                        raise RuntimeError("rollback suppression fictive")
            except RuntimeError as exc:
                assert not suppression_commise and str(exc) == "rollback suppression fictive"
                return "rollback"
            return "commit"

        return _dans_fil(operation_suppression)

    def tenter_transition():
        def operer():
            pids[1].put(connection.connection.get_backend_pid())
            try:
                with transaction.atomic():
                    registre = SeancePublicationRegistry.objects.select_for_update().get(pk=registre_id)
                    cible = Seance.objects.get(pk=cible_id)
                    if operation == "synchroniser":
                        sync_presences.synchroniser_snapshot_registre(cible, registre_existant=registre)
                    elif operation == "modifier":
                        cible.salle_nom = "Changement dans la course fictive"
                        cible.save(update_fields=["salle_nom"])
                        enregistrer_modification_seance(cible, confirmer_seance_proche=True)
                    elif operation == "depublier":
                        depublier_seance(registre, confirmer_seance_proche=True)
                    elif operation == "regenerer":
                        preparer_regeneration_groupe(cible.groupe_id)
                        # La préparation ne doit jamais être commise seule ;
                        # annuler volontairement pour ce test de sa garde.
                        raise RuntimeError("rollback preparation fictive")
                    else:
                        resultat = notifier_etat_pointage_depuis_presences_qr(
                            str(registre.seance_uuid), etat_pointage="OUVERTE_EN_COURS", nb_pointages=1
                        )
                        if isinstance(resultat, sync_presences.CallbackEnQuarantaine):
                            return "quarantaine"
            except sync_presences.HistoriquePublicationIncoherent:
                return "refuse"
            except RuntimeError as exc:
                assert operation == "regenerer" and str(exc) == "rollback preparation fictive"
            return "autorise"

        return _dans_fil(operer)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        premier = executeur.submit(supprimer_evenement)
        try:
            assert suppression_prete.wait(timeout=8)
            bloqueur = pids[0].get(timeout=8)
            second = executeur.submit(tenter_transition)
            bloque = pids[1].get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "La transition n'attend pas le verrou du registre."
        finally:
            liberer.set()
        assert premier.result(timeout=30) == ("commit" if suppression_commise else "rollback")
        resultat = second.result(timeout=30)

    registre = _seul_fil(lambda: SeancePublicationRegistry.objects.get(pk=registre_id))
    if suppression_commise:
        assert resultat == ("quarantaine" if operation == "callback" else "refuse")
        apres = _seul_fil(lambda: SeancePublicationRegistry.objects.filter(pk=registre_id).values().get())
        for champ in ("quarantaine_pointage_at", "updated_at"):
            apres.pop(champ)
            avant_registre.pop(champ)
        assert apres == avant_registre
        assert _seul_fil(lambda: Seance.objects.filter(pk=cible_id).values().get()) == avant_cible
        assert not _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=publication_id).exists())
        assert _seul_fil(lambda: registre.notifications_pointage_quarantaine.count()) == int(operation == "callback")
        if operation == "callback":
            notification = _seul_fil(lambda: registre.notifications_pointage_quarantaine.get())
            assert notification.motif == "HISTORIQUE_OUTBOX_INCOHERENT"
            barriere = _seul_fil(sync_presences.premiere_barriere_quarantaine_outbox)
            assert barriere.suspension_globale_historique_outbox and barriere.seance_uuid == str(registre.seance_uuid)
    else:
        assert resultat == "autorise"
        assert _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=publication_id).exists())
        assert not registre.est_en_quarantaine
        if operation in {"modifier", "depublier"}:
            assert registre.version == 2
        elif operation == "callback":
            assert (registre.version, registre.etat_pointage, registre.nb_pointages_signales) == (
                1,
                "OUVERTE_EN_COURS",
                1,
            )
            assert _seul_fil(lambda: registre.instantanes_attendus.filter(motif="DEBUT_POINTAGE").count()) == 1
        else:
            assert registre.version == 1


@pytest.mark.django_db
def test_suppression_directe_apres_controle_peut_encore_masquer_lhistorique(seance_publiee_commise, monkeypatch):
    """Limite délibérément reproduite : l'écriture directe ignore le verrou du registre."""
    from apps.injs_lmd.management.commands.auditer_historiques_interop import _conflits

    seance_id, module_id, _registre_id, _identifiant = seance_publiee_commise
    cible_id, registre_id, publication_id = _creer_publication_rejeu_commise(seance_id, module_id)
    controle_termine = threading.Event()
    liberer = threading.Event()
    controle_original = sync_presences._evenement_rejeu_publication

    def intercaler(registre):
        evenement = controle_original(registre)
        if registre.pk == registre_id:
            controle_termine.set()
            if not liberer.wait(timeout=8):
                raise TimeoutError("Le test n'a pas libéré la modification.")
        return evenement

    monkeypatch.setattr(sync_presences, "_evenement_rejeu_publication", intercaler)

    def modifier():
        def operation():
            with transaction.atomic():
                SeancePublicationRegistry.objects.select_for_update().get(pk=registre_id)
                cible = Seance.objects.get(pk=cible_id)
                cible.salle_nom = "Changement après contrôle fictif"
                cible.save(update_fields=["salle_nom"])
                return enregistrer_modification_seance(cible, confirmer_seance_proche=True).pk

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=1) as executeur:
        avenir = executeur.submit(modifier)
        try:
            assert controle_termine.wait(timeout=8)
            # Ici l'écrivain contourne délibérément les services et le registre.
            assert _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=publication_id).delete())[0] == 1
        finally:
            liberer.set()
        evenement_suivant_id = avenir.result(timeout=30)

    registre = _seul_fil(lambda: SeancePublicationRegistry.objects.get(pk=registre_id))
    assert (registre.statut, registre.version) == ("MODIFIEE", 2)
    assert _seul_fil(lambda: list(registre.evenements_sync.values_list("pk", flat=True))) == [evenement_suivant_id]
    assert _seul_fil(lambda: _conflits(registre)) == []
    assert not registre.est_en_quarantaine


@pytest.mark.django_db
def test_acquittement_etranger_deja_admis_peut_suivre_quarantaine_historique(
    seance_publiee_commise, settings, monkeypatch
):
    """La suspension globale nouvelle ne révoque pas une admission déjà donnée."""
    seance_id, module_id, registre_etranger_id, _identifiant = seance_publiee_commise
    _cible_id, registre_id, publication_id = _creer_publication_rejeu_commise(seance_id, module_id)
    _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=publication_id).delete())
    evenement_etranger_id = _seul_fil(lambda: SyncOutboxEvent.objects.get(registre_id=registre_etranger_id).pk)
    identifiant = str(_seul_fil(lambda: SeancePublicationRegistry.objects.get(pk=registre_id).seance_uuid))
    settings.SYGET_INTEROP_API_TOKEN = "jeton-historique-postgres-fictif"
    barriere_lue = threading.Event()
    liberer = threading.Event()
    originale = interop_api.premiere_barriere_quarantaine_outbox

    def barriere_suspendue():
        resultat = originale()
        assert resultat is None
        barriere_lue.set()
        if not liberer.wait(timeout=8):
            raise TimeoutError("Le test n'a pas libéré l'acquittement.")
        return resultat

    monkeypatch.setattr(interop_api, "premiere_barriere_quarantaine_outbox", barriere_suspendue)

    def acquitter():
        return _dans_fil(
            lambda: Client()
            .post(
                f"/api/interop/evenements/{evenement_etranger_id}/acquitter/",
                HTTP_AUTHORIZATION="Bearer jeton-historique-postgres-fictif",
            )
            .status_code
        )

    with ThreadPoolExecutor(max_workers=1) as executeur:
        avenir = executeur.submit(acquitter)
        try:
            assert barriere_lue.wait(timeout=8)
            resultat = _seul_fil(
                lambda: notifier_etat_pointage_depuis_presences_qr(identifiant, etat_pointage="CLOTUREE")
            )
            assert isinstance(resultat, sync_presences.CallbackEnQuarantaine)
            barriere = _seul_fil(sync_presences.premiere_barriere_quarantaine_outbox)
            assert barriere.suspension_globale_historique_outbox and barriere.seance_uuid == identifiant
        finally:
            liberer.set()
        assert avenir.result(timeout=30) == 200
    evenement = _seul_fil(lambda: SyncOutboxEvent.objects.get(pk=evenement_etranger_id))
    assert evenement.consomme_par_pull and evenement.statut_livraison == "DELIVERED"
    assert _seul_fil(lambda: SeancePublicationRegistry.objects.get(pk=registre_id).est_en_quarantaine)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "operation",
    [
        "notifier",
        "depublier_api",
        "depublier_ui",
        "publier_api",
        "publier_ui",
        "publier_groupe_api",
        "publier_groupe_ui",
        "patch_api",
        "modifier_ui",
        "supprimer_ui",
    ],
)
def test_session_refuse_registre_devenu_mutualise_hors_perimetre_avant_son_verrou(seance_publiee_commise, operation):
    """Une autorisation préalable ne suffit pas si une mutualisation est en cours."""
    from django.contrib.auth.models import Group, Permission

    seance_id, _module_id, registre_id, identifiant = seance_publiee_commise
    pret = threading.Event()
    liberer = threading.Event()
    pid_ajout = queue.Queue(maxsize=1)
    pid_requete = queue.Queue(maxsize=1)
    cle_session = queue.Queue(maxsize=1)

    def preparer():
        with transaction.atomic():
            registre = SeancePublicationRegistry.objects.select_related("formation").get(pk=registre_id)
            formation = registre.formation
            utilisateur = get_user_model().objects.create_user("p" + uuid.uuid4().hex)
            groupe_role, cree = Group.objects.get_or_create(name="GESTIONNAIRE_EDT")
            utilisateur.groups.add(groupe_role)
            utilisateur.user_permissions.add(
                Permission.objects.get(content_type__app_label="seances", codename="change_seance")
            )
            formation.responsable = utilisateur
            formation.save(update_fields=["responsable"])
            autre = Formation.objects.create(
                type_formation=formation.type_formation,
                intitule="Formation étrangère fictive",
                date_debut=formation.date_debut,
                date_fin=formation.date_fin,
            )
            groupe = Groupe.objects.create(formation=autre, nom="Groupe étranger fictif")
            return utilisateur.pk, groupe_role.pk, cree, autre.pk, groupe.pk

    user_id, role_id, role_cree, formation_etrangere_id, groupe_etranger_id = _seul_fil(preparer)

    def ajouter_groupe():
        def executer():
            with transaction.atomic():
                reg = SeancePublicationRegistry.objects.select_for_update().get(pk=registre_id)
                reg.groupes_mutualises.add(groupe_etranger_id)
                pid_ajout.put(connection.connection.get_backend_pid())
                pret.set()
                if not liberer.wait(timeout=12):
                    raise TimeoutError("Le test n'a pas libéré la mutualisation.")

        return _dans_fil(executer)

    def requete():
        def executer():
            client = Client()
            client.force_login(get_user_model().objects.get(pk=user_id))
            cle_session.put(client.session.session_key)
            pid_requete.put(connection.connection.get_backend_pid())
            if operation == "notifier":
                return client.post(
                    f"/api/interop/seances/{identifiant}/notifier-pointage/",
                    data=json.dumps({"etat_pointage": "OUVERTE_EN_COURS", "nb_pointages": 0}),
                    content_type="application/json",
                ).status_code
            if operation == "depublier_api":
                return client.post(f"/api/interop/seances/{identifiant}/depublier/").status_code
            if operation == "depublier_ui":
                return client.post(reverse("injs_lmd:depublier_seance_ui", args=[identifiant])).status_code
            if operation == "publier_api":
                return client.post(f"/api/interop/seances/syget/{seance_id}/publier/").status_code
            if operation == "publier_ui":
                return client.post(reverse("injs_lmd:publier_seance_ui", args=[seance_id])).status_code
            if operation in {"publier_groupe_api", "publier_groupe_ui"}:
                groupe_id = Seance.objects.get(pk=seance_id).groupe_id
                url = (
                    f"/api/interop/groupes/{groupe_id}/publier/"
                    if operation == "publier_groupe_api"
                    else reverse("injs_lmd:publier_groupe_ui", args=[groupe_id])
                )
                return client.post(url).status_code
            if operation == "patch_api":
                return client.patch(
                    reverse("api_seance_detail", args=[seance_id]),
                    data=json.dumps({"heure_fin": "11:00"}),
                    content_type="application/json",
                ).status_code
            if operation == "modifier_ui":
                return client.post(
                    reverse("seances:update", args=[seance_id]),
                    {"module": _module_id, "date": "2035-01-05", "heure_debut": "08:00", "heure_fin": "11:00"},
                ).status_code
            return client.post(reverse("seances:delete", args=[seance_id])).status_code

        return _dans_fil(executer)

    try:
        with ThreadPoolExecutor(max_workers=2) as executeur:
            avenir_ajout = executeur.submit(ajouter_groupe)
            try:
                assert pret.wait(timeout=8)
                bloqueur = pid_ajout.get(timeout=8)
                avenir_requete = executeur.submit(requete)
                bloque = pid_requete.get(timeout=8)
                assert _attendre_blocage(bloque, bloqueur), "La requête n'attend pas le registre mutualisé."
            finally:
                liberer.set()
            avenir_ajout.result(timeout=30)
            assert avenir_requete.result(timeout=30) == 404

        registre = SeancePublicationRegistry.objects.get(pk=registre_id)
        assert (registre.statut, registre.etat_pointage, registre.version) == ("PUBLIEE", "AUCUN", 1)
        assert not registre.instantanes_attendus.exists()
        assert list(registre.evenements_sync.values_list("event_type", flat=True)) == ["SEANCE_PUBLIEE"]
        seance = Seance.objects.get(pk=seance_id)
        assert (seance.heure_debut, seance.heure_fin, seance.duree_minutes) == (
            datetime.time(8),
            datetime.time(10),
            120,
        )
        assert not PlanningAuditLog.objects.filter(seance_id=seance_id).exists()
    finally:

        def nettoyer():
            with transaction.atomic():
                # Nettoyage ciblé des seules données fictives ; la table de
                # liaison directe permet aussi de nettoyer après un échec.
                SeancePublicationRegistry.groupes_mutualises.through.objects.filter(
                    seancepublicationregistry_id=registre_id, groupe_id=groupe_etranger_id
                ).delete()
                Groupe.objects.filter(pk=groupe_etranger_id).delete()
                Formation.objects.filter(pk=formation_etrangere_id).delete()
                if not cle_session.empty():
                    Session.objects.filter(session_key=cle_session.get_nowait()).delete()
                get_user_model().objects.filter(pk=user_id).delete()
                if role_cree:
                    Group.objects.filter(pk=role_id).delete()

        _seul_fil(nettoyer)


@pytest.mark.django_db
@pytest.mark.parametrize("interface", ["api", "ui"])
def test_session_refuse_lot_si_premiere_publication_apparait_pendant_verrouillage(seance_publiee_commise, interface):
    """Un nouveau registre n'est pas verrouillé après la séance déjà détenue par le lot."""
    from django.contrib.auth.models import Group, Permission
    from django.contrib.messages import get_messages

    seance_id, module_id, registre_initial_id, _ = seance_publiee_commise
    pret, liberer = threading.Event(), threading.Event()
    pid_individuel, pid_lot, cle_session = (queue.Queue(maxsize=1) for _ in range(3))

    def preparer():
        with transaction.atomic():
            ancienne = Seance.objects.select_related("groupe__formation").get(pk=seance_id)
            utilisateur = get_user_model().objects.create_user("lot" + uuid.uuid4().hex)
            role, cree = Group.objects.get_or_create(name="GESTIONNAIRE_EDT")
            utilisateur.groups.add(role)
            utilisateur.user_permissions.add(
                Permission.objects.get(content_type__app_label="seances", codename="change_seance")
            )
            formation = ancienne.groupe.formation
            formation.responsable = utilisateur
            formation.save(update_fields=["responsable"])
            nouvelle = Seance.objects.create(
                groupe=ancienne.groupe,
                module_id=module_id,
                date=datetime.date(2035, 1, 12),
                heure_debut=datetime.time(8),
                heure_fin=datetime.time(10),
                duree_minutes=120,
            )
            return utilisateur.pk, role.pk, cree, ancienne.groupe_id, nouvelle.pk

    user_id, role_id, role_cree, groupe_id, nouvelle_id = _seul_fil(preparer)

    def publier_individuellement():
        def executer():
            with transaction.atomic():
                reg, evt = publier_seance(Seance.objects.get(pk=nouvelle_id))
                pid_individuel.put(connection.connection.get_backend_pid())
                pret.set()
                if not liberer.wait(timeout=12):
                    raise TimeoutError("Le test n'a pas libéré la publication individuelle.")
                return reg.pk, evt.pk

        return _dans_fil(executer)

    def publier_lot():
        def executer():
            client = Client()
            client.force_login(get_user_model().objects.get(pk=user_id))
            cle_session.put(client.session.session_key)
            pid_lot.put(connection.connection.get_backend_pid())
            url = (
                f"/api/interop/groupes/{groupe_id}/publier/"
                if interface == "api"
                else reverse("injs_lmd:publier_groupe_ui", args=[groupe_id])
            )
            response = client.post(url)
            texte = (
                response.json()["detail"]
                if interface == "api"
                else " ".join(map(str, get_messages(response.wsgi_request)))
            )
            return response.status_code, texte

        return _dans_fil(executer)

    try:
        with ThreadPoolExecutor(max_workers=2) as executeur:
            individuel = executeur.submit(publier_individuellement)
            try:
                assert pret.wait(timeout=8)
                bloqueur = pid_individuel.get(timeout=8)
                lot = executeur.submit(publier_lot)
                bloque = pid_lot.get(timeout=8)
                assert _attendre_blocage(bloque, bloqueur), "Le lot n'attend pas la séance publiée individuellement."
            finally:
                liberer.set()
            registre_nouveau_id, evenement_id = individuel.result(timeout=30)
            code, detail = lot.result(timeout=30)
        assert code == (409 if interface == "api" else 302)
        assert "publications du groupe ont changé" in detail
        assert _seul_fil(lambda: SyncOutboxEvent.objects.filter(registre_id=registre_initial_id).count()) == 1
        assert _seul_fil(
            lambda: list(SyncOutboxEvent.objects.filter(registre_id=registre_nouveau_id).values_list("pk", flat=True))
        ) == [evenement_id]
        assert _seul_fil(lambda: InstantaneAttendusSeance.objects.filter(registre_id=registre_nouveau_id).count()) == 1
    finally:

        def nettoyer():
            if not cle_session.empty():
                Session.objects.filter(session_key=cle_session.get_nowait()).delete()
            get_user_model().objects.filter(pk=user_id).delete()
            if role_cree:
                Group.objects.filter(pk=role_id).delete()

        _seul_fil(nettoyer)
