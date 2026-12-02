"""Conversion ponctuelle sur données fictives, sans toucher à une base d'exploitation."""

import datetime
import hashlib
import json
import os
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, close_old_connections, connection, connections, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.formations.models import FormationModule
from apps.groupes.models import Groupe
from apps.injs_lmd.models import NiveauRef, SeancePublicationRegistry, SemestreRef
from apps.parametrage.models import ModuleTypeFormation, ModuleTypeFormationNiveau
from apps.parametrage.services import volume_horaire_effectif_formation_module_pour_dispatch
from apps.referentiels.models import Module
from apps.seances.models import Seance

COMMANDE = "convertir_tous_grades_niveaux"


def commander(**options):
    sortie = StringIO()
    call_command(COMMANDE, database="default", stdout=sortie, **options)
    return json.loads(sortie.getvalue())


def associer(module, type_formation, *, grade="", volume=20):
    return ModuleTypeFormation.objects.create(
        module=module, type_formation=type_formation, grade_cible=grade, volume_horaire_defaut=volume
    )


def appliquer(source, plan, chemin):
    return commander(
        association=source.pk,
        appliquer=True,
        empreinte=plan["empreinte_plan"],
        archive=str(chemin),
        confirmer_impact=True,
    )


@pytest.mark.django_db
def test_libelles_distinguent_tous_niveaux_des_grades_et_semestres(admin_client, module_referentiel, type_formation):
    niveau = NiveauRef.objects.create(code="L1", libelle="Licence 1")
    semestre = SemestreRef.objects.create(code="S1", numero=1, libelle="Semestre 1", niveau=niveau)
    associer(module_referentiel, type_formation)
    associer(module_referentiel, type_formation, grade="A3", volume=16)
    ModuleTypeFormationNiveau.objects.create(
        module=module_referentiel, type_formation=type_formation, volume_horaire_defaut=20
    )
    ModuleTypeFormationNiveau.objects.create(
        module=module_referentiel, type_formation=type_formation, semestre=semestre, volume_horaire_defaut=12
    )

    page = admin_client.get(reverse("parametrage:index"))
    assert page.status_code == 200
    html = " ".join(page.content.decode().split())
    assert "Niveau administratif — tous (historique) : 20h" in html
    assert "Niveau administratif A3 (historique) : 16h" in html
    assert "Niveau — tous : 20h" in html
    assert "Niveau L1 / S1 : 12h" in html
    assert f"{type_formation.code} / Niveau administratif — tous (historique)" in html
    assert f"{type_formation.code} / Niveau — tous" in html
    assert f"{type_formation.code} / Niveau L1 / S1" in html
    assert "y compris ceux ajoutés plus tard" in html


@pytest.mark.django_db
def test_analyse_et_inventaire_ne_font_que_des_lectures(module_referentiel, type_formation, specialite_generale):
    source = associer(module_referentiel, type_formation)
    autre_module = Module.objects.create(titre="Module fictif suivant", specialite=specialite_generale)
    autre = associer(autre_module, type_formation, volume=22)
    associer(autre_module, type_formation, grade="A3", volume=30)
    avant = list(ModuleTypeFormation.objects.order_by("pk").values())

    with CaptureQueriesContext(connection) as requetes:
        plan = commander(association=source.pk)["plan"]
        inventaire = commander(apres_id=source.pk - 1, max_affiches=1)
        seconde_page = commander(apres_id=source.pk, max_affiches=1)
    assert all(q["sql"].lstrip().upper().startswith("SELECT") for q in requetes.captured_queries)
    assert list(ModuleTypeFormation.objects.order_by("pk").values()) == avant
    assert not ModuleTypeFormationNiveau.objects.exists()
    assert plan["applicable"] and plan["source"]["volume_horaire_defaut"] == 20
    assert plan["destination_proposee"] == {"niveau": None, "semestre": None, "volume_horaire_defaut": 20}
    assert plan["impact_metier_exhaustif"] is False and plan["lecture_non_instantanee"] is True
    assert inventaire["details_tronques"] and inventaire["plans"][0]["source"]["id"] == source.pk
    assert seconde_page["plans"][0]["source"]["id"] == autre.pk
    assert "AUTRES_REGLES_DE_GRADE" in seconde_page["plans"][0]["blocages"]
    assert commander(apres_id=source.pk - 1, max_affiches=0)["details_tronques"]


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_convertit_un_seul_couple_archive_et_restaure_sans_toucher_aux_autres(
    admin_client, module_referentiel, type_formation, specialite_generale, tmp_path
):
    source = associer(module_referentiel, type_formation)
    autre_module = Module.objects.create(titre="Autre module fictif", specialite=specialite_generale)
    autre = associer(autre_module, type_formation, grade="A3", volume=42)
    avant_autre = ModuleTypeFormation.objects.filter(pk=autre.pk).values().get()
    chemin = tmp_path / "archive-exclusive.json"
    plan = commander(association=source.pk)["plan"]

    resultat = appliquer(source, plan, chemin)
    assert resultat["applique"] and not ModuleTypeFormation.objects.filter(pk=source.pk).exists()
    destination = ModuleTypeFormationNiveau.objects.get(pk=resultat["destination_id"])
    assert (destination.module_id, destination.type_formation_id, destination.niveau_id, destination.semestre_id) == (
        module_referentiel.pk,
        type_formation.pk,
        None,
        None,
    )
    assert destination.volume_horaire_defaut == 20
    assert ModuleTypeFormation.objects.filter(pk=autre.pk).values().get() == avant_autre
    html = " ".join(admin_client.get(reverse("parametrage:index")).content.decode().split())
    assert "Niveau — tous : 20h" in html and f"{type_formation.code} / Niveau — tous" in html
    assert "Niveau administratif — tous (historique) : 20h" not in html
    assert resultat["empreinte_archive"] == hashlib.sha256(chemin.read_bytes()).hexdigest()
    assert chemin.stat().st_mode & 0o777 == 0o600
    donnees = json.loads(chemin.read_text())
    assert donnees["source"]["id"] == source.pk and donnees["destination_id"] == destination.pk
    assert donnees["archive_avant_commit"] is True

    restauration = commander(restaurer=str(chemin), empreinte=resultat["empreinte_archive"], confirmer_impact=True)
    assert restauration["restaure"] and restauration["source_id"] == source.pk
    recuperee = ModuleTypeFormation.objects.get(pk=source.pk)
    assert recuperee.grade_cible == "" and recuperee.volume_horaire_defaut == 20
    assert not ModuleTypeFormationNiveau.objects.filter(pk=destination.pk).exists()
    assert ModuleTypeFormation.objects.filter(pk=autre.pk).values().get() == avant_autre
    with pytest.raises(CommandError):
        commander(restaurer=str(chemin), empreinte=resultat["empreinte_archive"], confirmer_impact=True)


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
@pytest.mark.parametrize(
    "cas,code",
    [
        ("grade_source", "GRADE_SPECIFIQUE_OU_NON_VIDE"),
        ("grade_blancs", "GRADE_SPECIFIQUE_OU_NON_VIDE"),
        ("volume_zero", "VOLUME_INVALIDE"),
        ("autre_grade", "AUTRES_REGLES_DE_GRADE"),
        ("niveau_general", "REGLES_NIVEAU_OU_SEMESTRE_EXISTANTES"),
        ("niveau_precis", "REGLES_NIVEAU_OU_SEMESTRE_EXISTANTES"),
        ("module_formation", "MODULES_DE_FORMATION_EXISTANTS"),
        ("seance", "SEANCES_EXISTANTES"),
        ("registre", "REGISTRES_INTEROP_EXISTANTS"),
    ],
)
def test_conflits_et_usages_bloquent_sans_modification(formation, module_referentiel, tmp_path, cas, code):
    source = associer(
        module_referentiel,
        formation.type_formation,
        grade="A3" if cas == "grade_source" else "  " if cas == "grade_blancs" else "",
        volume=0 if cas == "volume_zero" else 20,
    )
    if cas == "autre_grade":
        associer(module_referentiel, formation.type_formation, grade="A3", volume=30)
    if cas in {"niveau_general", "niveau_precis"}:
        niveau = NiveauRef.objects.create(code="L1", libelle="Licence 1") if cas == "niveau_precis" else None
        ModuleTypeFormationNiveau.objects.create(
            module=module_referentiel, type_formation=formation.type_formation, niveau=niveau, volume_horaire_defaut=20
        )
    if cas == "module_formation":
        FormationModule.objects.create(
            formation=formation, periode=formation.periodes.first(), module=module_referentiel, volume_horaire=None
        )
    if cas == "seance":
        groupe = Groupe.objects.create(formation=formation, nom="Groupe fictif")
        Seance.objects.create(
            groupe=groupe,
            module=module_referentiel,
            date=datetime.date(2099, 3, 5),
            heure_debut=datetime.time(8),
            heure_fin=datetime.time(10),
            duree_minutes=120,
        )
    if cas == "registre":
        SeancePublicationRegistry.objects.create(formation=formation, module=module_referentiel)
    avant = list(ModuleTypeFormation.objects.order_by("pk").values())
    avant_niveaux = list(ModuleTypeFormationNiveau.objects.order_by("pk").values())
    plan = commander(association=source.pk)["plan"]
    assert code in plan["blocages"] and not plan["applicable"]
    archive = tmp_path / "bloque.json"
    with pytest.raises(CommandError, match="examen manuel"):
        appliquer(source, plan, archive)
    assert not archive.exists()
    assert list(ModuleTypeFormation.objects.order_by("pk").values()) == avant
    assert list(ModuleTypeFormationNiveau.objects.order_by("pk").values()) == avant_niveaux


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_plan_perime_ou_archive_existante_refusent_sans_ecrasement(module_referentiel, type_formation, tmp_path):
    source = associer(module_referentiel, type_formation)
    plan = commander(association=source.pk)["plan"]
    ModuleTypeFormation.objects.filter(pk=source.pk).update(volume_horaire_defaut=22)
    archive = tmp_path / "nouvelle.json"
    with pytest.raises(CommandError, match="plan a changé"):
        appliquer(source, plan, archive)
    assert not archive.exists() and not ModuleTypeFormationNiveau.objects.exists()

    plan = commander(association=source.pk)["plan"]
    archive.write_text("NE PAS ECRASER")
    with pytest.raises(CommandError, match="archive exclusive"):
        appliquer(source, plan, archive)
    assert archive.read_text() == "NE PAS ECRASER"
    assert ModuleTypeFormation.objects.get(pk=source.pk).volume_horaire_defaut == 22
    assert not ModuleTypeFormationNiveau.objects.exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_conflit_apparu_apres_le_plan_est_refuse(module_referentiel, type_formation, tmp_path):
    source = associer(module_referentiel, type_formation)
    plan = commander(association=source.pk)["plan"]
    concurrente = ModuleTypeFormationNiveau.objects.create(
        module=module_referentiel, type_formation=type_formation, volume_horaire_defaut=30
    )
    chemin = tmp_path / "jamais.json"
    with pytest.raises(CommandError, match="plan a changé"):
        appliquer(source, plan, chemin)
    assert not chemin.exists()
    assert ModuleTypeFormation.objects.filter(pk=source.pk).exists()
    assert ModuleTypeFormationNiveau.objects.get(pk=concurrente.pk).volume_horaire_defaut == 30


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_archive_peut_exister_apres_rollback_et_ne_prouve_pas_un_commit(
    module_referentiel, type_formation, tmp_path, monkeypatch
):
    source = associer(module_referentiel, type_formation)
    plan = commander(association=source.pk)["plan"]
    archive = tmp_path / "avant-commit.json"
    with monkeypatch.context() as patch:

        def echouer(*_args, **_kwargs):
            raise DatabaseError("panne fictive après archivage")

        patch.setattr(ModuleTypeFormation, "delete", echouer)
        with pytest.raises(CommandError, match="archive peut exister sans commit"):
            appliquer(source, plan, archive)
    assert archive.exists()
    assert ModuleTypeFormation.objects.filter(pk=source.pk).exists()
    assert not ModuleTypeFormationNiveau.objects.exists()
    empreinte = hashlib.sha256(archive.read_bytes()).hexdigest()
    with pytest.raises(CommandError, match="destination est absente"):
        commander(restaurer=str(archive), empreinte=empreinte, confirmer_impact=True)


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
@pytest.mark.parametrize("changement", ["archive", "destination", "usage", "module", "autre_grade", "autre_niveau"])
def test_restauration_refuse_archive_modifiee_ou_changement_apres_conversion(
    formation, module_referentiel, tmp_path, changement
):
    source = associer(module_referentiel, formation.type_formation)
    plan = commander(association=source.pk)["plan"]
    archive = tmp_path / "archive.json"
    resultat = appliquer(source, plan, archive)
    destination = ModuleTypeFormationNiveau.objects.get(pk=resultat["destination_id"])
    if changement == "archive":
        archive.write_text("{}")
    elif changement == "destination":
        ModuleTypeFormationNiveau.objects.filter(pk=destination.pk).update(volume_horaire_defaut=99)
    elif changement == "usage":
        FormationModule.objects.create(
            formation=formation, periode=formation.periodes.first(), module=module_referentiel, volume_horaire=None
        )
    elif changement == "module":
        Module.objects.filter(pk=module_referentiel.pk).update(titre="Autre titre après conversion")
    elif changement == "autre_grade":
        associer(module_referentiel, formation.type_formation, grade="A3", volume=28)
    else:
        niveau = NiveauRef.objects.create(code="L1", libelle="Licence 1")
        ModuleTypeFormationNiveau.objects.create(
            module=module_referentiel, type_formation=formation.type_formation, niveau=niveau, volume_horaire_defaut=8
        )
    avant = list(ModuleTypeFormationNiveau.objects.order_by("pk").values())
    with pytest.raises(CommandError):
        commander(restaurer=str(archive), empreinte=resultat["empreinte_archive"], confirmer_impact=True)
    assert list(ModuleTypeFormationNiveau.objects.order_by("pk").values()) == avant
    assert not ModuleTypeFormation.objects.filter(pk=source.pk).exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_saisie_explicite_et_absence_transaction_englobante_sont_obligatoires(
    module_referentiel, type_formation, tmp_path
):
    source = associer(module_referentiel, type_formation)
    plan = commander(association=source.pk)["plan"]
    chemin = tmp_path / "exigee.json"
    for options in (
        {"appliquer": True},
        {"association": source.pk, "appliquer": True, "empreinte": plan["empreinte_plan"], "archive": str(chemin)},
        {
            "association": source.pk,
            "appliquer": True,
            "empreinte": "invalide",
            "archive": str(chemin),
            "confirmer_impact": True,
        },
        {"association": source.pk, "archive": str(chemin)},
    ):
        with pytest.raises(CommandError):
            commander(**options)
    with transaction.atomic():
        with pytest.raises(CommandError, match="transaction englobante"):
            appliquer(source, plan, chemin)
    assert not chemin.exists() and ModuleTypeFormation.objects.filter(pk=source.pk).exists()
    assert not ModuleTypeFormationNiveau.objects.exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_conversion_n_est_pas_presumee_equivalente_pour_le_planning(module_referentiel, type_formation, tmp_path):
    source = associer(module_referentiel, type_formation, volume=20)
    avant = volume_horaire_effectif_formation_module_pour_dispatch(module_referentiel.pk, None, type_formation.pk, "A3")
    assert avant is None  # le repli générique par grade est refusé pour ce groupe connu
    plan = commander(association=source.pk)["plan"]
    appliquer(source, plan, tmp_path / "impact.json")
    apres = volume_horaire_effectif_formation_module_pour_dispatch(module_referentiel.pk, None, type_formation.pk, "A3")
    assert apres == 20  # la règle académique générale est applicable dans ce cas


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_restauration_refuse_de_reutiliser_un_identifiant_occupe(
    module_referentiel, type_formation, specialite_generale, tmp_path
):
    source = associer(module_referentiel, type_formation)
    plan = commander(association=source.pk)["plan"]
    archive = tmp_path / "archive.json"
    resultat = appliquer(source, plan, archive)
    autre_module = Module.objects.create(titre="ID réutilisé fictif", specialite=specialite_generale)
    autre = ModuleTypeFormation.objects.create(
        pk=source.pk, module=autre_module, type_formation=type_formation, grade_cible="A3", volume_horaire_defaut=9
    )
    with pytest.raises(CommandError, match="identifiant historique est déjà utilisé"):
        commander(restaurer=str(archive), empreinte=resultat["empreinte_archive"], confirmer_impact=True)
    autre.refresh_from_db()
    assert autre.module_id == autre_module.pk and autre.volume_horaire_defaut == 9
    assert ModuleTypeFormationNiveau.objects.filter(pk=resultat["destination_id"]).exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_migrations_en_attente_bloquent_la_conversion(module_referentiel, type_formation, tmp_path, monkeypatch):
    from apps.parametrage import conversion_niveaux

    class FauxGraphe:
        def leaf_nodes(self):
            return [("parametrage", "9999_fictive")]

    class FauxChargeur:
        graph = FauxGraphe()

    class FauxExecuteur:
        loader = FauxChargeur()

        def __init__(self, _connection):
            pass

        def migration_plan(self, _cibles):
            return [("migration fictive", False)]

    source = associer(module_referentiel, type_formation)
    plan = commander(association=source.pk)["plan"]
    monkeypatch.setattr(conversion_niveaux, "MigrationExecutor", FauxExecuteur)
    archive = tmp_path / "inexistante.json"
    with pytest.raises(CommandError, match="migrations sont en attente"):
        appliquer(source, plan, archive)
    assert not archive.exists() and ModuleTypeFormation.objects.filter(pk=source.pk).exists()
    assert not ModuleTypeFormationNiveau.objects.exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_deux_conversions_concurrentes_du_meme_couple_se_serialisent_sur_postgresql(
    module_referentiel, type_formation, tmp_path, monkeypatch
):
    from apps.parametrage import conversion_niveaux

    if (
        os.environ.get("DJANGO_SETTINGS_MODULE") != "tests.settings_postgres_jetable"
        or connection.vendor != "postgresql"
    ):
        pytest.skip("Essai réservé au PostgreSQL explicitement jetable.")
    source = associer(module_referentiel, type_formation)
    plan = commander(association=source.pk)["plan"]
    premier_chemin = tmp_path / "premier.json"
    second_chemin = tmp_path / "second.json"
    archive_atteinte = threading.Event()
    liberer = threading.Event()
    pids = queue.Queue()
    ecrire = conversion_niveaux._ecrire_archive_exclusive

    def attendre_avant_archive(chemin, contenu):
        if chemin == str(premier_chemin):
            archive_atteinte.set()
            if not liberer.wait(timeout=15):
                raise RuntimeError("Fin d'attente du test fictif")
        return ecrire(chemin, contenu)

    def executer(chemin):
        close_old_connections()
        try:
            with connection.cursor() as curseur:
                curseur.execute("SELECT pg_backend_pid()")
                pids.put(curseur.fetchone()[0])
            return appliquer(source, plan, chemin)
        finally:
            connections.close_all()

    monkeypatch.setattr(conversion_niveaux, "_ecrire_archive_exclusive", attendre_avant_archive)
    with ThreadPoolExecutor(max_workers=2) as executeur:
        premier = executeur.submit(executer, premier_chemin)
        pid_premier = pids.get(timeout=10)
        try:
            assert archive_atteinte.wait(timeout=10)
            second = executeur.submit(executer, second_chemin)
            pid_second = pids.get(timeout=10)
            limite = time.monotonic() + 5
            bloque = False
            while time.monotonic() < limite:
                with connection.cursor() as curseur:
                    curseur.execute("SELECT pg_blocking_pids(%s)", [pid_second])
                    bloque = pid_premier in curseur.fetchone()[0]
                if bloque:
                    break
                threading.Event().wait(0.02)
            assert bloque, "La seconde conversion n'a pas attendu le verrou observé."
        finally:
            liberer.set()
        resultat = premier.result(timeout=15)
        with pytest.raises(CommandError, match="a changé"):
            second.result(timeout=15)
    assert resultat["applique"] and premier_chemin.exists() and not second_chemin.exists()
    assert not ModuleTypeFormation.objects.filter(pk=source.pk).exists()
    assert (
        ModuleTypeFormationNiveau.objects.filter(module=module_referentiel, type_formation=type_formation).count() == 1
    )
