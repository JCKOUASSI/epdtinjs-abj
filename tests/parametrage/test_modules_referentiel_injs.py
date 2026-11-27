"""Le choix des modules de paramétrage doit utiliser le référentiel partagé INJS."""

import datetime
from html.parser import HTMLParser

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.urls import reverse

from apps.formations.models import FormationModule
from apps.groupes.models import ConfigGroupe, Groupe, JourCours
from apps.injs_lmd.models import ECUERef
from apps.injs_lmd.services.importer import importer_referentiel_officiel_injs
from apps.parametrage.models import Batiment, ModuleTypeFormation, Salle, Site
from apps.referentiels.models import Module
from apps.seances.repositories import SeanceRepository
from apps.seances.services import PlanningService


class ModuleAssociationHTML(HTMLParser):
    """Extrait le sélecteur et les contrôles du formulaire affiché à l'utilisateur."""

    def __init__(self, content):
        super().__init__(convert_charrefs=True)
        self.form = None
        self.inputs = []
        self.links = []
        self.button = None
        self.select = None
        self.options = {}
        self._in_form = False
        self._in_select = False
        self._option_value = None
        self.feed(content)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form" and attrs.get("id") == "module-association-form":
            self.form = attrs
            self._in_form = True
        elif self._in_form and tag == "input":
            self.inputs.append(attrs)
        elif self._in_form and tag == "a":
            self.links.append(attrs.get("href"))
        elif self._in_form and tag == "button" and attrs.get("type") == "submit":
            self.button = attrs
        elif self._in_form and tag == "select" and attrs.get("name") == "module":
            self.select = attrs
            self._in_select = True
        elif self._in_select and tag == "option":
            self._option_value = attrs.get("value", "")
            self.options[self._option_value] = ""

    def handle_data(self, data):
        if self._in_select and self._option_value is not None:
            self.options[self._option_value] += data

    def handle_endtag(self, tag):
        if tag == "option":
            self._option_value = None
        elif tag == "select" and self._in_select:
            self._in_select = False
        elif tag == "form" and self._in_form:
            self._in_form = False


@pytest.fixture
def admin_client(client, db):
    user = get_user_model().objects.create_superuser("admin_modules", "admin@example.test", "testpass123")
    client.force_login(user)
    return client


def module_form(response):
    return ModuleAssociationHTML(response.content.decode("utf-8"))


@pytest.mark.django_db
def test_ajouter_module_affiche_les_modules_actifs_du_referentiel(admin_client, specialite_generale):
    anatomy = Module.objects.create(titre="Anatomie fonctionnelle", specialite=specialite_generale)
    teaching = Module.objects.create(titre="Pédagogie des activités physiques", specialite=specialite_generale)
    inactive = Module.objects.create(titre="Ancien module inactif", specialite=specialite_generale, actif=False)

    response = admin_client.get(reverse("parametrage:index"))
    assert response.status_code == 200
    form = module_form(response)
    assert form.form["method"] == "post"
    assert form.form["action"] == reverse("parametrage:module_associer")
    assert form.select["id"] == "id_module"
    assert form.options[str(anatomy.pk)] == anatomy.titre
    assert form.options[str(teaching.pk)] == teaching.titre
    assert str(inactive.pk) not in form.options
    assert reverse("referentiels:module_list") in form.links
    assert not any(field.get("name") == "titre" for field in form.inputs)
    assert any(field.get("name") == "csrfmiddlewaretoken" for field in form.inputs)
    assert response.context["ctx"].stats["nb_modules_actifs"] == 2
    assert "disabled" not in form.button


@pytest.mark.django_db
def test_referentiel_injs_importe_est_charge_sans_liste_figee(admin_client):
    importer_referentiel_officiel_injs(annee_code="2026-2027")
    ecue = ECUERef.objects.filter(module_syget__actif=True).select_related("module_syget").first()
    assert ecue is not None

    form = module_form(admin_client.get(reverse("parametrage:index")))
    assert form.options[str(ecue.module_syget_id)] == ecue.module_syget.titre
    assert len(form.options) - 1 == Module.objects.filter(actif=True).count()


@pytest.mark.django_db
def test_creation_modification_et_desactivation_dans_le_referentiel_sont_refletees(
    admin_client, specialite_generale
):
    reference_page = admin_client.get(reverse("referentiels:module_list"))
    assert b'name="specialite"' in reference_page.content

    response = admin_client.post(
        reverse("referentiels:module_create"),
        {"titre": "Sciences du sport INJS", "specialite": specialite_generale.pk},
    )
    assert response.status_code == 302
    module = Module.objects.get(titre="Sciences du sport INJS")
    assert module_form(admin_client.get(reverse("parametrage:index"))).options[str(module.pk)] == module.titre

    reference_page = admin_client.get(reverse("referentiels:module_list"))
    assert f'name="specialite" value="{specialite_generale.pk}"'.encode() in reference_page.content
    response = admin_client.post(
        reverse("referentiels:module_update", args=[module.pk]),
        {"titre": "Sciences du sport et santé", "specialite": specialite_generale.pk},
    )
    assert response.status_code == 302
    assert module_form(admin_client.get(reverse("parametrage:index"))).options[str(module.pk)] == (
        "Sciences du sport et santé"
    )

    module.refresh_from_db()
    module.actif = False
    module.save(update_fields=["actif"])
    assert str(module.pk) not in module_form(admin_client.get(reverse("parametrage:index"))).options


@pytest.mark.django_db
def test_module_choisi_est_associe_puis_utilisable_dans_formation_sans_copie(
    admin_client, formation, specialite_generale
):
    module = Module.objects.create(titre="Physiologie de l'effort", specialite=specialite_generale)
    site = Site.objects.create(nom="Campus INJS", actif=True)
    batiment = Batiment.objects.create(site=site, nom="Bâtiment INJS", actif=True)
    Salle.objects.create(batiment=batiment, nom="Salle INJS", capacite_max=40, actif=True)
    nb_modules = Module.objects.count()

    response = admin_client.post(
        reverse("parametrage:module_associer"),
        {
            "module": module.pk,
            "type_formation": formation.type_formation_id,
            "grade_cible": ["__ALL__"],
            "volume_horaire_defaut": 24,
        },
    )
    assert response.status_code == 302
    association = ModuleTypeFormation.objects.get(module=module, type_formation=formation.type_formation)
    assert association.grade_cible == ""
    assert association.volume_horaire_defaut == 24
    assert Module.objects.count() == nb_modules

    detail = admin_client.get(reverse("formations:detail", args=[formation.pk]))
    assert {item["id"] for item in detail.context["modules_catalog_data"]} == {module.pk}
    response = admin_client.post(
        reverse("formations:module_add", args=[formation.pk]),
        {
            "modules": [module.pk],
            "periode": formation.periodes.first().pk,
            "grade_cible": ["__ALL__"],
            "creneau_mode": "matin_et_soir",
            "sites": [site.pk],
        },
    )
    assert response.status_code == 302
    formation_module = FormationModule.objects.get(formation=formation, module=module)
    assert formation_module.volume_horaire == 24
    assert Module.objects.count() == nb_modules

    groupe = Groupe.objects.create(formation=formation, nom="Groupe INJS", max_auditeurs=25)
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
    seances = PlanningService(SeanceRepository()).generer_pour_groupe(groupe.pk)
    assert len(seances) == 6
    assert all(seance.module_id == module.pk for seance in seances)


@pytest.mark.django_db
@pytest.mark.parametrize("module_value", ["inactif", "inexistant", "texte"])
def test_association_refuse_un_module_inactif_ou_invalide(
    admin_client, type_formation, specialite_generale, module_value
):
    module = Module.objects.create(titre="Module inactif", specialite=specialite_generale, actif=False)
    values = {"inactif": module.pk, "inexistant": module.pk + 1000, "texte": "Titre libre"}
    response = admin_client.post(
        reverse("parametrage:module_associer"),
        {"module": values[module_value], "type_formation": type_formation.pk, "volume_horaire_defaut": 20},
        follow=True,
    )
    assert response.status_code == 200
    assert "Association non enregistrée" in response.content.decode()
    assert not ModuleTypeFormation.objects.filter(type_formation=type_formation).exists()
    assert Module.objects.count() == 1


@pytest.mark.django_db
def test_aucun_module_actif_indique_et_bouton_desactive(admin_client):
    form = module_form(admin_client.get(reverse("parametrage:index")))
    assert set(form.options) == {""}
    assert "disabled" in form.button


@pytest.mark.django_db
def test_permission_lecture_ne_permet_pas_l_association(client, specialite_generale, type_formation):
    module = Module.objects.create(titre="Référentiel INJS", specialite=specialite_generale)
    user = get_user_model().objects.create_user("lecture_modules", password="testpass123")
    user.user_permissions.add(
        Permission.objects.get(content_type__app_label="parametrage", codename="view_parametregeneral"),
        Permission.objects.get(content_type__app_label="referentiels", codename="view_module"),
    )
    client.force_login(user)
    form = module_form(client.get(reverse("parametrage:index")))
    assert form.options[str(module.pk)] == module.titre
    assert "disabled" in form.button
    response = client.post(
        reverse("parametrage:module_associer"),
        {"module": module.pk, "type_formation": type_formation.pk, "volume_horaire_defaut": 20},
    )
    assert response.status_code == 403
    assert not ModuleTypeFormation.objects.exists()
