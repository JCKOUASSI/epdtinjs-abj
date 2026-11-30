"""Comparaison fictive d'ordres de sélection, sans API ni modification du service.

La politique alternative n'existe que dans ce fichier de test : elle ne doit
pas être raccordée ni considérée comme une solution d'équité ou de livraison.
"""

from __future__ import annotations

import queue
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from django.db import DatabaseError, transaction
from django.db.models import Exists, OuterRef, Q, QuerySet
from django.db.models.functions import Now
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
from tests.injs_lmd.test_prototype_receptions_outbox import _declarer
from tests.injs_lmd.test_prototype_receptions_outbox import contexte as contexte
from tests.injs_lmd.test_prototype_selection_outbox import _ajouter, _suivant


def _choisir_dabord_sans_bail(consommateur, *, database):
    """Hypothèse de test : sans bail d'abord, puis les baux, avec ID comme départage.

    Recopie délibérément le filtre du prototype pour comparer l'ordre seulement.
    Aucun curseur ou état d'ordonnancement durable n'est introduit. Ce code n'est
    ni un service applicatif, ni une politique validée.
    """
    declarations = ReceptionOutboxPrototype.objects.using(database).filter(
        consommateur_id=consommateur.pk, evenement_id=OuterRef("event_uuid")
    )
    baux_du_consommateur = BailOutboxPrototype.objects.using(database).filter(
        consommateur_id=consommateur.pk, evenement_id=OuterRef("event_uuid")
    )
    baux_ouverts = baux_du_consommateur.filter(reception_declaree_le__isnull=True)
    baux_actifs = baux_ouverts.filter(expire_le__gt=Now())
    return (
        SyncOutboxEvent.objects.using(database)
        .alias(
            deja_recu=Exists(declarations),
            bail_ouvert=Exists(baux_ouverts),
            bail_actif=Exists(baux_actifs),
            possede_bail=Exists(baux_du_consommateur),
        )
        .filter(Q(deja_recu=False, bail_actif=False) | Q(deja_recu=True, bail_ouvert=True))
        .select_for_update(skip_locked=True, of=("self",))
        .order_by("possede_bail", "pk")
        .values_list("pk", "event_uuid")
        .first()
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("etat", "selectionne"),
    [
        ("jamais_revendique", True),
        ("actif", False),
        ("expire", True),
        ("reception_directe", False),
        ("bail_acquitte", False),
        ("reception_et_bail_ouvert", True),
        ("bail_clos_sans_reception", True),
        ("compteur_sature", True),
    ],
)
def test_filtre_hypothetique_compare_au_prototype_pour_un_seul_evenement(contexte_baux, etat, selectionne):
    event_id, premier, _, event_uuid, _ = contexte_baux
    if etat == "reception_directe":
        assert _declarer(premier, event_uuid)
    elif etat != "jamais_revendique":
        bail = _revendiquer(premier, event_uuid)
        if etat == "bail_acquitte":
            assert _acquitter(premier, event_uuid, bail.generation)
        elif etat in ("expire", "compteur_sature"):
            assert _expirer(premier, event_uuid) == 1
        if etat == "compteur_sature":
            _seul_fil(lambda: BailOutboxPrototype.objects.filter(evenement_id=event_uuid).update(generation=2**63 - 1))
        elif etat == "bail_clos_sans_reception":
            _seul_fil(
                lambda: BailOutboxPrototype.objects.filter(evenement_id=event_uuid).update(
                    reception_declaree_le=timezone.now()
                )
            )
        elif etat == "reception_et_bail_ouvert":

            def ajouter_reception():
                bail_courant = BailOutboxPrototype.objects.get(evenement_id=event_uuid)
                ReceptionOutboxPrototype.objects.create(consommateur=bail_courant.consommateur, evenement_id=event_uuid)

            _seul_fil(ajouter_reception)

    def comparer():
        consommateur = ConsommateurOutboxPrototype.objects.get(identifiant=premier)
        with transaction.atomic():
            original = baux._choisir_sous_verrou(consommateur, database="default")
            alternatif = _choisir_dabord_sans_bail(consommateur, database="default")
        return original, alternatif

    attendu = (event_id, event_uuid) if selectionne else None
    assert _seul_fil(comparer) == (attendu, attendu)


@pytest.mark.django_db
def test_priorite_aux_evenements_sans_bail_change_le_cas_de_famine(contexte_baux, monkeypatch):
    event_id, premier, second, event_uuid, registre_id = contexte_baux
    suivant = _ajouter(registre_id)[0]
    assert _suivant(premier).evenement_id == event_id
    assert _suivant(second).evenement_id == event_id
    assert _expirer(premier, event_uuid) == _expirer(second, event_uuid) == 1

    # La politique livrée dans le prototype choisit à nouveau le petit ID.
    resultat_par_id = _suivant(premier)
    assert resultat_par_id.evenement_id == event_id and resultat_par_id.bail.generation.numero == 2

    # Même état pour l'autre consommateur, mais ordre hypothétique de test.
    monkeypatch.setattr(baux, "_choisir_sous_verrou", _choisir_dabord_sans_bail)
    resultat_hypothetique = _suivant(second)
    assert (resultat_hypothetique.evenement_id, resultat_hypothetique.evenement_uuid) == (
        suivant.pk,
        suivant.event_uuid,
    )
    assert resultat_hypothetique.bail.generation.numero == 1
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 0


@pytest.mark.django_db
def test_nouveaux_evenements_repetes_peuvent_affamer_une_reprise(contexte_baux, monkeypatch):
    event_id, premier, _, event_uuid, registre_id = contexte_baux
    monkeypatch.setattr(baux, "_choisir_sous_verrou", _choisir_dabord_sans_bail)
    assert _suivant(premier).evenement_id == event_id
    assert _expirer(premier, event_uuid) == 1

    # Ces arrivées finies représentent un motif qui peut se répéter sans borne.
    for _ in range(4):
        nouvel_evenement = _ajouter(registre_id)[0]
        resultat = _suivant(premier)
        assert resultat.evenement_uuid == nouvel_evenement.event_uuid
        assert _acquitter(premier, resultat.evenement_uuid, resultat.bail.generation)
        assert _seul_fil(lambda: BailOutboxPrototype.objects.get(evenement_id=event_uuid).generation) == 1
        assert not _seul_fil(lambda: ReceptionOutboxPrototype.objects.filter(evenement_id=event_uuid).exists())

    # Quand les arrivées s'arrêtent, la reprise est de nouveau choisie ici.
    reprise = _suivant(premier)
    assert reprise.evenement_id == event_id and reprise.bail.generation.numero == 2


@pytest.mark.django_db
def test_premiere_reprise_expiree_peut_affamer_les_autres_reprises(contexte_baux, monkeypatch):
    event_id, premier, _, event_uuid, registre_id = contexte_baux
    autre = _ajouter(registre_id)[0]
    for identifiant in (event_uuid, autre.event_uuid):
        _revendiquer(premier, identifiant)
        assert _expirer(premier, identifiant) == 1
    monkeypatch.setattr(baux, "_choisir_sous_verrou", _choisir_dabord_sans_bail)

    # Dans la même classe, l'ID le plus petit reste prioritaire à chaque appel.
    for numero in (2, 3, 4):
        resultat = _suivant(premier)
        assert resultat.evenement_id == event_id and resultat.bail.generation.numero == numero
        if numero < 4:
            assert _expirer(premier, event_uuid) == 1
        assert _seul_fil(lambda: BailOutboxPrototype.objects.get(evenement_id=autre.event_uuid).generation) == 1
    # Laisser le premier bail actif permet de sélectionner le second dans ce cas.
    assert _suivant(premier).evenement_uuid == autre.event_uuid


@pytest.mark.django_db
@pytest.mark.parametrize("incoherence", ["reception_et_bail_ouvert", "bail_clos_sans_reception", "compteur_sature"])
def test_priorite_sans_bail_peut_differer_une_anomalie_puis_se_bloquer(contexte_baux, monkeypatch, incoherence):
    _, premier, _, event_uuid, registre_id = contexte_baux
    _revendiquer(premier, event_uuid)

    def creer_anomalie():
        bail = BailOutboxPrototype.objects.get(evenement_id=event_uuid)
        if incoherence == "reception_et_bail_ouvert":
            ReceptionOutboxPrototype.objects.create(consommateur=bail.consommateur, evenement_id=event_uuid)
        elif incoherence == "bail_clos_sans_reception":
            BailOutboxPrototype.objects.filter(pk=bail.pk).update(reception_declaree_le=timezone.now())
        else:
            BailOutboxPrototype.objects.filter(pk=bail.pk).update(
                generation=2**63 - 1, expire_le=timezone.now() - timedelta(seconds=10)
            )

    _seul_fil(creer_anomalie)
    suivant, autre_reprise = _ajouter(registre_id, 2)
    _revendiquer(premier, autre_reprise.event_uuid)
    assert _expirer(premier, autre_reprise.event_uuid) == 1
    monkeypatch.setattr(baux, "_choisir_sous_verrou", _choisir_dabord_sans_bail)
    # Ce contournement d'une anomalie est une limite de l'hypothèse, pas une
    # décision d'autoriser l'application d'un événement suivant en production.
    resultat = _suivant(premier)
    assert resultat.evenement_uuid == suivant.event_uuid
    assert _acquitter(premier, suivant.event_uuid, resultat.bail.generation)
    for _ in range(2):
        with pytest.raises(baux.EtatBailIncoherent):
            _suivant(premier)
    assert _seul_fil(lambda: BailOutboxPrototype.objects.filter(evenement_id=event_uuid).count()) == 1
    assert _seul_fil(lambda: BailOutboxPrototype.objects.get(evenement_id=autre_reprise.event_uuid).generation) == 1


@pytest.mark.django_db
def test_priorite_des_baux_est_propre_a_chaque_consommateur(contexte_baux, monkeypatch):
    event_id, premier, second, event_uuid, registre_id = contexte_baux
    autre = _ajouter(registre_id)[0]
    _revendiquer(premier, event_uuid)
    assert _expirer(premier, event_uuid) == 1
    _revendiquer(second, autre.event_uuid)  # actif pour le second seulement
    monkeypatch.setattr(baux, "_choisir_sous_verrou", _choisir_dabord_sans_bail)
    assert _suivant(premier).evenement_uuid == autre.event_uuid
    assert _suivant(second).evenement_id == event_id


@pytest.mark.django_db
def test_un_precontrole_local_non_verrouille_peut_manquer_une_anomalie(contexte_baux, monkeypatch):
    _, premier, _, event_uuid, registre_id = contexte_baux
    _revendiquer(premier, event_uuid)
    suivant = _ajouter(registre_id)[0]

    def selection_apres_precontrole_cible(consommateur, *, database):
        # Précontrôle fictif limité à un couple ; aucun verrou partagé n'interdit
        # à une autre transaction de créer une anomalie après cette lecture.
        if (
            ReceptionOutboxPrototype.objects.using(database)
            .filter(consommateur_id=consommateur.pk, evenement_id=event_uuid)
            .exists()
        ):
            raise baux.EtatBailIncoherent("Anomalie détectée par le contrôle fictif.")
        _seul_fil(
            lambda: ReceptionOutboxPrototype.objects.create(consommateur_id=consommateur.pk, evenement_id=event_uuid)
        )
        return _choisir_dabord_sans_bail(consommateur, database=database)

    monkeypatch.setattr(baux, "_choisir_sous_verrou", selection_apres_precontrole_cible)
    resultat = _suivant(premier)
    assert resultat.evenement_uuid == suivant.event_uuid  # anomalie non vue après le précontrôle
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.filter(evenement_id=event_uuid).exists())
    with pytest.raises(baux.EtatBailIncoherent, match="contrôle fictif"):
        _suivant(premier)


@pytest.mark.django_db
def test_quarantaine_globale_refuse_avant_la_selection_hypothetique(contexte_baux, monkeypatch):
    _, premier, _, _, registre_id = contexte_baux
    appelle = False

    def choisir(consommateur, *, database):
        nonlocal appelle
        appelle = True
        return _choisir_dabord_sans_bail(consommateur, database=database)

    monkeypatch.setattr(baux, "_choisir_sous_verrou", choisir)
    assert _quarantiner(registre_id) == 1
    with pytest.raises(receptions.PrototypeOutboxQuarantaine):
        _suivant(premier)
    assert appelle is False
    assert _seul_fil(lambda: BailOutboxPrototype.objects.count()) == 0


@pytest.mark.django_db
def test_priorite_hypothetique_saute_un_verrou_puis_revoit_la_ligne(contexte_baux, monkeypatch):
    event_id, premier, _, event_uuid, registre_id = contexte_baux
    autre = _ajouter(registre_id)[0]
    monkeypatch.setattr(baux, "_choisir_sous_verrou", _choisir_dabord_sans_bail)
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
            assert selection.result(timeout=8).evenement_uuid == autre.event_uuid
        finally:
            liberer.set()
        assert bloqueur.result(timeout=15) is None
    assert _suivant(premier).evenement_uuid == event_uuid


@pytest.mark.django_db
def test_deux_selections_hypothetiques_concurrentes_revendiquent_deux_lignes(contexte_baux, monkeypatch):
    _, premier, _, event_uuid, registre_id = contexte_baux
    autre = _ajouter(registre_id)[0]
    monkeypatch.setattr(baux, "_choisir_sous_verrou", _choisir_dabord_sans_bail)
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


@pytest.mark.django_db
def test_ordre_hypothetique_ne_supprime_pas_linterblocage_hors_protocole(contexte_baux, monkeypatch):
    _, premier, _, event_uuid, _ = contexte_baux
    consommateur_id = _seul_fil(lambda: ConsommateurOutboxPrototype.objects.get(identifiant=premier).pk)
    monkeypatch.setattr(baux, "_choisir_sous_verrou", _choisir_dabord_sans_bail)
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

    def inserer_sans_verrou_evenement():
        def operation():
            pids.put(("direct", _pid_courant()))
            try:
                with transaction.atomic():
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
            direct = executeur.submit(inserer_sans_verrou_evenement)
            correspondance = dict(pids.get(timeout=8) for _ in range(2))
            # La FK différée de l'insertion directe attend l'événement verrouillé.
            assert _attendre_blocage(correspondance["direct"], correspondance["selection"])
        finally:
            liberer.set()
        resultat = selection.result(timeout=15)
        resultat_direct = direct.result(timeout=15)
    # La sélection attend l'unicité : PostgreSQL annule l'une des transactions.
    assert (resultat == "40P01" and resultat_direct == "INSERE") or (
        isinstance(resultat, baux.RevendicationFictive) and resultat_direct == "40P01"
    )
    assert _seul_fil(lambda: BailOutboxPrototype.objects.filter(evenement_id=event_uuid).count()) == 1
    assert _seul_fil(lambda: ReceptionOutboxPrototype.objects.count()) == 0


@pytest.mark.django_db
def test_recontrole_dun_bail_devenu_actif_peut_retourner_none_malgre_un_autre_candidat(contexte_baux, monkeypatch):
    _, premier, _, event_uuid, registre_id = contexte_baux
    autre = _ajouter(registre_id)[0]
    for identifiant in (event_uuid, autre.event_uuid):
        _revendiquer(premier, identifiant)
        assert _expirer(premier, identifiant) == 1
    monkeypatch.setattr(baux, "_choisir_sous_verrou", _choisir_dabord_sans_bail)
    bail_verrouille, liberer = threading.Event(), threading.Event()
    pids = queue.Queue(maxsize=2)

    def modifier_sans_verrou_evenement():
        def operation():
            pids.put(("modification", _pid_courant()))
            with transaction.atomic():
                bail = BailOutboxPrototype.objects.select_for_update().get(evenement_id=event_uuid)
                bail.expire_le = timezone.now() + timedelta(minutes=2)
                bail.save(update_fields=["expire_le"])
                bail_verrouille.set()
                if not liberer.wait(timeout=20):
                    raise TimeoutError("Modification fictive non libérée.")

        return _dans_fil(operation)

    def selectionner():
        def operation():
            pids.put(("selection", _pid_courant()))
            return baux.revendiquer_prochain(premier, database="default")

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        modification = executeur.submit(modifier_sans_verrou_evenement)
        try:
            assert bail_verrouille.wait(timeout=8)
            selection = executeur.submit(selectionner)
            correspondance = dict(pids.get(timeout=8) for _ in range(2))
            assert _attendre_blocage(correspondance["selection"], correspondance["modification"])
        finally:
            liberer.set()
        assert modification.result(timeout=15) is None
        assert selection.result(timeout=15) is None
    assert _suivant(premier).evenement_uuid == autre.event_uuid


@pytest.mark.django_db
def test_priorite_hypothetique_peut_retrouver_un_petit_id_commis_tard(contexte_baux, monkeypatch):
    _, premier, _, initial_uuid, registre_id = contexte_baux
    assert _declarer(premier, initial_uuid)
    monkeypatch.setattr(baux, "_choisir_sous_verrou", _choisir_dabord_sans_bail)
    lent_pret, liberer = threading.Event(), threading.Event()
    identifiants = queue.Queue(maxsize=1)

    def lent():
        def operation():
            with transaction.atomic():
                event = SyncOutboxEvent.objects.create(
                    registre_id=registre_id,
                    event_type="SEANCE_MODIFIEE",
                    idempotency_key="ordre-fictif-lent-" + uuid.uuid4().hex,
                )
                identifiants.put((event.pk, event.event_uuid))
                lent_pret.set()
                if not liberer.wait(timeout=20):
                    raise TimeoutError("Transaction fictive non libérée.")

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=1) as executeur:
        avenir = executeur.submit(lent)
        try:
            assert lent_pret.wait(timeout=8)
            lent_id, lent_uuid = identifiants.get(timeout=8)
            rapide = _ajouter(registre_id)[0]
            assert lent_id < rapide.pk
            resultat = _suivant(premier)
            assert resultat.evenement_uuid == rapide.event_uuid
            assert _acquitter(premier, rapide.event_uuid, resultat.bail.generation)
        finally:
            liberer.set()
        assert avenir.result(timeout=15) is None
    tardif = _suivant(premier)
    assert (tardif.evenement_id, tardif.evenement_uuid) == (lent_id, lent_uuid)
