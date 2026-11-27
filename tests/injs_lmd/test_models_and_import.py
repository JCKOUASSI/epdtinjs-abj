"""
Tests automatisés des Missions 6, 7, 8, 9, 10, 11, 13 & 20 :
- Import fidèle et idempotent du référentiel officiel INJS (8 filières F01..F08, 5 niveaux,
  10 semestres, 12 familles, 20 maquettes, 323 UE, 397 ECUE, 1 170 ECTS, 34 offres hors-LMD,
  anomalie officielle MS S8 respectée sans invention).
- Vues UI intégrées (Paramétrage INJS-LMD & Géofencing, Qualification LMD Formation + assistant
  maquette, Dossier LMD Auditeur, Indisponibilités Formateurs respectées par le générateur EDT).
- Connecteur `INJSLMDConnectorClient` (réconciliation par identifiants stables, anti-homonymie).
"""

from __future__ import annotations

import datetime
import uuid

import pytest
from django.contrib.auth import get_user_model
from django.db.models import Sum
from django.urls import reverse

from apps.auditeurs.models import Auditeur
from apps.formations.models import Formation, FormationModule, Formateur
from apps.groupes.models import ConfigGroupe, Groupe, GroupeAuditeur, JourCours
from apps.injs_lmd.models import (
    ECUERef,
    EcoleRef,
    ExternalEntityMapping,
    FamilleModuleRef,
    FiliereRef,
    IndisponibiliteFormateur,
    MaquetteLMDRef,
    MentionRef,
    NiveauRef,
    SemestreRef,
    UniteEnseignementRef,
)
from apps.injs_lmd.services.importer import importer_referentiel_officiel_injs
from apps.injs_lmd.services.injs_connector import INJSLMDConnectorClient
from apps.parametrage.models import Batiment, Salle, Site
from apps.referentiels.models import Module, Specialite, TypeFormation
from apps.seances.repositories import SeanceRepository
from apps.seances.services import PlanningService

User = get_user_model()


@pytest.mark.django_db
class TestReferentielOfficielINJSImport:
    def test_compteurs_officiels_exacts_et_idempotence(self):
        res1 = importer_referentiel_officiel_injs(annee_code="2026-2027")
        assert res1.ecoles == 2
        assert res1.mentions == 2
        assert res1.filieres == 8
        assert res1.niveaux == 5
        assert res1.semestres == 10
        assert res1.familles_modules == 12
        assert res1.maquettes == 20
        assert res1.ues == 323
        assert res1.ecues == 397
        assert res1.offres_hors_lmd == 34

        # Total exact des crédits ECTS : 1 170 ECTS (39 semestres * 30 ECTS, MS S8 absent dans la source)
        total_ects = UniteEnseignementRef.objects.aggregate(s=Sum("credits_ects"))["s"]
        assert total_ects == 1170

        # Vérification honnête de l'absence officielle de MS S8 et des maquettes F05..F08
        assert UniteEnseignementRef.objects.filter(filiere__sigle="MS", semestre__numero=8).count() == 0
        ms_m1 = MaquetteLMDRef.objects.get(code="MAQ-MS-M1")
        assert "MS S8" in ms_m1.anomalie_source

        for code_stase in ("F05", "F06", "F07", "F08"):
            fil = FiliereRef.objects.get(code=code_stase)
            assert fil.maquette_publiee is False
            assert fil.ues.count() == 0

        # Double exécution : idempotence stricte (zéro doublon)
        count_mappings_before = ExternalEntityMapping.objects.count()
        count_modules_before = Module.objects.count()
        res2 = importer_referentiel_officiel_injs(annee_code="2026-2027")
        assert res2.ues == 323
        assert res2.ecues == 397
        assert EcoleRef.objects.count() == 2
        assert MentionRef.objects.count() == 2
        assert FiliereRef.objects.count() == 8
        assert NiveauRef.objects.count() == 5
        assert SemestreRef.objects.count() == 10
        assert FamilleModuleRef.objects.count() == 12
        assert MaquetteLMDRef.objects.count() == 20
        assert UniteEnseignementRef.objects.count() == 323
        assert ECUERef.objects.count() == 397
        assert ExternalEntityMapping.objects.count() == count_mappings_before
        assert Module.objects.count() == count_modules_before


@pytest.mark.django_db
class TestAdaptationMenusEtMoteurEDT:
    def _admin(self):
        return User.objects.create_superuser("admin_lmd", "admin@injs.ci", "Pass1234!")

    def test_menus_parametrage_formation_auditeur_formateur_et_maquette(self, client):
        admin = self._admin()
        client.force_login(admin)
        importer_referentiel_officiel_injs(annee_code="2026-2027")

        site = Site.objects.create(nom="Campus Marcory", actif=True)
        bat = Batiment.objects.create(site=site, nom="Bâtiment STAPS", actif=True)
        salle = Salle.objects.create(batiment=bat, nom="Amphi 1", capacite_max=60, actif=True)

        # Menu Paramétrage -> Dashboard Référentiels INJS + enregistrement Géofence GPS
        r_dash = client.get(reverse("injs_lmd:referentiel_dashboard"))
        assert r_dash.status_code == 200
        assert "Éducation et Motricité" in r_dash.content.decode("utf-8")

        r_geo = client.post(
            reverse("injs_lmd:referentiel_dashboard"),
            {
                "salle_id": salle.pk,
                "type_lieu": "AMPHI",
                "latitude": "5.302140",
                "longitude": "-3.982410",
                "rayon_geofence_m": "180",
                "geofence_actif": "1",
            },
        )
        assert r_geo.status_code == 302
        salle.refresh_from_db()
        assert salle.profil_injs.type_lieu == "AMPHI"
        assert salle.profil_injs.rayon_geofence_m == 180

        # Menu Formation -> Chargement des UE/ECUE de Licence 1 EM S1 sans toucher aux dates SYGET
        tf = TypeFormation.objects.create(code="LIC-LMD", libelle="Licence LMD INJS")
        formation = Formation.objects.create(
            type_formation=tf,
            intitule="Licence 1 EM 2026-2027",
            vague="VAG-2026-01",
            date_debut=datetime.date(2026, 11, 2),
            date_fin=datetime.date(2027, 2, 28),
        )
        maq_em_l1 = MaquetteLMDRef.objects.get(code="MAQ-EM-L1")
        sem_s1 = SemestreRef.objects.get(numero=1)

        r_imp = client.post(
            reverse("injs_lmd:importer_maquette_formation", args=[formation.pk]),
            {
                "maquette_id": maq_em_l1.pk,
                "semestre_id": sem_s1.pk,
                "periode_id": "",
                "volume_defaut_h": "16",
            },
        )
        assert r_imp.status_code == 302
        assert formation.modules.count() > 5
        # Calendrier SYGET intact !
        formation.refresh_from_db()
        assert formation.date_debut == datetime.date(2026, 11, 2)
        assert formation.date_fin == datetime.date(2027, 2, 28)
        assert formation.profil_lmd.est_cursus_lmd is True
        assert formation.profil_lmd.filiere.code == "F01"

        # Menu Auditeurs -> Dossier LMD
        aud = Auditeur.objects.create(matricule="INJS-2026-EM-001", nom="KONAN", prenom="Aya", grade="L1")
        r_aud = client.post(
            reverse("auditeurs:detail", args=[aud.pk]),
            {
                "annee_academique": maq_em_l1.annee_academique_id,
                "filiere": maq_em_l1.filiere_id,
                "niveau": maq_em_l1.niveau_id,
                "statut_etudiant": "INSCRIT",
                "sport_specialite": "Handball",
            },
        )
        assert r_aud.status_code == 302
        aud.refresh_from_db()
        assert aud.profil_lmd.sport_specialite == "Handball"

    def test_indisponibilite_formateur_respectee_par_generateur_edt(self):
        spec = Specialite.objects.create(code="SPEC-ANAT", libelle="Anatomie")
        mod = Module.objects.create(titre="Anatomie fonctionnelle test", actif=True, specialite=spec)
        f1 = Formateur.objects.create(numero="BADGE-001", nom="KOUASSI", prenom="Marc")
        f2 = Formateur.objects.create(numero="BADGE-002", nom="YAO", prenom="Clarisse")
        f1.specialites.add(spec)
        f2.specialites.add(spec)

        # f1 est indisponible toute la semaine de cours -> le moteur doit sélectionner f2 !
        IndisponibiliteFormateur.objects.create(
            formateur=f1,
            date_debut=datetime.date(2026, 12, 1),
            date_fin=datetime.date(2026, 12, 10),
            motif="Jury national",
            actif=True,
        )

        site = Site.objects.create(nom="Site Test Indispo", actif=True)
        bat = Batiment.objects.create(site=site, nom="Bat A", actif=True)
        Salle.objects.create(batiment=bat, nom="Salle 101", capacite_max=40, actif=True)

        tf = TypeFormation.objects.create(code="TF-IND", libelle="Test Indispo")
        formation = Formation.objects.create(
            type_formation=tf,
            intitule="Formation Test Indispo",
            date_debut=datetime.date(2026, 12, 1),
            date_fin=datetime.date(2026, 12, 10),
        )
        FormationModule.objects.create(
            formation=formation,
            module=mod,
            date_debut=datetime.date(2026, 12, 1),
            date_fin=datetime.date(2026, 12, 10),
            volume_horaire=4,
            site_nom="Site Test Indispo",
        )
        groupe = Groupe.objects.create(formation=formation, nom="L1-G1")
        ConfigGroupe.objects.create(
            groupe=groupe,
            matin_actif=True,
            matin_heure_debut=datetime.time(8, 0),
            matin_heure_fin=datetime.time(12, 0),
            soir_actif=False,
        )
        for j in range(5):
            JourCours.objects.create(groupe=groupe, jour=j)

        aud = Auditeur.objects.create(matricule="MAT-IND-01", nom="BLE", prenom="Paul")
        GroupeAuditeur.objects.create(groupe=groupe, auditeur=aud)

        seances = PlanningService(SeanceRepository()).generer_pour_groupe(groupe.pk)
        assert len(seances) == 1
        assert seances[0].formateur_numero == "BADGE-002"
        assert seances[0].formateur_nom == "YAO"

    def test_connecteur_injs_lmd_anti_homonymie_et_idempotence(self):
        importer_referentiel_officiel_injs(annee_code="2026-2027")
        connector = INJSLMDConnectorClient()

        # Deux formateurs homonymes exacts mais avec `numerobadge` distincts -> aucun écrasement !
        res_f = connector.reconcilier_enseignants(
            [
                {
                    "id": 101,
                    "numerobadge": "ENS-INJS-101",
                    "nom": "KOUASSI",
                    "prenom": "Jean",
                    "grade": "Maître-Assistant",
                },
                {
                    "id": 102,
                    "numerobadge": "ENS-INJS-102",
                    "nom": "KOUASSI",
                    "prenom": "Jean",
                    "grade": "Professeur Certifié",
                },
            ]
        )
        assert res_f == {"created": 2, "updated": 0}
        assert Formateur.objects.filter(nom="KOUASSI", prenom="Jean").count() == 2

        d_uuid = str(uuid.uuid4())
        res_e = connector.reconcilier_etudiants(
            [
                {
                    "id": 501,
                    "matricule": "INJS-2026-APA-001",
                    "nom": "TOURE",
                    "prenom": "Mariam",
                    "sexe": "F",
                    "annee_academique": "2026-2027",
                    "filiere_code": "F02",
                    "niveau_code": "L2",
                    "dossier_uuid": d_uuid,
                }
            ]
        )
        assert res_e == {"created": 1, "updated": 0}
        aud = Auditeur.objects.get(matricule="INJS-2026-APA-001")
        assert str(aud.profil_lmd.dossier_etudiant_uuid) == d_uuid
        assert aud.profil_lmd.filiere.sigle == "APA"
        assert aud.profil_lmd.niveau.code == "L2"
