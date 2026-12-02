"""Génération automatique : effets réels sur données fictives et messages HTTP."""

import datetime

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.contrib.messages import get_messages
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.models.deletion import ProtectedError
from django.db.models.signals import post_delete
from django.test import Client, RequestFactory
from django.urls import reverse

from apps.formations.models import (
    AffectationFormateurGroupe,
    Formation,
    FormationModule,
    Inscription,
    ResponsableUnitePedagogique,
)
from apps.groupes.models import ConfigGroupe, Groupe, GroupeAuditeur, JourCours
from apps.groupes.services import RegenerationAutomatiqueRefusee
from apps.groupes.view_helpers import make_groupe_service, messages_rapport_planning_formation
from apps.injs_lmd.models import GroupeProfilLMD, SeancePublicationRegistry
from apps.parametrage.models import Batiment, Salle, Site
from apps.referentiels.models import Module
from apps.seances.models import PlanningAuditLog, PlanningRun, Seance
from apps.seances.services import PlanningService


@pytest.fixture
def ancien_lot(formation, auditeur, module_referentiel, formateur_general_planning):
    """Un lot supprimable, sans registre, avec plusieurs données en cascade."""
    groupe = Groupe.objects.create(formation=formation, nom="ANCIEN-FICTIF", max_auditeurs=15)
    config = ConfigGroupe.objects.create(groupe=groupe, matin_actif=True, soir_actif=False)
    jour = JourCours.objects.create(groupe=groupe, jour=0)
    membre = GroupeAuditeur.objects.create(groupe=groupe, auditeur=auditeur)
    affectation = AffectationFormateurGroupe.objects.create(
        groupe=groupe, module=module_referentiel, formateur=formateur_general_planning
    )
    profil = GroupeProfilLMD.objects.create(groupe=groupe, injs_groupe_id="ancien-groupe-fictif")
    seance = Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        date=datetime.date(2099, 1, 5),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    audit = PlanningAuditLog.objects.create(
        groupe=groupe, seance=seance, action=PlanningAuditLog.Action.CREATE, details={"origine": "test fictif"}
    )
    run = PlanningRun.objects.create(
        formation=formation, mode="best_effort", statut=PlanningRun.Statut.TERMINE, synthese={"ancien": True}
    )
    return {
        "groupe": groupe,
        "config": config,
        "jour": jour,
        "membre": membre,
        "affectation": affectation,
        "profil": profil,
        "seance": seance,
        "audit": audit,
        "run": run,
    }


def _photographie(lot):
    return {nom: type(objet).objects.filter(pk=objet.pk).values().first() for nom, objet in lot.items()}


def _retirer_profil_fictif(lot):
    """Les essais de suppression autorisée ne contiennent pas de profil LMD."""
    lot.pop("profil").delete()


def _url(formation):
    return reverse("groupes:auto_generate", args=[formation.pk])


def _textes(reponse):
    return [str(message) for message in get_messages(reponse.wsgi_request)]


def _module_avec_planning(formation, module, parametres):
    parametres.jours_defaut = [0, 1, 2, 3, 4]
    parametres.save(update_fields=["jours_defaut"])
    site = Site.objects.create(nom="SITE-AUTO-FICTIF", actif=True)
    batiment = Batiment.objects.create(site=site, nom="BAT-AUTO-FICTIF", actif=True)
    Salle.objects.create(batiment=batiment, nom="SALLE-AUTO-FICTIF", capacite_max=40, actif=True)
    return FormationModule.objects.create(
        formation=formation, module=module, volume_horaire=4, grade_cible="A3", site_nom=site.nom
    )


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
@pytest.mark.parametrize("scenario", ["sans_module", "grade_incompatible"])
def test_service_reset_vide_conserve_le_lot(formation, ancien_lot, module_referentiel, scenario):
    _retirer_profil_fictif(ancien_lot)
    if scenario == "grade_incompatible":
        FormationModule.objects.create(
            formation=formation, module=module_referentiel, volume_horaire=4, grade_cible="B"
        )
    avant = _photographie(ancien_lot)

    nb = make_groupe_service().generer_automatiquement_par_grade(formation.pk, reset=True)

    assert nb == 0
    assert _photographie(ancien_lot) == avant
    assert not Inscription.objects.filter(formation=formation).exists()
    assert PlanningRun.objects.filter(formation=formation).count() == 1


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
@pytest.mark.parametrize("scenario", ["sans_module", "grade_incompatible"])
def test_vue_reset_vide_avertit_et_conserve_le_lot(admin_client, formation, ancien_lot, module_referentiel, scenario):
    _retirer_profil_fictif(ancien_lot)
    if scenario == "grade_incompatible":
        FormationModule.objects.create(
            formation=formation, module=module_referentiel, volume_horaire=4, grade_cible="B"
        )
    avant = _photographie(ancien_lot)

    reponse = admin_client.post(_url(formation))

    assert reponse.status_code == 302
    assert _photographie(ancien_lot) == avant
    assert not Inscription.objects.filter(formation=formation).exists()
    assert any(
        "Aucun groupe" in texte and "remplacement en base" in texte and "annulé" in texte and "modules" in texte
        for texte in _textes(reponse)
    )


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_reset_vide_annule_son_savepoint_et_ses_callbacks_pas_la_transaction_exterieure(formation, ancien_lot):
    _retirer_profil_fictif(ancien_lot)
    callbacks = []
    signaux = []
    groupe_id = ancien_lot["groupe"].pk

    def sur_suppression(sender, instance, using, **kwargs):
        if instance.pk == groupe_id:
            signaux.append(instance.pk)
            transaction.on_commit(lambda: callbacks.append(groupe_id), using=using)

    post_delete.connect(sur_suppression, sender=Groupe, weak=False)
    try:
        with transaction.atomic():
            get_user_model().objects.create(username="ecriture-exterieure-fictive")
            transaction.on_commit(lambda: callbacks.append("extérieur"))
            assert make_groupe_service().generer_automatiquement_par_grade(formation.pk, reset=True) == 0
            assert not transaction.get_rollback()
            assert Groupe.objects.filter(pk=groupe_id).exists()
        assert get_user_model().objects.filter(username="ecriture-exterieure-fictive").exists()
        assert signaux == [groupe_id]  # Le signal a bien été appelé avant le rollback du savepoint.
        assert callbacks == ["extérieur"]
    finally:
        post_delete.disconnect(sur_suppression, sender=Groupe)


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_sans_reset_zero_ne_complete_pas_les_modules_d_un_auditeur_deja_inscrit(
    formation, ancien_lot, auditeur, module_referentiel
):
    premier = FormationModule.objects.create(
        formation=formation, module=module_referentiel, volume_horaire=4, grade_cible="A3"
    )
    autre_module = Module.objects.create(titre="Autre module fictif", specialite=module_referentiel.specialite)
    second = FormationModule.objects.create(
        formation=formation, module=autre_module, volume_horaire=4, grade_cible="A3"
    )
    Inscription.objects.create(formation=formation, formation_module=premier, auditeur=auditeur)
    avant = _photographie(ancien_lot)

    nb = make_groupe_service().generer_automatiquement_par_grade(formation.pk, reset=False)

    assert nb == 0
    assert _photographie(ancien_lot) == avant
    # Le backfill actuel saute entièrement un auditeur déjà inscrit à la formation.
    assert not Inscription.objects.filter(formation=formation, formation_module=second, auditeur=auditeur).exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_vue_reset_reussie_reaffecte_et_ne_dit_pas_que_les_affectations_sont_inchangees(
    admin_client, formation, ancien_lot, auditeur, module_referentiel, parametres
):
    _retirer_profil_fictif(ancien_lot)
    fm = _module_avec_planning(formation, module_referentiel, parametres)
    # L'ancien membre n'a pas d'inscription ; le reset le libère pour le backfill.
    assert not Inscription.objects.filter(formation=formation, auditeur=auditeur).exists()

    reponse = admin_client.post(_url(formation))

    assert reponse.status_code == 302
    assert not Groupe.objects.filter(pk=ancien_lot["groupe"].pk).exists()
    nouveau = Groupe.objects.get(formation=formation)
    assert GroupeAuditeur.objects.filter(groupe=nouveau, auditeur=auditeur).exists()
    assert Inscription.objects.filter(formation=formation, formation_module=fm, auditeur=auditeur).exists()
    assert Seance.objects.filter(groupe=nouveau).exists()
    assert SeancePublicationRegistry.objects.filter(groupe_principal=nouveau).exists()
    assert not GroupeProfilLMD.objects.filter(groupe=nouveau).exists()
    ancien_lot["audit"].refresh_from_db()
    assert ancien_lot["audit"].groupe_id is None and ancien_lot["audit"].seance_id is None
    run = PlanningRun.objects.filter(formation=formation).exclude(pk=ancien_lot["run"].pk).get()
    assert run.statut == PlanningRun.Statut.TERMINE and run.actor_id == int(admin_client.session["_auth_user_id"])
    textes = _textes(reponse)
    assert any("Planning régénéré" in texte for texte in textes)
    assert any("groupe(s) régénéré(s)" in texte for texte in textes)
    assert not any(
        "ne modifie pas les affectations d'étudiants" in texte
        or "affectations d'étudiants aux groupes sont inchangées" in texte
        for texte in textes
    )


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_regeneration_planning_seule_peut_dire_que_les_affectations_sont_inchangees(
    admin_client, formation, ancien_lot, auditeur, module_referentiel, parametres
):
    fm = _module_avec_planning(formation, module_referentiel, parametres)
    Inscription.objects.create(formation=formation, formation_module=fm, auditeur=auditeur)

    reponse = admin_client.post(reverse("groupes:regenerer_planning", args=[formation.pk]))

    assert reponse.status_code == 302
    assert GroupeAuditeur.objects.filter(groupe=ancien_lot["groupe"], auditeur=auditeur).exists()
    assert any("ne modifie pas les affectations d'étudiants" in texte for texte in _textes(reponse))


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_best_effort_peut_remplacer_le_lot_sans_aucune_seance(
    admin_client, formation, ancien_lot, auditeur, module_referentiel, parametres
):
    _retirer_profil_fictif(ancien_lot)
    parametres.jours_defaut = []
    parametres.save(update_fields=["jours_defaut"])
    FormationModule.objects.create(formation=formation, module=module_referentiel, volume_horaire=4, grade_cible="A3")

    reponse = admin_client.post(_url(formation))

    assert reponse.status_code == 302
    assert not Groupe.objects.filter(pk=ancien_lot["groupe"].pk).exists()
    nouveau = Groupe.objects.get(formation=formation)
    assert GroupeAuditeur.objects.filter(groupe=nouveau, auditeur=auditeur).exists()
    assert not Seance.objects.filter(groupe=nouveau).exists()
    run = PlanningRun.objects.filter(formation=formation).exclude(pk=ancien_lot["run"].pk).get()
    assert run.statut == PlanningRun.Statut.TERMINE and run.groupes[0]["status"] == "erreur"
    assert any("Aucune séance" in texte for texte in _textes(reponse))


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_vue_avertit_apres_exception_dans_la_transaction_et_rollback_du_lot(
    admin_client, formation, ancien_lot, auditeur, module_referentiel, parametres, monkeypatch
):
    _retirer_profil_fictif(ancien_lot)
    _module_avec_planning(formation, module_referentiel, parametres)
    avant = _photographie(ancien_lot)
    generer = PlanningService.generer_pour_groupe
    observations = []

    def echouer_apres_generation(self, groupe_id, **kwargs):
        resultat = generer(self, groupe_id, **kwargs)
        observations.append(
            (
                Groupe.objects.filter(pk=ancien_lot["groupe"].pk).exists(),
                GroupeAuditeur.objects.filter(groupe_id=groupe_id, auditeur=auditeur).exists(),
                len(resultat),
            )
        )
        raise RuntimeError("detail-technique-fictif-a-ne-pas-afficher")

    monkeypatch.setattr(PlanningService, "generer_pour_groupe", echouer_apres_generation)
    assert not connection.in_atomic_block
    reponse = admin_client.post(_url(formation))

    assert reponse.status_code == 302
    assert observations and observations[0][0:2] == (False, True) and observations[0][2] > 0
    assert _photographie(ancien_lot) == avant
    assert not Inscription.objects.filter(formation=formation).exists()
    assert not SeancePublicationRegistry.objects.filter(groupe_principal__formation=formation).exists()
    assert PlanningRun.objects.filter(formation=formation).count() == 1
    textes = _textes(reponse)
    assert any("ont pu être modifiés" in texte and "avant toute relance" in texte for texte in textes)
    assert not any("detail-technique-fictif" in texte for texte in textes)


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
@pytest.mark.parametrize("type_erreur", ["runtime", "value", "validation", "permission", "protected", "garde"])
def test_vue_callback_fictif_apres_commit_ne_doit_pas_promettre_le_rollback(
    admin_client, formation, ancien_lot, auditeur, module_referentiel, parametres, monkeypatch, type_erreur
):
    _retirer_profil_fictif(ancien_lot)
    _module_avec_planning(formation, module_referentiel, parametres)
    generer = PlanningService.generer_pour_groupe
    erreurs = {
        "runtime": RuntimeError("callback fictif après commit"),
        "value": ValueError("callback fictif après commit"),
        "validation": ValidationError("callback fictif après commit"),
        "permission": PermissionDenied("callback fictif après commit"),
        "protected": ProtectedError("callback fictif après commit", []),
        "garde": RegenerationAutomatiqueRefusee("callback fictif après commit"),
    }

    def programmer_callback(self, groupe_id, **kwargs):
        resultat = generer(self, groupe_id, **kwargs)

        def echouer():
            raise erreurs[type_erreur]

        transaction.on_commit(echouer)
        return resultat

    monkeypatch.setattr(PlanningService, "generer_pour_groupe", programmer_callback)
    assert not connection.in_atomic_block
    reponse = admin_client.post(_url(formation))

    assert reponse.status_code == 302
    assert not Groupe.objects.filter(pk=ancien_lot["groupe"].pk).exists()
    nouveau = Groupe.objects.get(formation=formation)
    assert GroupeAuditeur.objects.filter(groupe=nouveau, auditeur=auditeur).exists()
    assert Seance.objects.filter(groupe=nouveau).exists()
    assert PlanningRun.objects.filter(formation=formation).exclude(pk=ancien_lot["run"].pk).exists()
    textes = _textes(reponse)
    assert any("ont pu être modifiés" in texte and "avant toute relance" in texte for texte in textes)
    assert not any("Régénération refusée : un registre" in texte for texte in textes)


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_reset_refuse_un_ancien_membre_inscrit_uniquement_ailleurs(
    admin_client, formation, ancien_lot, auditeur, auditeur2, module_referentiel, parametres
):
    """Un nouveau groupe ne doit plus masquer l'exclusion d'un ancien membre."""
    _retirer_profil_fictif(ancien_lot)
    avant = _photographie(ancien_lot)
    fm = _module_avec_planning(formation, module_referentiel, parametres)
    fm.grade_cible = ""
    fm.save(update_fields=["grade_cible"])
    autre = Formation.objects.create(
        type_formation=formation.type_formation,
        intitule="Autre formation fictive",
        date_debut=formation.date_debut,
        date_fin=formation.date_fin,
    )
    fm_autre = FormationModule.objects.create(formation=autre, module=module_referentiel, volume_horaire=4)
    Inscription.objects.create(formation=autre, formation_module=fm_autre, auditeur=auditeur)
    Inscription.objects.create(formation=formation, formation_module=fm, auditeur=auditeur2)

    reponse = admin_client.post(_url(formation))

    assert reponse.status_code == 302
    assert _photographie(ancien_lot) == avant
    assert GroupeAuditeur.objects.filter(groupe__formation=formation, auditeur=auditeur).exists()
    assert not GroupeAuditeur.objects.filter(groupe__formation=formation, auditeur=auditeur2).exists()
    assert any("étudiant" in texte and "réaffect" in texte for texte in _textes(reponse))


@pytest.mark.django_db
def test_confirmation_annonce_les_gardes_et_les_limites(admin_client, formation, ancien_lot):
    contenu = admin_client.get(reverse("groupes:list", args=[formation.pk])).content.decode()
    assert "profils ou liens LMD" in contenu
    assert "étudiants non réaffectables" in contenu
    assert "liens d'audit détachés" in contenu
    assert "ne figent pas les modifications concurrentes" in contenu
    assert "planning peut être incomplet" in contenu


@pytest.mark.django_db
def test_vue_refuse_le_perimetre_rup_partiel_meme_avec_permissions_directes(formation, ancien_lot, module_referentiel):
    FormationModule.objects.create(formation=formation, module=module_referentiel, volume_horaire=4)
    utilisateur = get_user_model().objects.create_user("rup-auto-fictif", password="mot-de-passe-fictif")
    role, _ = Group.objects.get_or_create(name="RUP_EDT")
    utilisateur.groups.add(role)
    utilisateur.user_permissions.add(
        *Permission.objects.filter(content_type__app_label="groupes", codename__in=["add_groupe", "delete_groupe"]),
        Permission.objects.get(content_type__app_label="seances", codename="change_seance"),
    )
    ResponsableUnitePedagogique.objects.create(user=utilisateur, module=module_referentiel)
    client = Client()
    client.force_login(utilisateur)
    avant = _photographie(ancien_lot)

    reponse = client.post(_url(formation))

    assert reponse.status_code == 403
    assert _photographie(ancien_lot) == avant


@pytest.mark.django_db
@pytest.mark.parametrize("partiel", [False, True])
@pytest.mark.parametrize("affectations_inchangees", [None, False, True])
def test_rapport_n_affirme_la_conservation_que_si_l_appelant_la_precise(partiel, affectations_inchangees):
    requete = RequestFactory().get("/")
    requete.session = {}
    requete._messages = FallbackStorage(requete)
    groupes = (
        [{"status": "partiel", "nom": "FICTIF", "echecs_modules": [{"module_titre": "FICTIF"}]}] if partiel else []
    )
    synthese = {"nb_groupes": 2, "nb_groupes_ok": 1 if partiel else 2, "nb_seances_total": 3}
    options = {} if affectations_inchangees is None else {"affectations_inchangees": affectations_inchangees}

    messages_rapport_planning_formation(requete, groupes, synthese, **options)

    textes = [str(message) for message in get_messages(requete)]
    assert any("Planning régénéré" in texte for texte in textes)
    assert any("ne modifie pas les affectations d'étudiants" in texte for texte in textes) is (
        affectations_inchangees is True
    )
    if partiel:
        assert any("planning partiel" in texte for texte in textes)


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_reutilisation_du_service_ne_reutilise_pas_le_rapport_precedent(
    formation, ancien_lot, module_referentiel, parametres
):
    _retirer_profil_fictif(ancien_lot)
    _module_avec_planning(formation, module_referentiel, parametres)
    service = make_groupe_service()
    assert service.generer_automatiquement_par_grade(formation.pk, reset=True) == 1
    assert service.dernier_rapport_planning and service.dernier_rapport_planning["formation_id"] == formation.pk

    vide = Formation.objects.create(
        type_formation=formation.type_formation,
        intitule="Formation vide fictive",
        date_debut=formation.date_debut,
        date_fin=formation.date_fin,
    )
    assert service.generer_automatiquement_par_grade(vide.pk, reset=False) == 0
    assert service.dernier_rapport_planning is None
    assert service.derniers_echecs_planning == []


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_un_second_reset_peut_etre_refuse_par_les_brouillons_du_premier(
    admin_client, formation, ancien_lot, auditeur, module_referentiel, parametres
):
    _retirer_profil_fictif(ancien_lot)
    _module_avec_planning(formation, module_referentiel, parametres)
    assert admin_client.post(_url(formation)).status_code == 302
    nouveau = Groupe.objects.get(formation=formation)
    registre = SeancePublicationRegistry.objects.get(groupe_principal=nouveau)
    assert registre.statut == SeancePublicationRegistry.StatutPublication.BROUILLON
    donnees_registre = SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get()
    seances = list(Seance.objects.filter(groupe=nouveau).values().order_by("pk"))

    reponse = admin_client.post(_url(formation))

    assert reponse.status_code == 302
    assert any("registre" in texte.lower() for texte in _textes(reponse))
    assert GroupeAuditeur.objects.filter(groupe=nouveau, auditeur=auditeur).exists()
    assert list(Seance.objects.filter(groupe=nouveau).values().order_by("pk")) == seances
    assert SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get() == donnees_registre


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_callback_apres_commit_exterieur_echappe_a_la_vue(
    admin_client, formation, ancien_lot, auditeur, module_referentiel, parametres, monkeypatch
):
    _retirer_profil_fictif(ancien_lot)
    _module_avec_planning(formation, module_referentiel, parametres)
    generer = PlanningService.generer_pour_groupe

    def programmer_callback(self, groupe_id, **kwargs):
        resultat = generer(self, groupe_id, **kwargs)

        def echouer():
            raise RuntimeError("callback extérieur fictif après commit")

        transaction.on_commit(echouer)
        return resultat

    monkeypatch.setattr(PlanningService, "generer_pour_groupe", programmer_callback)
    assert not connection.in_atomic_block
    with pytest.raises(RuntimeError, match="callback extérieur fictif"), transaction.atomic():
        reponse = admin_client.post(_url(formation))
        assert reponse.status_code == 302
        assert any("groupe(s) régénéré(s)" in texte for texte in _textes(reponse))
    assert not Groupe.objects.filter(pk=ancien_lot["groupe"].pk).exists()
    assert GroupeAuditeur.objects.filter(groupe__formation=formation, auditeur=auditeur).exists()
    assert PlanningRun.objects.filter(formation=formation).exclude(pk=ancien_lot["run"].pk).exists()


def _gestionnaire_avec_permissions(formation, codenames, *, permission_seance=False):
    utilisateur = get_user_model().objects.create_user("gestion-auto-fictif", password="mot-de-passe-fictif")
    role, _ = Group.objects.get_or_create(name="GESTIONNAIRE_EDT")
    role.permissions.clear()
    utilisateur.groups.add(role)
    utilisateur.user_permissions.add(
        *Permission.objects.filter(content_type__app_label="groupes", codename__in=codenames)
    )
    if permission_seance:
        utilisateur.user_permissions.add(
            Permission.objects.get(content_type__app_label="seances", codename="change_seance")
        )
    formation.responsable = utilisateur
    formation.save(update_fields=["responsable"])
    client = Client()
    client.force_login(utilisateur)
    return utilisateur, client


@pytest.mark.django_db
@pytest.mark.parametrize("droits", [[], ["add_groupe"], ["delete_groupe"]])
def test_vue_exige_les_deux_permissions_de_groupe(formation, ancien_lot, droits):
    _, client = _gestionnaire_avec_permissions(formation, droits, permission_seance=True)
    avant = _photographie(ancien_lot)
    assert client.post(_url(formation)).status_code == 403
    assert _photographie(ancien_lot) == avant


@pytest.mark.django_db
def test_vue_respecte_le_perimetre_du_gestionnaire(formation, ancien_lot):
    _retirer_profil_fictif(ancien_lot)
    utilisateur, client = _gestionnaire_avec_permissions(
        formation, ["add_groupe", "delete_groupe"], permission_seance=True
    )
    formation.responsable = None
    formation.save(update_fields=["responsable"])
    avant = _photographie(ancien_lot)
    assert client.post(_url(formation)).status_code == 404
    assert _photographie(ancien_lot) == avant
    formation.responsable = utilisateur
    formation.save(update_fields=["responsable"])
    assert client.post(_url(formation)).status_code == 302
    assert _photographie(ancien_lot) == avant  # Pas de module : remplacement annulé.


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_permissions_groupes_seules_ne_peuvent_pas_declencher_le_planning(
    formation, ancien_lot, auditeur, module_referentiel, parametres
):
    _retirer_profil_fictif(ancien_lot)
    _module_avec_planning(formation, module_referentiel, parametres)
    utilisateur, client = _gestionnaire_avec_permissions(formation, ["add_groupe", "delete_groupe"])
    avant = _photographie(ancien_lot)
    assert not utilisateur.has_perm("seances.change_seance")
    reponse = client.post(_url(formation))
    assert reponse.status_code == 403
    assert _photographie(ancien_lot) == avant
    assert not Inscription.objects.filter(formation=formation, auditeur=auditeur).exists()


@pytest.mark.django_db
def test_vue_exige_session_et_post(client, admin_client, formation, ancien_lot):
    avant = _photographie(ancien_lot)
    anonyme = client.post(_url(formation))
    assert anonyme.status_code == 302 and "login" in anonyme["Location"]
    assert admin_client.get(_url(formation)).status_code == 405
    assert _photographie(ancien_lot) == avant
