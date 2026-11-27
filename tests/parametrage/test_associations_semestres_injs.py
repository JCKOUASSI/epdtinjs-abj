"""Associations de modules aux semestres du référentiel INJS et usage par période."""

import datetime
from io import BytesIO

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.models.deletion import ProtectedError
from django.urls import reverse
from openpyxl import load_workbook

from apps.formations.models import FormationModule, FormationPeriode
from apps.formations.repositories import FormationModuleRepository, FormationRepository
from apps.formations.services import FormationService
from apps.groupes.models import ConfigGroupe, Groupe, GroupeAuditeur, JourCours
from apps.injs_lmd.models import (
    ECUERef,
    EcoleRef,
    FiliereRef,
    FormationModuleProfilLMD,
    FormationProfilLMD,
    GroupeProfilLMD,
    MaquetteLMDRef,
    MentionRef,
    NiveauRef,
    PeriodeProfilLMD,
    SemestreRef,
    UniteEnseignementRef,
)
from apps.injs_lmd.services.sync_presences import construire_payload_synchronisation, synchroniser_snapshot_registre
from apps.parametrage.forms import ModuleTypeFormationForm
from apps.parametrage.models import Batiment, ModuleTypeFormation, ModuleTypeFormationNiveau, Salle, Site
from apps.parametrage.services import (
    ModuleParametrageService,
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
    user = get_user_model().objects.create_superuser("admin_semestres", "semestres@example.test", "testpass123")
    client.force_login(user)
    return client


@pytest.fixture
def refs(db):
    l1 = NiveauRef.objects.create(code="L1", libelle="Licence 1", ordre=1)
    l2 = NiveauRef.objects.create(code="L2", libelle="Licence 2", ordre=2)
    s1 = SemestreRef.objects.create(numero=1, code="S1", libelle="Semestre 1", niveau=l1)
    s2 = SemestreRef.objects.create(numero=2, code="S2", libelle="Semestre 2", niveau=l1)
    s3 = SemestreRef.objects.create(numero=3, code="S3", libelle="Semestre 3", niveau=l2)
    return l1, l2, s1, s2, s3


def associer(client, module, type_formation, *, niveaux=None, semestres=None, volume=20):
    data = {
        "association_mode": "niveaux",
        "module": module.pk,
        "type_formation": type_formation.pk,
        "volume_horaire_defaut": volume,
    }
    if niveaux is not None:
        data["niveaux_cibles"] = niveaux
    if semestres is not None:
        data["semestres_cibles"] = semestres
    return client.post(reverse("parametrage:module_associer"), data, follow=True)


def section_formulaire(response):
    return response.content.decode().split('id="module-association-form"', 1)[1].split("</form>", 1)[0]


def parametrer_periode(client, formation, periode, semestre):
    return client.post(
        reverse("formations:periode_edit", args=[formation.pk, periode.pk]),
        {
            "libelle": periode.libelle,
            "date_debut": periode.date_debut.isoformat(),
            "date_fin": periode.date_fin.isoformat(),
            "rythme_mensuel": periode.rythme_mensuel,
            "semestre": semestre.pk if semestre else "",
        },
        follow=True,
    )


def groupe_planifiable(formation, auditeur):
    groupe = Groupe.objects.create(formation=formation, nom="Groupe semestre", max_auditeurs=25)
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
    GroupeAuditeur.objects.create(groupe=groupe, auditeur=auditeur)
    return groupe


@pytest.mark.django_db
def test_selecteur_semestres_suit_le_referentiel_et_se_trouve_sous_les_niveaux(admin_client, refs):
    l1, l2, s1, s2, s3 = refs
    s2.actif = False
    s2.save(update_fields=["actif"])
    l2.actif = False
    l2.save(update_fields=["actif"])
    response = admin_client.get(reverse("parametrage:index"))
    form = section_formulaire(response)
    assert form.index("Niveaux académiques INJS concernés") < form.index(">Semestres</legend>")
    assert 'name="semestres_cibles"' in form
    assert "S1 — Semestre 1 (L1)" in form
    assert "S2 — Semestre 2" not in form and "S3 — Semestre 3" not in form
    assert "Tous les semestres" in form
    assert reverse("injs_lmd:referentiel_dashboard") + "#semestres" in form

    s1.libelle = "Libellé mis à jour"
    s1.save(update_fields=["libelle"])
    s2.actif = True
    s2.save(update_fields=["actif"])
    nouveau = SemestreRef.objects.create(numero=4, code="S4", libelle="Semestre ajouté", niveau=l1)
    form = section_formulaire(admin_client.get(reverse("parametrage:index")))
    assert "S1 — Libellé mis à jour (L1)" in form
    assert form.index("S1 —") < form.index("S2 —") < form.index("S4 —")
    assert f'value="{nouveau.pk}"' in form
    assert str(s3.pk) not in dict(ModuleTypeFormationForm().fields["semestres_cibles"].choices)
    dashboard = admin_client.get(reverse("injs_lmd:referentiel_dashboard")).content.decode()
    assert 'id="semestres"' in dashboard and "Libellé mis à jour" in dashboard and "Semestre ajouté" in dashboard


@pytest.mark.django_db
def test_semestres_persistes_mis_a_jour_et_supprimes_independamment_des_regles_existantes(
    admin_client, module_referentiel, type_formation, refs
):
    l1, l2, s1, s2, _ = refs
    historique = ModuleTypeFormation.objects.create(
        module=module_referentiel, type_formation=type_formation, grade_cible="A3", volume_horaire_defaut=40
    )
    regle_niveau = ModuleTypeFormationNiveau.objects.create(
        module=module_referentiel, type_formation=type_formation, niveau=l2, volume_horaire_defaut=30
    )
    response = associer(
        admin_client, module_referentiel, type_formation, niveaux=[l1.pk], semestres=[s1.pk, s2.pk], volume=12
    )
    assert "Association enregistrée pour les semestres INJS : S1, S2" in response.content.decode()
    regles = ModuleTypeFormationNiveau.objects.filter(module=module_referentiel, semestre__isnull=False)
    assert set(regles.values_list("semestre_id", "niveau_id", "volume_horaire_defaut")) == {
        (s1.pk, None, 12),
        (s2.pk, None, 12),
    }
    html = response.content.decode()
    assert "L1 / S1" in html and "L1 / S2" in html and "Niveau L2" in html and "Grade A3" in html
    associer(admin_client, module_referentiel, type_formation, niveaux=[l1.pk], semestres=[s1.pk], volume=16)
    assert regles.count() == 2 and regles.get(semestre=s1).volume_horaire_defaut == 16
    assert regles.get(semestre=s2).volume_horaire_defaut == 12
    historique.refresh_from_db()
    regle_niveau.refresh_from_db()
    assert historique.volume_horaire_defaut == 40 and regle_niveau.volume_horaire_defaut == 30

    association_s1 = regles.get(semestre=s1)
    with pytest.raises(ProtectedError):
        s1.delete()
    response = admin_client.post(reverse("parametrage:module_niveau_dissocier", args=[association_s1.pk]), follow=True)
    assert response.status_code == 200 and not regles.filter(semestre=s1).exists()
    assert regles.filter(semestre=s2).exists() and ModuleTypeFormation.objects.filter(pk=historique.pk).exists()
    assert ModuleTypeFormationNiveau.objects.filter(pk=regle_niveau.pk).exists()


@pytest.mark.django_db
def test_semestre_inactif_reste_affiche_et_valable_sans_etre_propose(
    admin_client, module_referentiel, type_formation, refs
):
    l1, _, s1, _, _ = refs
    associer(admin_client, module_referentiel, type_formation, niveaux=[l1.pk], semestres=[s1.pk], volume=12)
    s1.code = "S1-NOUV"
    s1.actif = False
    s1.save(update_fields=["code", "actif"])
    response = admin_client.get(reverse("parametrage:index"))
    assert "L1 / S1-NOUV (inactif)" in response.content.decode()
    assert "S1-NOUV" not in section_formulaire(response)
    assert resoudre_association_niveau(module_referentiel.pk, type_formation.pk, l1.pk, semestre=s1).association


@pytest.mark.django_db
def test_selection_tous_semestres_garde_une_regle_niveau_durable(
    admin_client, module_referentiel, type_formation, refs
):
    l1, _, s1, _, _ = refs
    response = associer(
        admin_client,
        module_referentiel,
        type_formation,
        niveaux=[l1.pk],
        semestres=["__ALL__", s1.pk],
        volume=18,
    )
    assert "Association enregistrée pour les niveaux INJS" in response.content.decode()
    regle = ModuleTypeFormationNiveau.objects.get(module=module_referentiel)
    assert regle.niveau_id == l1.pk and regle.semestre_id is None
    futur = SemestreRef.objects.create(numero=4, code="S4", libelle="Semestre futur", niveau=l1)
    assert (
        resoudre_association_niveau(module_referentiel.pk, type_formation.pk, l1.pk, semestre=futur).association
        == regle
    )


@pytest.mark.django_db
@pytest.mark.parametrize("selection", [["99999"], ["A3"], ["__ALL__", "99999"]])
def test_semestres_falsifies_sont_refuses_sans_ecriture(
    admin_client, module_referentiel, type_formation, refs, selection
):
    l1, _, _, _, _ = refs
    response = associer(admin_client, module_referentiel, type_formation, niveaux=[l1.pk], semestres=selection)
    assert "Association non enregistrée" in response.content.decode()
    assert not ModuleTypeFormationNiveau.objects.exists()


@pytest.mark.django_db
def test_semestres_et_niveaux_incoherents_ou_inactifs_sont_refuses(
    admin_client, module_referentiel, type_formation, refs
):
    l1, l2, s1, s2, s3 = refs
    for niveaux, semestres in [([l1.pk], [s3.pk]), ([l1.pk, l2.pk], [s1.pk]), ([l2.pk], [s1.pk, s3.pk])]:
        response = associer(admin_client, module_referentiel, type_formation, niveaux=niveaux, semestres=semestres)
        assert "doivent correspondre aux niveaux cochés" in response.content.decode()
        assert not ModuleTypeFormationNiveau.objects.exists()
    s2.actif = False
    s2.save(update_fields=["actif"])
    response = associer(admin_client, module_referentiel, type_formation, niveaux=[l1.pk], semestres=[s2.pk])
    assert "Association non enregistrée" in response.content.decode()
    assert not ModuleTypeFormationNiveau.objects.exists()


@pytest.mark.django_db
def test_ciblage_grade_et_semestre_melange_est_refuse(admin_client, module_referentiel, type_formation, refs):
    _, _, s1, _, _ = refs
    for mode in ("niveaux", "grades_historiques"):
        response = admin_client.post(
            reverse("parametrage:module_associer"),
            {
                "association_mode": mode,
                "module": module_referentiel.pk,
                "type_formation": type_formation.pk,
                "volume_horaire_defaut": 20,
                "semestres_cibles": [s1.pk],
                "grade_cible": ["__ALL__"],
            },
            follow=True,
        )
        assert "choisissez un ciblage par niveau ou par grade" in response.content.decode()
    assert not ModuleTypeFormation.objects.exists() and not ModuleTypeFormationNiveau.objects.exists()


@pytest.mark.django_db
def test_semestres_multiples_sont_enregistres_atomiquement(monkeypatch, module_referentiel, type_formation, refs):
    l1, _, s1, s2, _ = refs
    manager = ModuleTypeFormationNiveau.objects
    original = manager.update_or_create

    def echouer_au_second_semestre(**kwargs):
        if kwargs["semestre_id"] == s2.pk:
            raise RuntimeError("échec simulé")
        return original(**kwargs)

    monkeypatch.setattr(manager, "update_or_create", echouer_au_second_semestre)
    service = ModuleParametrageService(ModuleRepository(), TypeFormationRepository())
    with pytest.raises(RuntimeError, match="échec simulé"):
        service.associer_niveaux(
            module_id=module_referentiel.pk,
            type_formation_id=type_formation.pk,
            niveau_ids=[l1.pk],
            semestre_ids=[s1.pk, s2.pk],
            volume_horaire_defaut=20,
        )
    assert not ModuleTypeFormationNiveau.objects.exists()


@pytest.mark.django_db
def test_contraintes_uniques_et_niveau_d_un_semestre_sont_garantis_en_base(module_referentiel, type_formation, refs):
    l1, _, s1, _, _ = refs
    donnees = {"module": module_referentiel, "type_formation": type_formation, "volume_horaire_defaut": 10}
    ModuleTypeFormationNiveau.objects.create(**donnees, semestre=s1)
    with pytest.raises(IntegrityError), transaction.atomic():
        ModuleTypeFormationNiveau.objects.create(**donnees, semestre=s1)
    with pytest.raises(IntegrityError), transaction.atomic():
        ModuleTypeFormationNiveau.objects.create(**donnees, semestre=s1, niveau=l1)
    assert ModuleTypeFormationNiveau.objects.count() == 1


@pytest.mark.django_db
def test_priorites_et_repli_preservent_les_niveaux_et_grades(module_referentiel, type_formation, refs):
    l1, l2, s1, s2, s3 = refs
    donnees = {"module": module_referentiel, "type_formation": type_formation}
    historique = ModuleTypeFormation.objects.create(**donnees, grade_cible="A3", volume_horaire_defaut=40)
    s1_regle = ModuleTypeFormationNiveau.objects.create(**donnees, semestre=s1, volume_horaire_defaut=8)
    # Une nouvelle règle par semestre ne désactive pas les anciennes règles de grade lorsque
    # la période n'est pas qualifiée ou cible un autre semestre.
    assert not resoudre_association_niveau(module_referentiel.pk, type_formation.pk, l1.pk).utilise_niveaux
    assert not resoudre_association_niveau(module_referentiel.pk, type_formation.pk, l1.pk, semestre=s2).utilise_niveaux
    assert (
        resoudre_association_niveau(module_referentiel.pk, type_formation.pk, l1.pk, semestre=s1).association
        == s1_regle
    )
    assert (
        volume_horaire_effectif_formation_module_pour_dispatch(
            module_referentiel.pk, None, type_formation.pk, "A3", niveau_id=l1.pk
        )
        == historique.volume_horaire_defaut
    )
    niveau_regle = ModuleTypeFormationNiveau.objects.create(**donnees, niveau=l1, volume_horaire_defaut=16)
    generale = ModuleTypeFormationNiveau.objects.create(**donnees, volume_horaire_defaut=24)
    assert (
        resoudre_association_niveau(module_referentiel.pk, type_formation.pk, l1.pk, semestre=s1).association
        == s1_regle
    )
    assert (
        resoudre_association_niveau(module_referentiel.pk, type_formation.pk, l1.pk, semestre=s2).association
        == niveau_regle
    )
    assert resoudre_association_niveau(module_referentiel.pk, type_formation.pk, l1.pk).association == niveau_regle
    assert (
        resoudre_association_niveau(module_referentiel.pk, type_formation.pk, l2.pk, semestre=s3).association
        == generale
    )
    assert resoudre_association_niveau(
        module_referentiel.pk, type_formation.pk, l1.pk, semestre=s3
    ).niveau_semestre_incompatible

    s1.actif = False
    s1.save(update_fields=["actif"])
    assert (
        resoudre_association_niveau(module_referentiel.pk, type_formation.pk, l1.pk, semestre=s1).association
        == s1_regle
    )
    assert str(s1.pk) not in dict(ModuleTypeFormationForm().fields["semestres_cibles"].choices)


@pytest.mark.django_db
def test_referentiel_vide_et_autorisations_protegent_les_associations(
    client, admin_client, module_referentiel, type_formation
):
    html = section_formulaire(admin_client.get(reverse("parametrage:index")))
    assert "Aucun semestre actif associé à un niveau actif" in html and "Tous les semestres" in html
    user = get_user_model().objects.create_user("lecteur_semestres", password="testpass123")
    client.force_login(user)
    response = associer(client, module_referentiel, type_formation, niveaux=["__ALL__"], semestres=["__ALL__"])
    assert response.status_code == 403
    assert not ModuleTypeFormationNiveau.objects.exists()
    admin_client.force_login(get_user_model().objects.get(username="admin_semestres"))
    response = associer(admin_client, module_referentiel, type_formation, niveaux=["__ALL__"], semestres=["__ALL__"])
    assert "Association enregistrée" in response.content.decode()
    assert ModuleTypeFormationNiveau.objects.get().niveau_id is None
    assert ModuleTypeFormationNiveau.objects.get().semestre_id is None


@pytest.mark.django_db(transaction=True)
def test_migration_conserve_les_associations_de_niveau_et_de_grade(module_referentiel, type_formation):
    old_target = ("parametrage", "0020_moduletypeformationniveau")
    new_target = ("parametrage", "0021_remove_moduletypeformationniveau_uniq_module_type_niveau_injs_and_more")
    try:
        executor = MigrationExecutor(connection)
        executor.migrate([old_target])
        old_apps = executor.loader.project_state([old_target]).apps
        Niveau = old_apps.get_model("injs_lmd", "NiveauRef")
        Association = old_apps.get_model("parametrage", "ModuleTypeFormationNiveau")
        Historique = old_apps.get_model("parametrage", "ModuleTypeFormation")
        niveau = Niveau.objects.create(code="L-MIG", libelle="Niveau historique")
        niveau_id = Association.objects.create(
            module_id=module_referentiel.pk,
            type_formation_id=type_formation.pk,
            niveau_id=niveau.pk,
            volume_horaire_defaut=16,
        ).pk
        generale_id = Association.objects.create(
            module_id=module_referentiel.pk, type_formation_id=type_formation.pk, volume_horaire_defaut=20
        ).pk
        historique_id = Historique.objects.create(
            module_id=module_referentiel.pk,
            type_formation_id=type_formation.pk,
            grade_cible="A3",
            volume_horaire_defaut=28,
        ).pk
    finally:
        MigrationExecutor(connection).migrate([new_target])
    assert ModuleTypeFormationNiveau.objects.get(pk=niveau_id).semestre_id is None
    assert ModuleTypeFormationNiveau.objects.get(pk=niveau_id).niveau_id == niveau.pk
    assert ModuleTypeFormationNiveau.objects.get(pk=generale_id).semestre_id is None
    assert ModuleTypeFormationNiveau.objects.get(pk=generale_id).volume_horaire_defaut == 20
    assert ModuleTypeFormation.objects.get(pk=historique_id).grade_cible == "A3"
    assert ModuleTypeFormation.objects.get(pk=historique_id).volume_horaire_defaut == 28


@pytest.mark.django_db
def test_periode_permet_choix_semestre_et_protege_les_anciennes_soumissions(admin_client, formation, refs):
    l1, _, s1, s2, s3 = refs
    FormationProfilLMD.objects.create(formation=formation, niveau=l1)
    periode = formation.periodes.first()
    response = parametrer_periode(admin_client, formation, periode, s1)
    assert "Période mise à jour" in response.content.decode()
    assert PeriodeProfilLMD.objects.get(periode=periode).semestre == s1
    html = response.content.decode()
    assert "Semestre INJS" in html and f'value="{s1.pk}" selected' in html

    # Un ancien formulaire qui ne transmet pas le nouveau champ ne le supprime pas.
    data = {
        "libelle": periode.libelle,
        "date_debut": periode.date_debut.isoformat(),
        "date_fin": periode.date_fin.isoformat(),
        "rythme_mensuel": periode.rythme_mensuel,
    }
    admin_client.post(reverse("formations:periode_edit", args=[formation.pk, periode.pk]), data)
    assert PeriodeProfilLMD.objects.get(periode=periode).semestre == s1
    response = parametrer_periode(admin_client, formation, periode, s3)
    assert "Le semestre doit appartenir au niveau académique INJS de la formation" in response.content.decode()
    assert PeriodeProfilLMD.objects.get(periode=periode).semestre == s1

    s1.actif = False
    s1.save(update_fields=["actif"])
    response = parametrer_periode(admin_client, formation, periode, s1)
    assert "Période mise à jour" in response.content.decode()  # association existante conservée
    assert f"{s1.code} — {l1.code} (inactif)" in response.content.decode()
    response = parametrer_periode(admin_client, formation, periode, s2)
    assert "Période mise à jour" in response.content.decode()
    assert PeriodeProfilLMD.objects.get(periode=periode).semestre == s2
    parametrer_periode(admin_client, formation, periode, None)
    assert PeriodeProfilLMD.objects.get(periode=periode).semestre_id is None


@pytest.mark.django_db
def test_creer_periode_avec_semestre_facultatif_et_refuser_un_autre_niveau(admin_client, formation, refs):
    l1, _, s1, _, s3 = refs
    FormationProfilLMD.objects.create(formation=formation, niveau=l1)
    data = {
        "libelle": "Deuxième période",
        "date_debut": "2025-04-01",
        "date_fin": "2025-05-31",
        "semestre": s3.pk,
    }
    response = admin_client.post(reverse("formations:periode_add", args=[formation.pk]), data, follow=True)
    assert "Le semestre doit appartenir au niveau" in response.content.decode()
    assert formation.periodes.count() == 1
    data["semestre"] = s1.pk
    response = admin_client.post(reverse("formations:periode_add", args=[formation.pk]), data, follow=True)
    assert "Période ajoutée" in response.content.decode()
    assert PeriodeProfilLMD.objects.get(periode__formation=formation).semestre == s1


@pytest.mark.django_db
def test_periode_sans_semestre_conserve_le_volume_niveau_existant(
    admin_client, formation, module_referentiel, auditeur, refs
):
    l1, _, s1, _, _ = refs
    FormationProfilLMD.objects.create(formation=formation, niveau=l1)
    associer(admin_client, module_referentiel, formation.type_formation, niveaux=[l1.pk], volume=8)
    site = Site.objects.create(nom="Campus sans semestre")
    batiment = Batiment.objects.create(site=site, nom="Bâtiment")
    Salle.objects.create(batiment=batiment, nom="Salle", capacite_max=40)
    periode = formation.periodes.first()
    fm = FormationService(FormationRepository(), FormationModuleRepository()).ajouter_module(
        formation.pk, module_referentiel.pk, periode_id=periode.pk, site_noms=[site.nom]
    )
    groupe = groupe_planifiable(formation, auditeur)
    associer(admin_client, module_referentiel, formation.type_formation, niveaux=[l1.pk], semestres=[s1.pk], volume=12)
    planning = PlanningService(SeanceRepository())
    assert len(planning.generer_pour_groupe(groupe.pk)) == 2
    assert _volume_horaire_formation_module(fm, formation.type_formation_id) == 8
    parametrer_periode(admin_client, formation, periode, s1)
    assert len(planning.generer_pour_groupe(groupe.pk)) == 3
    fm.refresh_from_db()
    assert _volume_horaire_formation_module(fm, formation.type_formation_id) == 12


@pytest.mark.django_db
def test_ajout_et_modification_refusent_un_semestre_incompatible_meme_avec_un_volume_fixe(
    admin_client, formation, module_referentiel, specialite_generale, refs
):
    l1, _, s1, s2, _ = refs
    FormationProfilLMD.objects.create(formation=formation, niveau=l1)
    p1 = formation.periodes.first()
    p2 = FormationPeriode.objects.create(
        formation=formation,
        libelle="S2",
        date_debut=datetime.date(2025, 4, 1),
        date_fin=datetime.date(2025, 5, 30),
        ordre=1,
    )
    parametrer_periode(admin_client, formation, p1, s1)
    parametrer_periode(admin_client, formation, p2, s2)
    associer(admin_client, module_referentiel, formation.type_formation, niveaux=[l1.pk], semestres=[s1.pk], volume=8)
    compatible = Module.objects.create(titre="Module compatible S2", specialite=specialite_generale)
    associer(admin_client, compatible, formation.type_formation, niveaux=[l1.pk], semestres=[s2.pk], volume=8)
    site = Site.objects.create(nom="Campus restrictions")
    response = admin_client.post(
        reverse("formations:module_add", args=[formation.pk]),
        {
            "modules": [compatible.pk, module_referentiel.pk],
            "periode": p2.pk,
            "grade_cible": ["__ALL__"],
            "creneau_mode": "matin_et_soir",
            "sites": [site.pk],
        },
    )
    assert response.status_code == 200 and "semestre INJS de cette période" in response.content.decode()
    assert not FormationModule.objects.filter(formation=formation).exists()
    service = FormationService(FormationRepository(), FormationModuleRepository())
    fm = service.ajouter_module(formation.pk, module_referentiel.pk, periode_id=p1.pk, site_noms=[site.nom])
    with pytest.raises(ValueError, match="semestre INJS"):
        service.modifier_module(fm.pk, module_referentiel.pk, volume_horaire=99, periode_id=p2.pk, site_noms=[site.nom])
    fm.refresh_from_db()
    assert fm.periode_id == p1.pk and fm.volume_horaire is None
    with pytest.raises(ValueError, match="semestre INJS"):
        service.ajouter_module(
            formation.pk, module_referentiel.pk, volume_horaire=99, periode_id=p2.pk, site_noms=[site.nom]
        )


@pytest.mark.django_db
def test_regles_semestre_par_occurrence_catalogue_planning_export_et_synchronisation(
    admin_client, formation, module_referentiel, specialite_generale, auditeur, refs
):
    l1, _, s1, s2, _ = refs
    FormationProfilLMD.objects.create(formation=formation, niveau=l1)
    p1 = formation.periodes.first()
    p1.date_fin = datetime.date(2025, 2, 2)
    p1.save(update_fields=["date_fin"])
    p2 = FormationPeriode.objects.create(
        formation=formation,
        libelle="Période 2",
        date_debut=datetime.date(2025, 2, 3),
        date_fin=datetime.date(2025, 3, 28),
        ordre=1,
    )
    parametrer_periode(admin_client, formation, p1, s1)
    parametrer_periode(admin_client, formation, p2, s2)
    associer(admin_client, module_referentiel, formation.type_formation, niveaux=[l1.pk], semestres=[s1.pk], volume=8)
    associer(admin_client, module_referentiel, formation.type_formation, niveaux=[l1.pk], semestres=[s2.pk], volume=12)
    uniquement_s1 = Module.objects.create(titre="Uniquement S1", specialite=specialite_generale)
    associer(admin_client, uniquement_s1, formation.type_formation, niveaux=[l1.pk], semestres=[s1.pk], volume=4)

    detail = admin_client.get(reverse("formations:detail", args=[formation.pk]))
    assert {m["id"] for m in detail.context["modules_catalog_data"]} == {module_referentiel.pk, uniquement_s1.pk}
    par_periode = detail.context["module_volumes_par_periode_data"]
    assert {v["module_id"]: v["volume_horaire_defaut"] for v in par_periode[str(p1.pk)]} == {
        module_referentiel.pk: 8,
        uniquement_s1.pk: 4,
    }
    assert {v["module_id"]: v["volume_horaire_defaut"] for v in par_periode[str(p2.pk)]} == {module_referentiel.pk: 12}
    assert 'id="module-volumes-par-periode-data"' in detail.content.decode()

    site = Site.objects.create(nom="Campus des semestres", actif=True)
    batiment = Batiment.objects.create(site=site, nom="Bâtiment semestres", actif=True)
    Salle.objects.create(batiment=batiment, nom="Salle semestres", capacite_max=40, actif=True)
    service = FormationService(FormationRepository(), FormationModuleRepository())
    fm1 = service.ajouter_module(formation.pk, module_referentiel.pk, periode_id=p1.pk, site_noms=[site.nom])
    fm2 = service.ajouter_module(formation.pk, module_referentiel.pk, periode_id=p2.pk, site_noms=[site.nom])
    assert fm1.volume_horaire is None and fm2.volume_horaire is None
    with pytest.raises(ValueError, match="semestre INJS"):
        service.ajouter_module(formation.pk, uniquement_s1.pk, periode_id=p2.pk, site_noms=[site.nom])
    assert _volume_horaire_formation_module(fm1, formation.type_formation_id) == 8
    assert _volume_horaire_formation_module(fm2, formation.type_formation_id) == 12

    groupe = groupe_planifiable(formation, auditeur)
    planning = PlanningService(SeanceRepository())
    seances = planning.generer_pour_groupe(groupe.pk)
    seances_s1 = [s for s in seances if p1.date_debut <= s.date <= p1.date_fin]
    seances_s2 = [s for s in seances if p2.date_debut <= s.date <= p2.date_fin]
    assert len(seances_s1) == 2 and len(seances_s2) == 3
    export = ExportSeancesService(SeanceRepository()).exporter(groupe.pk, format_export="cours")
    sheet = load_workbook(BytesIO(export), data_only=True)["Formations"]
    assert [sheet.cell(row, 9).value for row in (2, 3)] == [8, 12]
    assert sheet.cell(2, 7).value.date() <= p1.date_fin
    assert sheet.cell(3, 7).value.date() >= p2.date_debut
    for seance, periode, semestre in [(seances_s1[0], p1, s1), (seances_s2[0], p2, s2)]:
        registre = synchroniser_snapshot_registre(seance)
        payload = construire_payload_synchronisation(registre, event_type="SEANCE_PUBLIEE")
        assert payload["contexte_academique"]["semestre"]["periode_syget_id"] == periode.pk
        assert payload["contexte_academique"]["semestre"]["code"] == semestre.code

    # Ne pas soustraire une séance protégée du S1 au volume du S2 lors d'une régénération.
    verrou = synchroniser_snapshot_registre(seances_s1[0])
    verrou.etat_pointage = verrou.EtatPointageExterne.DEJA_POINTEE
    verrou.save(update_fields=["etat_pointage"])
    planning.generer_pour_groupe(groupe.pk)
    seances = list(Seance.objects.filter(groupe=groupe))
    assert len([s for s in seances if p1.date_debut <= s.date <= p1.date_fin]) == 2
    assert len([s for s in seances if p2.date_debut <= s.date <= p2.date_fin]) == 3
    assert Seance.objects.filter(pk=verrou.seance_id).exists()

    # Aucune période ne doit être déduite ou exclue silencieusement quand son semestre est absent.
    PeriodeProfilLMD.objects.filter(periode=p2).update(semestre=None)
    detail = admin_client.get(reverse("formations:detail", args=[formation.pk]))
    assert "Certaines associations exigent un semestre INJS" in detail.content.decode()
    avant = set(Seance.objects.filter(groupe=groupe).values_list("pk", flat=True))
    with pytest.raises(ValueError, match="renseignez le semestre INJS de sa période"):
        planning.generer_pour_groupe(groupe.pk)
    assert set(Seance.objects.filter(groupe=groupe).values_list("pk", flat=True)) == avant


@pytest.mark.django_db
def test_sync_qualifie_ue_ecue_selon_l_occurrence_et_conserve_le_registre_si_ambigu(
    formation, module_referentiel, refs
):
    l1, _, s1, s2, _ = refs
    p1 = formation.periodes.first()
    p1.date_fin = datetime.date(2025, 2, 2)
    p1.save(update_fields=["date_fin"])
    p2 = FormationPeriode.objects.create(
        formation=formation,
        libelle="Période 2",
        date_debut=datetime.date(2025, 2, 3),
        date_fin=datetime.date(2025, 3, 28),
        ordre=1,
    )
    PeriodeProfilLMD.objects.create(periode=p1, semestre=s1)
    PeriodeProfilLMD.objects.create(periode=p2, semestre=s2)
    fm1 = FormationModule.objects.create(formation=formation, module=module_referentiel, periode=p1, volume_horaire=8)
    fm2 = FormationModule.objects.create(formation=formation, module=module_referentiel, periode=p2, volume_horaire=12)
    ecole = EcoleRef.objects.create(code="ECOLE-T", libelle="École")
    mention = MentionRef.objects.create(sigle="MENTION-T", libelle="Mention", ecole=ecole)
    filiere = FiliereRef.objects.create(code="FIL-T", sigle="FT", libelle="Filière", ecole=ecole, mention=mention)
    maquette = MaquetteLMDRef.objects.create(code="MAQ-T", intitule="Maquette", filiere=filiere, niveau=l1)
    ue1 = UniteEnseignementRef.objects.create(
        cle_source="FT|S1|UE",
        code_technique="UE-S1-T",
        intitule="UE S1",
        maquette=maquette,
        filiere=filiere,
        semestre=s1,
    )
    ue2 = UniteEnseignementRef.objects.create(
        cle_source="FT|S2|UE",
        code_technique="UE-S2-T",
        intitule="UE S2",
        maquette=maquette,
        filiere=filiere,
        semestre=s2,
    )
    ecue1 = ECUERef.objects.create(code_technique="ECUE-S1-T", ue=ue1, intitule="ECUE S1")
    ecue2 = ECUERef.objects.create(code_technique="ECUE-S2-T", ue=ue2, intitule="ECUE S2")
    FormationModuleProfilLMD.objects.create(formation_module=fm1, ue=ue1, ecue=ecue1, type_seance_par_defaut="TD")
    FormationModuleProfilLMD.objects.create(formation_module=fm2, ue=ue2, ecue=ecue2, type_seance_par_defaut="TP")
    groupe = Groupe.objects.create(formation=formation, nom="Sync occurrences")
    seance = Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        date=datetime.date(2025, 2, 10),
        heure_debut=datetime.time(8, 0),
        heure_fin=datetime.time(12, 0),
        duree_minutes=240,
    )
    registre = synchroniser_snapshot_registre(seance)
    assert registre.ue_id == ue2.pk and registre.ecue_id == ecue2.pk and registre.type_seance == "TP"
    contexte = construire_payload_synchronisation(registre, event_type="SEANCE_PUBLIEE")["contexte_academique"]
    assert contexte["semestre"]["code"] == "S2" and contexte["ue"]["code_technique"] == ue2.code_technique

    # Une date qui devient ambiguë ne doit pas détruire le registre existant ni
    # divulguer l'ancienne qualification comme s'il s'agissait d'une certitude.
    FormationModule.objects.filter(pk=fm1.pk).update(date_fin=datetime.date(2025, 2, 28))
    registre = synchroniser_snapshot_registre(seance)
    assert registre.ue_id == ue2.pk and registre.ecue_id == ecue2.pk
    contexte = construire_payload_synchronisation(registre, event_type="SEANCE_PUBLIEE")["contexte_academique"]
    assert contexte["semestre"] is None and contexte["ue"] is None and contexte["ecue"] is None


@pytest.mark.django_db
def test_sync_ne_devine_pas_le_semestre_de_periodes_chevauchantes(formation, module_referentiel, refs):
    _, _, s1, s2, _ = refs
    p1 = formation.periodes.first()
    p2 = FormationPeriode.objects.create(
        formation=formation,
        libelle="Période chevauchante",
        date_debut=datetime.date(2025, 1, 20),
        date_fin=datetime.date(2025, 2, 28),
        ordre=1,
    )
    PeriodeProfilLMD.objects.create(periode=p1, semestre=s1)
    PeriodeProfilLMD.objects.create(periode=p2, semestre=s2)
    FormationModule.objects.create(formation=formation, module=module_referentiel, periode=p1, volume_horaire=8)
    FormationModule.objects.create(formation=formation, module=module_referentiel, periode=p2, volume_horaire=12)
    groupe = Groupe.objects.create(formation=formation, nom="Périodes ambiguës")
    seance = Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        date=datetime.date(2025, 1, 27),
        heure_debut=datetime.time(8, 0),
        heure_fin=datetime.time(12, 0),
        duree_minutes=240,
    )
    registre = synchroniser_snapshot_registre(seance)
    contexte = construire_payload_synchronisation(registre, event_type="SEANCE_PUBLIEE")["contexte_academique"]
    assert contexte["semestre"] is None and contexte["ue"] is None and contexte["ecue"] is None


@pytest.mark.django_db
def test_seance_protegee_ambigue_bloque_la_regeneration_sans_detruire_les_seances(
    formation, module_referentiel, auditeur
):
    p1 = formation.periodes.first()
    p2 = FormationPeriode.objects.create(
        formation=formation,
        libelle="Période chevauchante",
        date_debut=datetime.date(2025, 1, 20),
        date_fin=datetime.date(2025, 2, 28),
        ordre=1,
    )
    FormationModule.objects.create(formation=formation, module=module_referentiel, periode=p1, volume_horaire=8)
    FormationModule.objects.create(formation=formation, module=module_referentiel, periode=p2, volume_horaire=8)
    groupe = groupe_planifiable(formation, auditeur)
    commune = {
        "groupe": groupe,
        "module": module_referentiel,
        "heure_debut": datetime.time(8, 0),
        "heure_fin": datetime.time(12, 0),
        "duree_minutes": 240,
    }
    protege = Seance.objects.create(**commune, date=datetime.date(2025, 1, 27))
    ordinaire = Seance.objects.create(**commune, date=datetime.date(2025, 1, 13))
    registre = synchroniser_snapshot_registre(protege)
    registre.etat_pointage = registre.EtatPointageExterne.DEJA_POINTEE
    registre.save(update_fields=["etat_pointage"])
    with pytest.raises(ValueError, match="ne peut pas être reliée sans ambiguïté"):
        PlanningService(SeanceRepository()).generer_pour_groupe(groupe.pk)
    assert set(Seance.objects.filter(groupe=groupe).values_list("pk", flat=True)) == {protege.pk, ordinaire.pk}
    registre.refresh_from_db()
    assert registre.seance_id == protege.pk


@pytest.mark.django_db
def test_niveau_de_groupe_incompatible_avec_semestre_signale_avant_planification(
    admin_client, formation, module_referentiel, auditeur, refs
):
    l1, l2, s1, _, _ = refs
    FormationProfilLMD.objects.create(formation=formation, niveau=l1)
    periode = formation.periodes.first()
    parametrer_periode(admin_client, formation, periode, s1)
    associer(admin_client, module_referentiel, formation.type_formation, niveaux=[l1.pk], semestres=[s1.pk], volume=8)
    site = Site.objects.create(nom="Site niveaux")
    FormationService(FormationRepository(), FormationModuleRepository()).ajouter_module(
        formation.pk, module_referentiel.pk, periode_id=periode.pk, site_noms=[site.nom]
    )
    groupe = groupe_planifiable(formation, auditeur)
    GroupeProfilLMD.objects.create(groupe=groupe, niveau=l2)
    with pytest.raises(ValueError, match="ne correspond pas au niveau INJS du groupe"):
        PlanningService(SeanceRepository()).generer_pour_groupe(groupe.pk)
