"""Refus conservateurs du reset automatique et permission de planning."""

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import OperationalError, transaction
from django.db.models.signals import post_delete
from django.urls import reverse

from apps.auditeurs.models import Auditeur
from apps.formations.models import Formation, FormationModule, Inscription, ResponsableUnitePedagogique
from apps.groupes.models import Groupe, GroupeAuditeur
from apps.groupes.services import RegenerationAutomatiqueRefusee
from apps.groupes.view_helpers import make_groupe_service
from apps.injs_lmd.models import GroupeProfilLMD
from apps.seances.models import PlanningRun, Seance
from apps.seances.services import PlanningService
from tests.groupes.test_generation_automatique_securite import (
    _gestionnaire_avec_permissions,
    _module_avec_planning,
    _photographie,
    _retirer_profil_fictif,
    _textes,
    _url,
)
from tests.groupes.test_generation_automatique_securite import ancien_lot as ancien_lot


def _preparer_membre_exclu(formation, ancien_lot, auditeur, auditeur2, module, parametres):
    _retirer_profil_fictif(ancien_lot)
    fm = _module_avec_planning(formation, module, parametres)
    fm.grade_cible = ""
    fm.save(update_fields=["grade_cible"])
    autre = Formation.objects.create(
        type_formation=formation.type_formation,
        intitule="Autre formation fictive",
        date_debut=formation.date_debut,
        date_fin=formation.date_fin,
    )
    fm_autre = FormationModule.objects.create(formation=autre, module=module, volume_horaire=4)
    Inscription.objects.create(formation=autre, formation_module=fm_autre, auditeur=auditeur)
    Inscription.objects.create(formation=formation, formation_module=fm, auditeur=auditeur2)
    libre = Auditeur.objects.create(matricule="RESET-LIBRE-FICTIF", nom="Libre", prenom="Fictif", grade="A3")
    return fm, libre


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
@pytest.mark.parametrize("avec_module", [False, True])
def test_service_refuse_profil_lmd_avant_toute_suppression(
    formation, ancien_lot, module_referentiel, parametres, avec_module
):
    if avec_module:
        _module_avec_planning(formation, module_referentiel, parametres)
    avant = _photographie(ancien_lot)
    signaux = []

    def observer(sender, instance, **kwargs):
        if instance.pk == ancien_lot["groupe"].pk:
            signaux.append(instance.pk)

    post_delete.connect(observer, sender=Groupe, weak=False)
    try:
        with pytest.raises(RegenerationAutomatiqueRefusee, match="[Pp]rofil.*LMD"):
            make_groupe_service().generer_automatiquement_par_grade(formation.pk, reset=True)
    finally:
        post_delete.disconnect(observer, sender=Groupe)
    assert signaux == []
    assert _photographie(ancien_lot) == avant
    assert not Inscription.objects.filter(formation=formation).exists()
    assert PlanningRun.objects.filter(formation=formation).count() == 1


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_vue_signale_profil_lmd_et_ne_supprime_pas_le_lot(
    admin_client, formation, ancien_lot, module_referentiel, parametres
):
    _module_avec_planning(formation, module_referentiel, parametres)
    avant = _photographie(ancien_lot)
    reponse = admin_client.post(_url(formation))
    assert reponse.status_code == 302
    assert _photographie(ancien_lot) == avant
    assert not Inscription.objects.filter(formation=formation).exists()
    assert any("profil" in texte.lower() and "LMD" in texte for texte in _textes(reponse))


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_lien_parent_lmd_d_un_autre_groupe_refuse_aussi_le_reset(formation, ancien_lot, module_referentiel, parametres):
    _retirer_profil_fictif(ancien_lot)
    _module_avec_planning(formation, module_referentiel, parametres)
    autre = Formation.objects.create(
        type_formation=formation.type_formation,
        intitule="Formation étrangère fictive",
        date_debut=formation.date_debut,
        date_fin=formation.date_fin,
    )
    autre_groupe = Groupe.objects.create(formation=autre, nom="AUTRE-FICTIF")
    # Relation inter-formation artificielle créée directement, sans full_clean.
    profil = GroupeProfilLMD.objects.create(groupe=autre_groupe, groupe_parent=ancien_lot["groupe"])
    avant = _photographie(ancien_lot)
    with pytest.raises(RegenerationAutomatiqueRefusee, match="LMD"):
        make_groupe_service().generer_automatiquement_par_grade(formation.pk, reset=True)
    assert _photographie(ancien_lot) == avant
    profil.refresh_from_db()
    assert profil.groupe_parent_id == ancien_lot["groupe"].pk


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
@pytest.mark.parametrize("mixage", [False, True])
def test_service_refuse_ancien_membre_exclu_et_annule_le_backfill(
    formation, ancien_lot, auditeur, auditeur2, module_referentiel, parametres, mixage
):
    _, libre = _preparer_membre_exclu(formation, ancien_lot, auditeur, auditeur2, module_referentiel, parametres)
    avant = _photographie(ancien_lot)
    inscriptions_avant = list(Inscription.objects.filter(formation=formation).values().order_by("pk"))

    with pytest.raises(RegenerationAutomatiqueRefusee, match="réaffect"):
        make_groupe_service().generer_automatiquement_par_grade(formation.pk, reset=True, mixage_grades=mixage)

    assert _photographie(ancien_lot) == avant
    assert list(Inscription.objects.filter(formation=formation).values().order_by("pk")) == inscriptions_avant
    assert not Inscription.objects.filter(formation=formation, auditeur=libre).exists()
    assert not GroupeAuditeur.objects.filter(groupe__formation=formation, auditeur=auditeur2).exists()
    assert PlanningRun.objects.filter(formation=formation).count() == 1


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_refus_membre_annule_le_savepoint_et_ses_callbacks_mais_pas_les_effets_immediats(
    formation, ancien_lot, auditeur, auditeur2, module_referentiel, parametres
):
    _, libre = _preparer_membre_exclu(formation, ancien_lot, auditeur, auditeur2, module_referentiel, parametres)
    avant = _photographie(ancien_lot)
    callbacks = []
    signaux = []
    groupe_id = ancien_lot["groupe"].pk

    def observer(sender, instance, using, **kwargs):
        if instance.pk == groupe_id:
            signaux.append(instance.pk)
            transaction.on_commit(lambda: callbacks.append("reset"), using=using)

    post_delete.connect(observer, sender=Groupe, weak=False)
    try:
        with transaction.atomic():
            get_user_model().objects.create(username="ecriture-exterieure-garde-fictive")
            transaction.on_commit(lambda: callbacks.append("extérieur"))
            with pytest.raises(RegenerationAutomatiqueRefusee, match="réaffect"):
                make_groupe_service().generer_automatiquement_par_grade(formation.pk, reset=True)
            assert not transaction.get_rollback()
            assert _photographie(ancien_lot) == avant
            assert not Inscription.objects.filter(formation=formation, auditeur=libre).exists()
        assert get_user_model().objects.filter(username="ecriture-exterieure-garde-fictive").exists()
        assert signaux == [groupe_id]  # Un effet immédiat n'est pas annulé par la base.
        assert callbacks == ["extérieur"]
    finally:
        post_delete.disconnect(observer, sender=Groupe)


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_verification_finale_refuse_une_affectation_retiree_pendant_le_planning(
    formation, ancien_lot, auditeur, module_referentiel, parametres, monkeypatch
):
    _retirer_profil_fictif(ancien_lot)
    _module_avec_planning(formation, module_referentiel, parametres)
    avant = _photographie(ancien_lot)
    generer = PlanningService.generer_pour_formation

    def retirer_membre_apres_planning(self, formation_id, **kwargs):
        rapport = generer(self, formation_id, **kwargs)
        GroupeAuditeur.objects.filter(groupe__formation_id=formation_id, auditeur=auditeur).delete()
        return rapport

    monkeypatch.setattr(PlanningService, "generer_pour_formation", retirer_membre_apres_planning)
    service = make_groupe_service()
    with pytest.raises(RegenerationAutomatiqueRefusee, match="réaffect"):
        service.generer_automatiquement_par_grade(formation.pk, reset=True)
    assert _photographie(ancien_lot) == avant
    assert not Inscription.objects.filter(formation=formation).exists()
    assert PlanningRun.objects.filter(formation=formation).count() == 1
    assert service.dernier_rapport_planning is None


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_vue_signale_ancien_membre_exclu_et_conserve_tout(
    admin_client, formation, ancien_lot, auditeur, auditeur2, module_referentiel, parametres
):
    _, libre = _preparer_membre_exclu(formation, ancien_lot, auditeur, auditeur2, module_referentiel, parametres)
    avant = _photographie(ancien_lot)
    reponse = admin_client.post(_url(formation), {"mixage_grades": "on"})
    assert reponse.status_code == 302
    assert _photographie(ancien_lot) == avant
    assert not Inscription.objects.filter(formation=formation, auditeur=libre).exists()
    assert any("réaffect" in texte and "étudiant" in texte for texte in _textes(reponse))


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
@pytest.mark.parametrize("mixage", [False, True])
def test_membre_inscrit_dans_la_formation_reste_reaffectable_meme_inscrit_ailleurs(
    formation, ancien_lot, auditeur, module_referentiel, parametres, mixage
):
    _retirer_profil_fictif(ancien_lot)
    fm = _module_avec_planning(formation, module_referentiel, parametres)
    Inscription.objects.create(formation=formation, formation_module=fm, auditeur=auditeur)
    autre = Formation.objects.create(
        type_formation=formation.type_formation,
        intitule="Autre formation fictive",
        date_debut=formation.date_debut,
        date_fin=formation.date_fin,
    )
    fm_autre = FormationModule.objects.create(formation=autre, module=module_referentiel, volume_horaire=4)
    Inscription.objects.create(formation=autre, formation_module=fm_autre, auditeur=auditeur)
    nb = make_groupe_service().generer_automatiquement_par_grade(formation.pk, reset=True, mixage_grades=mixage)
    assert nb == 1
    assert not Groupe.objects.filter(pk=ancien_lot["groupe"].pk).exists()
    assert GroupeAuditeur.objects.filter(groupe__formation=formation, auditeur=auditeur).exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
@pytest.mark.parametrize("mixage", [False, True])
def test_tous_les_anciens_membres_sont_reaffectes_meme_si_un_etait_dans_deux_groupes(
    formation, ancien_lot, auditeur, auditeur2, module_referentiel, parametres, mixage
):
    _retirer_profil_fictif(ancien_lot)
    fm = _module_avec_planning(formation, module_referentiel, parametres)
    autre_groupe = Groupe.objects.create(formation=formation, nom="SECOND-ANCIEN-FICTIF")
    GroupeAuditeur.objects.create(groupe=autre_groupe, auditeur=auditeur)
    GroupeAuditeur.objects.create(groupe=autre_groupe, auditeur=auditeur2)
    Inscription.objects.create(formation=formation, formation_module=fm, auditeur=auditeur)
    Inscription.objects.create(formation=formation, formation_module=fm, auditeur=auditeur2)

    assert make_groupe_service().generer_automatiquement_par_grade(formation.pk, reset=True, mixage_grades=mixage) == (
        1 if mixage else 2
    )
    assert not Groupe.objects.filter(pk__in=[ancien_lot["groupe"].pk, autre_groupe.pk]).exists()
    membres = GroupeAuditeur.objects.filter(groupe__formation=formation)
    assert membres.filter(auditeur=auditeur).count() == 1
    assert membres.filter(auditeur=auditeur2).count() == 1


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_inscription_existante_est_reaffectee_meme_si_grade_cible_incompatible(
    formation, ancien_lot, auditeur, module_referentiel
):
    _retirer_profil_fictif(ancien_lot)
    fm = FormationModule.objects.create(
        formation=formation, module=module_referentiel, volume_horaire=4, grade_cible="B"
    )
    Inscription.objects.create(formation=formation, formation_module=fm, auditeur=auditeur)

    assert make_groupe_service().generer_automatiquement_par_grade(formation.pk, reset=True) == 1
    assert GroupeAuditeur.objects.filter(groupe__formation=formation, auditeur=auditeur).exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_profil_sans_lien_avec_formation_ne_bloque_pas_le_reset(
    formation, ancien_lot, auditeur, module_referentiel, parametres
):
    _retirer_profil_fictif(ancien_lot)
    _module_avec_planning(formation, module_referentiel, parametres)
    autre = Formation.objects.create(
        type_formation=formation.type_formation,
        intitule="Formation indépendante fictive",
        date_debut=formation.date_debut,
        date_fin=formation.date_fin,
    )
    autre_groupe = Groupe.objects.create(formation=autre, nom="INDEPENDANT-FICTIF")
    profil_independant = GroupeProfilLMD.objects.create(groupe=autre_groupe)

    assert make_groupe_service().generer_automatiquement_par_grade(formation.pk, reset=True) == 1
    assert GroupeProfilLMD.objects.filter(pk=profil_independant.pk, groupe=autre_groupe).exists()
    assert GroupeAuditeur.objects.filter(groupe__formation=formation, auditeur=auditeur).exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_generation_sans_reset_ne_refuse_pas_un_profil_existant(
    formation, ancien_lot, auditeur, auditeur2, module_referentiel, parametres
):
    fm = _module_avec_planning(formation, module_referentiel, parametres)
    Inscription.objects.create(formation=formation, formation_module=fm, auditeur=auditeur2)

    assert make_groupe_service().generer_automatiquement_par_grade(formation.pk, reset=False) == 1
    assert GroupeProfilLMD.objects.filter(pk=ancien_lot["profil"].pk, groupe=ancien_lot["groupe"]).exists()
    assert GroupeAuditeur.objects.filter(groupe=ancien_lot["groupe"], auditeur=auditeur).exists()
    assert GroupeAuditeur.objects.filter(groupe__formation=formation, auditeur=auditeur2).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("droits", [["view_groupe"], ["view_groupe", "add_groupe"], ["view_groupe", "delete_groupe"]])
def test_bouton_et_post_refusent_un_droit_de_groupe_manquant(formation, ancien_lot, droits):
    _, client = _gestionnaire_avec_permissions(formation, droits, permission_seance=True)
    avant = _photographie(ancien_lot)
    page = client.get(reverse("groupes:list", args=[formation.pk]))
    assert page.status_code == 200
    assert _url(formation) not in page.content.decode()
    assert client.post(_url(formation)).status_code == 403
    assert _photographie(ancien_lot) == avant


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_permission_seance_exigee_a_la_vue_et_au_bouton(
    formation, ancien_lot, auditeur, module_referentiel, parametres
):
    _retirer_profil_fictif(ancien_lot)
    _module_avec_planning(formation, module_referentiel, parametres)
    utilisateur, client = _gestionnaire_avec_permissions(formation, ["view_groupe", "add_groupe", "delete_groupe"])
    avant = _photographie(ancien_lot)
    assert not utilisateur.has_perm("seances.change_seance")
    page = client.get(reverse("groupes:list", args=[formation.pk]))
    reponse = client.post(_url(formation))
    assert page.status_code == 200
    assert _url(formation) not in page.content.decode()
    assert reponse.status_code == 403
    assert _photographie(ancien_lot) == avant

    permission = Permission.objects.get(content_type__app_label="seances", codename="change_seance")
    utilisateur.user_permissions.add(permission)
    page_autorisee = client.get(reverse("groupes:list", args=[formation.pk]))
    assert _url(formation) in page_autorisee.content.decode()
    assert client.post(_url(formation)).status_code == 302
    nouveau = Groupe.objects.get(formation=formation)
    assert GroupeAuditeur.objects.filter(groupe=nouveau, auditeur=auditeur).exists()
    assert Seance.objects.filter(groupe=nouveau).exists()


@pytest.mark.django_db
def test_rup_partiel_refuse_meme_avec_les_trois_permissions(formation, ancien_lot, module_referentiel):
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Group
    from django.test import Client

    FormationModule.objects.create(formation=formation, module=module_referentiel, volume_horaire=4)
    utilisateur = get_user_model().objects.create_user("rup-garde-fictif", password="mot-de-passe-fictif")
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
    assert client.post(_url(formation)).status_code == 403
    assert _photographie(ancien_lot) == avant


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_vue_signale_un_conflit_de_finalisation_sans_promettre_tout_rollback(
    admin_client, formation, ancien_lot, module_referentiel, parametres, monkeypatch
):
    _retirer_profil_fictif(ancien_lot)
    _module_avec_planning(formation, module_referentiel, parametres)
    avant = _photographie(ancien_lot)

    def refuser(_formation_id):
        raise RegenerationAutomatiqueRefusee("La formation est occupée par une autre opération.")

    monkeypatch.setattr("apps.groupes.services._verrouiller_formation_pour_finaliser", refuser)
    reponse = admin_client.post(_url(formation))
    assert reponse.status_code == 302
    assert _photographie(ancien_lot) == avant
    assert not Inscription.objects.filter(formation=formation).exists()
    assert PlanningRun.objects.filter(formation=formation).count() == 1
    assert any("formation est occupée" in texte and "ont pu être modifiés" in texte for texte in _textes(reponse))


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_erreur_de_base_non_liee_au_verrou_est_propagee_et_annule_le_reset(
    formation, ancien_lot, module_referentiel, parametres, monkeypatch
):
    _retirer_profil_fictif(ancien_lot)
    _module_avec_planning(formation, module_referentiel, parametres)
    avant = _photographie(ancien_lot)

    def panne(*args, **kwargs):
        raise OperationalError("panne de base fictive")

    monkeypatch.setattr(Formation.objects, "select_for_update", panne)
    with pytest.raises(OperationalError, match="panne de base fictive"):
        make_groupe_service().generer_automatiquement_par_grade(formation.pk, reset=True)
    assert _photographie(ancien_lot) == avant
    assert not Inscription.objects.filter(formation=formation).exists()
    assert PlanningRun.objects.filter(formation=formation).count() == 1
