"""Libellés INJS et compatibilité des parcours historiques, y compris hors LMD."""

from __future__ import annotations

import datetime
from collections import Counter
from io import BytesIO

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from apps.auditeurs.models import Auditeur
from apps.formations.models import AffectationFormateurGroupe, FormationModule, Formateur, Inscription
from apps.groupes.forms import GroupeForm
from apps.groupes.models import Groupe, GroupeAuditeur
from apps.injs_lmd.models import (
    AuditeurProfilLMD,
    ExternalEntityMapping,
    FormateurProfilLMD,
    NiveauRef,
    PeriodeProfilLMD,
    SemestreRef,
)
from apps.injs_lmd.services.sync_presences import publier_seance
from apps.parametrage.models import ModuleTypeFormationNiveau
from apps.seances.models import Seance
from apps.seances.planning import diagnostics
from apps.simulation.forms import SimulationFormationForm


@pytest.fixture
def admin_terminologie(client, db):
    user = get_user_model().objects.create_superuser("admin_terminologie", "admin@exemple.test", "testpass123")
    client.force_login(user)
    return client


@pytest.fixture
def parcours_historique(formation, module_referentiel, auditeur, auditeur2, formateur_general_planning):
    """Formation FAC sans profil LMD, avec ses inscriptions et son enseignant existants."""
    formation_module = FormationModule.objects.create(formation=formation, module=module_referentiel, volume_horaire=8)
    Inscription.objects.create(formation_module=formation_module, auditeur=auditeur)
    Inscription.objects.create(formation_module=formation_module, auditeur=auditeur2)
    groupe = Groupe.objects.create(formation=formation, nom="Groupe historique", max_auditeurs=25)
    GroupeAuditeur.objects.create(groupe=groupe, auditeur=auditeur)
    AffectationFormateurGroupe.objects.create(
        groupe=groupe, module=module_referentiel, formateur=formateur_general_planning
    )
    seance = Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        date=datetime.date(2025, 1, 6),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(12),
        duree_minutes=240,
        formateur_referentiel=formateur_general_planning,
        formateur_nom=formateur_general_planning.nom,
        formateur_prenom=formateur_general_planning.prenom,
        formateur_numero=formateur_general_planning.numero,
    )
    return formation, groupe, auditeur, auditeur2, formateur_general_planning, seance


def xlsx_upload(filename, *rows):
    workbook = Workbook()
    for row in rows:
        workbook.active.append(row)
    buffer = BytesIO()
    workbook.save(buffer)
    return SimpleUploadedFile(
        filename,
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@pytest.mark.django_db
def test_login_affiche_les_nouveaux_libelles(client):
    response = client.get(reverse("login"))
    assert response.status_code == 200
    assert "Import et gestion des étudiants" in response.content.decode()


@pytest.mark.django_db
def test_accueil_et_menus_conservent_les_liens_et_le_total(admin_terminologie, parcours_historique):
    response = admin_terminologie.get(reverse("home"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Liste des étudiants" in html and "Importer des enseignants" in html
    assert f'href="{reverse("auditeurs:list")}"' in html
    assert f'href="{reverse("formations:formateurs_list")}"' in html
    assert f'href="{reverse("auditeurs:import")}"' in html
    assert f'href="{reverse("formations:formateurs_import_page")}"' in html
    stat = next(item for item in response.context["stats"] if item["label"] == "Étudiants")
    assert stat["valeur"] == Auditeur.objects.count() == 2


@pytest.mark.django_db
def test_repertoires_incluent_les_participants_et_intervenants_hors_lmd(admin_terminologie, parcours_historique):
    _, _, auditeur, _, formateur, _ = parcours_historique
    assert not AuditeurProfilLMD.objects.filter(auditeur=auditeur).exists()
    assert not FormateurProfilLMD.objects.filter(formateur=formateur).exists()

    response = admin_terminologie.get(reverse("auditeurs:list"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Répertoire des étudiants et des participants des formations hors LMD." in html
    assert auditeur.matricule in html and auditeur.nom in html
    assert f'href="{reverse("auditeurs:detail", args=[auditeur.pk])}"' in html

    response = admin_terminologie.get(reverse("formations:formateurs_list"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "intervenants des formations hors LMD" in html
    assert formateur.numero in html and formateur.nom in html
    assert f'href="{reverse("injs_lmd:formateur_indisponibilites", args=[formateur.pk])}"' in html


@pytest.mark.django_db
def test_listes_mixtes_lmd_et_hors_lmd_ne_sont_pas_filtrees(admin_terminologie, parcours_historique):
    _, _, lmd, hors_lmd, enseignant_lmd, _ = parcours_historique
    niveau = NiveauRef.objects.create(code="L1-TERM", libelle="Licence 1")
    AuditeurProfilLMD.objects.create(auditeur=lmd, niveau=niveau)
    FormateurProfilLMD.objects.create(formateur=enseignant_lmd)
    intervenant = Formateur.objects.create(numero="EXT-TERM", nom="INTERVENANT", prenom="Hors LMD")
    html = admin_terminologie.get(reverse("auditeurs:list")).content.decode()
    assert lmd.matricule in html and hors_lmd.matricule in html
    html = admin_terminologie.get(reverse("formations:formateurs_list")).content.decode()
    assert enseignant_lmd.numero in html and intervenant.numero in html
    assert not AuditeurProfilLMD.objects.filter(auditeur=hors_lmd).exists()
    assert not FormateurProfilLMD.objects.filter(formateur=intervenant).exists()


@pytest.mark.django_db
def test_groupes_et_edition_utilisent_encore_les_champs_et_liens_historiques(admin_terminologie, parcours_historique):
    formation, groupe, _, disponible, _, _ = parcours_historique
    response = admin_terminologie.get(reverse("groupes:list", args=[formation.pk]))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Étudiants (Excel)" in html and "Enseignants (module)" in html
    assert "Onglets Excel historiques : « Auditeurs », « Formateurs »" in html
    assert f'{reverse("seances:formation_export", args=[formation.pk])}?format=formateurs' in html
    assert f'{reverse("groupes:export_auditeurs", args=[groupe.pk])}' in html
    assert "les étudiants restent dans leurs groupes actuels" in html

    response = admin_terminologie.get(reverse("groupes:membre_add", args=[groupe.pk]))
    html = response.content.decode()
    assert response.status_code == 200 and "Étudiants à affecter" in html
    assert 'name="auditeur_ids"' in html and disponible.matricule in html
    response = admin_terminologie.post(
        reverse("groupes:membre_add", args=[groupe.pk]),
        {"auditeur_ids": [disponible.pk], "from_page": "membres"},
        follow=True,
    )
    assert response.status_code == 200 and "1 étudiant(s) ajouté(s) au groupe." in response.content.decode()
    assert GroupeAuditeur.objects.filter(groupe=groupe, auditeur=disponible).exists()

    response = admin_terminologie.get(reverse("seances:preview", args=[groupe.pk]))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Enseignant — nom" in html and 'name="formateur_nom"' in html
    assert "Onglet Excel historique : « Formateurs »" in html
    assert f'{reverse("seances:export", args=[groupe.pk])}?format=formateurs' in html


@pytest.mark.django_db
def test_formulaires_et_administration_preservent_identifiants_et_valeurs(admin_terminologie):
    form = GroupeForm({"nom": "Groupe neuf", "max_auditeurs": 20})
    assert form.is_valid(), form.errors
    assert form.cleaned_data["max_auditeurs"] == 20
    assert form.fields["max_auditeurs"].label == "Capacité maximale d'étudiants"
    assert SimulationFormationForm().fields["capacite_groupe"].label == "Étudiants par groupe"
    assert Auditeur._meta.model_name == "auditeur" and Auditeur._meta.db_table == "auditeurs_auditeur"
    assert Formateur._meta.model_name == "formateur" and Formateur._meta.db_table == "formations_formateur"
    assert Groupe._meta.get_field("max_auditeurs").column == "max_auditeurs"
    assert Seance._meta.get_field("formateur_numero").column == "formateur_numero"
    assert ExternalEntityMapping.EntityType.AUDITEUR.value == "AUDITEUR"
    assert ExternalEntityMapping.EntityType.FORMATEUR.value == "FORMATEUR"
    assert ExternalEntityMapping.EntityType.AUDITEUR.label == "Étudiant / Participant"
    assert ExternalEntityMapping.EntityType.FORMATEUR.label == "Enseignant / Intervenant"

    response = admin_terminologie.get(reverse("admin:auditeurs_auditeur_changelist"))
    assert response.status_code == 200 and "Étudiants" in response.content.decode()
    response = admin_terminologie.get(reverse("admin:formations_formateur_changelist"))
    assert response.status_code == 200 and "Enseignants" in response.content.decode()


@pytest.mark.django_db
def test_permission_de_lecture_historique_ne_donne_pas_le_droit_de_modifier(client, parcours_historique):
    formation, groupe, _, disponible, _, _ = parcours_historique
    call_command("seed_roles", verbosity=0)
    user = get_user_model().objects.create_user("direction_terminologie", password="testpass123")
    user.groups.add(Group.objects.get(name="DIRECTION_EDT"))
    client.force_login(user)
    assert user.has_perm("auditeurs.view_auditeur") and user.has_perm("formations.view_formateur")
    assert not user.has_perm("auditeurs.add_auditeur") and not user.has_perm("groupes.add_groupeauditeur")
    assert client.get(reverse("auditeurs:list")).status_code == 200
    assert client.get(reverse("formations:formateurs_list")).status_code == 200
    assert client.get(reverse("groupes:list", args=[formation.pk])).status_code == 200
    assert client.post(reverse("auditeurs:create"), {}).status_code == 403
    assert (
        client.post(reverse("groupes:membre_add", args=[groupe.pk]), {"auditeur_ids": [disponible.pk]}).status_code
        == 403
    )
    assert not GroupeAuditeur.objects.filter(groupe=groupe, auditeur=disponible).exists()


@pytest.mark.django_db
def test_imports_excel_existants_et_messages_sont_preserves(admin_terminologie, parcours_historique):
    formation, _, _, _, _, _ = parcours_historique
    etudiants = xlsx_upload(
        "auditeurs.xlsx",
        ["N° INSCRIPTION", "NOM", "PRÉNOM(S)", "GRADE"],
        ["HIST-123", "IMPORT", "Alice", "A3"],
    )
    response = admin_terminologie.post(
        reverse("auditeurs:import"), {"formation": formation.pk, "fichier": etudiants}, follow=True
    )
    assert response.status_code == 200 and "1 étudiant(s) créé(s)" in response.content.decode()
    assert Inscription.objects.filter(formation=formation, auditeur__matricule="HIST-123").exists()

    enseignants = xlsx_upload("formateurs.xlsx", ["numero", "nom", "prenom"], ["F-HIST-01", "IMPORT", "Jean"])
    response = admin_terminologie.post(
        reverse("formations:formateurs_import_page"), {"fichier": enseignants}, follow=True
    )
    assert response.status_code == 200 and "1 enseignant(s) importé(s)" in response.content.decode()
    assert Formateur.objects.filter(numero="F-HIST-01", nom="IMPORT").exists()


@pytest.mark.django_db
def test_exports_xlsx_gardent_feuilles_colonnes_et_parametres(admin_terminologie, parcours_historique):
    formation, groupe, auditeur, _, formateur, _ = parcours_historique
    for url in (
        reverse("formations:export_auditeurs", args=[formation.pk]),
        reverse("groupes:export_auditeurs", args=[groupe.pk]),
    ):
        response = admin_terminologie.get(url)
        assert response.status_code == 200 and "auditeurs_" in response["Content-Disposition"]
        workbook = load_workbook(BytesIO(response.content), data_only=True)
        assert workbook.sheetnames == ["Auditeurs"]
        sheet = workbook["Auditeurs"]
        assert sheet.cell(1, 1).value == "Export auditeurs"
        assert sheet.cell(3, 1).value == "N° d'inscription"
        assert sheet.cell(4, 1).value == auditeur.matricule

    for url in (
        reverse("seances:formation_export", args=[formation.pk]),
        reverse("seances:export", args=[groupe.pk]),
    ):
        response = admin_terminologie.get(f"{url}?format=formateurs")
        assert response.status_code == 200
        workbook = load_workbook(BytesIO(response.content), data_only=True)
        assert workbook.sheetnames == ["Formateurs"]
        sheet = workbook["Formateurs"]
        assert [cell.value for cell in sheet[1]][:3] == ["Numéro", "Nom", "Prénom"]
        assert any(row[0] == formateur.numero for row in sheet.iter_rows(min_row=2, values_only=True))


def test_diagnostics_affichent_enseignant_mais_conservent_leurs_cles():
    compteurs = Counter({"pas_formateur_matin": 3})
    _, dominants, _ = diagnostics.diag_dominant_planning(compteurs)
    assert dominants == frozenset({"formateurs"})
    raison = diagnostics.raison_echec_planning_aucune_minute_placee(compteurs, ["Salle"], None)
    assert "aucun enseignant disponible" in raison
    assert "pas_formateur_matin_et_soir=3" in diagnostics.raison_planning_avec_diag(raison, compteurs)


@pytest.mark.django_db
def test_contrats_api_locaux_conservent_les_cles_techniques(admin_terminologie, parcours_historique):
    _, _, auditeur, _, formateur, seance = parcours_historique
    response = admin_terminologie.get(reverse("api_seance_detail", args=[seance.pk]))
    assert response.status_code == 200
    assert response.json()["formateur_referentiel_id"] == formateur.pk
    assert response.json()["formateur_libelle"] == f"{formateur.nom} {formateur.prenom}"

    registre, _ = publier_seance(seance)
    response = admin_terminologie.get(reverse("interop_seance_attendus", args=[registre.seance_uuid]))
    assert response.status_code == 200
    data = response.json()
    assert data["effectif"] == 1
    assert data["etudiants_attendus"][0]["syget_auditeur_id"] == auditeur.pk
    assert data["etudiants_attendus"][0]["matricule"] == auditeur.matricule
    response = admin_terminologie.get(reverse("interop_seance_detail", args=[registre.seance_uuid]))
    assert response.status_code == 200
    assert response.json()["enseignant"]["syget_formateur_id"] == formateur.pk
    assert response.json()["enseignant"]["numero_badge"] == formateur.numero


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_migrations_de_libelles_preservent_donnees_relations_et_semestres(parcours_historique):
    formation, groupe, auditeur, _, formateur, seance = parcours_historique
    niveau = NiveauRef.objects.create(code="L-TERM", libelle="Niveau de test")
    semestre = SemestreRef.objects.create(numero=1, code="S-TERM", libelle="Semestre de test", niveau=niveau)
    association = ModuleTypeFormationNiveau.objects.create(
        module=seance.module, type_formation=formation.type_formation, semestre=semestre, volume_horaire_defaut=16
    )
    periode = formation.periodes.first()
    PeriodeProfilLMD.objects.create(periode=periode, semestre=semestre)
    profil = AuditeurProfilLMD.objects.create(auditeur=auditeur, niveau=niveau, injs_participant_id="PART-123")
    mapping = ExternalEntityMapping.objects.create(
        entity_type=ExternalEntityMapping.EntityType.AUDITEUR,
        syget_id=auditeur.pk,
        external_id="PART-123",
    )
    inscription_id = Inscription.objects.get(formation=formation, auditeur=auditeur).pk
    affectation_id = AffectationFormateurGroupe.objects.get(groupe=groupe, module=seance.module).pk
    tables = [Auditeur._meta.db_table, Formateur._meta.db_table, Groupe._meta.db_table, Seance._meta.db_table]
    with connection.cursor() as cursor:
        schemas_avant = {table: connection.introspection.get_table_description(cursor, table) for table in tables}

    # Revenir à l'état précédent, puis appliquer les migrations uniquement de libellés.
    old_targets = [
        ("auditeurs", "0003_auditeur_nouveaux_champs"),
        ("formations", "0037_alter_formationmodule_volume_horaire"),
        ("groupes", "0003_groupe_rythme_mensuel_inherit"),
        ("injs_lmd", "0001_initial"),
        ("parametrage", "0021_remove_moduletypeformationniveau_uniq_module_type_niveau_injs_and_more"),
        ("referentiels", "0006_alter_module_specialite"),
        ("seances", "0010_seance_formateur_referentiel"),
    ]
    try:
        MigrationExecutor(connection).migrate(old_targets)
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        with connection.cursor() as cursor:
            schemas_apres = {table: connection.introspection.get_table_description(cursor, table) for table in tables}
        assert schemas_apres == schemas_avant
        assert Auditeur.objects.get(pk=auditeur.pk).matricule == auditeur.matricule
        assert Formateur.objects.get(pk=formateur.pk).numero == formateur.numero
        assert Inscription.objects.get(pk=inscription_id).auditeur_id == auditeur.pk
        assert GroupeAuditeur.objects.filter(groupe=groupe, auditeur=auditeur).exists()
        assert AffectationFormateurGroupe.objects.get(pk=affectation_id).formateur_id == formateur.pk
        assert Seance.objects.get(pk=seance.pk).formateur_referentiel_id == formateur.pk
        assert AuditeurProfilLMD.objects.get(pk=profil.pk).niveau_id == niveau.pk
        assert ExternalEntityMapping.objects.get(pk=mapping.pk).entity_type == "AUDITEUR"
        assert ModuleTypeFormationNiveau.objects.get(pk=association.pk).semestre_id == semestre.pk
        assert PeriodeProfilLMD.objects.get(periode=periode).semestre_id == semestre.pk
    finally:
        # Ne jamais laisser la base des autres tests sur un état de migrations ancien.
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.mark.django_db
def test_libelles_niveau_remplacent_grade_dans_les_listes(admin_terminologie, parcours_historique):
    """Le vocabulaire affiché est « Niveau », sans renommer les champs techniques."""
    from apps.parametrage.models import Grade

    formation, groupe, auditeur, _, _, _ = parcours_historique
    Grade.objects.update_or_create(libelle="A3", defaults={"ordre": 1, "actif": True})
    auditeur.grade = "A3"
    auditeur.save(update_fields=["grade"])

    html = admin_terminologie.get(reverse("auditeurs:list")).content.decode()
    assert "<th>Niveau</th>" in html and "<th>Grade</th>" not in html

    html = admin_terminologie.get(reverse("auditeurs:detail", args=[auditeur.pk])).content.decode()
    assert "NIVEAU-GROUPE" in html and "GRADE" not in html

    html = admin_terminologie.get(reverse("auditeurs:create")).content.decode()
    assert ">Niveau</label>" in html and ">Grade</label>" not in html

    html = admin_terminologie.get(reverse("groupes:list", args=[formation.pk])).content.decode()
    assert "<th>Niveau</th>" in html and "<th>Grade</th>" not in html
    assert "Mixage des niveaux (par catégorie)" in html

    html = admin_terminologie.get(reverse("groupes:membre_add", args=[groupe.pk])).content.decode()
    assert "<th>Niveau</th>" in html and "<th>Grade</th>" not in html

    html = admin_terminologie.get(reverse("formations:detail", args=[formation.pk])).content.decode()
    assert ">Niveaux administratifs</label>" in html and ">Grades administratifs</label>" not in html
    assert "<th>Niveau</th>" in html

    # Les identifiants techniques et les valeurs historiques ne changent pas.
    assert Auditeur._meta.get_field("grade").column == "grade"
    assert Groupe.objects.get(pk=groupe.pk).nom == groupe.nom


@pytest.mark.django_db
def test_parametrage_distingue_niveau_administratif_et_niveau_academique(
    admin_terminologie, module_referentiel, type_formation
):
    from apps.parametrage.models import Grade, ModuleTypeFormation

    Grade.objects.update_or_create(libelle="A3", defaults={"ordre": 1, "actif": True})
    for grade_cible, volume in (("", 20), ("A3", 16)):
        ModuleTypeFormation.objects.update_or_create(
            module=module_referentiel,
            type_formation=type_formation,
            grade_cible=grade_cible,
            defaults={"volume_horaire_defaut": volume},
        )
    ModuleTypeFormationNiveau.objects.update_or_create(
        module=module_referentiel, type_formation=type_formation, volume_horaire_defaut=20
    )

    html = " ".join(admin_terminologie.get(reverse("parametrage:index")).content.decode().split())
    assert "Niveau administratif — tous (historique) : 20h" in html
    assert "Niveau administratif A3 (historique) : 16h" in html
    assert "Niveau — tous : 20h" in html
    assert f"{type_formation.code} / Niveau administratif — tous (historique)" in html
    assert f"{type_formation.code} / Niveau — tous" in html
    assert "Grade — tous" not in html and "Grade A3" not in html
    assert "Gérer les niveaux administratifs historiques" in html
    assert "Niveaux administratifs</legend>" in html


@pytest.mark.django_db
def test_exports_planning_et_etudiants_utilisent_les_intitules_niveau(admin_terminologie, parcours_historique):
    from apps.parametrage.models import Grade

    formation, groupe, auditeur, _, formateur, _ = parcours_historique
    Grade.objects.update_or_create(libelle="A3", defaults={"ordre": 1, "actif": True})
    auditeur.grade = "A3"
    auditeur.save(update_fields=["grade"])

    response = admin_terminologie.get(f"{reverse('seances:formation_export', args=[formation.pk])}?format=formateurs")
    assert response.status_code == 200
    sheet = load_workbook(BytesIO(response.content), data_only=True)["Formateurs"]
    entetes = [cell.value for cell in sheet[1]]
    assert "Niveau" in entetes and "Grade" not in entetes
    assert any(row[0] == formateur.numero for row in sheet.iter_rows(min_row=2, values_only=True))

    response = admin_terminologie.get(reverse("formations:export_auditeurs", args=[formation.pk]))
    sheet = load_workbook(BytesIO(response.content), data_only=True)["Auditeurs"]
    entetes = [cell.value for cell in sheet[3]]
    assert "Niveau" in entetes and "Niveau-Groupe" in entetes
    assert "Grade" not in entetes and "Grade-Groupe" not in entetes


@pytest.mark.django_db
def test_import_accepte_la_colonne_niveau_comme_alias_de_grade(admin_terminologie, parcours_historique):
    """Une colonne « NIVEAU » est acceptée ; d'anciens fichiers « GRADE » restent acceptés."""
    from apps.parametrage.models import Grade

    formation = parcours_historique[0]
    Grade.objects.update_or_create(libelle="A3", defaults={"ordre": 1, "actif": True})
    fichier = xlsx_upload(
        "auditeurs-niveau.xlsx",
        ["N° INSCRIPTION", "NOM", "PRÉNOM(S)", "NIVEAU"],
        ["NIV-001", "ALIAS", "Béatrice", "A3"],
    )
    response = admin_terminologie.post(
        reverse("auditeurs:import"), {"formation": formation.pk, "fichier": fichier}, follow=True
    )
    assert response.status_code == 200
    assert "1 étudiant(s) créé(s)" in response.content.decode()
    assert Auditeur.objects.get(matricule="NIV-001").grade == "A3"
