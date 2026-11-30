"""Prototype local inactif : déclarations fictives, sans récepteur ni API."""

from __future__ import annotations

import os
import queue
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connection, transaction
from django.db.models import QuerySet
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.injs_lmd.models import (
    ConsommateurOutboxPrototype,
    ReceptionOutboxPrototype,
    SeancePublicationRegistry,
    SyncOutboxEvent,
)
from apps.injs_lmd.services import prototype_receptions_outbox as prototype
from tests.injs_lmd.test_concurrence_interop_postgres import _dans_fil, _seul_fil
from tests.injs_lmd.test_concurrence_interop_postgres import evenement_commis as evenement_commis


@pytest.fixture
def contexte(evenement_commis, settings):
    settings.SYGET_OUTBOX_PROTOTYPE_TEST = True
    evenement_id, _ = evenement_commis

    def creer():
        premier = ConsommateurOutboxPrototype.objects.create(nom="premier-" + uuid.uuid4().hex)
        second = ConsommateurOutboxPrototype.objects.create(nom="second-" + uuid.uuid4().hex)
        event = SyncOutboxEvent.objects.get(pk=evenement_id)
        return premier.identifiant, second.identifiant, event.event_uuid, event.registre_id

    premier, second, event_uuid, registre_id = _seul_fil(creer)
    try:
        yield evenement_id, premier, second, event_uuid, registre_id
    finally:

        def nettoyer():
            consommateurs = ConsommateurOutboxPrototype.objects.filter(identifiant__in=[premier, second])
            ReceptionOutboxPrototype.objects.filter(consommateur__in=consommateurs).delete()
            consommateurs.delete()

        _seul_fil(nettoyer)


def _lire(consommateur, limite=300):
    return _seul_fil(lambda: prototype.lister_non_recus(consommateur, database="default", limite=limite))


def _declarer(consommateur, evenement):
    return _seul_fil(lambda: prototype.declarer_reception(consommateur, evenement, database="default"))


@pytest.mark.django_db
def test_desactive_par_defaut_avant_toute_requete(settings):
    settings.SYGET_OUTBOX_PROTOTYPE_TEST = False
    with CaptureQueriesContext(connection) as requetes:
        with pytest.raises(prototype.PrototypeOutboxDesactive):
            prototype.lister_non_recus(uuid.uuid4(), database="default")
        with pytest.raises(prototype.PrototypeOutboxDesactive):
            prototype.declarer_reception(uuid.uuid4(), uuid.uuid4(), database="default")
    assert len(requetes) == 0


@pytest.mark.django_db
def test_meme_si_active_il_refuse_les_parametres_hors_cluster_de_test(settings):
    if os.environ.get("DJANGO_SETTINGS_MODULE") == "tests.settings_postgres_jetable":
        pytest.skip("Le refus hors paramètres de test est exercé sur SQLite.")
    settings.SYGET_OUTBOX_PROTOTYPE_TEST = True
    with CaptureQueriesContext(connection) as requetes, pytest.raises(prototype.PrototypeOutboxDesactive):
        prototype.lister_non_recus(uuid.uuid4(), database="default")
    assert len(requetes) == 0


@pytest.mark.django_db
def test_deux_consommateurs_ont_des_declarations_independantes_et_le_legacy_ne_change_pas(contexte):
    event_id, premier, second, event_uuid, _ = contexte
    _seul_fil(
        lambda: SyncOutboxEvent.objects.filter(pk=event_id).update(consomme_par_pull=True, statut_livraison="DELIVERED")
    )
    avant = _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=event_id).values().get())
    assert _lire(premier) == [(event_id, event_uuid)]
    assert _lire(premier) == [(event_id, event_uuid)]  # aucune revendication
    assert _lire(second) == [(event_id, event_uuid)]
    assert _declarer(premier, event_uuid) is True
    assert _declarer(premier, event_uuid) is False  # rejeu idempotent
    assert _lire(premier) == [] and _lire(second) == [(event_id, event_uuid)]
    assert _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=event_id).values().get()) == avant
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 1


@pytest.mark.django_db
def test_page_pleine_se_repete_jusqua_une_declaration_sans_progres_automatique(contexte):
    initial_id, premier, _, initial_uuid, registre_id = contexte

    def ajouter():
        return [
            SyncOutboxEvent.objects.create(
                registre_id=registre_id, event_type="SEANCE_MODIFIEE", idempotency_key="page-" + uuid.uuid4().hex
            )
            for _ in range(2)
        ]

    suivants = _seul_fil(ajouter)
    premiere = [(initial_id, initial_uuid), (suivants[0].pk, suivants[0].event_uuid)]
    assert _lire(premier, limite=2) == _lire(premier, limite=2) == premiere
    assert _declarer(premier, initial_uuid)
    assert _lire(premier, limite=2) == [(s.pk, s.event_uuid) for s in suivants]


@pytest.mark.django_db
def test_une_declaration_nest_pas_une_preuve_de_lecture_et_la_quarantaine_nest_pas_appliquee(contexte):
    event_id, premier, second, event_uuid, registre_id = contexte
    _seul_fil(
        lambda: SeancePublicationRegistry.objects.filter(pk=registre_id).update(quarantaine_pointage_at=timezone.now())
    )
    # Aucun appel de lecture pour le premier : le prototype accepte quand même
    # sa déclaration. Il ne doit jamais être connecté à une API en l'état.
    assert _declarer(premier, event_uuid)
    assert _lire(second) == [(event_id, event_uuid)]
    assert SeancePublicationRegistry.objects.get(pk=registre_id).quarantaine_pointage_at is not None


@pytest.mark.django_db
def test_les_uuid_reutilises_apres_suppression_peuvent_etre_masques(contexte):
    event_id, premier, second, event_uuid, registre_id = contexte
    assert _declarer(premier, event_uuid)

    def remplacer_artificiellement():
        SyncOutboxEvent.objects.filter(pk=event_id).delete()
        return SyncOutboxEvent.objects.create(
            registre_id=registre_id,
            event_uuid=event_uuid,
            event_type="SEANCE_MODIFIEE",
            idempotency_key="uuid-reutilise-" + uuid.uuid4().hex,
        ).pk

    nouvel_id = _seul_fil(remplacer_artificiellement)
    assert _lire(premier) == []  # ancienne déclaration orpheline, ce n'est pas une garantie de conservation
    assert _lire(second) == [(nouvel_id, event_uuid)]


@pytest.mark.django_db
def test_sans_curseur_un_commit_tardif_redevient_visible_sous_les_hypotheses_du_test(contexte):
    _initial_id, premier, _, initial_uuid, registre_id = contexte
    assert _declarer(premier, initial_uuid)
    lent_pret, liberer = threading.Event(), threading.Event()
    identifiants = queue.Queue(maxsize=1)

    def lent():
        def operation():
            with transaction.atomic():
                event = SyncOutboxEvent.objects.create(
                    registre_id=registre_id,
                    event_type="SEANCE_MODIFIEE",
                    idempotency_key="tardif-" + uuid.uuid4().hex,
                )
                identifiants.put((event.pk, event.event_uuid))
                lent_pret.set()
                if not liberer.wait(timeout=12):
                    raise TimeoutError("La transaction fictive n'a pas été libérée.")
                return event.pk

        return _dans_fil(operation)

    def rapide():
        event = SyncOutboxEvent.objects.create(
            registre_id=registre_id, event_type="SEANCE_MODIFIEE", idempotency_key="rapide-" + uuid.uuid4().hex
        )
        return event.pk, event.event_uuid

    with ThreadPoolExecutor(max_workers=1) as executeur:
        avenir = executeur.submit(lent)
        try:
            assert lent_pret.wait(timeout=8)
            lent_id, lent_uuid = identifiants.get(timeout=8)
            rapide_id, rapide_uuid = _seul_fil(rapide)
            assert lent_id < rapide_id
            assert _lire(premier) == [(rapide_id, rapide_uuid)]
            assert _declarer(premier, rapide_uuid)
        finally:
            liberer.set()
        assert avenir.result(timeout=30) == lent_id
    assert _lire(premier) == [(lent_id, lent_uuid)]


@pytest.mark.django_db
def test_declarations_concurrentes_du_meme_couple_restent_uniques(contexte, monkeypatch):
    _, premier, _, event_uuid, _ = contexte
    barriere = threading.Barrier(2, timeout=8)
    originale = QuerySet.create

    def creer_apres_rendez_vous(queryset, **kwargs):
        if queryset.model is ReceptionOutboxPrototype:
            barriere.wait()
        return originale(queryset, **kwargs)

    monkeypatch.setattr(QuerySet, "create", creer_apres_rendez_vous)
    with ThreadPoolExecutor(max_workers=2) as executeur:
        resultats = list(
            executeur.map(
                lambda _: _dans_fil(lambda: prototype.declarer_reception(premier, event_uuid, database="default")),
                range(2),
            )
        )
    assert sorted(resultats) == [False, True]
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 1


@pytest.mark.django_db
def test_refuse_une_transaction_exterieure_ou_une_isolation_repeatable_read(contexte):
    _, premier, _, event_uuid, _ = contexte

    def transaction_exterieure():
        with transaction.atomic(), pytest.raises(prototype.PrototypeOutboxDesactive):
            prototype.declarer_reception(premier, event_uuid, database="default")

    def isolation_incompatible():
        with connection.cursor() as curseur:
            curseur.execute("SET SESSION CHARACTERISTICS AS TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        with pytest.raises(prototype.PrototypeOutboxDesactive, match="READ COMMITTED"):
            prototype.lister_non_recus(premier, database="default")

    _seul_fil(transaction_exterieure)
    _seul_fil(isolation_incompatible)
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 0


@pytest.mark.django_db
def test_refuse_consommateur_evenement_alias_et_limite_invalides(contexte):
    _, premier, _, _, _ = contexte
    with pytest.raises(prototype.DonneePrototypeInconnue):
        _lire(uuid.uuid4())
    with pytest.raises(prototype.DonneePrototypeInconnue):
        _declarer(premier, uuid.uuid4())
    for limite in (0, 301, True, 1.5):
        with pytest.raises(ValueError):
            _lire(premier, limite=limite)
    with pytest.raises(ValueError):
        _seul_fil(lambda: prototype.lister_non_recus(premier, database="inexistante"))
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 0


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_migration_additive_preserve_legacy_mais_son_rollback_efface_le_prototype(formation):
    """Migration uniquement sur la base de test ; aucune reprise n'est déduite."""
    from django.db.migrations.executor import MigrationExecutor

    registre = SeancePublicationRegistry.objects.create(formation=formation)
    evenement = SyncOutboxEvent.objects.create(
        registre=registre,
        event_type="SEANCE_PUBLIEE",
        idempotency_key="migration-prototype-fictive",
        payload={"valeur": "fictive"},
        consomme_par_pull=True,
        statut_livraison="DELIVERED",
    )
    avant = SyncOutboxEvent.objects.filter(pk=evenement.pk).values().get()
    try:
        MigrationExecutor(connection).migrate([("injs_lmd", "0005_observation_historique_outbox")])
        assert SyncOutboxEvent.objects.filter(pk=evenement.pk).values().get() == avant
        MigrationExecutor(connection).migrate([("injs_lmd", "0006_outbox_consommateurs_prototype")])
        assert SyncOutboxEvent.objects.filter(pk=evenement.pk).values().get() == avant
        assert not ConsommateurOutboxPrototype.objects.exists() and not ReceptionOutboxPrototype.objects.exists()
        consommateur = ConsommateurOutboxPrototype.objects.create(nom="prototype-fictif")
        ReceptionOutboxPrototype.objects.create(consommateur=consommateur, evenement_uuid=evenement.event_uuid)
        # Revenir à 0005 détruit ces tables ; la remontée ne reconstitue rien.
        MigrationExecutor(connection).migrate([("injs_lmd", "0005_observation_historique_outbox")])
        MigrationExecutor(connection).migrate([("injs_lmd", "0006_outbox_consommateurs_prototype")])
        assert not ConsommateurOutboxPrototype.objects.exists() and not ReceptionOutboxPrototype.objects.exists()
        assert SyncOutboxEvent.objects.filter(pk=evenement.pk).values().get() == avant
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
