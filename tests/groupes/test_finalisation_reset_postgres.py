"""Finalisation du reset : entrelacements ciblés sur PostgreSQL jetable.

Ces essais utilisent des connexions indépendantes et des données fictives. Ils
vérifient les commits, pas seulement le retour de l'instruction INSERT/UPDATE :
les clés étrangères Django peuvent être différées jusqu'à la fin de transaction.
"""

from __future__ import annotations

import queue
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import OperationalError, connection, transaction
from django.db.models.signals import post_delete

from apps.formations.models import Formation, FormationModule, Inscription
from apps.groupes.models import ConfigGroupe, Groupe, GroupeAuditeur
from apps.groupes.services import RegenerationAutomatiqueRefusee
from apps.groupes.view_helpers import make_groupe_service
from apps.injs_lmd.models import SeancePublicationRegistry
from apps.seances.models import PlanningRun
from apps.seances.services import PlanningService
from tests.groupes.test_concurrence_reset_postgres import (
    _reset_suspendu_apres_lecture,
)
from tests.groupes.test_concurrence_reset_postgres import reset_commis as reset_commis
from tests.injs_lmd.test_concurrence_interop_postgres import _attendre_blocage, _dans_fil, _seul_fil


def _lecture_finale_des_membres(sql):
    return (
        'select "groupes_groupeauditeur"."auditeur_id"' in sql
        and 'from "groupes_groupeauditeur"' in sql
        and 'join "groupes_groupe"' in sql
        and "for update" not in sql
    )


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["creer", "transferer"])
@pytest.mark.parametrize("contraintes", ["differees", "immediates"])
def test_creation_ou_transfert_apres_lecture_attend_la_fin_du_reset(reset_commis, operation, contraintes):
    """Une création ultérieure peut réussir, mais pas être commise avant le reset."""
    ids = reset_commis
    lecture, continuer = threading.Event(), threading.Event()
    tentative, instruction_terminee, commit_termine = threading.Event(), threading.Event(), threading.Event()
    pid_reset, pid_ecriture = queue.Queue(), queue.Queue()

    def ecrire():
        def operation_en_transaction():
            connection.ensure_connection()
            pid_ecriture.put(connection.connection.get_backend_pid())
            with transaction.atomic():
                if contraintes == "immediates":
                    with connection.cursor() as curseur:
                        curseur.execute("SET CONSTRAINTS ALL IMMEDIATE")
                tentative.set()
                if operation == "creer":
                    groupe_id = Groupe.objects.create(formation_id=ids["formation"], nom="TARDIF-FICTIF").pk
                else:
                    groupe_id = ids["autre_groupe"]
                    assert Groupe.objects.filter(pk=groupe_id).update(formation_id=ids["formation"]) == 1
                instruction_terminee.set()
            commit_termine.set()
            return groupe_id

        return _dans_fil(operation_en_transaction)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        reset = executeur.submit(
            _reset_suspendu_apres_lecture,
            ids["formation"],
            _lecture_finale_des_membres,
            lecture,
            continuer,
            pid_reset,
        )
        try:
            assert lecture.wait(timeout=8)
            bloqueur = pid_reset.get(timeout=8)
            ecriture = executeur.submit(ecrire)
            bloque = pid_ecriture.get(timeout=8)
            assert tentative.wait(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "La validation de la clé n'attend pas le reset."
            if contraintes == "differees":
                assert instruction_terminee.wait(timeout=2), "La contrainte aurait dû rester différée."
            else:
                assert not instruction_terminee.is_set(), "La contrainte immédiate aurait dû bloquer l'instruction."
            assert not commit_termine.is_set()
            assert Groupe.objects.filter(pk=ids["groupe"]).exists()  # suppression encore non commise
            if operation == "transferer":
                assert Groupe.objects.get(pk=ids["autre_groupe"]).formation_id == ids["autre"]
            else:
                assert not Groupe.objects.filter(formation_id=ids["formation"], nom="TARDIF-FICTIF").exists()
        finally:
            continuer.set()
        assert reset.result(timeout=30) == 1
        groupe_id = ecriture.result(timeout=30)

    assert commit_termine.is_set()
    assert not Groupe.objects.filter(pk=ids["groupe"]).exists()
    assert Groupe.objects.filter(pk=groupe_id, formation_id=ids["formation"]).exists()
    assert Groupe.objects.filter(formation_id=ids["formation"]).count() == 2
    assert GroupeAuditeur.objects.filter(groupe__formation_id=ids["formation"], auditeur_id=ids["premier"]).exists()


@pytest.mark.django_db
def test_transfert_sortant_apres_verrou_du_groupe_attend_sans_perdre_une_ecriture_commise(reset_commis):
    ids = reset_commis
    lecture, continuer = threading.Event(), threading.Event()
    pid_reset, pid_transfert = queue.Queue(), queue.Queue()

    def transferer():
        def operation():
            connection.ensure_connection()
            pid_transfert.put(connection.connection.get_backend_pid())
            return Groupe.objects.filter(pk=ids["groupe"]).update(formation_id=ids["autre"])

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        reset = executeur.submit(
            _reset_suspendu_apres_lecture,
            ids["formation"],
            lambda sql: 'from "groupes_groupeauditeur"' in sql and "for update" in sql,
            lecture,
            continuer,
            pid_reset,
        )
        try:
            assert lecture.wait(timeout=8)
            bloqueur = pid_reset.get(timeout=8)
            transfert = executeur.submit(transferer)
            bloque = pid_transfert.get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "Le transfert n'attend pas le groupe verrouillé."
        finally:
            continuer.set()
        assert reset.result(timeout=30) == 1
        assert transfert.result(timeout=30) == 0  # la ligne visée a été supprimée avant l'update

    assert not Groupe.objects.filter(pk=ids["groupe"]).exists()
    assert GroupeAuditeur.objects.filter(groupe__formation_id=ids["formation"], auditeur_id=ids["premier"]).exists()


@pytest.mark.django_db
def test_transfert_sortant_commis_avant_verrou_est_relu_et_reset_refuse(reset_commis):
    ids = reset_commis
    pret, liberer = threading.Event(), threading.Event()
    pid_transfert, pid_reset = queue.Queue(), queue.Queue()

    def transferer():
        def operation():
            connection.ensure_connection()
            pid_transfert.put(connection.connection.get_backend_pid())
            with transaction.atomic():
                assert Groupe.objects.filter(pk=ids["groupe"]).update(formation_id=ids["autre"]) == 1
                pret.set()
                if not liberer.wait(timeout=8):
                    raise TimeoutError("Le transfert n'a pas été libéré.")

        return _dans_fil(operation)

    def regenerer():
        def operation():
            connection.ensure_connection()
            pid_reset.put(connection.connection.get_backend_pid())
            return make_groupe_service().generer_automatiquement_par_grade(ids["formation"], reset=True)

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        transfert = executeur.submit(transferer)
        try:
            assert pret.wait(timeout=8)
            bloqueur = pid_transfert.get(timeout=8)
            reset = executeur.submit(regenerer)
            bloque = pid_reset.get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "Le reset n'attend pas le groupe déplacé."
        finally:
            liberer.set()
        transfert.result(timeout=30)
        with pytest.raises(RegenerationAutomatiqueRefusee, match="groupes ont changé"):
            reset.result(timeout=30)

    assert Groupe.objects.filter(pk=ids["groupe"], formation_id=ids["autre"]).exists()
    assert GroupeAuditeur.objects.filter(pk=ids["membre"], groupe_id=ids["groupe"]).exists()
    assert not PlanningRun.objects.filter(formation_id=ids["formation"]).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("commettre", [True, False])
def test_verrou_reste_jusqu_a_fin_transaction_exterieure(reset_commis, commettre):
    ids = reset_commis
    service_termine, liberer = threading.Event(), threading.Event()
    callback = threading.Event()
    pid_reset, pid_ajout = queue.Queue(), queue.Queue()

    def reset_exterieur():
        def operation():
            connection.ensure_connection()
            pid_reset.put(connection.connection.get_backend_pid())
            with transaction.atomic():
                transaction.on_commit(callback.set)
                nb = make_groupe_service().generer_automatiquement_par_grade(ids["formation"], reset=True)
                service_termine.set()
                if not liberer.wait(timeout=12):
                    raise TimeoutError("La transaction extérieure n'a pas été libérée.")
                if not commettre:
                    transaction.set_rollback(True)
            return nb

        return _dans_fil(operation)

    def ajouter():
        def operation():
            connection.ensure_connection()
            pid_ajout.put(connection.connection.get_backend_pid())
            return Groupe.objects.create(formation_id=ids["formation"], nom="APRES-SAVEPOINT-FICTIF").pk

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        reset = executeur.submit(reset_exterieur)
        try:
            assert service_termine.wait(timeout=8)
            bloqueur = pid_reset.get(timeout=8)
            ajout = executeur.submit(ajouter)
            bloque = pid_ajout.get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "Le verrou a été relâché avant la transaction extérieure."
            assert not callback.is_set()
        finally:
            liberer.set()
        assert reset.result(timeout=30) == 1
        groupe_id = ajout.result(timeout=30)

    assert callback.is_set() is commettre
    assert Groupe.objects.filter(pk=groupe_id, formation_id=ids["formation"]).exists()
    assert Groupe.objects.filter(pk=ids["groupe"]).exists() is (not commettre)
    assert Groupe.objects.filter(formation_id=ids["formation"]).count() == 2
    if not commettre:
        assert not SeancePublicationRegistry.objects.filter(formation_id=ids["formation"]).exists()
        assert not PlanningRun.objects.filter(formation_id=ids["formation"]).exists()


def _ajouter_avec_cle_partagee(ids, nature, pret, liberer):
    """Garder un KEY SHARE sur la formation après validation immédiate de la FK."""

    def operation():
        with transaction.atomic():
            if nature == "groupe":
                reference_id = Groupe.objects.create(formation_id=ids["formation"], nom="EN-COURS-FICTIF").pk
            elif nature == "transfert":
                reference_id = ids["autre_groupe"]
                assert Groupe.objects.filter(pk=reference_id).update(formation_id=ids["formation"]) == 1
            else:
                fm_id = FormationModule.objects.filter(formation_id=ids["formation"]).values_list("pk", flat=True).get()
                reference_id = Inscription.objects.create(
                    formation_id=ids["formation"], formation_module_id=fm_id, auditeur_id=ids["tardif"]
                ).pk
            with connection.cursor() as curseur:
                curseur.execute("SET CONSTRAINTS ALL IMMEDIATE")
            pret.set()
            if not liberer.wait(timeout=20):
                raise TimeoutError("L'écriture concurrente n'a pas été libérée.")
        return reference_id

    return _dans_fil(operation)


@pytest.mark.django_db
@pytest.mark.parametrize("nature", ["groupe", "transfert", "inscription"])
def test_cle_partagee_existante_refuse_sans_attendre_et_preserve_les_ecritures(reset_commis, nature):
    ids = reset_commis
    pret, liberer = threading.Event(), threading.Event()
    with ThreadPoolExecutor(max_workers=2) as executeur:
        ajout = executeur.submit(_ajouter_avec_cle_partagee, ids, nature, pret, liberer)
        try:
            assert pret.wait(timeout=8)
            reset = executeur.submit(
                _dans_fil, lambda: make_groupe_service().generer_automatiquement_par_grade(ids["formation"], reset=True)
            )
            with pytest.raises(RegenerationAutomatiqueRefusee, match="formation.*modification") as erreur:
                reset.result(timeout=12)
            assert isinstance(erreur.value.__cause__, OperationalError)
            cause = erreur.value.__cause__.__cause__
            assert getattr(cause, "sqlstate", None) == "55P03" or getattr(cause, "pgcode", None) == "55P03"
            assert not ajout.done()
        finally:
            liberer.set()
        reference_id = ajout.result(timeout=30)

    assert Groupe.objects.filter(pk=ids["groupe"]).exists()
    assert GroupeAuditeur.objects.filter(pk=ids["membre"], groupe_id=ids["groupe"]).exists()
    assert not PlanningRun.objects.filter(formation_id=ids["formation"]).exists()
    if nature in {"groupe", "transfert"}:
        assert Groupe.objects.filter(pk=reference_id, formation_id=ids["formation"]).exists()
    else:
        assert Inscription.objects.filter(pk=reference_id, formation_id=ids["formation"]).exists()


@pytest.mark.django_db
def test_conflit_de_finalisation_annule_le_savepoint_pas_la_transaction_exterieure(reset_commis):
    ids = reset_commis
    pret, liberer = threading.Event(), threading.Event()
    callbacks = []

    def reset_dans_transaction_exterieure():
        def operation():
            with transaction.atomic():
                Formation.objects.filter(pk=ids["autre"]).update(intitule="Écriture extérieure fictive")
                transaction.on_commit(lambda: callbacks.append("extérieur"))
                with pytest.raises(RegenerationAutomatiqueRefusee, match="formation.*modification"):
                    make_groupe_service().generer_automatiquement_par_grade(ids["formation"], reset=True)
                assert not transaction.get_rollback()
                assert Groupe.objects.filter(pk=ids["groupe"]).exists()
            return True

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        ajout = executeur.submit(_ajouter_avec_cle_partagee, ids, "groupe", pret, liberer)
        try:
            assert pret.wait(timeout=8)
            reset = executeur.submit(reset_dans_transaction_exterieure)
            assert reset.result(timeout=12)
            assert not ajout.done()
        finally:
            liberer.set()
        groupe_id = ajout.result(timeout=30)

    assert callbacks == ["extérieur"]
    assert Formation.objects.get(pk=ids["autre"]).intitule == "Écriture extérieure fictive"
    assert Groupe.objects.filter(pk=ids["groupe"]).exists()
    assert Groupe.objects.filter(pk=groupe_id, formation_id=ids["formation"]).exists()
    assert not PlanningRun.objects.filter(formation_id=ids["formation"]).exists()


@pytest.mark.django_db
def test_nom_concurrent_et_cle_partagee_ne_creent_pas_un_cycle_a_la_finalisation(reset_commis, monkeypatch):
    """L'autre écriture attend le nom ; le reset doit refuser son verrou NOWAIT."""
    ids = reset_commis
    planning, continuer, cle_prise, tentative = (threading.Event() for _ in range(4))
    pid_reset, pid_ajout = queue.Queue(), queue.Queue()
    generer = PlanningService.generer_pour_formation

    def suspendre_planning(self, formation_id, **kwargs):
        connection.ensure_connection()
        pid_reset.put(connection.connection.get_backend_pid())
        planning.set()
        if not continuer.wait(timeout=12):
            raise TimeoutError("Le planning n'a pas été libéré.")
        return generer(self, formation_id, **kwargs)

    monkeypatch.setattr(PlanningService, "generer_pour_formation", suspendre_planning)

    def ajouter_deux_groupes():
        def operation():
            connection.ensure_connection()
            pid_ajout.put(connection.connection.get_backend_pid())
            with transaction.atomic():
                with connection.cursor() as curseur:
                    curseur.execute("SET CONSTRAINTS ALL IMMEDIATE")
                premier = Groupe.objects.create(formation_id=ids["formation"], nom="CLE-PARTAGEE-FICTIVE")
                cle_prise.set()
                tentative.set()
                # Ce nom a déjà été inséré, mais pas commis, par le reset.
                second = Groupe.objects.create(formation_id=ids["formation"], nom="A3_GROUPE1")
                return premier.pk, second.pk

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        reset = executeur.submit(
            _dans_fil, lambda: make_groupe_service().generer_automatiquement_par_grade(ids["formation"], reset=True)
        )
        try:
            assert planning.wait(timeout=8)
            bloqueur = pid_reset.get(timeout=8)
            ajout = executeur.submit(ajouter_deux_groupes)
            bloque = pid_ajout.get(timeout=8)
            assert cle_prise.wait(timeout=8) and tentative.wait(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "L'insertion ne rencontre pas le nom non commis du reset."
        finally:
            continuer.set()
        with pytest.raises(RegenerationAutomatiqueRefusee, match="formation.*modification"):
            reset.result(timeout=12)
        premier_id, second_id = ajout.result(timeout=30)

    assert Groupe.objects.filter(pk=ids["groupe"]).exists()
    assert Groupe.objects.filter(pk__in=[premier_id, second_id], formation_id=ids["formation"]).count() == 2
    assert GroupeAuditeur.objects.filter(pk=ids["membre"], groupe_id=ids["groupe"]).exists()
    assert not PlanningRun.objects.filter(formation_id=ids["formation"]).exists()


@pytest.mark.django_db
def test_repeatable_read_garde_une_photographie_ancienne_meme_apres_verrou_formation(reset_commis):
    """Caractérise PostgreSQL, sans contourner la garde du service."""
    ids = reset_commis
    lecture, continuer = threading.Event(), threading.Event()

    def relire():
        def operation():
            with transaction.atomic():
                with connection.cursor() as curseur:
                    curseur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                avant = set(Groupe.objects.filter(formation_id=ids["formation"]).values_list("pk", flat=True))
                lecture.set()
                if not continuer.wait(timeout=8):
                    raise TimeoutError("La lecture repeatable read n'a pas été libérée.")
                assert Formation.objects.select_for_update(nowait=True).filter(pk=ids["formation"]).exists()
                apres = set(Groupe.objects.filter(formation_id=ids["formation"]).values_list("pk", flat=True))
                return avant, apres

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=1) as executeur:
        lecture_future = executeur.submit(relire)
        try:
            assert lecture.wait(timeout=8)
            groupe_id = _seul_fil(
                lambda: Groupe.objects.create(formation_id=ids["formation"], nom="REPEATABLE-READ-FICTIF").pk
            )
        finally:
            continuer.set()
        avant, apres = lecture_future.result(timeout=30)

    assert avant == apres == {ids["groupe"]}
    assert groupe_id not in apres
    assert Groupe.objects.filter(pk=groupe_id, formation_id=ids["formation"]).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
def test_reset_refuse_autre_isolation_avant_suppression_et_sauve_la_transaction_exterieure(reset_commis, isolation):
    ids = reset_commis
    suppressions = []

    def observer(sender, instance, **kwargs):
        if instance.pk == ids["groupe"]:
            suppressions.append(instance.pk)

    def operation():
        with transaction.atomic():
            with connection.cursor() as curseur:
                # La valeur est issue des deux cas littéraux de paramétrisation.
                curseur.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
            Formation.objects.filter(pk=ids["autre"]).update(intitule="Écriture extérieure isolée fictive")
            with pytest.raises(RegenerationAutomatiqueRefusee, match="READ COMMITTED"):
                make_groupe_service().generer_automatiquement_par_grade(ids["formation"], reset=True)
            assert not transaction.get_rollback()
        return True

    post_delete.connect(observer, sender=Groupe, weak=False)
    try:
        assert _seul_fil(operation)
    finally:
        post_delete.disconnect(observer, sender=Groupe)
    assert suppressions == []
    assert Formation.objects.get(pk=ids["autre"]).intitule == "Écriture extérieure isolée fictive"
    assert Groupe.objects.filter(pk=ids["groupe"]).exists()
    assert GroupeAuditeur.objects.filter(pk=ids["membre"], groupe_id=ids["groupe"]).exists()
    assert not PlanningRun.objects.filter(formation_id=ids["formation"]).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
def test_generation_sans_reset_n_impose_pas_la_nouvelle_garde_isolation(reset_commis, isolation):
    ids = reset_commis

    def preparer():
        with transaction.atomic():
            ConfigGroupe.objects.create(groupe_id=ids["groupe"])
            fm_id = FormationModule.objects.filter(formation_id=ids["formation"]).values_list("pk", flat=True).get()
            Inscription.objects.create(
                formation_id=ids["formation"], formation_module_id=fm_id, auditeur_id=ids["tardif"]
            )

    _seul_fil(preparer)

    def operation():
        with transaction.atomic():
            with connection.cursor() as curseur:
                curseur.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
            return make_groupe_service().generer_automatiquement_par_grade(ids["formation"], reset=False)

    assert _seul_fil(operation) == 1
    assert Groupe.objects.filter(pk=ids["groupe"]).exists()
    assert GroupeAuditeur.objects.filter(groupe_id=ids["groupe"], auditeur_id=ids["premier"]).exists()
    assert GroupeAuditeur.objects.filter(groupe__formation_id=ids["formation"], auditeur_id=ids["tardif"]).exists()
