"""Tests des vues de lecture du planning : audit, chevauchements, aperçu HTMX, synthèse DOCX.

Ces écrans ne modifient rien mais exposent des périmètres et des explications : un journal
d'audit qui fuirait une formation hors périmètre, ou une synthèse UP téléchargeable par un
utilisateur non autorisé, seraient des incidents de confidentialité (C2/C3 de la revue).
"""

from __future__ import annotations

import datetime

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.formations.models import FormationModule
from apps.groupes.models import ConfigGroupe, Groupe, JourCours
from apps.referentiels.models import Module
from apps.seances.models import PlanningAuditLog, Seance


@pytest.fixture
def gestion_client_limite(db):
    """Gestionnaire EDT : périmètre limité aux formations dont il est responsable."""
    from django.contrib.auth.models import Group, User
    from django.core.management import call_command

    call_command("seed_roles")
    user = User.objects.create_user("gestionlimite", "limite@example.com", "testpass123")
    user.groups.add(Group.objects.get(name="GESTIONNAIRE_EDT"))
    client = Client()
    client.login(username="gestionlimite", password="testpass123")
    client.user_obj = user
    return client


@pytest.fixture
def direction_client(db):
    """Direction EDT : lecture seule du planning."""
    from django.contrib.auth.models import Group, User
    from django.core.management import call_command

    call_command("seed_roles")
    user = User.objects.create_user("directionvue", "directionvue@example.com", "testpass123")
    user.groups.add(Group.objects.get(name="DIRECTION_EDT"))
    client = Client()
    client.login(username="directionvue", password="testpass123")
    return client


@pytest.fixture
def logged_client(db):
    """Super-utilisateur : voit toutes les formations."""
    from django.contrib.auth.models import User

    User.objects.create_superuser("adminvue", "adminvue@example.com", "testpass123")
    client = Client()
    client.login(username="adminvue", password="testpass123")
    return client


@pytest.fixture
def autre_formation(db, type_formation):
    """Deuxième formation, pour éprouver l'isolation des périmètres."""
    from apps.formations.repositories import FormationModuleRepository, FormationRepository
    from apps.formations.services import FormationService

    service = FormationService(FormationRepository(), FormationModuleRepository())
    return service.creer(
        type_formation_id=type_formation.pk,
        intitule="Formation seconde",
        vague="Vague 2",
        date_debut=datetime.date(2025, 4, 7),
        date_fin=datetime.date(2025, 6, 27),
    )


@pytest.fixture
def groupe_planifiable(formation, specialite_generale):
    """Groupe configuré (horaires + jour de cours) avec un module à planifier."""
    module = Module.objects.create(titre="Module Lecture", specialite=specialite_generale)
    FormationModule.objects.create(
        formation=formation,
        module=module,
        volume_horaire=8,
        date_debut=formation.date_debut,
        date_fin=formation.date_fin,
        site_nom="SITE-A",
        batiment_nom="BAT-A",
        salle_nom="SALLE-A",
    )
    groupe = Groupe.objects.create(formation=formation, nom="GRP-LECTURE", max_auditeurs=20)
    ConfigGroupe.objects.create(
        groupe=groupe,
        matin_actif=True,
        matin_heure_debut=datetime.time(8, 0),
        matin_heure_fin=datetime.time(12, 0),
        soir_actif=True,
        soir_heure_debut=datetime.time(13, 0),
        soir_heure_fin=datetime.time(17, 0),
    )
    JourCours.objects.create(groupe=groupe, jour=0)
    return groupe, module


def _creer_seance(groupe, module, *, jour=datetime.date(2025, 1, 6), heure=8, duree=240, salle="SALLE-A"):
    debut = datetime.time(heure, 0)
    fin = (datetime.datetime.combine(jour, debut) + datetime.timedelta(minutes=duree)).time()
    return Seance.objects.create(
        groupe=groupe,
        module=module,
        date=jour,
        heure_debut=debut,
        heure_fin=fin,
        duree_minutes=duree,
        site_nom="SITE-A",
        batiment_nom="BAT-A",
        salle_nom=salle,
    )


@pytest.mark.django_db
class TestSeanceAuditListView:
    def test_perimetre_limite_masque_les_journaux_hors_formation(
        self, gestion_client_limite, formation, autre_formation, specialite_generale
    ):
        """Un gestionnaire ne voit que les journaux rattachables à sa formation, de façon cohérente."""
        formation.responsable = gestion_client_limite.user_obj
        formation.save(update_fields=["responsable"])
        groupe = Groupe.objects.create(formation=formation, nom="GRP-A", max_auditeurs=10)
        groupe_autre = Groupe.objects.create(formation=autre_formation, nom="GRP-B", max_auditeurs=10)
        module = Module.objects.create(titre="Module Audit", specialite=specialite_generale)
        seance = _creer_seance(groupe, module)

        visible_groupe = PlanningAuditLog.objects.create(action=PlanningAuditLog.Action.GENERATE, groupe=groupe)
        visible_seance = PlanningAuditLog.objects.create(
            action=PlanningAuditLog.Action.CREATE, groupe=groupe, seance=seance
        )
        invisible_groupe_divergent = PlanningAuditLog.objects.create(
            action=PlanningAuditLog.Action.UPDATE, groupe=groupe_autre, seance=seance
        )
        invisible_autre_formation = PlanningAuditLog.objects.create(
            action=PlanningAuditLog.Action.DELETE, groupe=groupe_autre
        )
        invisible_orphelin = PlanningAuditLog.objects.create(action=PlanningAuditLog.Action.EXPORT)

        response = gestion_client_limite.get(reverse("seances:audit_list"))

        assert response.status_code == 200
        vus = {log.pk for log in response.context["logs"]}
        assert vus == {visible_groupe.pk, visible_seance.pk}
        assert not vus & {
            invisible_groupe_divergent.pk,
            invisible_autre_formation.pk,
            invisible_orphelin.pk,
        }

    def test_filtres_action_utilisateur_groupe_et_dates(self, logged_client, groupe_planifiable):
        """Les quatre filtres de l'écran d'audit restreignent réellement la liste."""
        groupe, module = groupe_planifiable
        seance = _creer_seance(groupe, module)
        from django.contrib.auth.models import User

        acteur = User.objects.create_user("acteurplanning", "acteur@example.com", "x")

        cible = PlanningAuditLog.objects.create(
            actor=acteur, action=PlanningAuditLog.Action.CREATE, groupe=groupe, seance=seance
        )
        autre = PlanningAuditLog.objects.create(action=PlanningAuditLog.Action.EXPORT)
        PlanningAuditLog.objects.filter(pk=cible.pk).update(
            created_at=timezone.make_aware(datetime.datetime(2025, 1, 6, 9, 0))
        )
        PlanningAuditLog.objects.filter(pk=autre.pk).update(
            created_at=timezone.make_aware(datetime.datetime(2025, 3, 6, 9, 0))
        )

        url = reverse("seances:audit_list")
        cas = [
            ({"action": "CREATE"}, cible),
            ({"username": "acteurpla"}, cible),
            ({"groupe": "GRP-LECT"}, cible),
            ({"date_from": "2025-03-01"}, autre),
            ({"date_to": "2025-01-31"}, cible),
        ]
        for filtres, attendu in cas:
            response = logged_client.get(url, filtres)
            assert response.status_code == 200
            # On ne raisonne que sur les deux journaux du test : un journal créé par
            # une autre fixture ne doit pas décider du résultat de l'assertion.
            vus = {log.pk for log in response.context["logs"]} & {cible.pk, autre.pk}
            assert vus == {attendu.pk}, f"filtre {filtres} mal appliqué : {vus}"

        response = logged_client.get(url, {"action": "INCONNUE"})
        assert {log.pk for log in response.context["logs"]} & {cible.pk, autre.pk} == {cible.pk, autre.pk}


@pytest.mark.django_db
class TestPlanningChevauchementsView:
    def test_identifiant_invalide_est_ignore(self, logged_client, groupe_planifiable):
        """Un paramètre non numérique ne doit ni planter l'écran ni élargir l'analyse."""
        url = reverse("seances:chevauchements")

        for valeur in ("abc", "1e3", "9" * 25):
            response = logged_client.get(url, {"formation": valeur})
            assert response.status_code == 200
            assert response.context["formation_ids_selected"] == set()

    def test_selection_hors_perimetre_est_videe(self, gestion_client_limite, formation, autre_formation):
        """Un gestionnaire qui demande une formation non autorisée n'obtient aucune analyse."""
        formation.responsable = gestion_client_limite.user_obj
        formation.save(update_fields=["responsable"])

        response = gestion_client_limite.get(reverse("seances:chevauchements"), {"formation": autre_formation.pk})

        assert response.status_code == 200
        assert response.context["formation_ids_selected"] == set()
        assert response.context["report"].nb_formations == 0

    def test_collision_de_salle_entre_formations_detectee(
        self, logged_client, formation, autre_formation, specialite_generale
    ):
        """Deux formations dans la même salle au même créneau sont signalées."""
        module = Module.objects.create(titre="Module Collision", specialite=specialite_generale)
        groupe_a = Groupe.objects.create(formation=formation, nom="GRP-C1", max_auditeurs=10)
        groupe_b = Groupe.objects.create(formation=autre_formation, nom="GRP-C2", max_auditeurs=10)
        _creer_seance(groupe_a, module, jour=datetime.date(2025, 1, 8), heure=8)
        _creer_seance(groupe_b, module, jour=datetime.date(2025, 1, 8), heure=10)

        response = logged_client.get(
            reverse("seances:chevauchements"),
            {"formation": [formation.pk, autre_formation.pk]},
        )

        assert response.status_code == 200
        report = response.context["report"]
        assert report.nb_formations == 2
        assert report.nb_collisions >= 1
        assert response.context["formation_ids_selected"] == {formation.pk, autre_formation.pk}


@pytest.mark.django_db
class TestSeancePreviewHtmxView:
    def test_fragment_avec_compteurs(self, logged_client, groupe_planifiable):
        """Le fragment HTMX renvoie le nombre de séances, d'heures et de conflits."""
        groupe, _ = groupe_planifiable

        response = logged_client.post(reverse("seances:preview_htmx", kwargs={"groupe_pk": groupe.pk}))

        assert response.status_code == 200
        assert response.context["preview_total_seances"] >= 1
        assert response.context["preview_total_heures"] > 0
        assert response.context["preview_conflits_count"] == 0
        assert "preview_error" not in response.context
        assert Seance.objects.filter(groupe=groupe).count() == 0

    def test_groupe_non_configure_affiche_l_erreur(self, logged_client, groupe_planifiable):
        """Sans jour de cours, l'aperçu explique la configuration manquante sans lever d'erreur."""
        groupe, _ = groupe_planifiable
        groupe.jours_cours.all().delete()

        response = logged_client.post(reverse("seances:preview_htmx", kwargs={"groupe_pk": groupe.pk}))

        assert response.status_code == 200
        assert "configuré" in response.context["preview_error"]
        assert response.context["preview_total_seances"] == 0
        assert response.context["preview_conflits_count"] == 0


@pytest.mark.django_db
class TestSyntheseDocxViews:
    CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    def test_synthese_formation_module(self, logged_client, groupe_planifiable):
        formation = groupe_planifiable[0].formation
        _, module = groupe_planifiable
        _creer_seance(*groupe_planifiable)

        response = logged_client.get(
            reverse(
                "seances:formation_module_synthese_docx",
                kwargs={"formation_pk": formation.pk, "module_pk": module.pk},
            )
        )

        assert response.status_code == 200
        assert response["Content-Type"] == self.CONTENT_TYPE
        assert response["Content-Disposition"].startswith('attachment; filename="SYNTHESE_UP_')
        assert "FAB_2025" in response["Content-Disposition"]
        assert len(response.content) > 0
        log = PlanningAuditLog.objects.get(action=PlanningAuditLog.Action.EXPORT)
        assert log.details["scope"] == "formation_module"
        assert log.details["module_id"] == module.pk

    def test_synthese_groupe_module(self, logged_client, groupe_planifiable):
        groupe, module = groupe_planifiable
        _creer_seance(groupe, module)

        response = logged_client.get(
            reverse(
                "seances:groupe_module_synthese_docx",
                kwargs={"groupe_pk": groupe.pk, "module_pk": module.pk},
            )
        )

        assert response.status_code == 200
        assert response["Content-Type"] == self.CONTENT_TYPE
        assert "GRP-LECTURE" in response["Content-Disposition"]
        log = PlanningAuditLog.objects.get(action=PlanningAuditLog.Action.EXPORT)
        assert log.details["scope"] == "groupe_module"
        assert log.details["groupe_id"] == groupe.pk
        assert log.groupe_id == groupe.pk

    def test_synthese_docx_refusee_sans_role(self, db, groupe_planifiable, formation):
        """Les synthèses restent protégées par la permission de lecture planning."""
        from django.contrib.auth.models import User

        User.objects.create_user("sansrole", "sansrole@example.com", "testpass123")
        client = Client()
        client.login(username="sansrole", password="testpass123")
        groupe, module = groupe_planifiable

        for url in (
            reverse(
                "seances:formation_module_synthese_docx",
                kwargs={"formation_pk": formation.pk, "module_pk": module.pk},
            ),
            reverse(
                "seances:groupe_module_synthese_docx",
                kwargs={"groupe_pk": groupe.pk, "module_pk": module.pk},
            ),
        ):
            assert client.get(url).status_code == 403


@pytest.mark.django_db
class TestGenerationPlanning:
    def test_generation_persiste_et_journalise(self, logged_client, groupe_planifiable):
        """Le mode par défaut génère réellement les séances et laisse une trace d'audit."""
        groupe, _ = groupe_planifiable

        response = logged_client.post(reverse("seances:preview", kwargs={"groupe_pk": groupe.pk}))

        assert response.status_code == 302
        assert Seance.objects.filter(groupe=groupe).exists()
        log = PlanningAuditLog.objects.get(action=PlanningAuditLog.Action.GENERATE)
        assert log.groupe_id == groupe.pk
        assert log.details["nb_seances"] == Seance.objects.filter(groupe=groupe).count()

    def test_generation_impossible_message_erreur_sans_planter(self, logged_client, groupe_planifiable):
        """Un groupe non configuré produit un message d'erreur, pas une page 500."""
        groupe, _ = groupe_planifiable
        groupe.jours_cours.all().delete()

        response = logged_client.post(
            reverse("seances:preview", kwargs={"groupe_pk": groupe.pk}),
            follow=True,
        )

        assert response.status_code == 200
        assert Seance.objects.filter(groupe=groupe).count() == 0
        assert not PlanningAuditLog.objects.filter(action=PlanningAuditLog.Action.GENERATE).exists()
        messages_list = [m.message for m in response.context["messages"]]
        assert any("configuré" in m for m in messages_list)


@pytest.mark.django_db
class TestFormatsExportPlanning:
    def test_format_complet_est_normalise_en_cours(self, logged_client, groupe_planifiable):
        """L'alias historique `complet` produit l'export cours et se journalise comme tel."""
        groupe, _ = groupe_planifiable
        _creer_seance(groupe, groupe_planifiable[1])

        response = logged_client.get(reverse("seances:export", kwargs={"groupe_pk": groupe.pk}), {"format": "complet"})

        assert response.status_code == 200
        log = PlanningAuditLog.objects.get(action=PlanningAuditLog.Action.EXPORT)
        assert log.details["format_export"] == "cours"
        assert "_cours" not in response["Content-Disposition"]

    def test_format_inconnu_retombe_sur_cours(self, logged_client, groupe_planifiable):
        """Un format non prévu ne casse pas l'export : il retombe sur le format par défaut."""
        groupe, module = groupe_planifiable
        _creer_seance(groupe, module)

        response = logged_client.get(reverse("seances:export", kwargs={"groupe_pk": groupe.pk}), {"format": "bidon"})

        assert response.status_code == 200
        log = PlanningAuditLog.objects.get(action=PlanningAuditLog.Action.EXPORT)
        assert log.details["format_export"] == "cours"

    def test_format_seances_nomme_le_fichier(self, logged_client, groupe_planifiable):
        """La variante choisie apparaît dans le nom du fichier et dans le journal."""
        groupe, module = groupe_planifiable
        _creer_seance(groupe, module)

        response = logged_client.get(reverse("seances:export", kwargs={"groupe_pk": groupe.pk}), {"format": "seances"})

        assert response.status_code == 200
        assert "_seances.xlsx" in response["Content-Disposition"]
        assert PlanningAuditLog.objects.get(action=PlanningAuditLog.Action.EXPORT).details["format_export"] == "seances"

    def test_zip_formation_avec_variante_formateurs(self, logged_client, groupe_planifiable):
        """L'archive ZIP d'une formation porte la variante demandée."""
        groupe, module = groupe_planifiable
        _creer_seance(groupe, module)

        response = logged_client.get(
            reverse("seances:formation_export_zip", kwargs={"formation_pk": groupe.formation_id}),
            {"format": "formateurs"},
        )

        assert response.status_code == 200
        assert response["Content-Type"] == "application/zip"
        assert response["Content-Disposition"].endswith('_formateurs.zip"')
        log = PlanningAuditLog.objects.get(action=PlanningAuditLog.Action.EXPORT)
        assert log.details["scope"] == "formation_zip"
        assert log.details["format_export"] == "formateurs"


@pytest.mark.django_db
class TestFormulairesSeances:
    def test_creation_refusee_si_formulaire_incomplet(self, logged_client, groupe_planifiable):
        """Un formulaire vide n'écrit rien et explique l'erreur."""
        groupe, _ = groupe_planifiable

        response = logged_client.post(reverse("seances:create", kwargs={"groupe_pk": groupe.pk}), {}, follow=True)

        assert response.status_code == 200
        assert Seance.objects.filter(groupe=groupe).count() == 0
        messages_list = [m.message for m in response.context["messages"]]
        assert any(m.startswith("Erreur création séance") for m in messages_list)

    def test_modification_refusee_si_formulaire_incomplet(self, logged_client, groupe_planifiable):
        """Une modification invalide laisse la séance inchangée."""
        groupe, module = groupe_planifiable
        seance = _creer_seance(groupe, module)

        response = logged_client.post(reverse("seances:update", kwargs={"pk": seance.pk}), {}, follow=True)

        assert response.status_code == 200
        seance.refresh_from_db()
        assert seance.date == datetime.date(2025, 1, 6)
        messages_list = [m.message for m in response.context["messages"]]
        assert any(m.startswith("Erreur modification séance") for m in messages_list)


@pytest.mark.django_db
class TestGardesEtAvertissements:
    def test_htmx_refuse_a_un_role_lecture_seule(self, direction_client, groupe_planifiable):
        """L'aperçu HTMX génère des séances en mémoire : la permission d'écriture est exigée."""
        groupe, _ = groupe_planifiable

        response = direction_client.post(reverse("seances:preview_htmx", kwargs={"groupe_pk": groupe.pk}))

        assert response.status_code == 403

    def test_avertissement_modules_partiellement_planifies(self, logged_client, groupe_planifiable, monkeypatch):
        """Plus de trois modules en échec : le message d'avertissement résume et compte les autres."""
        from apps.seances.services import PlanningService

        groupe, _ = groupe_planifiable
        echecs = [{"module_titre": f"Module {index}"} for index in range(5)]

        def faux_generer(self, groupe_pk, *, mode, actor):  # noqa: ARG001 - signature du service
            self._derniers_echecs_modules = echecs
            return []

        monkeypatch.setattr(PlanningService, "generer_pour_groupe", faux_generer)

        response = logged_client.post(reverse("seances:preview", kwargs={"groupe_pk": groupe.pk}), follow=True)

        assert response.status_code == 200
        avertissements = [m.message for m in response.context["messages"] if "non entièrement planifié" in m.message]
        assert len(avertissements) == 1
        assert "Module 0, Module 1, Module 2 (+2 autres)" in avertissements[0]
        log = PlanningAuditLog.objects.get(action=PlanningAuditLog.Action.GENERATE)
        assert log.details["nb_modules_partiels"] == 5

    @pytest.mark.parametrize("route", ["seances:formation_export", "seances:formation_export_zip"])
    @pytest.mark.parametrize("format_demande", ["complet", "bidon"])
    def test_export_formation_normalise_le_format(self, logged_client, groupe_planifiable, route, format_demande):
        """Les exports de formation appliquent la même normalisation que l'export de groupe."""
        groupe, module = groupe_planifiable
        _creer_seance(groupe, module)

        response = logged_client.get(
            reverse(route, kwargs={"formation_pk": groupe.formation_id}), {"format": format_demande}
        )

        assert response.status_code == 200
        log = PlanningAuditLog.objects.get(action=PlanningAuditLog.Action.EXPORT)
        assert log.details["format_export"] == "cours"
