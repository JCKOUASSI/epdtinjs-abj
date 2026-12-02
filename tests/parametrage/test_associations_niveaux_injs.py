"""Associations académiques INJS : référentiel, conservation et usage opérationnel."""

import datetime
from io import BytesIO

import pytest
from openpyxl import load_workbook
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.urls import reverse

from apps.formations.models import FormationModule
from apps.formations.repositories import FormationModuleRepository, FormationRepository
from apps.formations.services import FormationService
from apps.groupes.models import ConfigGroupe, Groupe, GroupeAuditeur, JourCours
from apps.injs_lmd.models import FormationProfilLMD, GroupeProfilLMD, NiveauRef
from apps.injs_lmd.services.importer import importer_referentiel_officiel_injs
from apps.parametrage.forms import ModuleTypeFormationForm
from apps.parametrage.models import Batiment, Grade, ModuleTypeFormation, ModuleTypeFormationNiveau, Salle, Site
from apps.parametrage.services import (
    ModuleParametrageService,
    niveau_formation_id,
    niveau_groupe_id,
    resoudre_association_niveau,
    volume_horaire_effectif_formation_module_pour_dispatch,
)
from apps.referentiels.models import Module
from apps.referentiels.repositories import ModuleRepository, TypeFormationRepository
from apps.seances.excel_export import ExportSeancesService
from apps.seances.models import Seance
from apps.seances.repositories import SeanceRepository
from apps.seances.services import PlanningService
from apps.simulation.services import _volume_horaire_formation_module


@pytest.fixture
def admin_client(client, db):
    user = get_user_model().objects.create_superuser("admin_assoc_niveaux", "admin@example.test", "testpass123")
    client.force_login(user)
    return client


def associer(client, module, type_formation, niveaux=None, volume=20):
    data = {
        "association_mode": "niveaux",
        "module": module.pk,
        "type_formation": type_formation.pk,
        "volume_horaire_defaut": volume,
    }
    if niveaux is not None:
        data["niveaux_cibles"] = niveaux
    return client.post(reverse("parametrage:module_associer"), data, follow=True)


def section_formulaire(response):
    return response.content.decode().split('id="module-association-form"', 1)[1].split("</form>", 1)[0]


def ajouter_module(client, formation, module, site):
    return client.post(
        reverse("formations:module_add", args=[formation.pk]),
        {
            "modules": [module.pk],
            "periode": formation.periodes.first().pk,
            "grade_cible": ["__ALL__"],
            "creneau_mode": "matin_et_soir",
            "sites": [site.pk],
        },
    )


def configurer_groupe(formation, nom="Groupe INJS"):
    groupe = Groupe.objects.create(formation=formation, nom=nom, max_auditeurs=25)
    ConfigGroupe.objects.create(
        groupe=groupe,
        matin_actif=True,
        matin_heure_debut=datetime.time(8, 0),
        matin_heure_fin=datetime.time(12, 0),
        soir_actif=False,
        soir_heure_debut=datetime.time(13, 0),
        soir_heure_fin=datetime.time(17, 0),
    )
    JourCours.objects.create(groupe=groupe, jour=0)
    return groupe


@pytest.mark.django_db
def test_selecteur_lit_les_niveaux_actifs_ordonnes_et_s_actualise(admin_client):
    grade = Grade.objects.create(libelle="ANCIEN", ordre=1)
    master = NiveauRef.objects.create(code="M1", libelle="Master 1", ordre=4)
    licence = NiveauRef.objects.create(code="L1", libelle="Licence 1", ordre=1)
    inactive = NiveauRef.objects.create(code="L2", libelle="Licence 2", ordre=2, actif=False)

    response = admin_client.get(reverse("parametrage:index"))
    form = section_formulaire(response)
    assert "Niveaux académiques INJS concernés" in form
    assert 'name="niveaux_cibles"' in form
    assert 'name="association_mode" value="niveaux"' in form
    assert 'name="grade_cible"' not in form
    assert "ANCIEN" not in form and "Licence 2" not in form
    assert form.index("L1 — Licence 1") < form.index("M1 — Master 1")
    assert reverse("injs_lmd:referentiel_dashboard") + "#niveaux-academiques" in form

    licence.libelle = "Licence première année"
    licence.save(update_fields=["libelle"])
    master.actif = False
    master.save(update_fields=["actif"])
    doctorat = NiveauRef.objects.create(code="D1", libelle="Doctorat 1", ordre=6)
    form = section_formulaire(admin_client.get(reverse("parametrage:index")))
    assert "Licence première année" in form and "D1 — Doctorat 1" in form
    assert "M1 — Master 1" not in form and "Licence 2" not in form
    choices = dict(ModuleTypeFormationForm().fields["niveaux_cibles"].choices)
    assert str(licence.pk) in choices and str(doctorat.pk) in choices
    assert str(master.pk) not in choices and str(inactive.pk) not in choices
    assert grade.libelle not in choices


@pytest.mark.django_db
def test_import_officiel_alimente_le_selecteur_sans_liste_figee(admin_client):
    importer_referentiel_officiel_injs(annee_code="2026-2027")
    form = section_formulaire(admin_client.get(reverse("parametrage:index")))
    niveaux = NiveauRef.objects.filter(actif=True).order_by("ordre", "code")
    assert list(niveaux.values_list("code", flat=True)) == ["L1", "L2", "L3", "M1", "M2"]
    for niveau in niveaux:
        assert f"{niveau.code} — {niveau.libelle}" in form
        assert f'value="{niveau.pk}"' in form


@pytest.mark.django_db
def test_referentiel_vide_explique_que_seule_la_regle_generale_est_disponible(admin_client):
    form = section_formulaire(admin_client.get(reverse("parametrage:index")))
    assert "Aucun niveau actif" in form
    assert "Tous les niveaux" in form
    assert "y compris pour les niveaux ajoutés plus tard" in form


@pytest.mark.django_db
def test_enregistre_met_a_jour_et_affiche_les_niveaux_sans_toucher_aux_grades(
    admin_client, module_referentiel, type_formation
):
    l1 = NiveauRef.objects.create(code="L1", libelle="Licence 1", ordre=1)
    m1 = NiveauRef.objects.create(code="M1", libelle="Master 1", ordre=4)
    historique = ModuleTypeFormation.objects.create(
        module=module_referentiel, type_formation=type_formation, grade_cible="A3", volume_horaire_defaut=11
    )
    response = associer(admin_client, module_referentiel, type_formation, [l1.pk, m1.pk], 24)
    assert "Association enregistrée pour les niveaux INJS : L1, M1" in response.content.decode()
    associations = ModuleTypeFormationNiveau.objects.filter(module=module_referentiel).order_by("niveau__ordre")
    assert list(associations.values_list("niveau_id", "volume_horaire_defaut")) == [(l1.pk, 24), (m1.pk, 24)]
    historique.refresh_from_db()
    assert historique.grade_cible == "A3" and historique.volume_horaire_defaut == 11
    html = response.content.decode()
    assert "Niveau L1" in html and "Niveau M1" in html and "Niveau administratif A3" in html
    assert reverse("parametrage:module_niveau_dissocier", args=[associations.first().pk]) in html

    associer(admin_client, module_referentiel, type_formation, [l1.pk], 32)
    assert ModuleTypeFormationNiveau.objects.count() == 2
    assert ModuleTypeFormationNiveau.objects.get(niveau=l1).volume_horaire_defaut == 32
    assert ModuleTypeFormationNiveau.objects.get(niveau=m1).volume_horaire_defaut == 24
    l1.code = "L1-NOUVEAU"
    l1.save(update_fields=["code"])
    assert "Niveau L1-NOUVEAU" in admin_client.get(reverse("parametrage:index")).content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize("selection", [None, [], ["__ALL__"], ["__ALL__", "1"]])
def test_tous_niveaux_cree_une_regle_generale_durable(admin_client, module_referentiel, type_formation, selection):
    l1 = NiveauRef.objects.create(code="L1", libelle="Licence 1")
    selection = [l1.pk if value == "1" else value for value in selection] if selection is not None else None
    response = associer(admin_client, module_referentiel, type_formation, selection, 22)
    assert "tous les niveaux académiques INJS" in response.content.decode()
    regle = ModuleTypeFormationNiveau.objects.get(module=module_referentiel, niveau=None)
    assert regle.volume_horaire_defaut == 22
    assert ModuleTypeFormationNiveau.objects.count() == 1
    l2 = NiveauRef.objects.create(code="L2", libelle="Licence 2")
    resolution = resoudre_association_niveau(module_referentiel.pk, type_formation.pk, l2.pk)
    assert resolution.utilise_niveaux and resolution.association.pk == regle.pk
    associer(admin_client, module_referentiel, type_formation, ["__ALL__"], 28)
    assert ModuleTypeFormationNiveau.objects.count() == 1
    regle.refresh_from_db()
    assert regle.volume_horaire_defaut == 28


@pytest.mark.django_db
def test_regle_precise_prime_sur_tous_et_niveau_inactif_conserve_les_associations(
    admin_client, module_referentiel, type_formation
):
    l1 = NiveauRef.objects.create(code="L1", libelle="Licence 1")
    associer(admin_client, module_referentiel, type_formation, ["__ALL__"], 20)
    associer(admin_client, module_referentiel, type_formation, [l1.pk], 32)
    result = resoudre_association_niveau(module_referentiel.pk, type_formation.pk, l1.pk)
    assert result.association.niveau_id == l1.pk
    assert result.association.volume_horaire_defaut == 32
    l1.actif = False
    l1.save(update_fields=["actif"])
    assert str(l1.pk) not in dict(ModuleTypeFormationForm().fields["niveaux_cibles"].choices)
    assert (
        resoudre_association_niveau(module_referentiel.pk, type_formation.pk, l1.pk).association.pk
        == result.association.pk
    )
    assert "Niveau L1 (inactif)" in admin_client.get(reverse("parametrage:index")).content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize("selection", [["A3"], ["999999"], ["__ALL__", "999999"]])
def test_valeurs_falsifiees_ne_creent_aucune_association(admin_client, module_referentiel, type_formation, selection):
    response = associer(admin_client, module_referentiel, type_formation, selection)
    assert "Association non enregistrée" in response.content.decode()
    assert not ModuleTypeFormationNiveau.objects.exists()
    assert not ModuleTypeFormation.objects.exists()


@pytest.mark.django_db
def test_niveau_inactif_et_ciblage_mixte_sont_refuses(admin_client, module_referentiel, type_formation):
    niveau = NiveauRef.objects.create(code="L1", libelle="Licence 1", actif=False)
    response = associer(admin_client, module_referentiel, type_formation, [niveau.pk])
    assert "Association non enregistrée" in response.content.decode()
    response = admin_client.post(
        reverse("parametrage:module_associer"),
        {
            "association_mode": "niveaux",
            "module": module_referentiel.pk,
            "type_formation": type_formation.pk,
            "grade_cible": ["A3"],
            "volume_horaire_defaut": 20,
        },
        follow=True,
    )
    assert "choisissez un ciblage par niveau ou par grade" in response.content.decode()
    assert not ModuleTypeFormationNiveau.objects.exists() and not ModuleTypeFormation.objects.exists()


@pytest.mark.django_db
def test_unicite_et_protection_referentielle(module_referentiel, type_formation):
    niveau = NiveauRef.objects.create(code="L1", libelle="Licence 1")
    args = {"module": module_referentiel, "type_formation": type_formation, "volume_horaire_defaut": 20}
    ModuleTypeFormationNiveau.objects.create(niveau=niveau, **args)
    ModuleTypeFormationNiveau.objects.create(niveau=None, **args)
    for cible in [niveau, None]:
        with pytest.raises(IntegrityError), transaction.atomic():
            ModuleTypeFormationNiveau.objects.create(niveau=cible, **args)
    with pytest.raises(ProtectedError), transaction.atomic():
        niveau.delete()
    assert NiveauRef.objects.filter(pk=niveau.pk).exists()


@pytest.mark.django_db
def test_permissions_et_suppression_independante(client, admin_client, module_referentiel, type_formation):
    niveau = NiveauRef.objects.create(code="L1", libelle="Licence 1")
    ancien = ModuleTypeFormation.objects.create(
        module=module_referentiel, type_formation=type_formation, grade_cible="A3", volume_horaire_defaut=10
    )
    associer(admin_client, module_referentiel, type_formation, [niveau.pk])
    association = ModuleTypeFormationNiveau.objects.get()
    user = get_user_model().objects.create_user("lecture_associations", password="testpass123")
    user.user_permissions.add(
        Permission.objects.get(content_type__app_label="parametrage", codename="view_parametregeneral")
    )
    client.force_login(user)
    assert client.get(reverse("parametrage:index")).status_code == 200
    assert client.post(reverse("parametrage:module_niveau_dissocier", args=[association.pk])).status_code == 403
    response = client.post(
        reverse("parametrage:module_associer"),
        {
            "association_mode": "niveaux",
            "module": module_referentiel.pk,
            "type_formation": type_formation.pk,
            "niveaux_cibles": [niveau.pk],
            "volume_horaire_defaut": 20,
        },
    )
    assert response.status_code == 403
    admin_client.force_login(get_user_model().objects.get(username="admin_assoc_niveaux"))
    assert admin_client.post(reverse("parametrage:module_niveau_dissocier", args=[association.pk])).status_code == 302
    assert not ModuleTypeFormationNiveau.objects.exists()
    assert ModuleTypeFormation.objects.filter(pk=ancien.pk, grade_cible="A3").exists()


@pytest.mark.django_db
def test_formulaire_historique_reste_separe_et_utilisable(admin_client, module_referentiel, type_formation):
    Grade.objects.update_or_create(libelle="A3", defaults={"ordre": 1, "actif": True})
    NiveauRef.objects.create(code="L1", libelle="Licence 1")
    html = admin_client.get(reverse("parametrage:index")).content.decode()
    assert 'id="grades-historiques"' in html
    assert 'name="association_mode" value="grades_historiques"' in html
    response = admin_client.post(
        reverse("parametrage:module_associer"),
        {
            "association_mode": "grades_historiques",
            "module": module_referentiel.pk,
            "type_formation": type_formation.pk,
            "grade_cible": ["A3"],
            "volume_horaire_defaut": 16,
        },
        follow=True,
    )
    assert "Association historique enregistrée" in response.content.decode()
    historique = ModuleTypeFormation.objects.get(module=module_referentiel, type_formation=type_formation)
    assert historique.grade_cible == "A3" and historique.volume_horaire_defaut == 16
    assert not ModuleTypeFormationNiveau.objects.exists()


@pytest.mark.django_db
def test_roles_applicatifs_conservent_les_droits_d_association(client, module_referentiel, type_formation):
    call_command("seed_roles", verbosity=0)
    niveau = NiveauRef.objects.create(code="L1", libelle="Licence 1")
    admin = get_user_model().objects.create_user("administrateur_edt", password="testpass123")
    admin.groups.add(Group.objects.get(name="ADMIN_EDT"))
    assert admin.has_perm("parametrage.add_moduletypeformationniveau")
    client.force_login(admin)
    response = associer(client, module_referentiel, type_formation, [niveau.pk])
    assert "Association enregistrée pour les niveaux INJS" in response.content.decode()
    association = ModuleTypeFormationNiveau.objects.get()
    assert client.post(reverse("parametrage:module_niveau_dissocier", args=[association.pk])).status_code == 302
    assert not ModuleTypeFormationNiveau.objects.exists()

    gestionnaire = get_user_model().objects.create_user("gestionnaire_edt", password="testpass123")
    gestionnaire.groups.add(Group.objects.get(name="GESTIONNAIRE_EDT"))
    assert gestionnaire.has_perm("parametrage.view_moduletypeformationniveau")
    assert not gestionnaire.has_perm("parametrage.add_moduletypeformationniveau")
    client.force_login(gestionnaire)
    response = client.post(
        reverse("parametrage:module_associer"),
        {
            "association_mode": "niveaux",
            "module": module_referentiel.pk,
            "type_formation": type_formation.pk,
            "niveaux_cibles": [niveau.pk],
            "volume_horaire_defaut": 20,
        },
    )
    assert response.status_code == 403
    assert not ModuleTypeFormationNiveau.objects.exists()


@pytest.mark.django_db
def test_enregistrement_multiniveau_est_atomique(monkeypatch, module_referentiel, type_formation):
    l1 = NiveauRef.objects.create(code="L1", libelle="Licence 1")
    l2 = NiveauRef.objects.create(code="L2", libelle="Licence 2")
    manager = ModuleTypeFormationNiveau.objects
    original = manager.update_or_create

    def echouer_au_second_niveau(**kwargs):
        if kwargs["niveau_id"] == l2.pk:
            raise RuntimeError("échec simulé")
        return original(**kwargs)

    monkeypatch.setattr(manager, "update_or_create", echouer_au_second_niveau)
    service = ModuleParametrageService(ModuleRepository(), TypeFormationRepository())
    with pytest.raises(RuntimeError, match="échec simulé"):
        service.associer_niveaux(
            module_id=module_referentiel.pk,
            type_formation_id=type_formation.pk,
            niveau_ids=[l1.pk, l2.pk],
            volume_horaire_defaut=20,
        )
    assert not ModuleTypeFormationNiveau.objects.exists()


@pytest.mark.django_db
def test_formation_et_planning_utilisent_le_niveau_sans_le_confondre_avec_le_grade(
    admin_client, formation, module_referentiel, auditeur
):
    l1 = NiveauRef.objects.create(code="L1", libelle="Licence 1", ordre=1)
    l2 = NiveauRef.objects.create(code="L2", libelle="Licence 2", ordre=2)
    l3 = NiveauRef.objects.create(code="L3", libelle="Licence 3", ordre=3)
    profil = FormationProfilLMD.objects.create(formation=formation, est_cursus_lmd=True, niveau=l1)
    ancien = ModuleTypeFormation.objects.create(
        module=module_referentiel, type_formation=formation.type_formation, grade_cible="A3", volume_horaire_defaut=40
    )
    associer(admin_client, module_referentiel, formation.type_formation, [l1.pk], 12)
    associer(admin_client, module_referentiel, formation.type_formation, [l2.pk], 20)
    site = Site.objects.create(nom="Campus INJS", actif=True)
    batiment = Batiment.objects.create(site=site, nom="Bâtiment INJS", actif=True)
    Salle.objects.create(batiment=batiment, nom="Salle INJS", capacite_max=40, actif=True)

    detail = admin_client.get(reverse("formations:detail", args=[formation.pk]))
    assert {item["id"] for item in detail.context["modules_catalog_data"]} == {module_referentiel.pk}
    assert detail.context["module_volumes_data"] == [
        {"module_id": module_referentiel.pk, "grade_cible": "", "volume_horaire_defaut": 12, "niveau_injs": True}
    ]
    response = ajouter_module(admin_client, formation, module_referentiel, site)
    assert response.status_code == 302
    fm = FormationModule.objects.get(formation=formation, module=module_referentiel)
    assert fm.grade_cible == "" and fm.volume_horaire is None
    assert auditeur.grade == "A3"  # le niveau L1 n'a pas été stocké comme grade

    groupe = configurer_groupe(formation)
    GroupeAuditeur.objects.create(groupe=groupe, auditeur=auditeur)
    service = PlanningService(SeanceRepository())
    seances = service.generer_pour_groupe(groupe.pk)
    assert len(seances) == 3
    assert all(s.module_id == module_referentiel.pk for s in seances)
    assert _volume_horaire_formation_module(fm, formation.type_formation_id) == 12
    assert ExportSeancesService._volume_horaire_ligne_onglet_formations(fm, formation, "A3", niveau_id=l1.pk) == 12
    export = ExportSeancesService(SeanceRepository()).exporter(groupe.pk, format_export="cours")
    assert load_workbook(BytesIO(export), data_only=True)["Formations"].cell(2, 9).value == 12

    # Une requalification utilise le volume du nouveau niveau, sans écraser la règle de grade historique.
    profil.niveau = l2
    profil.save(update_fields=["niveau"])
    formation.refresh_from_db()
    fm.refresh_from_db()
    assert niveau_formation_id(formation) == l2.pk
    assert _volume_horaire_formation_module(fm, formation.type_formation_id) == 20
    assert (
        volume_horaire_effectif_formation_module_pour_dispatch(
            module_referentiel.pk, fm.volume_horaire, formation.type_formation_id, "A3", niveau_id=l2.pk
        )
        == 20
    )
    # Régénérer par le service : il détache et réconcilie les registres.
    assert len(service.generer_pour_groupe(groupe.pk)) == 5
    export = ExportSeancesService(SeanceRepository()).exporter(groupe.pk, format_export="cours")
    assert load_workbook(BytesIO(export), data_only=True)["Formations"].cell(2, 9).value == 20
    ancien.refresh_from_db()
    assert ancien.grade_cible == "A3" and ancien.volume_horaire_defaut == 40

    # Un groupe disposant de son propre niveau suit celui-ci ; un niveau non associé est refusé.
    groupe_profil = GroupeProfilLMD.objects.create(groupe=groupe, niveau=l1)
    groupe = Groupe.objects.get(pk=groupe.pk)
    assert niveau_groupe_id(groupe) == l1.pk
    groupe_profil.niveau = l3
    groupe_profil.save(update_fields=["niveau"])
    ids_avant_refus = set(Seance.objects.filter(groupe=groupe).values_list("pk", flat=True))
    with pytest.raises(ValueError, match="Aucun module planifiable"):
        service.generer_pour_groupe(groupe.pk)
    assert set(Seance.objects.filter(groupe=groupe).values_list("pk", flat=True)) == ids_avant_refus


@pytest.mark.django_db
def test_tous_niveaux_fonctionne_sans_qualification_et_pour_un_groupe_avec_grade(
    admin_client, formation, module_referentiel, auditeur
):
    associer(admin_client, module_referentiel, formation.type_formation, ["__ALL__"], 8)
    site = Site.objects.create(nom="Site sans niveau")
    batiment = Batiment.objects.create(site=site, nom="Bâtiment")
    Salle.objects.create(batiment=batiment, nom="Salle", capacite_max=40)
    detail = admin_client.get(reverse("formations:detail", args=[formation.pk]))
    assert {item["id"] for item in detail.context["modules_catalog_data"]} == {module_referentiel.pk}
    assert ajouter_module(admin_client, formation, module_referentiel, site).status_code == 302
    groupe = configurer_groupe(formation, "Groupe sans qualification")
    GroupeAuditeur.objects.create(groupe=groupe, auditeur=auditeur)
    seances = PlanningService(SeanceRepository()).generer_pour_groupe(groupe.pk)
    assert len(seances) == 2 and all(s.module_id == module_referentiel.pk for s in seances)


@pytest.mark.django_db
def test_ajout_multiple_est_atomique_si_un_module_est_incompatible(admin_client, formation, specialite_generale):
    l1 = NiveauRef.objects.create(code="L1", libelle="Licence 1")
    l2 = NiveauRef.objects.create(code="L2", libelle="Licence 2")
    FormationProfilLMD.objects.create(formation=formation, niveau=l1)
    valide = Module.objects.create(titre="A — module valide", specialite=specialite_generale)
    invalide = Module.objects.create(titre="Z — module incompatible", specialite=specialite_generale)
    associer(admin_client, valide, formation.type_formation, [l1.pk], 12)
    associer(admin_client, invalide, formation.type_formation, [l2.pk], 20)
    site = Site.objects.create(nom="Campus atomique")
    response = admin_client.post(
        reverse("formations:module_add", args=[formation.pk]),
        {
            "modules": [valide.pk, invalide.pk],
            "periode": formation.periodes.first().pk,
            "grade_cible": ["__ALL__"],
            "creneau_mode": "matin_et_soir",
            "sites": [site.pk],
        },
    )
    assert response.status_code == 200
    assert "n&#x27;est pas associé au niveau académique INJS" in response.content.decode()
    assert not FormationModule.objects.filter(formation=formation).exists()


@pytest.mark.django_db
def test_un_niveau_non_associe_est_absent_du_catalogue_et_refuse_cote_serveur(
    admin_client, formation, module_referentiel
):
    l1 = NiveauRef.objects.create(code="L1", libelle="Licence 1")
    l2 = NiveauRef.objects.create(code="L2", libelle="Licence 2", ordre=2)
    associer(admin_client, module_referentiel, formation.type_formation, [l1.pk], 12)
    profil = FormationProfilLMD.objects.create(formation=formation, niveau=l2)
    site = Site.objects.create(nom="Campus INJS")
    detail = admin_client.get(reverse("formations:detail", args=[formation.pk]))
    assert not detail.context["modules_catalog_data"]
    response = ajouter_module(admin_client, formation, module_referentiel, site)
    assert response.status_code == 200
    assert "n&#x27;est pas associé au niveau académique INJS" in response.content.decode()
    assert not FormationModule.objects.filter(formation=formation, module=module_referentiel).exists()

    # Un volume fixe transmis à l'API de service ne contourne pas la restriction.
    service = FormationService(FormationRepository(), FormationModuleRepository())
    with pytest.raises(ValueError, match="niveau académique INJS"):
        service.ajouter_module(formation.pk, module_referentiel.pk, volume_horaire=99, site_noms=[site.nom])
    profil.delete()
    detail = admin_client.get(reverse("formations:detail", args=[formation.pk]))
    assert not detail.context["modules_catalog_data"]
    response = ajouter_module(admin_client, formation, module_referentiel, site)
    assert "Renseignez le niveau académique de la formation" in response.content.decode()


@pytest.mark.django_db
def test_regles_historiques_restent_actives_pour_une_formation_non_qualifiee(
    admin_client, formation, module_referentiel
):
    l1 = NiveauRef.objects.create(code="L1", libelle="Licence 1")
    historique = ModuleTypeFormation.objects.create(
        module=module_referentiel, type_formation=formation.type_formation, grade_cible="A3", volume_horaire_defaut=28
    )
    associer(admin_client, module_referentiel, formation.type_formation, [l1.pk], 12)
    resolution = resoudre_association_niveau(module_referentiel.pk, formation.type_formation_id, None)
    assert not resolution.utilise_niveaux
    detail = admin_client.get(reverse("formations:detail", args=[formation.pk]))
    assert {item["id"] for item in detail.context["modules_catalog_data"]} == {module_referentiel.pk}
    assert detail.context["module_volumes_data"][0]["grade_cible"] == "A3"
    assert detail.context["module_volumes_data"][0]["volume_horaire_defaut"] == historique.volume_horaire_defaut
    assert (
        volume_horaire_effectif_formation_module_pour_dispatch(
            module_referentiel.pk, None, formation.type_formation_id, "A3"
        )
        == 28
    )
