"""Sélection et baux fictifs, sans réseau, identité réelle ni API INJS."""

from __future__ import annotations

import os
import queue
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.models import QuerySet
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.injs_lmd.models import (
    BailOutboxPrototype,
    ConsommateurOutboxPrototype,
    ReceptionOutboxPrototype,
    SyncOutboxEvent,
)
from apps.injs_lmd.services import prototype_baux_outbox as baux
from apps.injs_lmd.services import prototype_receptions_outbox as receptions
from tests.injs_lmd.test_concurrence_interop_postgres import _attendre_blocage, _dans_fil, _seul_fil
from tests.injs_lmd.test_concurrence_interop_postgres import evenement_commis as evenement_commis
from tests.injs_lmd.test_prototype_baux_outbox import _acquitter, _expirer, _revendiquer
from tests.injs_lmd.test_prototype_baux_outbox import contexte_baux as contexte_baux
from tests.injs_lmd.test_prototype_gardes_outbox import _pid_courant, _quarantiner
from tests.injs_lmd.test_prototype_receptions_outbox import _declarer, _lire
from tests.injs_lmd.test_prototype_receptions_outbox import contexte as contexte


def _suivant(consommateur, duree=60):
    return _seul_fil(lambda: baux.revendiquer_prochain(consommateur, database="default", duree_secondes=duree))


def _ajouter(registre_id, nombre=1):
    def creer():
        return SyncOutboxEvent.objects.bulk_create(
            [
                SyncOutboxEvent(
                    registre_id=registre_id,
                    event_type="SEANCE_MODIFIEE",
                    idempotency_key="selection-fictive-" + uuid.uuid4().hex,
                    payload={"fictif": True},
                )
                for _ in range(nombre)
            ]
        )

    return _seul_fil(creer)


@pytest.mark.django_db
def test_selection_desactivee_et_parametres_invalides_sans_requete(settings):
    settings.SYGET_OUTBOX_PROTOTYPE_TEST = False
    with CaptureQueriesContext(connection) as requetes:
        with pytest.raises(receptions.PrototypeOutboxDesactive):
            baux.revendiquer_prochain(uuid.uuid4(), database="default")
        for duree in (0, -1, 301, True, 1.5, "60"):
            with pytest.raises(ValueError):
                baux.revendiquer_prochain(uuid.uuid4(), database="default", duree_secondes=duree)
        with pytest.raises(ValueError):
            baux.revendiquer_prochain("non-uuid", database="default")
    assert len(requetes) == 0


@pytest.mark.django_db
def test_selection_refusee_hors_parametres_postgresql_jetables(settings):
    if os.environ.get("DJANGO_SETTINGS_MODULE") == "tests.settings_postgres_jetable":
        pytest.skip("Ce refus est exercé hors des paramètres PostgreSQL jetables.")
    settings.SYGET_OUTBOX_PROTOTYPE_TEST = True
    with CaptureQueriesContext(connection) as requetes, pytest.raises(receptions.PrototypeOutboxDesactive):
        baux.revendiquer_prochain(uuid.uuid4(), database="default")
    assert len(requetes) == 0


@pytest.mark.django_db
def test_selection_refuse_autre_isolation_transaction_exterieure_et_inconnus(contexte_baux):
    _, premier, _, _, _ = contexte_baux

    def transaction_exterieure():
        with transaction.atomic(), pytest.raises(receptions.PrototypeOutboxDesactive):
            baux.revendiquer_prochain(premier, database="default")

    def isolation_incompatible():
        with connection.cursor() as curseur:
            curseur.execute("SET SESSION CHARACTERISTICS AS TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        with pytest.raises(receptions.PrototypeOutboxDesactive, match="READ COMMITTED"):
            baux.revendiquer_prochain(premier, database="default")

    _seul_fil(transaction_exterieure)
    _seul_fil(isolation_incompatible)
    with pytest.raises(receptions.DonneePrototypeInconnue):
        _suivant(uuid.uuid4())
    with pytest.raises(ValueError):
        _seul_fil(lambda: baux.revendiquer_prochain(premier, database="inexistante"))
    assert _seul_fil(lambda: BailOutboxPrototype.objects.count()) == 0


@pytest.mark.django_db
def test_selection_reclamation_expiration_et_consommateurs_independants(contexte_baux):
    event_id, premier, second, event_uuid, _ = contexte_baux
    avant = _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=event_id).values().get())
    premier_bail = _suivant(premier)
    assert (premier_bail.evenement_id, premier_bail.evenement_uuid) == (event_id, event_uuid)
    assert premier_bail.bail.generation.numero == 1
    assert _suivant(premier) is None  # un bail actif n'est pas une preuve de fin de file
    second_bail = _suivant(second)
    assert second_bail.evenement_uuid == event_uuid
    assert second_bail.bail.generation != premier_bail.bail.generation
    assert _acquitter(premier, event_uuid, premier_bail.bail.generation)
    assert _suivant(premier) is None
    assert _expirer(second, event_uuid) == 1
    nouveau = _suivant(second)
    assert nouveau.evenement_uuid == event_uuid
    assert nouveau.bail.generation.identifiant_bail == second_bail.bail.generation.identifiant_bail
    assert nouveau.bail.generation.numero == second_bail.bail.generation.numero + 1
    with pytest.raises(baux.BailPerime):
        _acquitter(second, event_uuid, second_bail.bail.generation)
    assert _acquitter(second, event_uuid, nouveau.bail.generation)
    assert _suivant(second) is None
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 2
    assert _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=event_id).values().get()) == avant


@pytest.mark.django_db
def test_selection_depasse_une_page_de_300_baux_actifs_sans_curseur(contexte_baux):
    event_id, premier, second, _, registre_id = contexte_baux
    suivants = _ajouter(registre_id, 300)

    def rendre_les_300_premiers_actifs():
        consommateur = ConsommateurOutboxPrototype.objects.get(identifiant=premier)
        premier_event = SyncOutboxEvent.objects.get(pk=event_id)
        BailOutboxPrototype.objects.bulk_create(
            [
                BailOutboxPrototype(
                    consommateur=consommateur, evenement=event, expire_le=timezone.now() + timedelta(minutes=5)
                )
                for event in [premier_event, *suivants[:-1]]
            ]
        )

    _seul_fil(rendre_les_300_premiers_actifs)
    ancienne_page = _lire(premier, limite=300)
    assert len(ancienne_page) == 300 and suivants[-1].pk not in [pk for pk, _ in ancienne_page]
    resultat = _suivant(premier)
    assert (resultat.evenement_id, resultat.evenement_uuid) == (suivants[-1].pk, suivants[-1].event_uuid)
    assert _suivant(premier) is None
    # Les baux du premier consommateur ne masquent pas l'événement pour le second.
    assert _suivant(second).evenement_id == event_id


@pytest.mark.django_db
def test_selection_sans_equite_peut_reprendre_indefiniment_le_premier_expire(contexte_baux):
    event_id, premier, _, event_uuid, registre_id = contexte_baux
    autre = _ajouter(registre_id)[0]
    for numero in (1, 2, 3):
        resultat = _suivant(premier)
        assert resultat.evenement_id == event_id and resultat.bail.generation.numero == numero
        assert _expirer(premier, event_uuid) == 1
    assert not _seul_fil(lambda: BailOutboxPrototype.objects.filter(evenement_id=autre.event_uuid).exists())
    # Un retour récurrent du premier expiré peut affamer le suivant : pas d'équité.


@pytest.mark.django_db
def test_declaration_directe_preexistante_est_ignoree_pour_ce_seul_consommateur(contexte_baux):
    _, premier, second, event_uuid, registre_id = contexte_baux
    autre = _ajouter(registre_id)[0]
    assert _declarer(premier, event_uuid)
    assert _suivant(premier).evenement_uuid == autre.event_uuid
    assert _suivant(second).evenement_uuid == event_uuid


@pytest.mark.django_db
@pytest.mark.parametrize("incoherence", ["reception_et_bail_ouvert", "bail_clos_sans_reception", "compteur_sature"])
def test_etat_incoherent_selectionne_refuse_et_peut_bloquer_les_suivants(contexte_baux, incoherence):
    _, premier, _, event_uuid, registre_id = contexte_baux
    autre = _ajouter(registre_id)[0]
    _revendiquer(premier, event_uuid)

    def fabriquer():
        bail = BailOutboxPrototype.objects.get(evenement_id=event_uuid)
        if incoherence == "reception_et_bail_ouvert":
            ReceptionOutboxPrototype.objects.create(consommateur=bail.consommateur, evenement_id=event_uuid)
        elif incoherence == "bail_clos_sans_reception":
            BailOutboxPrototype.objects.filter(pk=bail.pk).update(reception_declaree_le=timezone.now())
        else:
            BailOutboxPrototype.objects.filter(pk=bail.pk).update(
                generation=2**63 - 1, expire_le=timezone.now() - timedelta(seconds=10)
            )

    _seul_fil(fabriquer)
    for _ in range(2):
        with pytest.raises(baux.EtatBailIncoherent):
            _suivant(premier)
    # Le refus n'est pas une résolution : cette ligne peut bloquer la suivante.
    assert not _seul_fil(lambda: BailOutboxPrototype.objects.filter(evenement_id=autre.event_uuid).exists())


@pytest.mark.django_db
def test_candidat_dont_le_bail_devient_actif_est_recontrole_apres_attente(contexte_baux):
    _, premier, _, event_uuid, _ = contexte_baux
    ancien = _revendiquer(premier, event_uuid)
    assert _expirer(premier, event_uuid) == 1
    bail_verrouille, liberer = threading.Event(), threading.Event()
    pids = queue.Queue(maxsize=2)

    def modifier_bail_sans_verrou_evenement():
        def operation():
            pids.put(("modification", _pid_courant()))
            with transaction.atomic():
                bail = BailOutboxPrototype.objects.select_for_update().get(evenement_id=event_uuid)
                bail.expire_le = timezone.now() + timedelta(minutes=2)
                bail.save(update_fields=["expire_le"])
                bail_verrouille.set()
                if not liberer.wait(timeout=15):
                    raise TimeoutError("Modification fictive non libérée.")

        return _dans_fil(operation)

    def selectionner():
        def operation():
            pids.put(("selection", _pid_courant()))
            return baux.revendiquer_prochain(premier, database="default")

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        modification = executeur.submit(modifier_bail_sans_verrou_evenement)
        try:
            assert bail_verrouille.wait(timeout=8)
            selection = executeur.submit(selectionner)
            correspondance = dict(pids.get(timeout=8) for _ in range(2))
            assert _attendre_blocage(correspondance["selection"], correspondance["modification"])
        finally:
            liberer.set()
        assert modification.result(timeout=15) is None
        assert selection.result(timeout=15) is None
    # La première requête voyait le bail expiré ; la relecture voit le commit.
    assert _seul_fil(lambda: BailOutboxPrototype.objects.get().generation) == ancien.generation.numero
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 0


@pytest.mark.django_db
def test_candidat_dont_la_declaration_devient_coherente_est_recontrole(contexte_baux, monkeypatch):
    event_id, premier, _, event_uuid, _ = contexte_baux
    _revendiquer(premier, event_uuid)

    def ajouter_reception_sans_garde():
        bail = BailOutboxPrototype.objects.get(evenement_id=event_uuid)
        ReceptionOutboxPrototype.objects.create(consommateur=bail.consommateur, evenement_id=event_uuid)

    _seul_fil(ajouter_reception_sans_garde)
    choisir = baux._choisir_sous_verrou

    def intercaler(consommateur, *, database):
        candidat = choisir(consommateur, database=database)
        assert candidat == (event_id, event_uuid)  # incohérence visible au moment de sélectionner
        # Simule une clôture directe qui rend les traces cohérentes avant la relecture.
        assert (
            _seul_fil(
                lambda: BailOutboxPrototype.objects.filter(evenement_id=event_uuid).update(
                    reception_declaree_le=timezone.now()
                )
            )
            == 1
        )
        return candidat

    monkeypatch.setattr(baux, "_choisir_sous_verrou", intercaler)
    assert _suivant(premier) is None
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 1


@pytest.mark.django_db
@pytest.mark.parametrize("moment", ["avant", "entre", "apres"])
def test_quarantaine_de_la_selection_a_les_memes_limites(contexte_baux, monkeypatch, moment):
    _, premier, _, _, registre_id = contexte_baux
    verifier = baux._verifier_absence_quarantaine
    appels = 0

    def intercaler(*, database):
        nonlocal appels
        verifier(database=database)
        appels += 1
        if (moment == "entre" and appels == 1) or (moment == "apres" and appels == 2):
            assert _quarantiner(registre_id) == 1

    if moment == "avant":
        assert _quarantiner(registre_id) == 1
    else:
        monkeypatch.setattr(baux, "_verifier_absence_quarantaine", intercaler)
    if moment == "apres":
        assert isinstance(_suivant(premier), baux.RevendicationFictive)
        assert _seul_fil(lambda: BailOutboxPrototype.objects.count()) == 1
        assert appels == 2
    else:
        with pytest.raises(receptions.PrototypeOutboxQuarantaine):
            _suivant(premier)
        assert _seul_fil(lambda: BailOutboxPrototype.objects.count()) == 0
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 0


@pytest.mark.django_db
@pytest.mark.parametrize("autre_visible", [False, True])
def test_ligne_verrouillee_est_sautee_mais_redevient_eligible(contexte_baux, autre_visible):
    event_id, premier, _, event_uuid, registre_id = contexte_baux
    autre = _ajouter(registre_id)[0] if autre_visible else None
    verrou_pris, liberer = threading.Event(), threading.Event()

    def bloquer():
        def operation():
            with transaction.atomic():
                SyncOutboxEvent.objects.select_for_update().get(pk=event_id)
                verrou_pris.set()
                if not liberer.wait(timeout=20):
                    raise TimeoutError("Verrou fictif non libéré.")

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        bloqueur = executeur.submit(bloquer)
        try:
            assert verrou_pris.wait(timeout=8)
            selection = executeur.submit(
                lambda: _dans_fil(lambda: baux.revendiquer_prochain(premier, database="default"))
            )
            resultat = selection.result(timeout=8)  # le verrou est encore détenu
            if autre_visible:
                assert resultat.evenement_uuid == autre.event_uuid
            else:
                assert resultat is None  # pas une preuve que l'Outbox est vide
        finally:
            liberer.set()
        assert bloqueur.result(timeout=15) is None
    assert _suivant(premier).evenement_uuid == event_uuid


@pytest.mark.django_db
@pytest.mark.parametrize("meme_consommateur", [False, True])
def test_selections_concurrentes_sautent_le_verrou_partage(contexte_baux, monkeypatch, meme_consommateur):
    _, premier, second, event_uuid, _ = contexte_baux
    creation_demarre, liberer = threading.Event(), threading.Event()
    create = QuerySet.create

    def pause(queryset, **kwargs):
        if queryset.model is BailOutboxPrototype and not creation_demarre.is_set():
            creation_demarre.set()
            if not liberer.wait(timeout=20):
                raise TimeoutError("Revendication fictive non libérée.")
        return create(queryset, **kwargs)

    monkeypatch.setattr(QuerySet, "create", pause)
    avec = premier if meme_consommateur else second
    with ThreadPoolExecutor(max_workers=2) as executeur:
        premiere = executeur.submit(lambda: _dans_fil(lambda: baux.revendiquer_prochain(premier, database="default")))
        try:
            assert creation_demarre.wait(timeout=8)
            suivante = executeur.submit(lambda: _dans_fil(lambda: baux.revendiquer_prochain(avec, database="default")))
            assert suivante.result(timeout=8) is None
        finally:
            liberer.set()
        assert premiere.result(timeout=15).evenement_uuid == event_uuid
    assert _suivant(premier) is None
    if not meme_consommateur:
        assert _suivant(second).evenement_uuid == event_uuid
    assert _seul_fil(lambda: BailOutboxPrototype.objects.count()) == (1 if meme_consommateur else 2)


@pytest.mark.django_db
def test_deux_selections_concurrentes_revendiquent_deux_evenements_distincts(contexte_baux, monkeypatch):
    _, premier, _, event_uuid, registre_id = contexte_baux
    autre = _ajouter(registre_id)[0]
    creation_demarre, liberer = threading.Event(), threading.Event()
    create = QuerySet.create

    def pause(queryset, **kwargs):
        if queryset.model is BailOutboxPrototype and not creation_demarre.is_set():
            creation_demarre.set()
            if not liberer.wait(timeout=20):
                raise TimeoutError("Revendication fictive non libérée.")
        return create(queryset, **kwargs)

    monkeypatch.setattr(QuerySet, "create", pause)
    with ThreadPoolExecutor(max_workers=2) as executeur:
        premiere = executeur.submit(lambda: _dans_fil(lambda: baux.revendiquer_prochain(premier, database="default")))
        try:
            assert creation_demarre.wait(timeout=8)
            seconde = executeur.submit(
                lambda: _dans_fil(lambda: baux.revendiquer_prochain(premier, database="default"))
            )
            assert seconde.result(timeout=8).evenement_uuid == autre.event_uuid
        finally:
            liberer.set()
        assert premiere.result(timeout=15).evenement_uuid == event_uuid
    assert _seul_fil(lambda: BailOutboxPrototype.objects.count()) == 2
    assert _suivant(premier) is None


@pytest.mark.django_db
def test_ecriture_hors_protocole_peut_interbloquer_la_selection(contexte_baux, monkeypatch):
    _, premier, _, event_uuid, _ = contexte_baux
    consommateur_id = _seul_fil(lambda: ConsommateurOutboxPrototype.objects.get(identifiant=premier).pk)
    creation_demarre, liberer = threading.Event(), threading.Event()
    pids = queue.Queue(maxsize=2)
    create = QuerySet.create

    def pause(queryset, **kwargs):
        if queryset.model is BailOutboxPrototype and not creation_demarre.is_set():
            creation_demarre.set()
            if not liberer.wait(timeout=20):
                raise TimeoutError("Revendication fictive non libérée.")
        return create(queryset, **kwargs)

    monkeypatch.setattr(QuerySet, "create", pause)

    def code_erreur(exc):
        cause = exc.__cause__
        return getattr(cause, "pgcode", None) or getattr(cause, "sqlstate", None)

    def selectionner():
        def operation():
            pids.put(("selection", _pid_courant()))
            try:
                return baux.revendiquer_prochain(premier, database="default")
            except DatabaseError as exc:
                return code_erreur(exc)

        return _dans_fil(operation)

    def ecrire_hors_protocole():
        def operation():
            pids.put(("direct", _pid_courant()))
            try:
                with transaction.atomic():
                    # Contourne le verrou événement ; la FK est vérifiée au commit.
                    BailOutboxPrototype.objects.bulk_create(
                        [
                            BailOutboxPrototype(
                                consommateur_id=consommateur_id,
                                evenement_id=event_uuid,
                                expire_le=timezone.now() + timedelta(minutes=2),
                            )
                        ]
                    )
            except DatabaseError as exc:
                return code_erreur(exc)
            return "INSERE"

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        selection = executeur.submit(selectionner)
        try:
            assert creation_demarre.wait(timeout=8)
            direct = executeur.submit(ecrire_hors_protocole)
            correspondance = dict(pids.get(timeout=8) for _ in range(2))
            # Le commit direct attend la FK de l'événement verrouillé.
            assert _attendre_blocage(correspondance["direct"], correspondance["selection"])
        finally:
            liberer.set()
        resultat = selection.result(timeout=15)
        resultat_direct = direct.result(timeout=15)
    # La sélection attend à son tour l'unicité du bail non commis : PG tranche.
    assert (resultat == "40P01" and resultat_direct == "INSERE") or (
        isinstance(resultat, baux.RevendicationFictive) and resultat_direct == "40P01"
    )
    assert _seul_fil(lambda: BailOutboxPrototype.objects.filter(evenement_id=event_uuid).count()) == 1
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 0


@pytest.mark.django_db
def test_declaration_directe_en_cours_est_sautee_puis_nest_pas_revendiquee(contexte_baux, monkeypatch):
    _, premier, _, event_uuid, _ = contexte_baux
    creation_demarre, liberer = threading.Event(), threading.Event()
    create = QuerySet.create

    def pause(queryset, **kwargs):
        if queryset.model is ReceptionOutboxPrototype:
            creation_demarre.set()
            if not liberer.wait(timeout=20):
                raise TimeoutError("Déclaration fictive non libérée.")
        return create(queryset, **kwargs)

    monkeypatch.setattr(QuerySet, "create", pause)
    with ThreadPoolExecutor(max_workers=2) as executeur:
        declaration = executeur.submit(
            lambda: _dans_fil(lambda: receptions.declarer_reception(premier, event_uuid, database="default"))
        )
        try:
            assert creation_demarre.wait(timeout=8)
            selection = executeur.submit(
                lambda: _dans_fil(lambda: baux.revendiquer_prochain(premier, database="default"))
            )
            assert selection.result(timeout=8) is None
        finally:
            liberer.set()
        assert declaration.result(timeout=15) is True
    assert _suivant(premier) is None
    assert _seul_fil(lambda: BailOutboxPrototype.objects.count()) == 0
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 1


@pytest.mark.django_db
def test_declaration_directe_attend_selection_puis_refuse_le_bail(contexte_baux, monkeypatch):
    _, premier, _, event_uuid, _ = contexte_baux
    creation_demarre, liberer = threading.Event(), threading.Event()
    pids = queue.Queue(maxsize=2)
    create = QuerySet.create

    def pause(queryset, **kwargs):
        if queryset.model is BailOutboxPrototype:
            creation_demarre.set()
            if not liberer.wait(timeout=20):
                raise TimeoutError("Revendication fictive non libérée.")
        return create(queryset, **kwargs)

    monkeypatch.setattr(QuerySet, "create", pause)

    def selectionner():
        def operation():
            pids.put(("selection", _pid_courant()))
            return baux.revendiquer_prochain(premier, database="default")

        return _dans_fil(operation)

    def declarer():
        def operation():
            pids.put(("declaration", _pid_courant()))
            try:
                receptions.declarer_reception(premier, event_uuid, database="default")
            except receptions.PrototypeOutboxBailExistant:
                return "BAIL_EXISTANT"
            return "DECLARE"

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        selection = executeur.submit(selectionner)
        try:
            assert creation_demarre.wait(timeout=8)
            declaration = executeur.submit(declarer)
            correspondance = dict(pids.get(timeout=8) for _ in range(2))
            assert _attendre_blocage(correspondance["declaration"], correspondance["selection"])
        finally:
            liberer.set()
        assert selection.result(timeout=15).evenement_uuid == event_uuid
        assert declaration.result(timeout=15) == "BAIL_EXISTANT"
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 0


@pytest.mark.django_db
def test_suppression_non_commise_est_sautee_sans_conclure_que_la_file_est_vide(contexte_baux):
    event_id, premier, _, _, _ = contexte_baux
    suppression_demarre, liberer = threading.Event(), threading.Event()

    def supprimer():
        def operation():
            with transaction.atomic():
                with connection.cursor() as curseur:
                    curseur.execute("DELETE FROM injs_lmd_syncoutboxevent WHERE id = %s", [event_id])
                suppression_demarre.set()
                if not liberer.wait(timeout=20):
                    raise TimeoutError("Suppression fictive non libérée.")

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        suppression = executeur.submit(supprimer)
        try:
            assert suppression_demarre.wait(timeout=8)
            selection = executeur.submit(
                lambda: _dans_fil(lambda: baux.revendiquer_prochain(premier, database="default"))
            )
            assert selection.result(timeout=8) is None
        finally:
            liberer.set()
        assert suppression.result(timeout=15) is None
    assert _suivant(premier) is None
    assert _seul_fil(lambda: BailOutboxPrototype.objects.count()) == 0


@pytest.mark.django_db
def test_suppression_attend_selection_et_la_fk_refuse_le_commit(contexte_baux, monkeypatch):
    event_id, premier, _, event_uuid, _ = contexte_baux
    creation_demarre, liberer = threading.Event(), threading.Event()
    pids = queue.Queue(maxsize=2)
    create = QuerySet.create

    def pause(queryset, **kwargs):
        if queryset.model is BailOutboxPrototype:
            creation_demarre.set()
            if not liberer.wait(timeout=20):
                raise TimeoutError("Revendication fictive non libérée.")
        return create(queryset, **kwargs)

    monkeypatch.setattr(QuerySet, "create", pause)

    def selectionner():
        def operation():
            pids.put(("selection", _pid_courant()))
            return baux.revendiquer_prochain(premier, database="default")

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
            return "SUPPRIME"

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        selection = executeur.submit(selectionner)
        try:
            assert creation_demarre.wait(timeout=8)
            suppression = executeur.submit(supprimer)
            correspondance = dict(pids.get(timeout=8) for _ in range(2))
            assert _attendre_blocage(correspondance["suppression"], correspondance["selection"])
        finally:
            liberer.set()
        assert selection.result(timeout=15).evenement_uuid == event_uuid
        assert suppression.result(timeout=15) == "FK_REFUSEE"
    assert _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=event_id).exists())


@pytest.mark.django_db
def test_sans_curseur_un_petit_id_commis_tard_redevient_selectionnable(contexte_baux):
    _, premier, _, initial_uuid, registre_id = contexte_baux
    assert _declarer(premier, initial_uuid)
    lent_pret, liberer = threading.Event(), threading.Event()
    identifiants = queue.Queue(maxsize=1)

    def lent():
        def operation():
            with transaction.atomic():
                event = SyncOutboxEvent.objects.create(
                    registre_id=registre_id,
                    event_type="SEANCE_MODIFIEE",
                    idempotency_key="selection-lente-" + uuid.uuid4().hex,
                )
                identifiants.put((event.pk, event.event_uuid))
                lent_pret.set()
                if not liberer.wait(timeout=12):
                    raise TimeoutError("Transaction fictive non libérée.")

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=1) as executeur:
        avenir = executeur.submit(lent)
        try:
            assert lent_pret.wait(timeout=8)
            lent_id, lent_uuid = identifiants.get(timeout=8)
            rapide = _ajouter(registre_id)[0]
            assert lent_id < rapide.pk
            selection = _suivant(premier)
            assert selection.evenement_uuid == rapide.event_uuid
            assert _acquitter(premier, rapide.event_uuid, selection.bail.generation)
        finally:
            liberer.set()
        assert avenir.result(timeout=15) is None
    tardif = _suivant(premier)
    assert (tardif.evenement_id, tardif.evenement_uuid) == (lent_id, lent_uuid)
    assert _acquitter(premier, lent_uuid, tardif.bail.generation)
