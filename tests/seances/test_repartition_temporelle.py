"""Validation de la décision C2 : répartition temporelle des enseignements.

Les tests 1 à 7 reprennent les exigences du document de décision : mode régulier par
défaut, absence de concentration, respect des contraintes, mode intensif explicite,
exploitation de la fenêtre, solution dégradée identifiée et traçabilité.
"""

from __future__ import annotations

import datetime

import pytest

from apps.formations.models import FormationModule
from apps.groupes.models import ConfigGroupe, Groupe, JourCours
from apps.referentiels.models import Module
from apps.seances.planning import repartition as planning_repartition
from apps.seances.repositories import SeanceRepository
from apps.seances.services import PlanningService
from tests.conftest import configurer_periode_principale

DEBUT = datetime.date(2025, 1, 6)  # lundi
FIN = datetime.date(2025, 2, 14)  # vendredi de la 6e semaine


def _groupe(formation, nom="G-REPARTITION", jours=(0, 2), soir=False):
    """Groupe configuré : matin 8-12, jours actifs paramétrables."""
    groupe = Groupe.objects.create(formation=formation, nom=nom, max_auditeurs=25)
    ConfigGroupe.objects.create(
        groupe=groupe,
        matin_actif=True,
        matin_heure_debut=datetime.time(8, 0),
        matin_heure_fin=datetime.time(12, 0),
        soir_actif=soir,
        soir_heure_debut=datetime.time(13, 0),
        soir_heure_fin=datetime.time(17, 0),
    )
    for jour in jours:
        JourCours.objects.create(groupe=groupe, jour=jour)
    return groupe


def _module_24h(formation, module, *, debut=DEBUT, fin=FIN, mode="", volume=24, creneau="matin"):
    return FormationModule.objects.create(
        formation=formation,
        module=module,
        volume_horaire=volume,
        creneau_mode=creneau,
        mode_repartition=mode,
        site_nom="Site C2",
        batiment_nom="Bat C2",
        salle_nom="Salle C2",
        date_debut=debut,
        date_fin=fin,
    )


def _semaines(dates):
    return sorted({date.isocalendar()[1] for date in dates})


@pytest.mark.django_db
class TestRepartitionReguliere:
    """Tests 1, 2, 5 : répartition régulière, sans concentration, sur toute la fenêtre."""

    def test_test1_repartition_24h_sur_six_semaines(self, formation, module_referentiel, formateur_general_planning):
        configurer_periode_principale(formation, date_debut=DEBUT, date_fin=FIN)
        groupe = _groupe(formation)
        _module_24h(formation, module_referentiel)

        seances = PlanningService(SeanceRepository()).generer_pour_groupe(groupe.pk)

        dates = sorted(s.date for s in seances)
        assert len(seances) == 6
        assert sum(s.duree_minutes for s in seances) == 24 * 60
        # Test 1 : réparti sur la période, pas sur les premiers jours.
        assert len(_semaines(dates)) == 6
        assert dates[0].isocalendar()[1] + 5 == dates[-1].isocalendar()[1]

    def test_test2_une_seule_seance_du_module_par_jour(self, formation, module_referentiel, formateur_general_planning):
        configurer_periode_principale(formation, date_debut=DEBUT, date_fin=FIN)
        groupe = _groupe(formation, soir=True)  # deux créneaux disponibles par jour
        # Le module est autorisé sur les deux créneaux : c'est le plafond de
        # répartition, et non l'indisponibilité du soir, qui doit limiter à 1/jour.
        _module_24h(formation, module_referentiel, creneau="matin_et_soir")

        seances = PlanningService(SeanceRepository()).generer_pour_groupe(groupe.pk)

        par_jour: dict[datetime.date, int] = {}
        for seance in seances:
            par_jour[seance.date] = par_jour.get(seance.date, 0) + 1
        assert max(par_jour.values()) == 1, f"concentration le même jour : {par_jour}"

    def test_test5_fenetre_exploitee_jusqu_a_la_derniere_semaine(
        self, formation, module_referentiel, formateur_general_planning
    ):
        configurer_periode_principale(formation, date_debut=DEBUT, date_fin=FIN)
        groupe = _groupe(formation)
        _module_24h(formation, module_referentiel)

        seances = PlanningService(SeanceRepository()).generer_pour_groupe(groupe.pk)

        derniere_semaine = max(s.date for s in seances).isocalendar()[1]
        premiere_semaine = min(s.date for s in seances).isocalendar()[1]
        assert derniere_semaine - premiere_semaine == 5
        assert derniere_semaine == FIN.isocalendar()[1]


@pytest.mark.django_db
class TestModesAlternatifs:
    def test_test4_mode_intensif_regroupe_sur_les_premiers_jours(
        self, formation, module_referentiel, formateur_general_planning
    ):
        configurer_periode_principale(formation, date_debut=DEBUT, date_fin=FIN)
        groupe = _groupe(formation, jours=(0, 1, 2, 3, 4), soir=True)
        _module_24h(formation, module_referentiel, mode="INTENSIF", creneau="matin_et_soir")

        seances = PlanningService(SeanceRepository()).generer_pour_groupe(groupe.pk)

        dates = sorted(s.date for s in seances)
        assert sum(s.duree_minutes for s in seances) == 24 * 60
        assert len(_semaines(dates)) == 1, f"intensif attendu sur une semaine, obtenu {_semaines(dates)}"
        assert dates[-1] <= DEBUT + datetime.timedelta(days=6)

    def test_mode_semi_intensif_limite_a_trois_seances_par_semaine(
        self, formation, module_referentiel, formateur_general_planning
    ):
        configurer_periode_principale(formation, date_debut=DEBUT, date_fin=FIN)
        groupe = _groupe(formation, jours=(0, 1, 2, 3), soir=False)
        _module_24h(formation, module_referentiel, mode="SEMI_INTENSIF")

        seances = PlanningService(SeanceRepository()).generer_pour_groupe(groupe.pk)

        par_semaine: dict[int, int] = {}
        for seance in seances:
            semaine = seance.date.isocalendar()[1]
            par_semaine[semaine] = par_semaine.get(semaine, 0) + 1
        assert sum(s.duree_minutes for s in seances) == 24 * 60
        assert max(par_semaine.values()) <= 3
        assert len(par_semaine) >= 2


@pytest.mark.django_db
class TestContraintesEtDegradation:
    def test_test3_etalement_sans_conflit_ni_depassement(
        self, formation, module_referentiel, formateur_general_planning
    ):
        """L'étalement ne doit pas créer de conflit ni dépasser le volume."""
        configurer_periode_principale(formation, date_debut=DEBUT, date_fin=FIN)
        groupe = _groupe(formation, soir=True)
        module_secondaire = Module.objects.create(
            titre="Module secondaire C2", specialite=module_referentiel.specialite
        )
        _module_24h(formation, module_referentiel)
        _module_24h(formation, module_secondaire, volume=8)

        seances = PlanningService(SeanceRepository()).generer_pour_groupe(groupe.pk)

        # Volume respecté, module par module.
        par_module: dict[int, int] = {}
        for seance in seances:
            par_module[seance.module_id] = par_module.get(seance.module_id, 0) + seance.duree_minutes
        assert par_module[module_referentiel.pk] == 24 * 60
        assert par_module[module_secondaire.pk] == 8 * 60

        # Aucun chevauchement de salle ni de groupe dans la même demi-journée.
        creneaux = [(s.date, s.heure_debut, s.heure_fin, (s.salle_nom or "").upper()) for s in seances]
        for index, (jour, debut, fin, salle) in enumerate(creneaux):
            for autre_jour, autre_debut, autre_fin, autre_salle in creneaux[index + 1 :]:
                if jour != autre_jour:
                    continue
                chevauche = debut < autre_fin and autre_debut < fin
                assert not chevauche, f"conflit de groupe le {jour} entre {debut} et {autre_debut}"
                assert salle != autre_salle or not chevauche

    def test_test6_fenetre_trop_courte_produit_une_solution_identifiee(
        self, formation, module_referentiel, formateur_general_planning
    ):
        """Une fenêtre d'une semaine ne peut pas être régulière : le manque est signalé en clair."""
        configurer_periode_principale(formation, date_debut=DEBUT, date_fin=DEBUT + datetime.timedelta(days=4))
        groupe = _groupe(formation, jours=(0, 1, 2, 3, 4), soir=False)
        _module_24h(formation, module_referentiel, debut=DEBUT, fin=DEBUT + datetime.timedelta(days=4))

        resultat = PlanningService(SeanceRepository()).previsualiser_pour_groupe(groupe.pk)

        rapport = resultat[1] if isinstance(resultat, tuple) else resultat
        ligne = rapport[0]
        assert ligne["couverture"] < 100.0
        assert ligne["heures_restantes"] > 0
        assert ligne["reason"], "une solution dégradée doit être expliquée"
        assert ligne["repartition"]["regle"]["mode"] == planning_repartition.MODE_REGULIER

    def test_test7_tracabilite_des_parametres_et_des_cibles(
        self, formation, module_referentiel, formateur_general_planning
    ):
        configurer_periode_principale(formation, date_debut=DEBUT, date_fin=FIN)
        groupe = _groupe(formation)
        _module_24h(formation, module_referentiel)

        resultat = PlanningService(SeanceRepository()).previsualiser_pour_groupe(groupe.pk)

        rapport = resultat[1] if isinstance(resultat, tuple) else resultat
        ligne = rapport[0]
        trace = ligne["repartition"]
        assert trace["regle"]["mode"] == planning_repartition.MODE_REGULIER
        assert trace["regle"]["max_par_semaine"] == 1
        assert trace["nb_semaines_couvertes"] == 6
        assert len(trace["dates_cibles"]) == 6
        assert trace["dates_cibles"][0] < trace["dates_cibles"][-1]


class TestFonctionsDeRepartition:
    """Tests unitaires de la stratégie, sans base ni moteur."""

    def _dates_semaine(self, nombre, debut=DEBUT):
        return [debut + datetime.timedelta(days=7 * index) for index in range(nombre)]

    def test_regulier_une_cible_par_semaine_et_extremites(self):
        dates = self._dates_semaine(6)
        regle = planning_repartition.resoudre_regle(mode_parametres="REGULIER")

        ordonnees, trace = planning_repartition.proposer_dates(dates, nb_seances=6, regle=regle)

        assert ordonnees == dates
        assert len(trace["cibles"]) == 6
        assert trace["cibles"][0] == dates[0].isoformat()
        assert trace["cibles"][-1] == dates[-1].isoformat()
        assert trace["degrade"] is False

    def test_deux_seances_sur_six_semaines_occupent_les_extremites(self):
        dates = self._dates_semaine(6)
        regle = planning_repartition.resoudre_regle(mode_parametres="REGULIER")

        _ordonnees, trace = planning_repartition.proposer_dates(dates, nb_seances=2, regle=regle)

        assert trace["cibles"] == [dates[0].isoformat(), dates[-1].isoformat()]

    def test_aucune_date_perdue_ni_dupliquee(self):
        dates = [DEBUT + datetime.timedelta(days=jour) for jour in range(0, 42, 2)]
        regle = planning_repartition.resoudre_regle(mode_parametres="REGULIER")

        ordonnees, _ = planning_repartition.proposer_dates(dates, nb_seances=6, regle=regle)

        assert sorted(ordonnees) == dates
        assert len(ordonnees) == len(set(ordonnees))

    def test_plafond_journalier_du_mode(self):
        date = DEBUT
        dates = [date, date + datetime.timedelta(days=1), date + datetime.timedelta(days=2)]
        # Plafond hebdomadaire levé pour éprouver le seul plafond journalier.
        regle = planning_repartition.resoudre_regle(mode_parametres="REGULIER", max_par_semaine=5, max_par_jour=1)

        ordonnees, trace = planning_repartition.proposer_dates(dates, nb_seances=2, regle=regle)

        assert len(trace["cibles"]) == 2
        assert len(set(trace["cibles"])) == 2, "deux cibles le même jour violent le plafond journalier"
        assert ordonnees[:2] == [datetime.date.fromisoformat(cible) for cible in trace["cibles"]]

    def test_mode_intensif_conserve_l_ordre_chronologique(self):
        dates = self._dates_semaine(4)
        regle = planning_repartition.resoudre_regle(mode_module="INTENSIF")

        ordonnees, trace = planning_repartition.proposer_dates(dates, nb_seances=2, regle=regle)

        assert ordonnees[:2] == dates[:2]
        assert trace["mode"] == "INTENSIF"

    def test_mode_inconnu_retombe_sur_regulier(self):
        assert planning_repartition.normaliser_mode("n_importe_quoi") == "REGULIER"
        assert planning_repartition.normaliser_mode("") == "REGULIER"
        assert planning_repartition.normaliser_mode(None) == "REGULIER"

    def test_le_module_prime_sur_les_parametres(self):
        regle = planning_repartition.resoudre_regle(
            mode_module="INTENSIF", mode_parametres="REGULIER", max_par_semaine=1
        )

        assert regle.mode == "INTENSIF"
        assert regle.origine == "module"
        assert regle.max_par_semaine == 0

    def test_mesure_d_un_etalement_et_d_une_concentration(self):
        etale = planning_repartition.mesurer_repartition(self._dates_semaine(6))
        concentre = planning_repartition.mesurer_repartition([DEBUT, DEBUT + datetime.timedelta(days=1)])

        assert etale["nb_semaines_couvertes"] == 6
        assert etale["etale"] is True
        assert concentre["nb_semaines_couvertes"] == 1
        assert concentre["etale"] is False
