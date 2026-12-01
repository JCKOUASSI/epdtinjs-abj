"""Baux fictifs, sans API, identité authentifiée, réseau ni récepteur INJS."""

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
from django.db.models.deletion import ProtectedError
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.injs_lmd.models import (
    BailOutboxPrototype,
    ConsommateurOutboxPrototype,
    OutboxLivraison,
    ReceptionOutboxPrototype,
    SeancePublicationRegistry,
    SyncOutboxEvent,
)
from apps.injs_lmd.services import prototype_baux_outbox as baux
from apps.injs_lmd.services import prototype_receptions_outbox as receptions
from tests.injs_lmd.test_concurrence_interop_postgres import _attendre_blocage, _dans_fil, _seul_fil
from tests.injs_lmd.test_concurrence_interop_postgres import evenement_commis as evenement_commis
from tests.injs_lmd.test_prototype_gardes_outbox import _pid_courant, _quarantiner
from tests.injs_lmd.test_prototype_receptions_outbox import _declarer, _lire
from tests.injs_lmd.test_prototype_receptions_outbox import contexte as contexte


@pytest.fixture
def contexte_baux(contexte):
    try:
        yield contexte
    finally:
        _, premier, second, _, _ = contexte
        _seul_fil(lambda: BailOutboxPrototype.objects.filter(consommateur__identifiant__in=[premier, second]).delete())


def _revendiquer(consommateur, evenement, duree=60):
    return _seul_fil(lambda: baux.revendiquer_bail(consommateur, evenement, database="default", duree_secondes=duree))


def _acquitter(consommateur, evenement, generation):
    return _seul_fil(lambda: baux.acquitter_bail(consommateur, evenement, generation, database="default"))


def _expirer(consommateur, evenement):
    return _seul_fil(
        lambda: BailOutboxPrototype.objects.filter(
            consommateur__identifiant=consommateur, evenement_id=evenement
        ).update(expire_le=timezone.now() - timedelta(seconds=10))
    )


@pytest.mark.django_db
def test_baux_desactives_par_defaut_et_parametres_invalides_sans_requete(settings):
    settings.SYGET_OUTBOX_PROTOTYPE_TEST = False
    with CaptureQueriesContext(connection) as requetes:
        with pytest.raises(receptions.PrototypeOutboxDesactive):
            baux.revendiquer_bail(uuid.uuid4(), uuid.uuid4(), database="default")
        with pytest.raises(receptions.PrototypeOutboxDesactive):
            baux.acquitter_bail(uuid.uuid4(), uuid.uuid4(), baux.GenerationBail(uuid.uuid4(), 1), database="default")
        for duree in (0, -1, 301, True, 1.5, "60"):
            with pytest.raises(ValueError):
                baux.revendiquer_bail(uuid.uuid4(), uuid.uuid4(), database="default", duree_secondes=duree)
        for invalide in (
            "generation",
            uuid.uuid4(),
            baux.GenerationBail(uuid.uuid4(), True),
            baux.GenerationBail(uuid.uuid4(), 0),
            baux.GenerationBail(uuid.uuid4(), 2**63),
        ):
            with pytest.raises(ValueError):
                baux.acquitter_bail(uuid.uuid4(), uuid.uuid4(), invalide, database="default")
    assert len(requetes) == 0


@pytest.mark.django_db
def test_activation_refusee_hors_parametres_postgresql_jetables(settings):
    if os.environ.get("DJANGO_SETTINGS_MODULE") == "tests.settings_postgres_jetable":
        pytest.skip("Ce refus est exercé hors des paramètres PostgreSQL jetables.")
    settings.SYGET_OUTBOX_PROTOTYPE_TEST = True
    with CaptureQueriesContext(connection) as requetes:
        with pytest.raises(receptions.PrototypeOutboxDesactive):
            baux.revendiquer_bail(uuid.uuid4(), uuid.uuid4(), database="default")
        with pytest.raises(receptions.PrototypeOutboxDesactive):
            baux.acquitter_bail(uuid.uuid4(), uuid.uuid4(), baux.GenerationBail(uuid.uuid4(), 1), database="default")
    assert len(requetes) == 0


@pytest.mark.django_db
def test_baux_refusent_transaction_exterieure_et_isolation_repeatable_read(contexte_baux):
    _, premier, _, event_uuid, _ = contexte_baux
    bail = _revendiquer(premier, event_uuid)

    def transaction_exterieure():
        with transaction.atomic():
            with pytest.raises(receptions.PrototypeOutboxDesactive):
                baux.revendiquer_bail(premier, event_uuid, database="default")
            with pytest.raises(receptions.PrototypeOutboxDesactive):
                baux.acquitter_bail(premier, event_uuid, bail.generation, database="default")

    def isolation_incompatible():
        with connection.cursor() as curseur:
            curseur.execute("SET SESSION CHARACTERISTICS AS TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        with pytest.raises(receptions.PrototypeOutboxDesactive, match="READ COMMITTED"):
            baux.revendiquer_bail(premier, event_uuid, database="default")
        with pytest.raises(receptions.PrototypeOutboxDesactive, match="READ COMMITTED"):
            baux.acquitter_bail(premier, event_uuid, bail.generation, database="default")

    _seul_fil(transaction_exterieure)
    _seul_fil(isolation_incompatible)
    assert _seul_fil(lambda: BailOutboxPrototype.objects.get().reception_declaree_le) is None
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 0


@pytest.mark.django_db
def test_revendication_et_acquittement_idempotent_sans_modifier_legacy(contexte_baux):
    event_id, premier, second, event_uuid, _ = contexte_baux
    avant = _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=event_id).values().get())
    bail = _revendiquer(premier, event_uuid)
    assert isinstance(bail.generation.identifiant_bail, uuid.UUID)
    assert bail.generation.numero == 1
    assert _lire(premier) == [(event_id, event_uuid)]  # la lecture ancienne ne filtre pas les baux
    with pytest.raises(baux.BailDejaActif):
        _revendiquer(premier, event_uuid)
    assert _acquitter(premier, event_uuid, bail.generation) is True
    declaration = _seul_fil(lambda: BailOutboxPrototype.objects.get(evenement_id=event_uuid).reception_declaree_le)
    assert _lire(premier) == [] and _lire(second) == [(event_id, event_uuid)]
    assert _expirer(premier, event_uuid) == 1
    assert _acquitter(premier, event_uuid, bail.generation) is False  # réponse perdue, même après échéance
    assert (
        _seul_fil(lambda: BailOutboxPrototype.objects.get(evenement_id=event_uuid).reception_declaree_le) == declaration
    )
    with pytest.raises(baux.EvenementDejaDeclare):
        _revendiquer(premier, event_uuid)
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 1
    assert _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=event_id).values().get()) == avant


@pytest.mark.django_db
def test_expiration_redelivre_avec_nouvelle_generation_et_refuse_lancienne(contexte_baux):
    _, premier, _, event_uuid, _ = contexte_baux
    ancien = _revendiquer(premier, event_uuid)
    assert _expirer(premier, event_uuid) == 1
    with pytest.raises(baux.BailPerime):
        _acquitter(premier, event_uuid, ancien.generation)
    nouveau = _revendiquer(premier, event_uuid)
    assert nouveau.generation.identifiant_bail == ancien.generation.identifiant_bail
    assert nouveau.generation.numero == ancien.generation.numero + 1
    assert _expirer(premier, event_uuid) == 1
    dernier = _revendiquer(premier, event_uuid)
    assert dernier.generation.identifiant_bail == ancien.generation.identifiant_bail
    assert dernier.generation.numero == 3
    for perime in (ancien.generation, nouveau.generation):
        with pytest.raises(baux.BailPerime):
            _acquitter(premier, event_uuid, perime)
    assert _acquitter(premier, event_uuid, dernier.generation) is True
    assert _seul_fil(lambda: BailOutboxPrototype.objects.count()) == 1
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 1


@pytest.mark.django_db
@pytest.mark.parametrize("duree", [1, 300])
def test_egalite_exacte_avec_lecheance_est_expiree(contexte_baux, monkeypatch, duree):
    _, premier, _, event_uuid, _ = contexte_baux
    instant = timezone.now()
    monkeypatch.setattr(baux, "_heure_serveur", lambda _connexion: instant)
    ancien = _revendiquer(premier, event_uuid, duree=duree)
    assert ancien.expire_le == instant + timedelta(seconds=duree)
    monkeypatch.setattr(baux, "_heure_serveur", lambda _connexion: ancien.expire_le)
    with pytest.raises(baux.BailPerime):
        _acquitter(premier, event_uuid, ancien.generation)
    nouveau = _revendiquer(premier, event_uuid)
    assert nouveau.generation != ancien.generation


@pytest.mark.django_db
def test_consommateurs_independants_et_generation_du_mauvais_consommateur_refusee(contexte_baux):
    _, premier, second, event_uuid, _ = contexte_baux
    premier_bail = _revendiquer(premier, event_uuid)
    with pytest.raises(baux.BailPerime):
        _acquitter(second, event_uuid, premier_bail.generation)
    second_bail = _revendiquer(second, event_uuid)
    assert premier_bail.generation != second_bail.generation
    with pytest.raises(baux.BailPerime):
        _acquitter(second, event_uuid, premier_bail.generation)
    assert _acquitter(premier, event_uuid, premier_bail.generation)
    assert _acquitter(second, event_uuid, second_bail.generation)
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 2


@pytest.mark.django_db
def test_collision_didentifiant_actuel_echoue_sans_creer_un_second_bail(contexte_baux, monkeypatch):
    _, premier, second, event_uuid, _ = contexte_baux
    premier_bail = _revendiquer(premier, event_uuid)
    monkeypatch.setattr(baux, "uuid4", lambda: premier_bail.generation.identifiant_bail)
    with pytest.raises(IntegrityError):
        _revendiquer(second, event_uuid)
    assert _seul_fil(lambda: BailOutboxPrototype.objects.count()) == 1
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 0


@pytest.mark.django_db
def test_compteur_sature_refuse_le_renouvellement_sans_mutation(contexte_baux):
    _, premier, _, event_uuid, _ = contexte_baux
    _revendiquer(premier, event_uuid)
    assert _expirer(premier, event_uuid) == 1
    _seul_fil(lambda: BailOutboxPrototype.objects.filter(evenement_id=event_uuid).update(generation=2**63 - 1))
    avant = _seul_fil(lambda: BailOutboxPrototype.objects.values().get())
    with pytest.raises(baux.EtatBailIncoherent):
        _revendiquer(premier, event_uuid)
    assert _seul_fil(lambda: BailOutboxPrototype.objects.values().get()) == avant


@pytest.mark.django_db
def test_suppression_puis_recreation_normale_change_lidentifiant_du_bail(contexte_baux):
    _, premier, _, event_uuid, _ = contexte_baux
    ancien = _revendiquer(premier, event_uuid)
    _seul_fil(lambda: BailOutboxPrototype.objects.filter(evenement_id=event_uuid).delete())
    nouveau = _revendiquer(premier, event_uuid)
    assert nouveau.generation.identifiant_bail != ancien.generation.identifiant_bail
    assert nouveau.generation.numero == ancien.generation.numero == 1
    with pytest.raises(baux.BailPerime):
        _acquitter(premier, event_uuid, ancien.generation)
    assert _acquitter(premier, event_uuid, nouveau.generation)


@pytest.mark.django_db
def test_restauration_artificielle_du_meme_identifiant_peut_reactiver_une_ancienne_generation(contexte_baux):
    _, premier, _, event_uuid, _ = contexte_baux
    ancien = _revendiquer(premier, event_uuid)

    def restaurer():
        BailOutboxPrototype.objects.filter(evenement_id=event_uuid).delete()
        consommateur = ConsommateurOutboxPrototype.objects.get(identifiant=premier)
        BailOutboxPrototype.objects.create(
            consommateur=consommateur,
            evenement_id=event_uuid,
            identifiant=ancien.generation.identifiant_bail,
            generation=ancien.generation.numero,
            expire_le=timezone.now() + timedelta(seconds=60),
        )

    _seul_fil(restaurer)
    # Une restauration ou écriture directe hors protocole peut répéter l'état.
    assert _acquitter(premier, event_uuid, ancien.generation)


@pytest.mark.django_db
def test_declaration_directe_refusee_tant_quun_bail_existe(contexte_baux):
    _, premier, second, event_uuid, _ = contexte_baux
    bail = _revendiquer(premier, event_uuid)
    with pytest.raises(receptions.PrototypeOutboxBailExistant):
        _declarer(premier, event_uuid)
    # Le bail d'un consommateur ne bloque pas la déclaration d'un autre.
    assert _declarer(second, event_uuid)
    assert _expirer(premier, event_uuid) == 1
    with pytest.raises(receptions.PrototypeOutboxBailExistant):
        _declarer(premier, event_uuid)
    bail = _revendiquer(premier, event_uuid)
    assert _acquitter(premier, event_uuid, bail.generation)
    with pytest.raises(receptions.PrototypeOutboxBailExistant):
        _declarer(premier, event_uuid)
    assert _acquitter(premier, event_uuid, bail.generation) is False
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 2


@pytest.mark.django_db
def test_declaration_directe_preexistante_empeche_la_revendication(contexte_baux):
    _, premier, _, event_uuid, _ = contexte_baux
    assert _declarer(premier, event_uuid)
    with pytest.raises(baux.EvenementDejaDeclare):
        _revendiquer(premier, event_uuid)
    assert _seul_fil(lambda: BailOutboxPrototype.objects.count()) == 0


@pytest.mark.django_db
def test_ecriture_sans_nouvelle_garde_contourne_le_bail_et_signale_incoherence(contexte_baux):
    _, premier, _, event_uuid, _ = contexte_baux
    bail = _revendiquer(premier, event_uuid)

    def ancienne_operation():
        # Schéma de la fonction précédente : verrou événement puis écriture sans
        # rechercher les baux. Une ancienne version peut toujours contourner.
        with transaction.atomic():
            SyncOutboxEvent.objects.select_for_update().get(event_uuid=event_uuid)
            consommateur = ConsommateurOutboxPrototype.objects.get(identifiant=premier)
            return ReceptionOutboxPrototype.objects.get_or_create(consommateur=consommateur, evenement_id=event_uuid)[1]

    assert _seul_fil(ancienne_operation)
    with pytest.raises(baux.EtatBailIncoherent):
        _acquitter(premier, event_uuid, bail.generation)
    with pytest.raises(baux.EtatBailIncoherent):
        _revendiquer(premier, event_uuid)
    assert _seul_fil(lambda: BailOutboxPrototype.objects.get().reception_declaree_le) is None
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 1


@pytest.mark.django_db
def test_echec_de_cloture_annule_la_reception_et_permet_une_nouvelle_tentative(contexte_baux, monkeypatch):
    _, premier, _, event_uuid, _ = contexte_baux
    bail = _revendiquer(premier, event_uuid)
    save = BailOutboxPrototype.save

    def echouer(instance, *args, **kwargs):
        if instance.reception_declaree_le is not None:
            raise RuntimeError("Échec fictif après la création de la réception.")
        return save(instance, *args, **kwargs)

    monkeypatch.setattr(BailOutboxPrototype, "save", echouer)
    with pytest.raises(RuntimeError, match="Échec fictif"):
        _acquitter(premier, event_uuid, bail.generation)
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 0
    assert _seul_fil(lambda: BailOutboxPrototype.objects.get().reception_declaree_le) is None
    monkeypatch.setattr(BailOutboxPrototype, "save", save)
    assert _acquitter(premier, event_uuid, bail.generation)
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 1


@pytest.mark.django_db
def test_declaration_supprimee_apres_acquittement_refuse_rejeu_et_reclamation(contexte_baux):
    _, premier, _, event_uuid, _ = contexte_baux
    bail = _revendiquer(premier, event_uuid)
    assert _acquitter(premier, event_uuid, bail.generation)
    _seul_fil(lambda: ReceptionOutboxPrototype.objects.filter(evenement_id=event_uuid).delete())
    with pytest.raises(baux.EtatBailIncoherent):
        _acquitter(premier, event_uuid, bail.generation)
    with pytest.raises(baux.EtatBailIncoherent):
        _revendiquer(premier, event_uuid)
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 0


@pytest.mark.django_db
def test_bail_actif_empeche_certaines_suppressions_mais_pas_sa_propre_suppression(contexte_baux):
    event_id, premier, _, event_uuid, registre_id = contexte_baux
    _revendiquer(premier, event_uuid)

    def verifier():
        with pytest.raises(ProtectedError):
            SyncOutboxEvent.objects.filter(pk=event_id).delete()
        with pytest.raises(ProtectedError):
            SeancePublicationRegistry.objects.filter(pk=registre_id).delete()
        with pytest.raises(IntegrityError), transaction.atomic():
            with connection.cursor() as curseur:
                curseur.execute("DELETE FROM injs_lmd_syncoutboxevent WHERE id = %s", [event_id])
        # Une écriture directe peut supprimer le bail puis l'événement : limite.
        BailOutboxPrototype.objects.filter(evenement_id=event_uuid).delete()
        assert SyncOutboxEvent.objects.filter(pk=event_id).delete()[0] == 1

    _seul_fil(verifier)
    with pytest.raises(receptions.DonneePrototypeInconnue):
        _revendiquer(premier, event_uuid)


@pytest.mark.django_db
def test_quarantaine_visible_suspend_aussi_le_rejeu_de_bail_acquitte(contexte_baux):
    _, premier, _, event_uuid, registre_id = contexte_baux
    bail = _revendiquer(premier, event_uuid)
    assert _acquitter(premier, event_uuid, bail.generation)
    avant = _seul_fil(lambda: BailOutboxPrototype.objects.values().get())
    assert _quarantiner(registre_id) == 1
    with pytest.raises(receptions.PrototypeOutboxQuarantaine):
        _acquitter(premier, event_uuid, bail.generation)
    with pytest.raises(receptions.PrototypeOutboxQuarantaine):
        _revendiquer(premier, event_uuid)
    with pytest.raises(receptions.PrototypeOutboxQuarantaine):
        _declarer(premier, event_uuid)
    assert _seul_fil(lambda: BailOutboxPrototype.objects.values().get()) == avant
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 1


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["revendication", "acquittement"])
def test_quarantaine_entre_controles_annule_bail_ou_declaration(contexte_baux, monkeypatch, operation):
    _, premier, _, event_uuid, registre_id = contexte_baux
    bail = _revendiquer(premier, event_uuid) if operation == "acquittement" else None
    verifier = baux._verifier_absence_quarantaine
    appels = 0

    def intercaler(*, database):
        nonlocal appels
        verifier(database=database)
        appels += 1
        if appels == 1:
            assert _quarantiner(registre_id) == 1

    monkeypatch.setattr(baux, "_verifier_absence_quarantaine", intercaler)
    with pytest.raises(receptions.PrototypeOutboxQuarantaine):
        if operation == "revendication":
            _revendiquer(premier, event_uuid)
        else:
            _acquitter(premier, event_uuid, bail.generation)
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 0
    assert _seul_fil(lambda: BailOutboxPrototype.objects.count()) == (0 if bail is None else 1)
    if bail is not None:
        assert _seul_fil(lambda: BailOutboxPrototype.objects.get().reception_declaree_le) is None


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["revendication", "acquittement"])
def test_quarantaine_apres_dernier_controle_reste_une_course(contexte_baux, monkeypatch, operation):
    _, premier, _, event_uuid, registre_id = contexte_baux
    bail = _revendiquer(premier, event_uuid) if operation == "acquittement" else None
    verifier = baux._verifier_absence_quarantaine
    appels = 0

    def trop_tard(*, database):
        nonlocal appels
        verifier(database=database)
        appels += 1
        if appels == 2:
            assert _quarantiner(registre_id) == 1

    monkeypatch.setattr(baux, "_verifier_absence_quarantaine", trop_tard)
    if operation == "revendication":
        assert _revendiquer(premier, event_uuid).generation
    else:
        assert _acquitter(premier, event_uuid, bail.generation) is True
    assert appels == 2


@pytest.mark.django_db
def test_expiration_pendant_lattente_du_verrou_est_verifiee_apres_lattente(contexte_baux):
    event_id, premier, _, event_uuid, _ = contexte_baux
    bail = _revendiquer(premier, event_uuid)
    verrou_pris, liberer = threading.Event(), threading.Event()
    pids = queue.Queue(maxsize=2)

    def bloquer_evenement():
        def operation():
            pids.put(("bloqueur", _pid_courant()))
            with transaction.atomic():
                SyncOutboxEvent.objects.select_for_update().get(pk=event_id)
                verrou_pris.set()
                if not liberer.wait(timeout=8):
                    raise TimeoutError("Verrou fictif non libéré.")

        return _dans_fil(operation)

    def acquitter():
        def operation():
            pids.put(("acquittement", _pid_courant()))
            try:
                baux.acquitter_bail(premier, event_uuid, bail.generation, database="default")
            except baux.BailPerime:
                return "EXPIRE"
            return "ACQUITTE"

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        bloqueur = executeur.submit(bloquer_evenement)
        try:
            assert verrou_pris.wait(timeout=8)
            acquittement = executeur.submit(acquitter)
            correspondance = dict(pids.get(timeout=8) for _ in range(2))
            assert _attendre_blocage(correspondance["acquittement"], correspondance["bloqueur"])
            assert _expirer(premier, event_uuid) == 1
        finally:
            liberer.set()
        assert bloqueur.result(timeout=15) is None
        assert acquittement.result(timeout=15) == "EXPIRE"
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 0


@pytest.mark.django_db
def test_horloge_murale_avance_reellement_pendant_lattente_du_verrou(contexte_baux, monkeypatch):
    event_id, premier, _, event_uuid, _ = contexte_baux
    bail = _revendiquer(premier, event_uuid, duree=3)
    verrou_pris, liberer = threading.Event(), threading.Event()
    pids = queue.Queue(maxsize=2)
    debut_transaction = queue.Queue(maxsize=1)
    verrouiller = baux._verrouiller_evenement

    def mesurer_puis_verrouiller(evenement, database):
        with connection.cursor() as curseur:
            curseur.execute("SELECT transaction_timestamp()")
            debut_transaction.put(curseur.fetchone()[0])
        return verrouiller(evenement, database)

    monkeypatch.setattr(baux, "_verrouiller_evenement", mesurer_puis_verrouiller)

    def bloquer():
        def operation():
            pids.put(("bloqueur", _pid_courant()))
            with transaction.atomic():
                SyncOutboxEvent.objects.select_for_update().get(pk=event_id)
                verrou_pris.set()
                if not liberer.wait(timeout=12):
                    raise TimeoutError("Verrou fictif non libéré.")

        return _dans_fil(operation)

    def acquitter():
        def operation():
            pids.put(("acquittement", _pid_courant()))
            try:
                baux.acquitter_bail(premier, event_uuid, bail.generation, database="default")
            except baux.BailPerime:
                return "EXPIRE"
            return "ACQUITTE"

        return _dans_fil(operation)

    def attendre_echeance():
        with connection.cursor() as curseur:
            # L'horloge et l'attente sont celles du serveur PostgreSQL jetable.
            curseur.execute(
                "SELECT pg_sleep(GREATEST(0, EXTRACT(EPOCH FROM (%s::timestamptz - clock_timestamp())) + 0.2))",
                [bail.expire_le],
            )

    with ThreadPoolExecutor(max_workers=2) as executeur:
        bloqueur = executeur.submit(bloquer)
        try:
            assert verrou_pris.wait(timeout=8)
            acquittement = executeur.submit(acquitter)
            correspondance = dict(pids.get(timeout=8) for _ in range(2))
            assert _attendre_blocage(correspondance["acquittement"], correspondance["bloqueur"])
            assert debut_transaction.get(timeout=8) < bail.expire_le
            _seul_fil(attendre_echeance)
        finally:
            liberer.set()
        assert bloqueur.result(timeout=15) is None
        assert acquittement.result(timeout=15) == "EXPIRE"
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 0


@pytest.mark.django_db
@pytest.mark.parametrize("meme_consommateur", [False, True])
def test_revendications_concurrentes_se_serialisent_par_evenement(contexte_baux, monkeypatch, meme_consommateur):
    _, premier, second, event_uuid, _ = contexte_baux
    creation_demarre, liberer = threading.Event(), threading.Event()
    pids = queue.Queue(maxsize=2)
    create = QuerySet.create

    def pause_premiere(queryset, **kwargs):
        if queryset.model is BailOutboxPrototype and not creation_demarre.is_set():
            creation_demarre.set()
            if not liberer.wait(timeout=8):
                raise TimeoutError("Bail fictif non libéré.")
        return create(queryset, **kwargs)

    monkeypatch.setattr(QuerySet, "create", pause_premiere)

    def revendiquer(nom, identifiant):
        def operation():
            pids.put((nom, _pid_courant()))
            try:
                return baux.revendiquer_bail(identifiant, event_uuid, database="default")
            except baux.BailDejaActif:
                return "OCCUPE"

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        premiere = executeur.submit(revendiquer, "premiere", premier)
        try:
            assert creation_demarre.wait(timeout=8)
            suivante = executeur.submit(revendiquer, "suivante", premier if meme_consommateur else second)
            correspondance = dict(pids.get(timeout=8) for _ in range(2))
            assert _attendre_blocage(correspondance["suivante"], correspondance["premiere"])
        finally:
            liberer.set()
        resultat_premier = premiere.result(timeout=15)
        resultat_suivant = suivante.result(timeout=15)
    assert isinstance(resultat_premier, baux.BailFictif)
    if meme_consommateur:
        assert resultat_suivant == "OCCUPE"
    else:
        assert isinstance(resultat_suivant, baux.BailFictif)
        assert resultat_premier.generation != resultat_suivant.generation
    assert _seul_fil(lambda: BailOutboxPrototype.objects.count()) == (1 if meme_consommateur else 2)


@pytest.mark.django_db
@pytest.mark.parametrize("premiere_voie", ["bail", "directe"])
def test_course_entre_declaration_directe_et_revendication(contexte_baux, monkeypatch, premiere_voie):
    _, premier, _, event_uuid, _ = contexte_baux
    premiere_creation, liberer = threading.Event(), threading.Event()
    pids = queue.Queue(maxsize=2)
    create = QuerySet.create
    modele_premier = BailOutboxPrototype if premiere_voie == "bail" else ReceptionOutboxPrototype

    def pause(queryset, **kwargs):
        if queryset.model is modele_premier and not premiere_creation.is_set():
            premiere_creation.set()
            if not liberer.wait(timeout=8):
                raise TimeoutError("Première opération fictive non libérée.")
        return create(queryset, **kwargs)

    monkeypatch.setattr(QuerySet, "create", pause)

    def effectuer(voie):
        def operation():
            pids.put((voie, _pid_courant()))
            try:
                if voie == "bail":
                    return baux.revendiquer_bail(premier, event_uuid, database="default")
                return receptions.declarer_reception(premier, event_uuid, database="default")
            except baux.EvenementDejaDeclare:
                return "DEJA_DECLARE"
            except receptions.PrototypeOutboxBailExistant:
                return "BAIL_EXISTANT"

        return _dans_fil(operation)

    autre_voie = "directe" if premiere_voie == "bail" else "bail"
    with ThreadPoolExecutor(max_workers=2) as executeur:
        premiere = executeur.submit(effectuer, premiere_voie)
        try:
            assert premiere_creation.wait(timeout=8)
            suivante = executeur.submit(effectuer, autre_voie)
            correspondance = dict(pids.get(timeout=8) for _ in range(2))
            assert _attendre_blocage(correspondance[autre_voie], correspondance[premiere_voie])
        finally:
            liberer.set()
        resultat_premier = premiere.result(timeout=15)
        resultat_suivant = suivante.result(timeout=15)
    if premiere_voie == "bail":
        assert isinstance(resultat_premier, baux.BailFictif)
        assert resultat_suivant == "BAIL_EXISTANT"
        assert _seul_fil(lambda: BailOutboxPrototype.objects.count()) == 1
        assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 0
    else:
        assert resultat_premier is True and resultat_suivant == "DEJA_DECLARE"
        assert _seul_fil(lambda: BailOutboxPrototype.objects.count()) == 0
        assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 1


@pytest.mark.django_db
@pytest.mark.parametrize("premiere_voie", ["bail", "suppression"])
def test_course_entre_suppression_sql_et_revendication(contexte_baux, monkeypatch, premiere_voie):
    event_id, premier, _, event_uuid, _ = contexte_baux
    premiere_operation, liberer = threading.Event(), threading.Event()
    pids = queue.Queue(maxsize=2)
    create = QuerySet.create

    def pause_creation(queryset, **kwargs):
        if queryset.model is BailOutboxPrototype and premiere_voie == "bail":
            premiere_operation.set()
            if not liberer.wait(timeout=8):
                raise TimeoutError("Revendication fictive non libérée.")
        return create(queryset, **kwargs)

    monkeypatch.setattr(QuerySet, "create", pause_creation)

    def effectuer(voie):
        def operation():
            pids.put((voie, _pid_courant()))
            if voie == "bail":
                try:
                    return baux.revendiquer_bail(premier, event_uuid, database="default")
                except receptions.DonneePrototypeInconnue:
                    return "ABSENT"
            try:
                with transaction.atomic():
                    with connection.cursor() as curseur:
                        curseur.execute("DELETE FROM injs_lmd_syncoutboxevent WHERE id = %s", [event_id])
                    if premiere_voie == "suppression":
                        premiere_operation.set()
                        if not liberer.wait(timeout=8):
                            raise TimeoutError("Suppression fictive non libérée.")
            except IntegrityError:
                return "FK_REFUSEE"
            return "SUPPRIME"

        return _dans_fil(operation)

    autre_voie = "suppression" if premiere_voie == "bail" else "bail"
    with ThreadPoolExecutor(max_workers=2) as executeur:
        premiere = executeur.submit(effectuer, premiere_voie)
        try:
            assert premiere_operation.wait(timeout=8)
            suivante = executeur.submit(effectuer, autre_voie)
            correspondance = dict(pids.get(timeout=8) for _ in range(2))
            assert _attendre_blocage(correspondance[autre_voie], correspondance[premiere_voie])
        finally:
            liberer.set()
        resultat_premier = premiere.result(timeout=15)
        resultat_suivant = suivante.result(timeout=15)
    if premiere_voie == "bail":
        assert isinstance(resultat_premier, baux.BailFictif)
        assert resultat_suivant == "FK_REFUSEE"
        assert _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=event_id).exists())
        assert _seul_fil(lambda: BailOutboxPrototype.objects.count()) == 1
    else:
        assert resultat_premier == "SUPPRIME" and resultat_suivant == "ABSENT"
        assert not _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=event_id).exists())
        assert _seul_fil(lambda: BailOutboxPrototype.objects.count()) == 0


@pytest.mark.django_db
def test_acquittements_concurrents_de_la_meme_generation_sont_idempotents(contexte_baux, monkeypatch):
    _, premier, _, event_uuid, _ = contexte_baux
    bail = _revendiquer(premier, event_uuid)
    creation_demarre, liberer = threading.Event(), threading.Event()
    pids = queue.Queue(maxsize=2)
    create = QuerySet.create

    def pause_premiere_reception(queryset, **kwargs):
        if queryset.model is ReceptionOutboxPrototype:
            creation_demarre.set()
            if not liberer.wait(timeout=8):
                raise TimeoutError("Réception fictive non libérée.")
        return create(queryset, **kwargs)

    monkeypatch.setattr(QuerySet, "create", pause_premiere_reception)

    def acquitter(nom):
        def operation():
            pids.put((nom, _pid_courant()))
            return baux.acquitter_bail(premier, event_uuid, bail.generation, database="default")

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        premiere = executeur.submit(acquitter, "premiere")
        try:
            assert creation_demarre.wait(timeout=8)
            suivante = executeur.submit(acquitter, "suivante")
            correspondance = dict(pids.get(timeout=8) for _ in range(2))
            assert _attendre_blocage(correspondance["suivante"], correspondance["premiere"])
        finally:
            liberer.set()
        assert premiere.result(timeout=15) is True
        assert suivante.result(timeout=15) is False
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 1


@pytest.mark.django_db
def test_ancien_acquittement_attend_le_renouvellement_puis_est_refuse(contexte_baux, monkeypatch):
    _, premier, _, event_uuid, _ = contexte_baux
    ancien = _revendiquer(premier, event_uuid)
    assert _expirer(premier, event_uuid) == 1
    renouvellement_demarre, liberer = threading.Event(), threading.Event()
    pids = queue.Queue(maxsize=2)
    save = BailOutboxPrototype.save

    def pause_renouvellement(instance, *args, **kwargs):
        if instance.generation == ancien.generation.numero + 1:
            renouvellement_demarre.set()
            if not liberer.wait(timeout=8):
                raise TimeoutError("Renouvellement fictif non libéré.")
        return save(instance, *args, **kwargs)

    monkeypatch.setattr(BailOutboxPrototype, "save", pause_renouvellement)

    def renouveler():
        def operation():
            pids.put(("renouvellement", _pid_courant()))
            return baux.revendiquer_bail(premier, event_uuid, database="default")

        return _dans_fil(operation)

    def acquitter_ancien():
        def operation():
            pids.put(("ancien", _pid_courant()))
            try:
                baux.acquitter_bail(premier, event_uuid, ancien.generation, database="default")
            except baux.BailPerime:
                return "PERIME"
            return "ACQUITTE"

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        renouvellement = executeur.submit(renouveler)
        try:
            assert renouvellement_demarre.wait(timeout=8)
            acquittement = executeur.submit(acquitter_ancien)
            correspondance = dict(pids.get(timeout=8) for _ in range(2))
            assert _attendre_blocage(correspondance["ancien"], correspondance["renouvellement"])
        finally:
            liberer.set()
        nouveau = renouvellement.result(timeout=15)
        assert acquittement.result(timeout=15) == "PERIME"
    assert nouveau.generation.numero == ancien.generation.numero + 1
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 0
    assert _acquitter(premier, event_uuid, nouveau.generation)


@pytest.mark.django_db
def test_validation_avant_echeance_ne_prouve_pas_un_commit_avant_echeance(contexte_baux, monkeypatch):
    _, premier, _, event_uuid, _ = contexte_baux
    horloge = [timezone.now()]
    monkeypatch.setattr(baux, "_heure_serveur", lambda _connexion: horloge[0])
    bail = _revendiquer(premier, event_uuid, duree=1)
    verifier = baux._verifier_absence_quarantaine
    appels = 0

    def avancer_apres_verification(*, database):
        nonlocal appels
        verifier(database=database)
        appels += 1
        if appels == 2:
            horloge[0] = bail.expire_le + timedelta(seconds=1)

    monkeypatch.setattr(baux, "_verifier_absence_quarantaine", avancer_apres_verification)
    assert _acquitter(premier, event_uuid, bail.generation)
    assert appels == 2 and horloge[0] > bail.expire_le
    # Horloge simulée : caractérise le contrôle, pas une preuve de timing réel.


@pytest.mark.django_db
def test_la_base_refuse_un_compteur_de_generation_nul(contexte_baux):
    _, premier, _, event_uuid, _ = contexte_baux
    _revendiquer(premier, event_uuid)

    def operation():
        with pytest.raises(IntegrityError), transaction.atomic():
            BailOutboxPrototype.objects.filter(evenement_id=event_uuid).update(generation=0)

    _seul_fil(operation)
    assert _seul_fil(lambda: BailOutboxPrototype.objects.get().generation) == 1


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_migration_baux_preserve_legacy_mais_rollback_perd_les_baux(formation, settings):
    from django.db.migrations.executor import MigrationExecutor

    settings.SYGET_OUTBOX_PROTOTYPE_TEST = False
    registre = SeancePublicationRegistry.objects.create(formation=formation)
    evenement = SyncOutboxEvent.objects.create(
        registre=registre,
        event_type="SEANCE_PUBLIEE",
        idempotency_key="migration-bail-fictif",
        payload={"fictif": True},
    )
    sans_trace = SyncOutboxEvent.objects.create(
        registre=registre, event_type="SEANCE_PUBLIEE", idempotency_key="migration-bail-sans-trace", payload={}
    )
    consommateur = ConsommateurOutboxPrototype.objects.create(nom="consommateur-bail-fictif")
    reception = ReceptionOutboxPrototype.objects.create(consommateur=consommateur, evenement=evenement)
    avant = SyncOutboxEvent.objects.filter(pk=evenement.pk).values().get()
    cible_ancienne = [("injs_lmd", "0007_proteger_receptions_prototype")]
    cible_nouvelle = [("injs_lmd", "0008_baux_outbox_prototype")]
    try:
        MigrationExecutor(connection).migrate(cible_ancienne)
        assert SyncOutboxEvent.objects.filter(pk=evenement.pk).values().get() == avant
        assert ReceptionOutboxPrototype.objects.filter(pk=reception.pk).exists()
        # Nouveau code avant migration : le collecteur ORM cherche la table absente,
        # même si la fonctionnalité est désactivée. La suppression est annulée.
        with pytest.raises(DatabaseError) as erreur, transaction.atomic():
            SyncOutboxEvent.objects.filter(pk=sans_trace.pk).delete()
        # Depuis `injs_lmd.0010`, deux tables de socle peuvent manquer après un retour
        # arrière : le collecteur ORM en consulte une avant l'autre selon son ordre de
        # parcours. La propriété testée est le refus de supprimer sans trace, pas le nom de
        # la première table absente rencontrée.
        tables_absentes = {BailOutboxPrototype._meta.db_table, OutboxLivraison._meta.db_table}
        assert any(table in str(erreur.value) for table in tables_absentes), str(erreur.value)
        assert SyncOutboxEvent.objects.filter(pk=sans_trace.pk).exists()
        MigrationExecutor(connection).migrate(cible_nouvelle)
        # Depuis `injs_lmd.0010`, le code courant attend aussi les tables du socle de
        # reprise : revenir à `0008` ne suffit plus pour utiliser l'ORM. On remonte donc au
        # dernier nœud avant de vérifier que la suppression redevient possible.
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        assert not BailOutboxPrototype.objects.exists()
        assert SyncOutboxEvent.objects.filter(pk=sans_trace.pk).delete()[0] == 1
        BailOutboxPrototype.objects.create(
            consommateur=consommateur, evenement=evenement, expire_le=timezone.now() + timedelta(seconds=60)
        )
        MigrationExecutor(connection).migrate(cible_ancienne)
        assert SyncOutboxEvent.objects.filter(pk=evenement.pk).values().get() == avant
        assert ReceptionOutboxPrototype.objects.filter(pk=reception.pk).exists()
        MigrationExecutor(connection).migrate(cible_nouvelle)
        assert not BailOutboxPrototype.objects.exists()
        assert SyncOutboxEvent.objects.filter(pk=evenement.pk).values().get() == avant
        assert ReceptionOutboxPrototype.objects.filter(pk=reception.pk).exists()
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
