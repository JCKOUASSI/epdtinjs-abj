"""Tests des messages de diagnostic de planification (explications montrées à l'utilisateur).

Le module `planning.diagnostics` décide de la phrase affichée quand un module ne peut pas
être planifié, en entier ou en partie. Ces messages guident l'exploitant ; les figer par
des tests évite qu'une évolution du moteur ne les rende faux ou trompeurs.
"""

from __future__ import annotations

import datetime
import logging
from collections import Counter

import pytest

from apps.seances.planning import diagnostics


@pytest.mark.parametrize(
    "diag, fragment",
    [
        (Counter({"pas_de_salle_matin": 5}), "pas_de_salle_matin_et_soir=5 (matin=5)"),
        (Counter({"pas_de_salle_soir": 3}), "pas_de_salle_matin_et_soir=3 (soir=3)"),
        (
            Counter({"pas_de_salle_matin": 4, "pas_de_salle_soir": 6}),
            "pas_de_salle_matin_et_soir=10 (matin=4, soir=6)",
        ),
        (Counter({"pas_formateur_soir": 4}), "pas_formateur_matin_et_soir=4 (soir=4)"),
        (Counter({"pas_formateur_matin": 3}), "pas_formateur_matin_et_soir=3 (matin=3)"),
        (
            Counter({"plancher_bloque_matin": 2, "plancher_bloque_soir": 3}),
            "plancher_bloque_matin_et_soir=5 (matin=2, soir=3)",
        ),
        (Counter({"jour_ferie": 7}), "jour_ferie=7"),
        (
            Counter({"pas_formateur_matin": 2, "pas_formateur_soir": 1}),
            "pas_formateur_matin_et_soir=3 (matin=2, soir=1)",
        ),
        (Counter({"plancher_bloque_matin": 6}), "plancher_bloque_matin_et_soir=6 (matin=6)"),
        (Counter({"plancher_bloque_soir": 2}), "plancher_bloque_matin_et_soir=2 (soir=2)"),
    ],
)
def test_raison_planning_avec_diag_libelles(diag, fragment):
    """Chaque famille de rejet est agrégée et libellée explicitement."""
    message = diagnostics.raison_planning_avec_diag("cause", diag)

    assert message.startswith("cause Détail des rejets sur la période :")
    assert fragment in message


def test_raison_planning_avec_diag_sans_rejet_renvoie_la_cause():
    """Sans compteur, la cause d'origine est renvoyée telle quelle."""
    assert diagnostics.raison_planning_avec_diag("cause seule", Counter()) == "cause seule"


def test_raison_planning_avec_diag_ignore_les_compteurs_nuls():
    """Un compteur à zéro n'apparaît pas dans le détail."""
    message = diagnostics.raison_planning_avec_diag("cause", Counter({"jour_ferie": 0, "autre_module_deja_ce_jour": 2}))

    assert "jour_ferie=0" not in message
    assert "autre_module_deja_ce_jour=2" in message


def test_raison_planning_avec_diag_tous_nuls_renvoie_la_cause():
    """Un diagnostic ne contenant que des zéros ne produit aucun détail."""
    assert diagnostics.raison_planning_avec_diag("cause", Counter({"jour_ferie": 0})) == "cause"


def test_raison_planning_avec_diag_trie_par_frequence():
    """Les rejets les plus fréquents apparaissent en premier."""
    diag = Counter({"jour_ferie": 1, "jour_hors_jours_actifs": 9, "autre_module_deja_ce_jour": 4})

    message = diagnostics.raison_planning_avec_diag("cause", diag)

    assert message.index("jour_hors_jours_actifs=9") < message.index("autre_module_deja_ce_jour=4")
    assert message.index("autre_module_deja_ce_jour=4") < message.index("jour_ferie=1")


def test_raison_planning_avec_diag_borne_a_vingt_lignes():
    """Le détail est borné à vingt entrées pour rester lisible dans l'interface."""
    diag = Counter({f"rejet_{index:02d}": index + 1 for index in range(25)})

    message = diagnostics.raison_planning_avec_diag("cause", diag)

    assert message.count("rejet_") == 20
    assert "rejet_24=25" in message
    assert "rejet_00=1" not in message


@pytest.mark.parametrize(
    "diag, at_max, buckets",
    [
        (Counter({"pas_formateur_matin": 2, "pas_formateur_soir": 1}), {"formateurs"}, (3, 0)),
        (
            Counter({"autre_module_deja_ce_jour": 3}),
            {"autre_module_jour"},
            (0, 0),
        ),
        (
            Counter({"inter_groupes_pool_module_epuise_ce_jour": 2}),
            {"module_occupe"},
            (0, 0),
        ),
        (Counter({"plancher_bloque_matin": 1}), {"plancher"}, (0, 0)),
        (Counter({"jour_hors_jours_actifs": 4}), {"hors_jours"}, (0, 0)),
        (Counter({"jour_ferie": 4}), {"ferie"}, (0, 0)),
        (
            Counter({"pas_de_salle_matin": 2, "pas_formateur_matin": 2}),
            {"salles", "formateurs"},
            (2, 2),
        ),
        (
            Counter(),
            {"formateurs", "salles", "autre_module_jour", "module_occupe", "plancher", "hors_jours", "ferie"},
            (0, 0),
        ),
    ],
)
def test_diag_dominant_planning_familles(diag, at_max, buckets):
    """Les compteurs sont agrégés par famille et l'égalité est conservée."""
    max_val, familles, compteurs = diagnostics.diag_dominant_planning(diag)

    assert familles == frozenset(at_max)
    assert (compteurs["pf"], compteurs["ps"]) == buckets
    assert max_val == max(compteurs.values())


@pytest.mark.parametrize(
    "diag, salles, not_before, fragment",
    [
        (Counter(), [], None, "aucun créneau exploitable sur la période"),
        (
            Counter({"pas_de_salle_matin": 3, "pas_formateur_matin": 3}),
            ["S1"],
            None,
            "une salle du pool peut manquer ou un enseignant éligible",
        ),
        (
            Counter({"pas_de_salle_matin": 2, "jour_ferie": 2}),
            ["S1"],
            None,
            "plusieurs contraintes excluent les créneaux au même niveau",
        ),
        (
            Counter({"pas_formateur_matin": 5}),
            [],
            None,
            "aucun enseignant éligible et en plus aucune salle candidate",
        ),
        (
            Counter({"pas_formateur_matin": 5}),
            ["S1"],
            None,
            "aucun enseignant disponible avec la spécialité requise",
        ),
        (
            Counter({"pas_de_salle_matin": 5}),
            ["S1"],
            None,
            "aucune salle libre dans le pool du module",
        ),
        (
            Counter({"autre_module_deja_ce_jour": 5}),
            ["S1"],
            None,
            "un seul module par jour pour ce groupe",
        ),
        (
            Counter({"inter_groupes_pool_module_epuise_ce_jour": 5}),
            ["S1"],
            None,
            "ce même module référentiel est déjà planifié",
        ),
        (
            Counter({"plancher_bloque_matin": 5}),
            ["S1"],
            datetime.datetime(2026, 3, 2, 8, 0),
            "aucun créneau ne peut commencer avant 02/03/2026 08:00",
        ),
        (
            Counter({"plancher_bloque_matin": 5}),
            ["S1"],
            None,
            "créneaux repoussés par une contrainte de date minimale",
        ),
        (
            Counter({"jour_hors_jours_actifs": 5}),
            ["S1"],
            None,
            "les dates de la fenêtre ne recoupent pas les jours de cours",
        ),
        (
            Counter({"jour_ferie": 5}),
            ["S1"],
            None,
            "coïncident avec des jours fériés paramétrés",
        ),
        # Un compteur inconnu n'est rattaché à aucune famille : il ne fabrique pas
        # de cause dominante et le message générique « aucun créneau exploitable »
        # reste celui qui s'affiche.
        (
            Counter({"rejet_inconnu": 5}),
            ["S1"],
            None,
            "aucun créneau exploitable sur la période",
        ),
    ],
)
def test_raison_echec_aucune_minute_placee(diag, salles, not_before, fragment):
    """Chaque cause dominante produit le message d'aide correspondant."""
    message = diagnostics.raison_echec_planning_aucune_minute_placee(diag, salles, not_before)

    assert fragment in message


@pytest.mark.parametrize(
    "diag, salles, not_before, fragment",
    [
        (Counter(), [], None, "aucun rejet n'a été comptabilisé"),
        (
            Counter({"pas_de_salle_matin": 2, "pas_formateur_matin": 2}),
            ["S1"],
            None,
            "une salle du pool peut manquer ou",
        ),
        (
            Counter({"pas_de_salle_matin": 3, "jour_ferie": 3}),
            ["S1"],
            None,
            "plusieurs contraintes au même niveau",
        ),
        (
            Counter({"pas_formateur_matin": 4}),
            [],
            None,
            "absence d'enseignant éligible et aucune salle candidate",
        ),
        (
            Counter({"pas_formateur_matin": 4}),
            ["S1"],
            None,
            "absence d'enseignant disponible avec la spécialité requise",
        ),
        (
            Counter({"pas_de_salle_soir": 4}),
            ["S1"],
            None,
            "absence de salle libre dans le pool du module",
        ),
        (
            Counter({"autre_module_deja_ce_jour": 4}),
            ["S1"],
            None,
            "un autre module occupe déjà le jour",
        ),
        (
            Counter({"inter_groupes_pool_module_epuise_ce_jour": 4}),
            ["S1"],
            None,
            "chaque salle candidate est déjà utilisée pour ce module",
        ),
        (
            Counter({"plancher_bloque_soir": 4}),
            ["S1"],
            datetime.datetime(2026, 3, 2, 13, 0),
            "commençant au plus tôt le 02/03/2026 13:00",
        ),
        (
            Counter({"plancher_bloque_soir": 4}),
            ["S1"],
            None,
            "repoussé par une contrainte de date minimale",
        ),
        (
            Counter({"jour_hors_jours_actifs": 4}),
            ["S1"],
            None,
            "ne recoupent pas les jours de cours",
        ),
        (
            Counter({"jour_ferie": 4}),
            ["S1"],
            None,
            "coïncident avec des jours fériés",
        ),
        (
            Counter({"rejet_inconnu": 4}),
            ["S1"],
            None,
            "aucun rejet n'a été comptabilisé",
        ),
    ],
)
def test_raison_echec_partielle_reliquat(diag, salles, not_before, fragment):
    """Le reliquat est expliqué avec le même niveau de détail que l'échec total."""
    message = diagnostics.raison_echec_planning_partielle_reliquat(diag, salles, not_before)

    assert message.startswith("volume horaire du module partiellement planifié")
    assert fragment in message


def test_log_echec_planning_module_trace_les_compteurs(caplog):
    """Le journal contient les identifiants utiles au diagnostic, sans lever d'exception."""
    with caplog.at_level(logging.ERROR, logger=diagnostics.logger.name):
        diagnostics.log_echec_planning_module(
            contexte="dispatch",
            groupe_id=12,
            groupe_nom="A3_GROUPE1",
            formation_id=3,
            module_id=7,
            module_titre="Culture Civique",
            module_date_debut=datetime.date(2026, 1, 5),
            module_date_fin=datetime.date(2026, 1, 30),
            grade_principal="A3",
            minutes_initial=480,
            minutes_restants=240,
            reason="aucune salle",
            diag=Counter({"pas_de_salle_matin": 2}),
            salles_module=["S1"],
            not_before_dt=None,
        )

    assert len(caplog.records) == 1
    message = caplog.records[0].getMessage()
    assert "groupe_id=12" in message
    assert "module_id=7" in message
    assert "grade=A3" in message
    assert "reason='aucune salle'" in message
    assert "not_before_dt=None" in message
