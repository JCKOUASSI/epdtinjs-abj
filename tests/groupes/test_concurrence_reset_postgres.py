"""Interleavings ciblés du reset sur PostgreSQL jetable, avec données fictives.

Les pauses sont placées après l'exécution d'une lecture précise, afin de tester
ce qui peut être commis avant la suppression ORM, pas une simple simultanéité.
"""

from __future__ import annotations

import datetime
import os
import queue
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import IntegrityError, OperationalError, connection, transaction

from apps.auditeurs.models import Auditeur
from apps.formations.models import Formation, FormationModule, Inscription
from apps.groupes.models import ConfigGroupe, Groupe, GroupeAuditeur
from apps.groupes.services import RegenerationAutomatiqueRefusee
from apps.groupes.view_helpers import make_groupe_service
from apps.injs_lmd.models import GroupeProfilLMD, SeancePublicationRegistry
from apps.referentiels.models import Module, Specialite, TypeFormation
from apps.seances.services import PlanningService
from tests.injs_lmd.test_concurrence_interop_postgres import _attendre_blocage, _dans_fil, _seul_fil


@pytest.fixture
def reset_commis(db):
    if (
        os.environ.get("DJANGO_SETTINGS_MODULE") != "tests.settings_postgres_jetable"
        or connection.vendor != "postgresql"
    ):
        pytest.skip("Essai réservé au PostgreSQL local explicitement jetable.")

    def creer():
        with transaction.atomic():
            jeton = uuid.uuid4().hex[:16]
            type_formation = TypeFormation.objects.create(code="R" + jeton[:12], libelle="Reset fictif")
            formation = Formation.objects.create(
                type_formation=type_formation,
                intitule="Reset fictif " + jeton,
                date_debut=datetime.date(2035, 1, 1),
                date_fin=datetime.date(2035, 1, 31),
            )
            autre = Formation.objects.create(
                type_formation=type_formation,
                intitule="Autre formation fictive " + jeton,
                date_debut=formation.date_debut,
                date_fin=formation.date_fin,
            )
            module = Module.objects.create(
                titre="Module de reset fictif " + jeton, specialite=Specialite.objects.get(code="GENERAL")
            )
            fm = FormationModule.objects.create(formation=formation, module=module, volume_horaire=4, grade_cible="A3")
            fm_autre = FormationModule.objects.create(formation=autre, module=module, volume_horaire=4)
            premier = Auditeur.objects.create(matricule="P" + jeton, nom="Premier", prenom="Fictif", grade="A3")
            tardif = Auditeur.objects.create(matricule="T" + jeton, nom="Tardif", prenom="Fictif", grade="A3")
            Inscription.objects.create(formation=formation, formation_module=fm, auditeur=premier)
            Inscription.objects.create(formation=autre, formation_module=fm_autre, auditeur=tardif)
            groupe = Groupe.objects.create(formation=formation, nom="GROUPE-FICTIF-" + jeton)
            autre_groupe = Groupe.objects.create(formation=autre, nom="AUTRE-GROUPE-FICTIF-" + jeton)
            membre = GroupeAuditeur.objects.create(groupe=groupe, auditeur=premier)
            return {
                "formation": formation.pk,
                "autre": autre.pk,
                "type": type_formation.pk,
                "module": module.pk,
                "groupe": groupe.pk,
                "autre_groupe": autre_groupe.pk,
                "membre": membre.pk,
                "premier": premier.pk,
                "tardif": tardif.pk,
            }

    ids = _seul_fil(creer)
    try:
        yield ids
    finally:

        def nettoyer():
            with transaction.atomic():
                SeancePublicationRegistry.objects.filter(formation_id__in=[ids["formation"], ids["autre"]]).delete()
                FormationModule.objects.filter(formation_id__in=[ids["formation"], ids["autre"]]).delete()
                Formation.objects.filter(pk__in=[ids["formation"], ids["autre"]]).delete()
                Auditeur.objects.filter(pk__in=[ids["premier"], ids["tardif"]]).delete()
                Module.objects.filter(pk=ids["module"]).delete()
                TypeFormation.objects.filter(pk=ids["type"]).delete()

        _seul_fil(nettoyer)


def _reset_suspendu_apres_lecture(formation_id, correspond, lecture_terminee, continuer, pid_reset):
    def reset():
        connection.ensure_connection()
        pid_reset.put(connection.connection.get_backend_pid())
        deja_suspendu = False

        def suspendre(execute, sql, params, many, contexte):
            nonlocal deja_suspendu
            resultat = execute(sql, params, many, contexte)
            if not deja_suspendu and sql.lstrip().upper().startswith("SELECT") and correspond(sql.lower()):
                deja_suspendu = True
                lecture_terminee.set()
                if not continuer.wait(timeout=8):
                    raise TimeoutError("La lecture du reset n'a pas été libérée.")
            return resultat

        with connection.execute_wrapper(suspendre):
            return make_groupe_service().generer_automatiquement_par_grade(formation_id, reset=True)

    return _dans_fil(reset)


def _ajouter_reference(ids, nature):
    if nature == "profil":
        return GroupeProfilLMD.objects.create(groupe_id=ids["groupe"]).pk
    if nature == "parent":
        return GroupeProfilLMD.objects.create(groupe_id=ids["autre_groupe"], groupe_parent_id=ids["groupe"]).pk
    return GroupeAuditeur.objects.create(groupe_id=ids["groupe"], auditeur_id=ids["tardif"]).pk


def _reference_presente(ids, nature, pk):
    if nature == "profil":
        return GroupeProfilLMD.objects.filter(pk=pk, groupe_id=ids["groupe"]).exists()
    if nature == "parent":
        return GroupeProfilLMD.objects.filter(pk=pk, groupe_parent_id=ids["groupe"]).exists()
    return GroupeAuditeur.objects.filter(pk=pk, groupe_id=ids["groupe"], auditeur_id=ids["tardif"]).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("nature", ["profil", "parent", "membre"])
def test_ajout_sur_ancien_groupe_apres_verrou_attend_et_ne_disparait_pas_silencieusement(reset_commis, nature):
    """Une insertion concurrente doit échouer ou être conservée si le reset échoue."""
    ids = reset_commis
    lecture = threading.Event()
    continuer = threading.Event()
    pid_reset, pid_ajout = queue.Queue(), queue.Queue()
    table = 'from "groupes_groupeauditeur"' if nature == "membre" else 'from "injs_lmd_groupeprofillmd"'

    def ajouter():
        def operation():
            connection.ensure_connection()
            pid_ajout.put(connection.connection.get_backend_pid())
            return _ajouter_reference(ids, nature)

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        reset = executeur.submit(
            _reset_suspendu_apres_lecture,
            ids["formation"],
            lambda sql: table in sql,
            lecture,
            continuer,
            pid_reset,
        )
        try:
            assert lecture.wait(timeout=8)
            bloqueur = pid_reset.get(timeout=8)
            ajout = executeur.submit(ajouter)
            bloque = pid_ajout.get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "L'ajout n'attend pas le verrou du groupe."
        finally:
            continuer.set()

        try:
            nb_crees = reset.result(timeout=30)
            reset_reussi = nb_crees == 1
        except (OperationalError, RegenerationAutomatiqueRefusee):
            reset_reussi = False
        try:
            reference_id = ajout.result(timeout=30)
            ajout_reussi = True
        except (IntegrityError, OperationalError):
            ajout_reussi = False

    # Un éventuel interblocage peut faire annuler l'une des transactions, pas
    # valider l'ajout pour ensuite le supprimer à l'insu de son auteur.
    assert reset_reussi != ajout_reussi
    if ajout_reussi:
        assert Groupe.objects.filter(pk=ids["groupe"]).exists()
        assert _reference_presente(ids, nature, reference_id)
    else:
        assert not Groupe.objects.filter(pk=ids["groupe"]).exists()
        assert GroupeAuditeur.objects.filter(groupe__formation_id=ids["formation"], auditeur_id=ids["premier"]).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("nature", ["profil", "parent", "membre"])
def test_ajout_commis_avant_verrou_est_relu_et_refuse_le_reset(reset_commis, nature):
    ids = reset_commis
    ajout_pret, liberer_ajout = threading.Event(), threading.Event()
    pid_ajout, pid_reset = queue.Queue(), queue.Queue()

    def ajouter():
        def operation():
            connection.ensure_connection()
            pid_ajout.put(connection.connection.get_backend_pid())
            with transaction.atomic():
                reference_id = _ajouter_reference(ids, nature)
                # Forcer le contrôle FK maintenant pour conserver le verrou KEY SHARE
                # sur l'ancien groupe jusqu'au commit de cette transaction.
                with connection.cursor() as curseur:
                    curseur.execute("SET CONSTRAINTS ALL IMMEDIATE")
                ajout_pret.set()
                if not liberer_ajout.wait(timeout=8):
                    raise TimeoutError("L'ajout n'a pas été libéré.")
            return reference_id

        return _dans_fil(operation)

    def regenerer():
        def operation():
            connection.ensure_connection()
            pid_reset.put(connection.connection.get_backend_pid())
            return make_groupe_service().generer_automatiquement_par_grade(ids["formation"], reset=True)

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        ajout = executeur.submit(ajouter)
        try:
            assert ajout_pret.wait(timeout=8)
            bloqueur = pid_ajout.get(timeout=8)
            reset = executeur.submit(regenerer)
            bloque = pid_reset.get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "Le reset n'attend pas le verrou de clé étrangère."
        finally:
            liberer_ajout.set()
        reference_id = ajout.result(timeout=30)
        with pytest.raises(RegenerationAutomatiqueRefusee, match="LMD|réaffect"):
            reset.result(timeout=30)

    assert Groupe.objects.filter(pk=ids["groupe"]).exists()
    assert _reference_presente(ids, nature, reference_id)
    assert GroupeAuditeur.objects.filter(groupe_id=ids["groupe"], auditeur_id=ids["premier"]).exists()


@pytest.mark.django_db
def test_modification_membre_apres_verrou_attend_sans_effacer_une_ecriture_commise(reset_commis):
    ids = reset_commis
    lecture, continuer = threading.Event(), threading.Event()
    pid_reset, pid_modification = queue.Queue(), queue.Queue()

    def modifier():
        def operation():
            connection.ensure_connection()
            pid_modification.put(connection.connection.get_backend_pid())
            return GroupeAuditeur.objects.filter(pk=ids["membre"]).update(auditeur_id=ids["tardif"])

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
            modification = executeur.submit(modifier)
            bloque = pid_modification.get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "La modification n'attend pas le verrou du membre."
        finally:
            continuer.set()
        assert reset.result(timeout=30) == 1
        assert modification.result(timeout=30) == 0  # la ligne ciblée n'existe plus

    assert not Groupe.objects.filter(pk=ids["groupe"]).exists()
    assert GroupeAuditeur.objects.filter(groupe__formation_id=ids["formation"], auditeur_id=ids["premier"]).exists()
    assert not GroupeAuditeur.objects.filter(groupe__formation_id=ids["formation"], auditeur_id=ids["tardif"]).exists()


@pytest.mark.django_db
def test_modification_membre_commise_avant_sa_lecture_est_revue_et_protegee(reset_commis):
    ids = reset_commis
    modification_prete, liberer_modification = threading.Event(), threading.Event()
    pid_modification, pid_reset = queue.Queue(), queue.Queue()

    def modifier():
        def operation():
            connection.ensure_connection()
            pid_modification.put(connection.connection.get_backend_pid())
            with transaction.atomic():
                assert GroupeAuditeur.objects.filter(pk=ids["membre"]).update(auditeur_id=ids["tardif"]) == 1
                modification_prete.set()
                if not liberer_modification.wait(timeout=8):
                    raise TimeoutError("La modification n'a pas été libérée.")

        return _dans_fil(operation)

    def regenerer():
        def operation():
            connection.ensure_connection()
            pid_reset.put(connection.connection.get_backend_pid())
            return make_groupe_service().generer_automatiquement_par_grade(ids["formation"], reset=True)

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        modification = executeur.submit(modifier)
        try:
            assert modification_prete.wait(timeout=8)
            bloqueur = pid_modification.get(timeout=8)
            reset = executeur.submit(regenerer)
            bloque = pid_reset.get(timeout=8)
            assert _attendre_blocage(bloque, bloqueur), "Le reset n'attend pas la modification du membre."
        finally:
            liberer_modification.set()
        modification.result(timeout=30)
        with pytest.raises(RegenerationAutomatiqueRefusee, match="réaffect"):
            reset.result(timeout=30)

    assert Groupe.objects.filter(pk=ids["groupe"]).exists()
    assert GroupeAuditeur.objects.filter(pk=ids["membre"], auditeur_id=ids["tardif"]).exists()


@pytest.mark.django_db
def test_groupe_ajoute_avant_controle_final_est_preserve_et_reset_annule(reset_commis):
    ids = reset_commis
    lecture, continuer, pid = threading.Event(), threading.Event(), queue.Queue()

    def ajouter_groupe():
        with transaction.atomic():
            groupe = Groupe.objects.create(formation_id=ids["formation"], nom="NOUVEAU-CONCURRENT-FICTIF")
            ConfigGroupe.objects.create(groupe=groupe)
            profil = GroupeProfilLMD.objects.create(groupe=groupe)
            membre = GroupeAuditeur.objects.create(groupe=groupe, auditeur_id=ids["tardif"])
            return groupe.pk, profil.pk, membre.pk

    with ThreadPoolExecutor(max_workers=1) as executeur:
        reset = executeur.submit(
            _reset_suspendu_apres_lecture,
            ids["formation"],
            lambda sql: 'from "injs_lmd_groupeprofillmd"' in sql,
            lecture,
            continuer,
            pid,
        )
        try:
            assert lecture.wait(timeout=8)
            groupe_id, profil_id, membre_id = _seul_fil(ajouter_groupe)
        finally:
            continuer.set()
        with pytest.raises(RegenerationAutomatiqueRefusee, match="groupes ont changé"):
            reset.result(timeout=30)

    assert Groupe.objects.filter(pk=ids["groupe"]).exists()
    assert Groupe.objects.filter(pk=groupe_id).exists()
    assert GroupeProfilLMD.objects.filter(pk=profil_id, groupe_id=groupe_id).exists()
    assert GroupeAuditeur.objects.filter(pk=membre_id, groupe_id=groupe_id).exists()


@pytest.mark.django_db
def test_groupe_ajoute_pendant_le_planning_est_preserve_et_reset_annule(reset_commis, monkeypatch):
    ids = reset_commis
    planning_commence, continuer = threading.Event(), threading.Event()
    generer = PlanningService.generer_pour_formation

    def suspendre_planning(self, formation_id, **kwargs):
        planning_commence.set()
        if not continuer.wait(timeout=8):
            raise TimeoutError("Le planning n'a pas été libéré.")
        return generer(self, formation_id, **kwargs)

    monkeypatch.setattr(PlanningService, "generer_pour_formation", suspendre_planning)

    def ajouter_groupe():
        with transaction.atomic():
            groupe = Groupe.objects.create(formation_id=ids["formation"], nom="PENDANT-PLANNING-FICTIF")
            ConfigGroupe.objects.create(groupe=groupe)
            profil = GroupeProfilLMD.objects.create(groupe=groupe)
            membre = GroupeAuditeur.objects.create(groupe=groupe, auditeur_id=ids["tardif"])
            return groupe.pk, profil.pk, membre.pk

    with ThreadPoolExecutor(max_workers=1) as executeur:
        reset = executeur.submit(
            _dans_fil, lambda: make_groupe_service().generer_automatiquement_par_grade(ids["formation"], reset=True)
        )
        try:
            assert planning_commence.wait(timeout=8)
            groupe_id, profil_id, membre_id = _seul_fil(ajouter_groupe)
        finally:
            continuer.set()
        with pytest.raises(RegenerationAutomatiqueRefusee, match="groupes ont changé"):
            reset.result(timeout=30)

    assert Groupe.objects.filter(pk=ids["groupe"]).exists()
    assert Groupe.objects.filter(pk=groupe_id).exists()
    assert GroupeProfilLMD.objects.filter(pk=profil_id, groupe_id=groupe_id).exists()
    assert GroupeAuditeur.objects.filter(pk=membre_id, groupe_id=groupe_id).exists()


@pytest.mark.django_db
def test_nouveau_groupe_apres_controle_final_peut_coexister_avec_le_reset(reset_commis):
    """Le contrôle final ne verrouille pas les nouveaux groupes absents."""
    ids = reset_commis
    lecture, continuer, pid = threading.Event(), threading.Event(), queue.Queue()

    def lecture_finale(sql):
        return (
            'select "groupes_groupeauditeur"."auditeur_id"' in sql
            and 'from "groupes_groupeauditeur"' in sql
            and 'join "groupes_groupe"' in sql
            and "for update" not in sql
        )

    with ThreadPoolExecutor(max_workers=1) as executeur:
        reset = executeur.submit(
            _reset_suspendu_apres_lecture, ids["formation"], lecture_finale, lecture, continuer, pid
        )
        try:
            assert lecture.wait(timeout=8)
            groupe_id = _seul_fil(
                lambda: Groupe.objects.create(formation_id=ids["formation"], nom="APRES-CONTROLE-FICTIF").pk
            )
        finally:
            continuer.set()
        assert reset.result(timeout=30) == 1

    assert not Groupe.objects.filter(pk=ids["groupe"]).exists()
    assert Groupe.objects.filter(pk=groupe_id).exists()
    assert Groupe.objects.filter(formation_id=ids["formation"]).count() == 2
    assert GroupeAuditeur.objects.filter(groupe__formation_id=ids["formation"], auditeur_id=ids["premier"]).exists()
