"""Gardes exploratoires du prototype, sans livraison ni données réelles."""

from __future__ import annotations

import queue
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.models import QuerySet
from django.db.models.deletion import ProtectedError
from django.utils import timezone

from apps.injs_lmd.models import NotificationPointageEnQuarantaine, ReceptionOutboxPrototype, SeancePublicationRegistry
from apps.injs_lmd.models import SyncOutboxEvent
from apps.injs_lmd.services import prototype_receptions_outbox as prototype
from tests.injs_lmd.test_concurrence_interop_postgres import _attendre_blocage, _dans_fil, _seul_fil
from tests.injs_lmd.test_concurrence_interop_postgres import evenement_commis as evenement_commis
from tests.injs_lmd.test_prototype_receptions_outbox import _declarer, _lire
from tests.injs_lmd.test_prototype_receptions_outbox import contexte as contexte


def _quarantiner(registre_id):
    return _seul_fil(
        lambda: SeancePublicationRegistry.objects.filter(pk=registre_id).update(quarantaine_pointage_at=timezone.now())
    )


def _pid_courant():
    with connection.cursor() as curseur:
        curseur.execute("SELECT pg_backend_pid()")
        return curseur.fetchone()[0]


@pytest.mark.django_db
@pytest.mark.parametrize("signal_seul", [False, True])
def test_quarantaine_ou_notification_isolee_bloquent_lecture_et_declaration(contexte, signal_seul):
    event_id, premier, _, event_uuid, registre_id = contexte
    avant = _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=event_id).values().get())
    if signal_seul:
        _seul_fil(
            lambda: NotificationPointageEnQuarantaine.objects.create(
                registre_id=registre_id, etat_pointage="AUCUN", nb_pointages=0, motif="SIGNAL_FICTIF"
            )
        )
    else:
        _quarantiner(registre_id)
    with pytest.raises(prototype.PrototypeOutboxQuarantaine):
        _lire(premier)
    with pytest.raises(prototype.PrototypeOutboxQuarantaine):
        _declarer(premier, event_uuid)
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 0
    assert _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=event_id).values().get()) == avant


@pytest.mark.django_db
def test_quarantaine_dun_autre_registre_sans_evenement_bloque_tout_le_prototype(contexte):
    _, premier, _, event_uuid, registre_id = contexte

    def creer_registre_suspect():
        formation_id = SeancePublicationRegistry.objects.get(pk=registre_id).formation_id
        return SeancePublicationRegistry.objects.create(
            formation_id=formation_id, quarantaine_pointage_at=timezone.now()
        )

    autre = _seul_fil(creer_registre_suspect)
    assert not _seul_fil(lambda: SyncOutboxEvent.objects.filter(registre_id=autre.pk).exists())
    with pytest.raises(prototype.PrototypeOutboxQuarantaine):
        _lire(premier)
    with pytest.raises(prototype.PrototypeOutboxQuarantaine):
        _declarer(premier, event_uuid)


@pytest.mark.django_db
def test_rejeu_de_declaration_existant_refuse_pendant_quarantaine_sans_leffacer(contexte):
    _, premier, _, event_uuid, registre_id = contexte
    assert _declarer(premier, event_uuid) is True
    _quarantiner(registre_id)
    with pytest.raises(prototype.PrototypeOutboxQuarantaine):
        _declarer(premier, event_uuid)
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 1


@pytest.mark.django_db
def test_quarantaine_commise_entre_les_deux_controles_annule_la_page(contexte, monkeypatch):
    _, premier, _, _, registre_id = contexte
    verificateur = prototype._verifier_absence_quarantaine
    appels = 0

    def intercaler_quarantaine(*, database):
        nonlocal appels
        verificateur(database=database)
        appels += 1
        if appels == 1:
            assert _quarantiner(registre_id) == 1

    monkeypatch.setattr(prototype, "_verifier_absence_quarantaine", intercaler_quarantaine)
    with pytest.raises(prototype.PrototypeOutboxQuarantaine):
        _lire(premier)
    assert appels == 1  # le deuxième contrôle a refusé avant son retour


@pytest.mark.django_db
def test_quarantaine_commise_apres_insertion_annule_la_declaration(contexte, monkeypatch):
    _, premier, _, event_uuid, registre_id = contexte
    get_or_create = QuerySet.get_or_create
    cree = threading.Event()

    def creer_puis_quarantiner(queryset, *args, **kwargs):
        resultat = get_or_create(queryset, *args, **kwargs)
        if queryset.model is ReceptionOutboxPrototype:
            cree.set()
            assert _quarantiner(registre_id) == 1
        return resultat

    monkeypatch.setattr(QuerySet, "get_or_create", creer_puis_quarantiner)
    with pytest.raises(prototype.PrototypeOutboxQuarantaine):
        _declarer(premier, event_uuid)
    assert cree.is_set()
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 0


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["lecture", "declaration"])
def test_quarantaine_apres_le_dernier_controle_peut_encore_arriver_trop_tard(contexte, monkeypatch, operation):
    event_id, premier, _, event_uuid, registre_id = contexte
    verificateur = prototype._verifier_absence_quarantaine
    appels = 0

    def quarantaine_juste_apres_controle(*, database):
        nonlocal appels
        verificateur(database=database)
        appels += 1
        if appels == 2:
            assert _quarantiner(registre_id) == 1

    monkeypatch.setattr(prototype, "_verifier_absence_quarantaine", quarantaine_juste_apres_controle)
    # Caractérisation d'une limite : aucune sérialisation globale ni révocation.
    if operation == "lecture":
        assert _lire(premier) == [(event_id, event_uuid)]
        assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 0
    else:
        assert _declarer(premier, event_uuid) is True
        assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 1
    assert appels == 2


@pytest.mark.django_db
def test_evenement_declare_est_protege_par_lorm_et_par_la_fk_sql(contexte):
    event_id, premier, _, event_uuid, registre_id = contexte
    assert _declarer(premier, event_uuid)

    def suppressions_refusees():
        with pytest.raises(ProtectedError):
            SyncOutboxEvent.objects.filter(pk=event_id).delete()
        with pytest.raises(ProtectedError):
            SeancePublicationRegistry.objects.filter(pk=registre_id).delete()
        # Le contrôle SQL est exercé au commit même si la contrainte est différée.
        with pytest.raises(IntegrityError):
            with transaction.atomic():
                with connection.cursor() as curseur:
                    curseur.execute("DELETE FROM injs_lmd_syncoutboxevent WHERE id = %s", [event_id])
        assert SyncOutboxEvent.objects.filter(pk=event_id).exists()

    _seul_fil(suppressions_refusees)
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 1


@pytest.mark.django_db
def test_evenement_non_declare_peut_etre_supprime_et_ne_reapparait_pas(contexte):
    event_id, premier, _, event_uuid, _ = contexte
    assert _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=event_id).delete())[0] == 1
    assert _lire(premier) == []
    with pytest.raises(prototype.DonneePrototypeInconnue):
        _declarer(premier, event_uuid)


@pytest.mark.django_db
def test_la_suppression_sql_attend_la_declaration_puis_echoue_a_la_validation_fk(contexte, monkeypatch):
    event_id, premier, _, event_uuid, _ = contexte
    creation_demarre, liberer = threading.Event(), threading.Event()
    pids = queue.Queue(maxsize=2)
    create = QuerySet.create

    def creer_apres_pause(queryset, **kwargs):
        if queryset.model is ReceptionOutboxPrototype:
            creation_demarre.set()
            if not liberer.wait(timeout=8):
                raise TimeoutError("Déclaration fictive non libérée.")
        return create(queryset, **kwargs)

    monkeypatch.setattr(QuerySet, "create", creer_apres_pause)

    def declarer():
        def operation():
            pids.put(("declaration", _pid_courant()))
            return prototype.declarer_reception(premier, event_uuid, database="default")

        return _dans_fil(operation)

    def supprimer():
        def operation():
            pids.put(("suppression", _pid_courant()))
            try:
                with transaction.atomic():
                    with connection.cursor() as curseur:
                        curseur.execute("DELETE FROM injs_lmd_syncoutboxevent WHERE id = %s", [event_id])
            except IntegrityError:
                return "FK_REFUSEE"
            return "SUPPRIMEE"

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        declaration = executeur.submit(declarer)
        try:
            assert creation_demarre.wait(timeout=8)
            suppression = executeur.submit(supprimer)
            correspondance = dict(pids.get(timeout=8) for _ in range(2))
            assert _attendre_blocage(correspondance["suppression"], correspondance["declaration"])
        finally:
            liberer.set()
        assert declaration.result(timeout=15) is True
        assert suppression.result(timeout=15) == "FK_REFUSEE"
    assert _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=event_id).exists())
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 1


@pytest.mark.django_db
def test_suppression_gagnante_est_vue_avant_la_declaration(contexte):
    event_id, premier, _, event_uuid, _ = contexte
    suppression_en_attente, liberer = threading.Event(), threading.Event()
    pids = queue.Queue(maxsize=2)

    def supprimer():
        def operation():
            pids.put(("suppression", _pid_courant()))
            with transaction.atomic():
                with connection.cursor() as curseur:
                    curseur.execute("DELETE FROM injs_lmd_syncoutboxevent WHERE id = %s", [event_id])
                suppression_en_attente.set()
                if not liberer.wait(timeout=8):
                    raise TimeoutError("Suppression fictive non libérée.")

        return _dans_fil(operation)

    def declarer():
        def operation():
            pids.put(("declaration", _pid_courant()))
            try:
                prototype.declarer_reception(premier, event_uuid, database="default")
            except prototype.DonneePrototypeInconnue:
                return "ABSENT"
            return "DECLARE"

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        suppression = executeur.submit(supprimer)
        try:
            assert suppression_en_attente.wait(timeout=8)
            declaration = executeur.submit(declarer)
            correspondance = dict(pids.get(timeout=8) for _ in range(2))
            assert _attendre_blocage(correspondance["declaration"], correspondance["suppression"])
        finally:
            liberer.set()
        assert suppression.result(timeout=15) is None
        assert declaration.result(timeout=15) == "ABSENT"
    assert not _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=event_id).exists())
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 0


@pytest.mark.django_db
@pytest.mark.parametrize("meme_consommateur", [False, True])
def test_deux_declarations_attendent_le_meme_evenement_sans_se_masquer(contexte, monkeypatch, meme_consommateur):
    _, premier, second, event_uuid, _ = contexte
    creation_demarre, liberer = threading.Event(), threading.Event()
    pids = queue.Queue(maxsize=2)
    create = QuerySet.create

    def pause_premiere_creation(queryset, **kwargs):
        if queryset.model is ReceptionOutboxPrototype and not creation_demarre.is_set():
            creation_demarre.set()
            if not liberer.wait(timeout=8):
                raise TimeoutError("Première déclaration fictive non libérée.")
        return create(queryset, **kwargs)

    monkeypatch.setattr(QuerySet, "create", pause_premiere_creation)

    def declarer(nom, identifiant):
        def operation():
            pids.put((nom, _pid_courant()))
            return prototype.declarer_reception(identifiant, event_uuid, database="default")

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        premiere = executeur.submit(declarer, "premiere", premier)
        try:
            assert creation_demarre.wait(timeout=8)
            suivante = executeur.submit(declarer, "suivante", premier if meme_consommateur else second)
            correspondance = dict(pids.get(timeout=8) for _ in range(2))
            assert _attendre_blocage(correspondance["suivante"], correspondance["premiere"])
        finally:
            liberer.set()
        assert premiere.result(timeout=15) is True
        assert suivante.result(timeout=15) is (not meme_consommateur)
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == (1 if meme_consommateur else 2)


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_migration_refuse_orphelines_preserve_les_valides_et_limite_lancien_modele(formation):
    """Les données ci-dessous sont uniquement fictives ; aucune réparation réelle."""
    from django.db.migrations.executor import MigrationExecutor
    from django.db.migrations.recorder import MigrationRecorder

    registre = SeancePublicationRegistry.objects.create(formation=formation)
    evenement = SyncOutboxEvent.objects.create(
        registre=registre,
        event_type="SEANCE_PUBLIEE",
        idempotency_key="migration-fk-prototype-fictive",
        payload={"fictif": True},
        consomme_par_pull=True,
    )
    avant = SyncOutboxEvent.objects.filter(pk=evenement.pk).values().get()
    cible_ancienne = [("injs_lmd", "0006_outbox_consommateurs_prototype")]
    cible_nouvelle = [("injs_lmd", "0007_proteger_receptions_prototype")]
    try:
        MigrationExecutor(connection).migrate(cible_ancienne)
        executor = MigrationExecutor(connection)
        ancien_etat = executor.loader.project_state(cible_ancienne).apps
        AncienConsommateur = ancien_etat.get_model("injs_lmd", "ConsommateurOutboxPrototype")
        AncienneReception = ancien_etat.get_model("injs_lmd", "ReceptionOutboxPrototype")
        consommateur = AncienConsommateur.objects.create(nom="fictif-migration-fk")
        valide = AncienneReception.objects.create(consommateur_id=consommateur.pk, evenement_uuid=evenement.event_uuid)
        orpheline = AncienneReception.objects.create(consommateur_id=consommateur.pk, evenement_uuid=uuid.uuid4())
        date_initiale = valide.declaree_le

        with pytest.raises(RuntimeError, match="déclarations sans événement"):
            MigrationExecutor(connection).migrate(cible_nouvelle)
        assert ("injs_lmd", "0007_proteger_receptions_prototype") not in MigrationRecorder(
            connection
        ).applied_migrations()
        assert AncienneReception.objects.filter(pk__in=[valide.pk, orpheline.pk]).count() == 2
        assert SyncOutboxEvent.objects.filter(pk=evenement.pk).values().get() == avant

        # La suppression ne concerne que l'orpheline artificielle créée ci-dessus.
        AncienneReception.objects.filter(pk=orpheline.pk).delete()
        MigrationExecutor(connection).migrate(cible_nouvelle)
        nouveau = ReceptionOutboxPrototype.objects.get(pk=valide.pk)
        assert (nouveau.consommateur_id, nouveau.evenement_id, nouveau.declaree_le) == (
            consommateur.pk,
            evenement.event_uuid,
            date_initiale,
        )
        assert SyncOutboxEvent.objects.filter(pk=evenement.pk).values().get() == avant

        # L'ancien modèle peut encore insérer un UUID présent, mais le schéma
        # renforcé refuse un UUID absent. Il ignore toutefois la nouvelle garde.
        autre = AncienConsommateur.objects.create(nom="ancien-processus-fictif")
        AncienneReception.objects.create(consommateur_id=autre.pk, evenement_uuid=evenement.event_uuid)
        uuid_absent = uuid.uuid4()
        with pytest.raises(IntegrityError), transaction.atomic():
            AncienneReception.objects.create(consommateur_id=autre.pk, evenement_uuid=uuid_absent)
        assert not AncienneReception.objects.filter(evenement_uuid=uuid_absent).exists()

        # La redescente de 0007 enlève la FK mais conserve ici les déclarations.
        MigrationExecutor(connection).migrate(cible_ancienne)
        assert AncienneReception.objects.get(pk=valide.pk).evenement_uuid == evenement.event_uuid
        MigrationExecutor(connection).migrate(cible_nouvelle)
        assert ReceptionOutboxPrototype.objects.count() == 2
        assert SyncOutboxEvent.objects.filter(pk=evenement.pk).values().get() == avant
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
