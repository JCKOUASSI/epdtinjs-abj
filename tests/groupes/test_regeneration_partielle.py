"""Traçabilité d'une régénération de formation interrompue sur données fictives."""

import datetime

import pytest
from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.db import IntegrityError, connection, transaction
from django.urls import reverse

from apps.formations.models import FormationModule, Inscription
from apps.groupes.models import ConfigGroupe, Groupe, GroupeAuditeur
from apps.groupes.view_helpers import make_groupe_service
from apps.injs_lmd.services.sync_presences import HistoriquePublicationIncoherent, publier_seance
from apps.seances.models import PlanningRun, Seance
from apps.seances.planning.orchestrator import GroupePlanningOrchestrator
from apps.seances.repositories import SeanceRepository
from apps.seances.services import PlanningService
from tests.seances.test_planning_service import _creer_groupe_configure


@pytest.fixture
def formation_avec_conflit(formation, module_referentiel, formateur_general_planning, monkeypatch):
    premier = _creer_groupe_configure(formation, "PREMIER", jours=[0])
    suspect = _creer_groupe_configure(formation, "SUSPECT", jours=[0])
    suivant = _creer_groupe_configure(formation, "SUIVANT", jours=[0])
    FormationModule.objects.create(
        formation=formation,
        module=module_referentiel,
        volume_horaire=4,
        site_nom="Site fictif",
        batiment_nom="Bâtiment fictif",
        salle_nom="Salle fictive",
    )
    seance = Seance.objects.create(
        groupe=suspect,
        module=module_referentiel,
        date=datetime.date(2099, 4, 6),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    registre, publication = publier_seance(seance)
    publication.delete()  # Anomalie artificielle ; aucune instance réelle n'est concernée.
    monkeypatch.setattr(
        PlanningService,
        "ordonner_groupes_par_difficulte",
        lambda _self, _formation_id: [premier.pk, suspect.pk, suivant.pk],
    )
    return {
        "formation": formation,
        "premier": premier,
        "suspect": suspect,
        "suivant": suivant,
        "seance": seance,
        "registre": registre,
    }


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_vue_avertit_et_rapport_conserve_les_groupes_termines(admin_client, formation_avec_conflit):
    contexte = formation_avec_conflit
    seance_avant = Seance.objects.filter(pk=contexte["seance"].pk).values().get()
    reponse = admin_client.post(reverse("groupes:regenerer_planning", args=[contexte["formation"].pk]))
    assert reponse.status_code == 302
    textes = [str(message) for message in get_messages(reponse.wsgi_request)]
    assert any("ont pu être modifiés" in texte and "avant toute relance" in texte for texte in textes)
    assert Seance.objects.filter(groupe=contexte["premier"]).exists()
    assert Seance.objects.filter(pk=contexte["seance"].pk).values().get() == seance_avant
    assert not Seance.objects.filter(groupe=contexte["suivant"]).exists()
    assert not contexte["registre"].notifications_pointage_quarantaine.exists()

    run = PlanningRun.objects.get(formation=contexte["formation"])
    assert run.statut == PlanningRun.Statut.ERREUR and run.finished_at is not None
    assert run.synthese["bilan_incomplet"] is True
    assert run.synthese["phase_interruption"] == "groupes"
    assert run.synthese["groupe_sans_bilan_id"] == contexte["suspect"].pk
    assert run.synthese["ordre_groupes"] == [contexte["premier"].pk, contexte["suspect"].pk, contexte["suivant"].pk]
    assert run.synthese["nb_groupes_rapportes"] == 1
    assert [item["groupe_id"] for item in run.groupes] == [contexte["premier"].pk]
    assert run.groupes[0]["status"] == "ok" and run.groupes[0]["nb_seances"] > 0
    assert run.synthese["nb_seances_rapportees"] == run.groupes[0]["nb_seances"]
    assert str(run.actor_id) == admin_client.session["_auth_user_id"]
    assert any(f"n° {run.pk}" in texte and "s'il est disponible" in texte for texte in textes)

    suivi = admin_client.get(reponse["Location"])
    contenu = suivi.content.decode()
    assert suivi.status_code == 200
    assert "Certains groupes ont pu être modifiés" in contenu
    assert "avant toute relance" in contenu
    assert f"Rapport partiel n° {run.pk}" in contenu
    url_admin = reverse("admin:seances_planningrun_change", args=[run.pk])
    liste_admin = admin_client.get(reverse("admin:seances_planningrun_changelist"))
    assert liste_admin.status_code == 200 and url_admin in liste_admin.content.decode()
    detail_admin = admin_client.get(url_admin)
    assert detail_admin.status_code == 200 and "bilan_incomplet" in detail_admin.content.decode()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_transaction_englobante_annule_aussi_le_rapport_et_les_groupes(formation_avec_conflit):
    contexte = formation_avec_conflit
    service = PlanningService(SeanceRepository())
    with pytest.raises(HistoriquePublicationIncoherent), transaction.atomic():
        service.generer_pour_formation(contexte["formation"].pk)
    assert not Seance.objects.filter(groupe=contexte["premier"]).exists()
    assert not PlanningRun.objects.filter(formation=contexte["formation"]).exists()
    assert service.dernier_rapport_interrompu_id is not None  # référence non durable après rollback
    assert Seance.objects.filter(pk=contexte["seance"].pk).exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_echec_d_ecriture_du_bilan_ne_masque_pas_le_conflit_original(formation_avec_conflit, monkeypatch):
    contexte = formation_avec_conflit
    enregistrer = PlanningRun.save

    def echouer_en_erreur(self, *args, **kwargs):
        if self.statut == PlanningRun.Statut.ERREUR:
            raise RuntimeError("stockage du bilan fictivement indisponible")
        return enregistrer(self, *args, **kwargs)

    monkeypatch.setattr(PlanningRun, "save", echouer_en_erreur)
    service = PlanningService(SeanceRepository())
    with pytest.raises(HistoriquePublicationIncoherent):
        service.generer_pour_formation(contexte["formation"].pk)
    assert service.dernier_rapport_interrompu_id is None
    assert Seance.objects.filter(groupe=contexte["premier"]).exists()
    run = PlanningRun.objects.get(formation=contexte["formation"])
    assert run.statut == PlanningRun.Statut.EN_COURS and not run.groupes


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_sans_persistance_l_erreur_et_la_portee_par_groupe_restent_inchangees(formation_avec_conflit):
    contexte = formation_avec_conflit
    service = PlanningService(SeanceRepository())
    with pytest.raises(HistoriquePublicationIncoherent):
        service.generer_pour_formation(contexte["formation"].pk, persister_run=False)
    assert service.dernier_rapport_interrompu_id is None
    assert not PlanningRun.objects.filter(formation=contexte["formation"]).exists()
    assert Seance.objects.filter(groupe=contexte["premier"]).exists()
    assert not Seance.objects.filter(groupe=contexte["suivant"]).exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_mode_strict_conserve_aussi_le_bilan_du_groupe_en_erreur(
    formation, module_referentiel, formateur_general_planning, monkeypatch
):
    premier = _creer_groupe_configure(formation, "PREMIER-STRICT", jours=[0])
    invalide = Groupe.objects.create(formation=formation, nom="INVALIDE-STRICT", max_auditeurs=25)
    ConfigGroupe.objects.create(groupe=invalide)  # Aucun jour actif : ValueError de configuration.
    FormationModule.objects.create(
        formation=formation,
        module=module_referentiel,
        volume_horaire=4,
        site_nom="Site fictif",
        batiment_nom="Bâtiment fictif",
        salle_nom="Salle fictive",
    )
    monkeypatch.setattr(
        PlanningService, "ordonner_groupes_par_difficulte", lambda _self, _formation_id: [premier.pk, invalide.pk]
    )
    service = PlanningService(SeanceRepository())
    with pytest.raises(ValueError):
        service.generer_pour_formation(formation.pk, mode="strict")
    run = PlanningRun.objects.get(formation=formation)
    assert service.dernier_rapport_interrompu_id == run.pk
    assert run.statut == PlanningRun.Statut.ERREUR
    assert run.synthese["bilan_incomplet"] and run.synthese["groupe_sans_bilan_id"] is None
    assert run.synthese["nb_groupes_rapportes"] == 2
    assert [(item["groupe_id"], item["status"]) for item in run.groupes] == [
        (premier.pk, "ok"),
        (invalide.pk, "erreur"),
    ]
    assert Seance.objects.filter(groupe=premier).exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_exception_interceptee_dans_transaction_peut_commettre_groupes_et_rapport(formation_avec_conflit):
    contexte = formation_avec_conflit
    service = PlanningService(SeanceRepository())
    with transaction.atomic():
        with pytest.raises(HistoriquePublicationIncoherent):
            service.generer_pour_formation(contexte["formation"].pk)
        reference = service.dernier_rapport_interrompu_id
        assert reference is not None
        assert PlanningRun.objects.get(pk=reference).statut == PlanningRun.Statut.ERREUR
        assert Seance.objects.filter(groupe=contexte["premier"]).exists()

    # L'appelant a laissé sa transaction aller au commit : les deux subsistent.
    assert PlanningRun.objects.get(pk=reference).synthese["groupe_sans_bilan_id"] == contexte["suspect"].pk
    assert Seance.objects.filter(groupe=contexte["premier"]).exists()
    assert Seance.objects.filter(pk=contexte["seance"].pk).exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_erreur_sql_d_ecriture_du_bilan_preserve_une_transaction_exterieure_saine(
    formation_avec_conflit, monkeypatch, caplog
):
    contexte = formation_avec_conflit
    User = get_user_model()
    User.objects.create_user(username="collision-fictive")
    enregistrer = PlanningRun.save

    def echouer_par_violation_unicite(self, *args, **kwargs):
        if self.statut == PlanningRun.Statut.ERREUR:
            User.objects.create(username="collision-fictive")  # vraie IntegrityError dans le savepoint
        return enregistrer(self, *args, **kwargs)

    monkeypatch.setattr(PlanningRun, "save", echouer_par_violation_unicite)
    service = PlanningService(SeanceRepository())
    with transaction.atomic():
        with pytest.raises(HistoriquePublicationIncoherent):
            service.generer_pour_formation(contexte["formation"].pk)
        assert not transaction.get_rollback()
        assert service.dernier_rapport_interrompu_id is None
        run = PlanningRun.objects.get(formation=contexte["formation"])
        assert run.statut == PlanningRun.Statut.EN_COURS
        assert Seance.objects.filter(groupe=contexte["premier"]).exists()

    assert "planning sauvegarde du rapport partiel non confirmée" in caplog.text
    assert PlanningRun.objects.get(pk=run.pk).statut == PlanningRun.Statut.EN_COURS
    assert Seance.objects.filter(groupe=contexte["premier"]).exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_vue_signale_bilan_non_confirme_sans_utiliser_un_attribut_etranger(
    admin_client, formation_avec_conflit, monkeypatch
):
    contexte = formation_avec_conflit
    generer_groupe = PlanningService.generer_pour_groupe
    enregistrer = PlanningRun.save
    erreur_etrangere = RuntimeError("interruption fictive")
    erreur_etrangere.planning_run_id = 424242  # Ce numéro n'est pas un bilan confirmé par ce service.

    def interrompre(self, groupe_id, **kwargs):
        if groupe_id == contexte["suspect"].pk:
            raise erreur_etrangere
        return generer_groupe(self, groupe_id, **kwargs)

    def echec_bilan(self, *args, **kwargs):
        if self.statut == PlanningRun.Statut.ERREUR:
            raise RuntimeError("panne fictive du rapport")
        return enregistrer(self, *args, **kwargs)

    monkeypatch.setattr(PlanningService, "generer_pour_groupe", interrompre)
    monkeypatch.setattr(PlanningRun, "save", echec_bilan)
    reponse = admin_client.post(reverse("groupes:regenerer_planning", args=[contexte["formation"].pk]))
    textes = [str(message) for message in get_messages(reponse.wsgi_request)]
    assert reponse.status_code == 302
    assert any("ont pu être modifiés" in texte and "avant toute relance" in texte for texte in textes)
    assert any("Aucun rapport d'interruption n'a pu être confirmé" in texte for texte in textes)
    assert not any("424242" in texte or "Rapport partiel n°" in texte for texte in textes)
    assert Seance.objects.filter(groupe=contexte["premier"]).exists()
    assert PlanningRun.objects.get(formation=contexte["formation"]).statut == PlanningRun.Statut.EN_COURS


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_resultats_partiels_et_erreurs_best_effort_sont_serialises_avant_conflit(formation_avec_conflit, monkeypatch):
    contexte = formation_avec_conflit
    invalide = Groupe.objects.create(formation=contexte["formation"], nom="INVALIDE", max_auditeurs=25)
    ConfigGroupe.objects.create(groupe=invalide)  # Pas de jour actif : ValueError gérée par best_effort.
    FormationModule.objects.filter(formation=contexte["formation"]).update(volume_horaire=1000)
    ordre = [invalide.pk, contexte["premier"].pk, contexte["suspect"].pk, contexte["suivant"].pk]
    monkeypatch.setattr(PlanningService, "ordonner_groupes_par_difficulte", lambda _self, _formation_id: ordre)

    service = PlanningService(SeanceRepository())
    with pytest.raises(HistoriquePublicationIncoherent):
        service.generer_pour_formation(contexte["formation"].pk)
    run = PlanningRun.objects.get(pk=service.dernier_rapport_interrompu_id)
    assert [(g["groupe_id"], g["status"]) for g in run.groupes] == [
        (invalide.pk, "erreur"),
        (contexte["premier"].pk, "partiel"),
    ]
    assert run.groupes[0]["error"]
    echec_module = run.groupes[1]["echecs_modules"][0]
    assert isinstance(echec_module["module_date_debut"], str)
    assert isinstance(echec_module["module_date_fin"], str)
    assert isinstance(echec_module["diag"], dict)
    assert run.synthese["nb_groupes_rapportes"] == 2
    assert run.synthese["nb_seances_rapportees"] == run.groupes[1]["nb_seances"]
    assert run.synthese["groupe_sans_bilan_id"] == contexte["suspect"].pk
    assert Seance.objects.filter(groupe=contexte["premier"]).exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_exception_apres_commit_du_groupe_ne_prouve_pas_qu_il_est_inchange(formation_avec_conflit, monkeypatch):
    contexte = formation_avec_conflit
    executer = GroupePlanningOrchestrator.executer
    erreur_apres_commit = RuntimeError("callback fictif en erreur après commit")

    def executer_avec_callback(self, groupe_id, **kwargs):
        resultat = executer(self, groupe_id, **kwargs)
        if groupe_id == contexte["premier"].pk:

            def echouer_apres_commit():
                raise erreur_apres_commit

            transaction.on_commit(echouer_apres_commit)
        return resultat

    monkeypatch.setattr(GroupePlanningOrchestrator, "executer", executer_avec_callback)
    service = PlanningService(SeanceRepository())
    with pytest.raises(RuntimeError) as erreur:
        service.generer_pour_formation(contexte["formation"].pk)
    assert erreur.value is erreur_apres_commit
    assert Seance.objects.filter(groupe=contexte["premier"]).exists()
    run = PlanningRun.objects.get(pk=service.dernier_rapport_interrompu_id)
    assert run.groupes == []
    assert run.synthese["groupe_sans_bilan_id"] == contexte["premier"].pk
    assert run.synthese["phase_interruption"] == "groupes"
    assert Seance.objects.filter(pk=contexte["seance"].pk).exists()
    assert not Seance.objects.filter(groupe=contexte["suivant"]).exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_erreur_de_finalisation_tente_un_bilan_et_propage_la_meme_exception(formation_avec_conflit, monkeypatch):
    contexte = formation_avec_conflit
    monkeypatch.setattr(
        PlanningService, "ordonner_groupes_par_difficulte", lambda _self, _formation_id: [contexte["premier"].pk]
    )
    enregistrer = PlanningRun.save
    erreur_initiale = RuntimeError("finalisation fictivement indisponible")

    def echouer_seulement_sur_termine(self, *args, **kwargs):
        if self.statut == PlanningRun.Statut.TERMINE:
            raise erreur_initiale
        return enregistrer(self, *args, **kwargs)

    monkeypatch.setattr(PlanningRun, "save", echouer_seulement_sur_termine)
    service = PlanningService(SeanceRepository())
    with pytest.raises(RuntimeError) as erreur:
        service.generer_pour_formation(contexte["formation"].pk)
    assert erreur.value is erreur_initiale
    run = PlanningRun.objects.get(pk=service.dernier_rapport_interrompu_id)
    assert run.statut == PlanningRun.Statut.ERREUR
    assert run.synthese["phase_interruption"] == "finalisation"
    assert run.synthese["bilan_incomplet"] is True
    assert run.synthese["groupe_sans_bilan_id"] is None
    assert run.synthese["nb_groupes_rapportes"] == 1
    assert run.groupes[0]["groupe_id"] == contexte["premier"].pk
    assert Seance.objects.filter(groupe=contexte["premier"]).exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_finalisation_sql_peut_deja_avoir_marque_la_transaction_pour_rollback(
    formation_avec_conflit, monkeypatch, caplog
):
    contexte = formation_avec_conflit
    User = get_user_model()
    User.objects.create_user(username="collision-finalisation")
    monkeypatch.setattr(
        PlanningService, "ordonner_groupes_par_difficulte", lambda _self, _formation_id: [contexte["premier"].pk]
    )
    enregistrer = PlanningRun.save

    def erreur_sql_en_finalisation(self, *args, **kwargs):
        if self.statut == PlanningRun.Statut.TERMINE:
            User.objects.create(username="collision-finalisation")
        return enregistrer(self, *args, **kwargs)

    monkeypatch.setattr(PlanningRun, "save", erreur_sql_en_finalisation)
    service = PlanningService(SeanceRepository())
    with transaction.atomic():
        with pytest.raises(IntegrityError):
            service.generer_pour_formation(contexte["formation"].pk)
        assert transaction.get_rollback()
        assert connection.needs_rollback
        assert service.dernier_rapport_interrompu_id is None
    assert "planning sauvegarde du rapport partiel non confirmée" in caplog.text
    assert not PlanningRun.objects.filter(formation=contexte["formation"]).exists()
    assert not Seance.objects.filter(groupe=contexte["premier"]).exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_reference_du_service_est_reinitialisee_avant_un_nouvel_appel(formation_avec_conflit, monkeypatch):
    contexte = formation_avec_conflit
    service = PlanningService(SeanceRepository())
    with pytest.raises(HistoriquePublicationIncoherent):
        service.generer_pour_formation(contexte["formation"].pk)
    assert service.dernier_rapport_interrompu_id is not None

    def echouer_avant_creation_du_run(_formation_id):
        raise ValueError("ordre fictivement indisponible")

    monkeypatch.setattr(service, "ordonner_groupes_par_difficulte", echouer_avant_creation_du_run)
    with pytest.raises(ValueError, match="ordre fictivement indisponible"):
        service.generer_pour_formation(contexte["formation"].pk)
    assert service.dernier_rapport_interrompu_id is None


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_une_valueerror_apres_commit_peut_laisser_un_groupe_modifie_malgre_statut_erreur(
    formation_avec_conflit, monkeypatch
):
    contexte = formation_avec_conflit
    executer = GroupePlanningOrchestrator.executer

    def executer_avec_callback(self, groupe_id, **kwargs):
        resultat = executer(self, groupe_id, **kwargs)
        if groupe_id == contexte["premier"].pk:

            def echouer_apres_commit():
                raise ValueError("callback fictif en erreur après commit")

            transaction.on_commit(echouer_apres_commit)
        return resultat

    monkeypatch.setattr(GroupePlanningOrchestrator, "executer", executer_avec_callback)
    service = PlanningService(SeanceRepository())
    with pytest.raises(HistoriquePublicationIncoherent):
        service.generer_pour_formation(contexte["formation"].pk, mode="best_effort")
    run = PlanningRun.objects.get(pk=service.dernier_rapport_interrompu_id)
    assert run.groupes[0]["groupe_id"] == contexte["premier"].pk
    assert run.groupes[0]["status"] == "erreur" and run.groupes[0]["nb_seances"] == 0
    assert Seance.objects.filter(groupe=contexte["premier"]).exists()
    assert run.synthese["groupe_sans_bilan_id"] == contexte["suspect"].pk


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_sauvegarde_non_confirmee_peut_pourtant_avoir_ete_commise(formation_avec_conflit, monkeypatch, caplog):
    contexte = formation_avec_conflit
    enregistrer = PlanningRun.save

    def enregistrer_avec_callback_en_erreur(self, *args, **kwargs):
        resultat = enregistrer(self, *args, **kwargs)
        if self.statut == PlanningRun.Statut.ERREUR:

            def echouer_apres_commit():
                raise RuntimeError("callback fictif de rapport après commit")

            transaction.on_commit(echouer_apres_commit)
        return resultat

    monkeypatch.setattr(PlanningRun, "save", enregistrer_avec_callback_en_erreur)
    service = PlanningService(SeanceRepository())
    with pytest.raises(HistoriquePublicationIncoherent):
        service.generer_pour_formation(contexte["formation"].pk)
    assert service.dernier_rapport_interrompu_id is None
    assert "planning sauvegarde du rapport partiel non confirmée" in caplog.text
    run = PlanningRun.objects.get(formation=contexte["formation"])
    assert run.statut == PlanningRun.Statut.ERREUR and run.groupes[0]["groupe_id"] == contexte["premier"].pk
    assert Seance.objects.filter(groupe=contexte["premier"]).exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_pannes_de_finalisation_et_de_bilan_conservent_l_exception_initiale(formation_avec_conflit, monkeypatch):
    contexte = formation_avec_conflit
    monkeypatch.setattr(
        PlanningService, "ordonner_groupes_par_difficulte", lambda _self, _formation_id: [contexte["premier"].pk]
    )
    enregistrer = PlanningRun.save
    erreur_initiale = RuntimeError("finalisation fictive")

    def echouer_fin_et_bilan(self, *args, **kwargs):
        if self.statut == PlanningRun.Statut.TERMINE:
            raise erreur_initiale
        if self.statut == PlanningRun.Statut.ERREUR:
            raise RuntimeError("panne fictive du bilan")
        return enregistrer(self, *args, **kwargs)

    monkeypatch.setattr(PlanningRun, "save", echouer_fin_et_bilan)
    service = PlanningService(SeanceRepository())
    with pytest.raises(RuntimeError) as erreur:
        service.generer_pour_formation(contexte["formation"].pk)
    assert erreur.value is erreur_initiale
    assert service.dernier_rapport_interrompu_id is None
    assert PlanningRun.objects.get(formation=contexte["formation"]).statut == PlanningRun.Statut.EN_COURS
    assert Seance.objects.filter(groupe=contexte["premier"]).exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_generation_automatique_des_groupes_annule_son_planning_et_son_bilan_sur_exception(
    formation_avec_conflit, auditeur, monkeypatch
):
    contexte = formation_avec_conflit
    formation = contexte["formation"]
    module_formation = FormationModule.objects.get(formation=formation)
    Inscription.objects.create(formation=formation, formation_module=module_formation, auditeur=auditeur)
    ids_avant = set(Groupe.objects.filter(formation=formation).values_list("pk", flat=True))
    enregistrer = PlanningRun.save
    observations = []

    def observer_avant_rollback(self, *args, **kwargs):
        resultat = enregistrer(self, *args, **kwargs)
        if self.statut == PlanningRun.Statut.ERREUR:
            observations.append(
                (
                    self.pk,
                    self.groupes[0]["groupe_id"],
                    Seance.objects.filter(groupe=contexte["premier"]).exists(),
                    GroupeAuditeur.objects.filter(auditeur=auditeur, groupe__formation=formation).exists(),
                )
            )
        return resultat

    monkeypatch.setattr(PlanningRun, "save", observer_avant_rollback)
    with pytest.raises(HistoriquePublicationIncoherent):
        make_groupe_service().generer_automatiquement_par_grade(formation.pk, reset=False)

    assert len(observations) == 1
    assert observations[0][1:] == (contexte["premier"].pk, True, True)
    assert not PlanningRun.objects.filter(formation=formation).exists()
    assert not Seance.objects.filter(groupe=contexte["premier"]).exists()
    assert not GroupeAuditeur.objects.filter(auditeur=auditeur, groupe__formation=formation).exists()
    assert set(Groupe.objects.filter(formation=formation).values_list("pk", flat=True)) == ids_avant
    assert Seance.objects.filter(pk=contexte["seance"].pk).exists()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_vue_en_transaction_exterieure_peut_annoncer_une_reference_ensuite_annulee(
    admin_client, formation_avec_conflit
):
    contexte = formation_avec_conflit
    with pytest.raises(RuntimeError, match="rollback extérieur fictif"), transaction.atomic():
        reponse = admin_client.post(reverse("groupes:regenerer_planning", args=[contexte["formation"].pk]))
        assert reponse.status_code == 302
        run = PlanningRun.objects.get(formation=contexte["formation"])
        assert Seance.objects.filter(groupe=contexte["premier"]).exists()
        textes = [str(message) for message in get_messages(reponse.wsgi_request)]
        assert any(f"n° {run.pk}" in texte and "s'il est disponible" in texte for texte in textes)
        raise RuntimeError("rollback extérieur fictif")

    assert not PlanningRun.objects.filter(formation=contexte["formation"]).exists()
    assert not Seance.objects.filter(groupe=contexte["premier"]).exists()
    assert Seance.objects.filter(pk=contexte["seance"].pk).exists()
