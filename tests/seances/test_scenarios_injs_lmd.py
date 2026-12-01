"""Scénarios INJS-LMD réalistes et indisponibilités d'enseignants.

Ces tests complètent la décision C2 (répartition temporelle) par les cas de figure que
rencontre réellement une formation INJS-LMD : plusieurs modules et plusieurs modes dans la
même formation, jours fériés et jours actifs restreints, salle partagée entre deux groupes,
et indisponibilités déclarées sur un enseignant (Mission 9/12), qui n'étaient jusqu'ici
couvertes par aucun test du moteur.
"""

from __future__ import annotations

import datetime

import pytest

from apps.formations.models import FormationModule
from apps.groupes.models import ConfigGroupe, Groupe, JourCours
from apps.injs_lmd.models import IndisponibiliteFormateur
from apps.parametrage.models import JourFerie
from apps.referentiels.models import Module
from apps.seances.planning import repartition as planning_repartition
from apps.seances.planning import trainer_allocator
from apps.seances.repositories import SeanceRepository
from apps.seances.services import PlanningService
from tests.conftest import configurer_periode_principale

DEBUT = datetime.date(2026, 1, 5)  # lundi
FIN = datetime.date(2026, 2, 13)  # vendredi de la 6e semaine


def _groupe(formation, nom, *, jours=(0, 2), soir=False, max_auditeurs=25):
    groupe = Groupe.objects.create(formation=formation, nom=nom, max_auditeurs=max_auditeurs)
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


def _module(
    formation,
    module,
    *,
    volume=24,
    mode="",
    creneau="matin",
    debut=DEBUT,
    fin=FIN,
    salle="Salle INJS-A",
):
    return FormationModule.objects.create(
        formation=formation,
        module=module,
        volume_horaire=volume,
        creneau_mode=creneau,
        mode_repartition=mode,
        site_nom="Campus INJS Marcory",
        batiment_nom="Bâtiment Central",
        salle_nom=salle,
        date_debut=debut,
        date_fin=fin,
    )


def _semaines(dates):
    return sorted({date.isocalendar()[1] for date in dates})


def _formateur_dict(formateur, *, avec_id=True):
    donnees = {
        "nom": formateur.nom,
        "prenom": formateur.prenom,
        "numero": formateur.numero,
        "email": formateur.email,
        "telephone": "",
        "organisation": "",
    }
    if avec_id:
        donnees["formateur_id"] = str(formateur.pk)
    return donnees


class TestIndisponibilitesEnseignant:
    """Mission 9/12 : une indisponibilité déclarée doit bloquer l'allocation.

    Le moteur interroge `IndisponibiliteFormateur` depuis `formateur_disponible`, mais
    aucune suite ne couvrait cette branche : une régression y serait passée inaperçue.
    """

    def _indispo(self, formateur, debut, fin, heure_debut=None, heure_fin=None, actif=True):
        return IndisponibiliteFormateur.objects.create(
            formateur=formateur,
            date_debut=debut,
            date_fin=fin,
            heure_debut=heure_debut,
            heure_fin=heure_fin,
            motif="Mission INJS",
            actif=actif,
        )

    @pytest.mark.django_db
    def test_journee_entierement_indisponible_bloque_le_formateur(self, formateur_general_planning):
        self._indispo(formateur_general_planning, DEBUT, DEBUT)
        formateur = _formateur_dict(formateur_general_planning)

        bloque = trainer_allocator.formateur_disponible(
            {}, DEBUT, formateur, 2, heure_debut=datetime.time(8), heure_fin=datetime.time(12)
        )
        lendemain = trainer_allocator.formateur_disponible({}, DEBUT + datetime.timedelta(days=1), formateur, 2)

        assert bloque is False
        assert lendemain is True

    @pytest.mark.django_db
    def test_indisponibilite_partielle_ne_bloque_que_le_creneau_chevauchant(self, formateur_general_planning):
        # Indisponible de 9 h à 11 h : le créneau du matin (8-12) est touché, celui de
        # l'après-midi (13-17) ne l'est pas.
        self._indispo(
            formateur_general_planning,
            DEBUT,
            DEBUT,
            heure_debut=datetime.time(9),
            heure_fin=datetime.time(11),
        )
        formateur = _formateur_dict(formateur_general_planning)

        matin = trainer_allocator.formateur_disponible(
            {}, DEBUT, formateur, 2, heure_debut=datetime.time(8), heure_fin=datetime.time(12)
        )
        apres_midi = trainer_allocator.formateur_disponible(
            {}, DEBUT, formateur, 2, heure_debut=datetime.time(13), heure_fin=datetime.time(17)
        )

        assert matin is False
        assert apres_midi is True

    @pytest.mark.django_db
    def test_indisponibilite_inactive_est_ignoree(self, formateur_general_planning):
        self._indispo(formateur_general_planning, DEBUT, DEBUT, actif=False)
        formateur = _formateur_dict(formateur_general_planning)

        assert (
            trainer_allocator.formateur_disponible(
                {}, DEBUT, formateur, 2, heure_debut=datetime.time(8), heure_fin=datetime.time(12)
            )
            is True
        )

    @pytest.mark.django_db
    def test_indisponibilite_hors_periode_ne_bloque_pas(self, formateur_general_planning):
        self._indispo(
            formateur_general_planning,
            DEBUT + datetime.timedelta(days=30),
            DEBUT + datetime.timedelta(days=40),
        )
        formateur = _formateur_dict(formateur_general_planning)

        assert trainer_allocator.formateur_disponible({}, DEBUT, formateur, 2) is True

    @pytest.mark.django_db
    def test_indisponibilite_retrouvee_par_numero_quand_l_identifiant_manque(self, formateur_general_planning):
        """Le dict de planning peut ne pas porter `formateur_id` : le numéro doit suffire."""
        self._indispo(formateur_general_planning, DEBUT, DEBUT)
        formateur = _formateur_dict(formateur_general_planning, avec_id=False)
        assert "formateur_id" not in formateur

        assert (
            trainer_allocator.formateur_disponible(
                {}, DEBUT, formateur, 2, heure_debut=datetime.time(8), heure_fin=datetime.time(12)
            )
            is False
        )
        assert trainer_allocator.formateur_disponible({}, DEBUT + datetime.timedelta(days=2), formateur, 2) is True

    @pytest.mark.django_db
    def test_indisponibilite_sans_heures_bloque_la_journee_sans_creneau_precise(self, formateur_general_planning):
        """Sans créneau connu, une indisponibilité datée interdit la journée entière.

        Le moteur appelle parfois la disponibilité avant de fixer l'horaire : dans ce cas
        une indisponibilité même partielle doit être traitée comme bloquante, faute de
        pouvoir prouver qu'aucun créneau n'est touché.
        """
        self._indispo(
            formateur_general_planning,
            DEBUT,
            DEBUT,
            heure_debut=datetime.time(9),
            heure_fin=datetime.time(11),
        )
        formateur = _formateur_dict(formateur_general_planning)

        assert trainer_allocator.formateur_disponible({}, DEBUT, formateur, 2) is False

    @pytest.mark.django_db
    def test_indisponibilite_de_journee_entiere_sans_creneau_precise(self, formateur_general_planning):
        """Une indisponibilité sans heures couvre la journée, même sans créneau demandé."""
        self._indispo(formateur_general_planning, DEBUT, DEBUT)
        formateur = _formateur_dict(formateur_general_planning)

        assert trainer_allocator.formateur_disponible({}, DEBUT, formateur, 2) is False

    @pytest.mark.django_db
    def test_quota_journalier_atteint_prime_sur_la_disponibilite(self, formateur_general_planning):
        """Le quota reste le premier motif de refus, même sans indisponibilité."""
        formateur = _formateur_dict(formateur_general_planning)
        occupations = {}
        for cle in trainer_allocator.formateur_occupation_keys(DEBUT, formateur):
            occupations[cle] = 2

        assert trainer_allocator.formateur_disponible({}, DEBUT, formateur, 2) is True
        assert trainer_allocator.formateur_disponible(occupations, DEBUT, formateur, 2) is False


@pytest.mark.django_db
class TestScenariosInjsLmd:
    """Cas de figure INJS-LMD combinant plusieurs contraintes avec la répartition C2."""

    def test_semi_intensif_plafonne_par_jour_et_par_semaine(
        self, formation, module_referentiel, formateur_general_planning
    ):
        fin = DEBUT + datetime.timedelta(days=11)  # deux semaines utiles
        configurer_periode_principale(formation, date_debut=DEBUT, date_fin=fin)
        groupe = _groupe(formation, "L1-EM-G1", jours=(0, 1, 2, 3, 4), soir=True)
        _module(formation, module_referentiel, mode="SEMI_INTENSIF", creneau="matin_et_soir", fin=fin)

        seances = PlanningService(SeanceRepository()).generer_pour_groupe(groupe.pk)

        assert sum(s.duree_minutes for s in seances) == 24 * 60
        par_semaine: dict[int, int] = {}
        par_jour: dict[datetime.date, int] = {}
        for seance in seances:
            par_semaine[seance.date.isocalendar()[1]] = par_semaine.get(seance.date.isocalendar()[1], 0) + 1
            par_jour[seance.date] = par_jour.get(seance.date, 0) + 1
        assert max(par_semaine.values()) <= 3, "le semi-intensif plafonne à 3 séances par semaine"
        assert max(par_jour.values()) <= 2, "le semi-intensif plafonne à 2 séances par jour"

    def test_jour_ferie_jamais_planifie_et_volume_preserve(
        self, formation, module_referentiel, formateur_general_planning
    ):
        configurer_periode_principale(formation, date_debut=DEBUT, date_fin=FIN)
        groupe = _groupe(formation, "L1-EM-G1")
        _module(formation, module_referentiel)
        ferie = JourFerie.objects.create(date=DEBUT, libelle="Fête fictive INJS")

        seances = PlanningService(SeanceRepository()).generer_pour_groupe(groupe.pk)

        assert ferie.date not in {s.date for s in seances}
        assert sum(s.duree_minutes for s in seances) == 24 * 60
        assert len(_semaines([s.date for s in seances])) >= 5

    def test_jours_actifs_restreints_respectes_avec_etalement(
        self, formation, module_referentiel, formateur_general_planning
    ):
        """Deux jours actifs par semaine (lundi, mercredi) : jamais un autre jour."""
        configurer_periode_principale(formation, date_debut=DEBUT, date_fin=FIN)
        groupe = _groupe(formation, "L1-EM-G1", jours=(0, 2))
        _module(formation, module_referentiel)

        seances = PlanningService(SeanceRepository()).generer_pour_groupe(groupe.pk)

        assert {s.date.weekday() for s in seances} <= {0, 2}
        assert len(_semaines([s.date for s in seances])) == 6

    def test_deux_modules_de_modes_differents_dans_la_meme_formation(
        self, formation, module_referentiel, formateur_general_planning
    ):
        """Un séminaire intensif et un module régulier cohabitent dans le même groupe.

        Le mode se résout module par module : le séminaire se regroupe, le module
        ordinaire reste étalé, et aucun des deux ne perd de volume.
        """
        configurer_periode_principale(formation, date_debut=DEBUT, date_fin=FIN)
        module_seminaire = Module.objects.create(
            titre="Séminaire intensif fictif", specialite=module_referentiel.specialite
        )
        groupe = _groupe(formation, "L1-EM-G1", jours=(0, 2))
        fm_seminaire = _module(formation, module_seminaire, volume=8, mode="INTENSIF")
        fm_regulier = _module(formation, module_referentiel, volume=24)

        seances = PlanningService(SeanceRepository()).generer_pour_groupe(groupe.pk)

        seminaire = [s for s in seances if s.module_id == fm_seminaire.module_id]
        regulier = [s for s in seances if s.module_id == fm_regulier.module_id]
        assert sum(s.duree_minutes for s in seminaire) == 8 * 60
        assert sum(s.duree_minutes for s in regulier) == 24 * 60
        # Le séminaire prend les premières dates libres (le groupe n'a que deux jours
        # actifs par semaine : sa seconde séance peut glisser à la semaine suivante) ;
        # le module ordinaire, lui, couvre la fenêtre. L'écart entre les deux mesures
        # est la preuve que le mode se résout module par module.
        semaines_seminaire = _semaines([s.date for s in seminaire])
        semaines_regulier = _semaines([s.date for s in regulier])
        assert len(semaines_seminaire) <= 2, "le séminaire intensif reste groupé en début de fenêtre"
        assert len(semaines_regulier) >= 5, "le module ordinaire reste étalé"
        assert len(semaines_seminaire) < len(semaines_regulier)
        assert max(s.date for s in seminaire) < max(s.date for s in regulier)
        for seance in seminaire + regulier:
            assert seance.date.weekday() in {0, 2}

    def test_salle_partagee_entre_deux_groupes_sans_chevauchement(
        self, formation, module_referentiel, formateur_general_planning
    ):
        """Une seule salle pour deux groupes : la répartition ne doit pas la doubler."""
        configurer_periode_principale(formation, date_debut=DEBUT, date_fin=FIN)
        groupe_a = _groupe(formation, "L1-EM-G1", jours=(0, 2))
        groupe_b = _groupe(formation, "L1-EM-G2", jours=(0, 2))
        _module(formation, module_referentiel, salle="Salle INJS-A")

        service = PlanningService(SeanceRepository())
        seances_a = service.generer_pour_groupe(groupe_a.pk)
        seances_b = service.generer_pour_groupe(groupe_b.pk)

        assert sum(s.duree_minutes for s in seances_a) == 24 * 60
        assert sum(s.duree_minutes for s in seances_b) == 24 * 60
        occupations: dict[tuple[datetime.date, str], int] = {}
        for seance in list(seances_a) + list(seances_b):
            if not seance.salle_nom:
                continue
            for cle in ((seance.date, seance.heure_debut.strftime("%H:%M")),):
                occupations.setdefault(cle, 0)
            occupation = (seance.date, f"{seance.salle_nom}|{seance.heure_debut}")
            occupations[occupation] = occupations.get(occupation, 0) + 1
        doublons = {cle: nb for cle, nb in occupations.items() if nb > 1 and isinstance(cle[1], str) and "|" in cle[1]}
        assert doublons == {}, f"salle occupée deux fois au même créneau : {doublons}"

    def test_repartition_tracable_pour_chaque_groupe_de_la_formation(
        self, formation, module_referentiel, formateur_general_planning
    ):
        """La traçabilité C2 reste disponible quand plusieurs groupes coexistent."""
        configurer_periode_principale(formation, date_debut=DEBUT, date_fin=FIN)
        groupe_a = _groupe(formation, "L1-EM-G1", jours=(0, 2))
        groupe_b = _groupe(formation, "L1-EM-G2", jours=(1, 3))
        _module(formation, module_referentiel)

        service = PlanningService(SeanceRepository())
        service.generer_pour_groupe(groupe_a.pk)
        resultat = service.previsualiser_pour_groupe(groupe_b.pk)

        rapport = resultat[1] if isinstance(resultat, tuple) else resultat
        trace = rapport[0]["repartition"]
        assert trace["regle"]["mode"] == planning_repartition.MODE_REGULIER
        assert trace["nb_semaines_couvertes"] == 6
        assert trace["degrade"] is False


class TestRepartitionCasLimites:
    """Cas limites de la stratégie de répartition (aucune séance, fenêtre trop courte)."""

    def test_aucune_seance_demandee_ne_produit_aucune_cible(self):
        dates = [DEBUT + datetime.timedelta(days=7 * index) for index in range(3)]
        regle = planning_repartition.resoudre_regle(mode_parametres="REGULIER")

        ordonnees, trace = planning_repartition.proposer_dates(dates, nb_seances=0, regle=regle)

        assert trace["cibles"] == []
        assert trace["degrade"] is False
        assert ordonnees == dates

    def test_fenetre_plus_courte_que_le_volume_signale_une_degradation(self):
        # Deux lundis seulement pour six séances : la règle régulière ne peut pas tenir.
        dates = [DEBUT, DEBUT + datetime.timedelta(days=7)]
        regle = planning_repartition.resoudre_regle(mode_parametres="REGULIER")

        ordonnees, trace = planning_repartition.proposer_dates(dates, nb_seances=6, regle=regle)

        assert trace["degrade"] is True
        # La raison nomme la cause réelle : deux semaines utiles pour six séances.
        assert "semaine(s) utile(s)" in trace["raison_degradation"]
        assert sorted(ordonnees) == dates, "aucune date ne doit être perdue ni dupliquée"

    def test_mode_intensif_concentre_sur_une_seule_semaine(self):
        dates = [DEBUT + datetime.timedelta(days=jour) for jour in range(5)]
        regle = planning_repartition.resoudre_regle(mode_module="INTENSIF")

        _ordonnees, trace = planning_repartition.proposer_dates(dates, nb_seances=3, regle=regle)

        assert len(trace["cibles"]) == 3
        assert (
            planning_repartition.mesurer_repartition([datetime.date.fromisoformat(cible) for cible in trace["cibles"]])[
                "nb_semaines_couvertes"
            ]
            == 1
        )

    def test_intervalle_minimal_ecarte_les_jours_consecutifs(self):
        dates = [DEBUT + datetime.timedelta(days=jour) for jour in range(10)]
        regle = planning_repartition.resoudre_regle(
            mode_parametres="SEMI_INTENSIF",
            max_par_jour=1,
            max_par_semaine=3,
            intervalle_min_jours=2,
        )

        _ordonnees, trace = planning_repartition.proposer_dates(dates, nb_seances=3, regle=regle)

        cibles = [datetime.date.fromisoformat(cible) for cible in trace["cibles"]]
        assert len(cibles) == 3
        ecarts = [(b - a).days for a, b in zip(cibles, cibles[1:])]
        assert all(ecart >= 2 for ecart in ecarts), f"intervalle minimal non respecté : {ecarts}"


class TestChoixFormateurModuleSansSpecialite:
    """Module transversal sans spécialité référentielle (cas INJS fréquent).

    L'allocation suit alors l'affectation du groupe, puis le formateur saisi sur le
    module de formation ; à défaut de disponible, la séance reste sans formateur au lieu
    d'échouer. Ces trois chemins n'étaient couverts par aucune suite.
    """

    @pytest.fixture
    def candidat(self, formateur_general_planning):
        return _formateur_dict(formateur_general_planning)

    def _choisir(self, candidat, *, affectations=None, fallback=None, occupations=None):
        return trainer_allocator.choisir_formateur_disponible(
            occupations or {},
            affectations or {},
            module_id=1,
            module_specialite_id=None,
            date=DEBUT,
            max_seances_jour=2,
            fallback=fallback or {},
            specialite_ids=frozenset(),
            salle_nom="Salle INJS-A",
        )

    @pytest.mark.django_db
    def test_affectation_du_groupe_est_utilisee(self, candidat):
        choisi = self._choisir(candidat, affectations={1: candidat})

        assert choisi["numero"] == candidat["numero"]

    @pytest.mark.django_db
    def test_formateur_saisi_sur_le_module_sert_de_repli(self, candidat):
        choisi = self._choisir(candidat, fallback=candidat)

        assert choisi["nom"] == candidat["nom"]

    @pytest.mark.django_db
    def test_formateur_indisponible_laisse_la_seance_sans_formateur(self, candidat):
        occupations = {}
        for cle in trainer_allocator.formateur_occupation_keys(DEBUT, candidat):
            occupations[cle] = 2

        choisi = self._choisir(candidat, fallback=candidat, occupations=occupations)

        assert choisi["nom"] == ""
        assert choisi["numero"] == ""

    @pytest.mark.django_db
    def test_aucune_source_de_formateur_donne_une_seance_sans_formateur(self, candidat):
        choisi = self._choisir(candidat)

        assert choisi["nom"] == ""


class TestRepartitionHelpersDefensifs:
    """Garde-fous internes de la stratégie, éprouvés directement.

    Ces branches ne sont pas atteignables par `proposer_dates` (qui filtre en amont) ;
    les tester explicitement évite qu'une refonte les rende fausses sans témoin.
    """

    def test_quotas_vides_si_aucune_semaine_ou_aucune_seance(self):
        assert planning_repartition._quotas(0, 5, 1) == []
        assert planning_repartition._quotas(3, 0, 1) == []

    def test_semaines_espacees_vides_si_entree_nulle(self):
        assert planning_repartition._semaines_espacees(0, 2) == []
        assert planning_repartition._semaines_espacees(3, 0) == []
        assert planning_repartition._semaines_espacees(3, 5) == [0, 1, 2]

    def test_plafond_journalier_borne_les_cibles_au_dela_des_semaines(self):
        """Deux semaines, un seul jour utile dans chacune : 4 séances ne peuvent tenir."""
        dates = [DEBUT, DEBUT + datetime.timedelta(days=7)]
        regle = planning_repartition.resoudre_regle(mode_parametres="REGULIER", max_par_jour=1, max_par_semaine=2)

        _ordonnees, trace = planning_repartition.proposer_dates(dates, nb_seances=4, regle=regle)

        assert trace["degrade"] is True
        assert trace["raison_degradation"], "une dégradation doit toujours être expliquée"
