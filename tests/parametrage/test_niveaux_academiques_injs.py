"""Le paramétrage lit les niveaux INJS sans modifier les grades historiques."""

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.urls import reverse

from apps.injs_lmd.models import CycleLMDChoices, NiveauRef
from apps.injs_lmd.services.importer import importer_referentiel_officiel_injs
from apps.parametrage.forms import ModuleTypeFormationForm, ModuleTypeFormationGradeHistoriqueForm
from apps.parametrage.models import Grade


@pytest.fixture
def admin_client(client, db):
    user = get_user_model().objects.create_superuser("admin_niveaux", "admin@example.test", "testpass123")
    client.force_login(user)
    return client


def niveau_card(response):
    """Extrait uniquement la carte située à la place de l'ancienne carte Grades."""
    html = response.content.decode("utf-8")
    return html.split('id="niveaux-academiques"', 1)[1].split("<!-- Section 4 : Vagues -->", 1)[0]


@pytest.mark.django_db
def test_carte_affiche_les_niveaux_du_referentiel_sans_modifier_les_grades(admin_client):
    ancien = Grade.objects.create(libelle="GRADE-ANCIEN", ordre=99)
    master = NiveauRef.objects.create(code="M1", libelle="Master 1", cycle=CycleLMDChoices.MASTER, ordre=4)
    licence = NiveauRef.objects.create(code="L1", libelle="Licence 1", ordre=1)
    doctorat = NiveauRef.objects.create(code="D1", libelle="Doctorat 1", cycle=CycleLMDChoices.DOCTORAT, ordre=6)
    inactif = NiveauRef.objects.create(code="L2", libelle="Licence 2", ordre=2, actif=False)
    snapshot_grades = list(Grade.objects.order_by("pk").values_list("pk", "libelle", "actif"))

    response = admin_client.get(reverse("parametrage:index"))
    assert response.status_code == 200
    ctx = response.context["ctx"]
    assert [n.pk for n in ctx.niveaux_academiques] == [licence.pk, inactif.pk, master.pk, doctorat.pk]
    assert ctx.stats["nb_niveaux_academiques"] == 4
    assert ctx.stats["nb_niveaux_academiques_actifs"] == 3
    card = niveau_card(response)
    assert "Niveaux académiques INJS" in card
    assert "Licence 1" in card and "Master 1" in card and "Doctorat 1" in card
    assert "Licence 2" in card and "Inactif" in card
    assert "GRADE-ANCIEN" not in card
    assert reverse("parametrage:grade_create") not in card
    assert reverse("parametrage:grade_delete", args=[ancien.pk]) not in card
    assert reverse("injs_lmd:referentiel_dashboard") + "#niveaux-academiques" in card
    assert reverse("admin:injs_lmd_niveauref_changelist") in card
    assert reverse("admin:injs_lmd_niveauref_add") in card
    assert list(Grade.objects.order_by("pk").values_list("pk", "libelle", "actif")) == snapshot_grades


@pytest.mark.django_db
def test_referentiel_vide_et_aucun_niveau_actif(admin_client):
    response = admin_client.get(reverse("parametrage:index"))
    assert response.context["ctx"].stats["nb_niveaux_academiques_actifs"] == 0
    assert "Aucun niveau académique dans le référentiel" in niveau_card(response)

    NiveauRef.objects.create(code="L1", libelle="Licence 1", actif=False)
    response = admin_client.get(reverse("parametrage:index"))
    assert "Aucun niveau n'est actif" in niveau_card(response)
    assert response.context["ctx"].stats["nb_niveaux_academiques"] == 1
    assert response.context["ctx"].stats["nb_niveaux_academiques_actifs"] == 0


@pytest.mark.django_db
def test_creation_et_modification_dans_admin_se_repercutent_dans_les_deux_ecrans(admin_client):
    response = admin_client.post(
        reverse("admin:injs_lmd_niveauref_add"),
        {
            "code": "D3",
            "libelle": "Doctorat 3",
            "cycle": CycleLMDChoices.DOCTORAT,
            "ordre": 8,
            "credits_annuels_ects": 60,
            "actif": "on",
            "_save": "Enregistrer",
        },
    )
    assert response.status_code == 302
    niveau = NiveauRef.objects.get(code="D3")
    assert "Doctorat 3" in niveau_card(admin_client.get(reverse("parametrage:index")))

    niveau.libelle = "Doctorat troisième année"
    niveau.actif = False
    niveau.save(update_fields=["libelle", "actif"])
    parametrage = admin_client.get(reverse("parametrage:index"))
    card = niveau_card(parametrage)
    dashboard = admin_client.get(reverse("injs_lmd:referentiel_dashboard"))
    assert "Doctorat troisième année" in card and "Inactif" in card
    assert parametrage.context["ctx"].stats["nb_niveaux_academiques_actifs"] == 0
    assert dashboard.context["nb_niveaux"] == 1
    assert [n.pk for n in dashboard.context["niveaux"]] == [niveau.pk]
    assert "Doctorat troisième année" in dashboard.content.decode("utf-8")
    assert "Inactif" in dashboard.content.decode("utf-8")


@pytest.mark.django_db
def test_import_officiel_ajoute_les_niveaux_sans_supprimer_un_niveau_existant(admin_client):
    doctorat = NiveauRef.objects.create(code="D1", libelle="Doctorat 1", cycle=CycleLMDChoices.DOCTORAT, ordre=6)
    grades_avant = list(Grade.objects.order_by("pk").values_list("pk", "libelle"))
    importer_referentiel_officiel_injs(annee_code="2026-2027")

    response = admin_client.get(reverse("parametrage:index"))
    assert [n.code for n in response.context["ctx"].niveaux_academiques] == ["L1", "L2", "L3", "M1", "M2", "D1"]
    assert NiveauRef.objects.filter(pk=doctorat.pk, libelle="Doctorat 1").exists()
    assert list(Grade.objects.order_by("pk").values_list("pk", "libelle")) == grades_avant


@pytest.mark.django_db
def test_niveaux_actifs_partages_avec_formation_et_dossier_auditeur(admin_client, formation, auditeur):
    actif = NiveauRef.objects.create(code="D1", libelle="Doctorat 1", cycle=CycleLMDChoices.DOCTORAT, ordre=6)
    inactif = NiveauRef.objects.create(code="D2", libelle="Doctorat 2", cycle=CycleLMDChoices.DOCTORAT, actif=False)
    grade_initial = auditeur.grade

    detail_formation = admin_client.get(reverse("formations:detail", args=[formation.pk]))
    detail_auditeur = admin_client.get(reverse("auditeurs:detail", args=[auditeur.pk]))
    for response in (detail_formation, detail_auditeur):
        assert actif.pk in {n.pk for n in response.context["injs_niveaux"]}
        assert inactif.pk not in {n.pk for n in response.context["injs_niveaux"]}

    response = admin_client.post(
        reverse("injs_lmd:formation_qualification_lmd", args=[formation.pk]),
        {"niveau": actif.pk, "est_cursus_lmd": "1"},
    )
    assert response.status_code == 302
    assert formation.profil_lmd.niveau_id == actif.pk
    response = admin_client.post(
        reverse("auditeurs:detail", args=[auditeur.pk]),
        {"niveau": actif.pk, "statut_etudiant": "INSCRIT"},
    )
    assert response.status_code == 302
    auditeur.refresh_from_db()
    assert auditeur.profil_lmd.niveau_id == actif.pk
    assert auditeur.grade == grade_initial


@pytest.mark.django_db
def test_niveaux_et_grades_des_associations_restent_distincts(admin_client):
    niveau = NiveauRef.objects.create(code="L1", libelle="Licence 1")
    grade = Grade.objects.create(libelle="GRADE-ANCIEN", ordre=99)
    form = ModuleTypeFormationForm()
    choix = [value for value, _ in form.fields["niveaux_cibles"].choices]
    assert str(niveau.pk) in choix
    assert grade.libelle not in choix
    historique = ModuleTypeFormationGradeHistoriqueForm()
    assert grade.libelle in [value for value, _ in historique.fields["grade_cible"].choices]
    assert "niveaux administratifs restent distincts" in admin_client.get(reverse("parametrage:index")).content.decode()


@pytest.mark.django_db
def test_gestion_des_grades_historiques_reste_disponible_hors_de_la_carte_niveaux(admin_client):
    page = admin_client.get(reverse("parametrage:index"))
    html = page.content.decode()
    assert 'id="grades-historiques"' in html
    assert reverse("parametrage:grade_create") in html
    assert reverse("parametrage:grade_create") not in niveau_card(page)

    response = admin_client.post(reverse("parametrage:grade_create"), {"libelle": "X9"})
    assert response.status_code == 302
    grade = Grade.objects.get(libelle="X9")
    page = admin_client.get(reverse("parametrage:index"))
    assert "X9" in page.content.decode()
    assert "X9" not in niveau_card(page)
    assert reverse("parametrage:grade_delete", args=[grade.pk]) in page.content.decode()
    response = admin_client.post(reverse("parametrage:grade_delete", args=[grade.pk]))
    assert response.status_code == 302
    assert not Grade.objects.filter(pk=grade.pk).exists()


@pytest.mark.django_db
def test_utilisateur_non_staff_voit_les_niveaux_sans_liens_d_administration(client):
    user = get_user_model().objects.create_user("lecture_niveaux", password="testpass123")
    user.user_permissions.add(
        Permission.objects.get(content_type__app_label="parametrage", codename="view_parametregeneral"),
        Permission.objects.get(content_type__app_label="injs_lmd", codename="view_niveauref"),
    )
    client.force_login(user)
    NiveauRef.objects.create(code="L1", libelle="Licence 1")

    response = client.get(reverse("parametrage:index"))
    card = niveau_card(response)
    assert "Licence 1" in card
    assert reverse("injs_lmd:referentiel_dashboard") + "#niveaux-academiques" in card
    assert reverse("admin:injs_lmd_niveauref_changelist") not in card
    assert reverse("admin:injs_lmd_niveauref_add") not in card
    assert client.get(reverse("injs_lmd:referentiel_dashboard")).status_code == 200
    assert client.get(reverse("admin:injs_lmd_niveauref_add")).status_code == 302
