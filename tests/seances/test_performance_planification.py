"""Coût SQL de la génération de planning (mesure, pas jugement de valeur).

Ces tests ne mesurent pas des secondes — le temps dépend de la machine — mais le nombre
de requêtes exécutées. Un compteur est reproductible et il attrape la cause réelle des
lenteurs : une requête par date, par candidat ou par séance. Ils sont volontairement
tolérants : ils signalent une régression d'ordre de grandeur, pas un écart de 2 %.
"""

from __future__ import annotations

import datetime

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.formations.models import FormationModule
from apps.groupes.models import ConfigGroupe, Groupe, JourCours
from apps.injs_lmd.models import IndisponibiliteFormateur
from apps.seances.repositories import SeanceRepository
from apps.seances.services import PlanningService
from tests.conftest import configurer_periode_principale

DEBUT = datetime.date(2026, 1, 5)  # lundi


def _preparer(formation, module, *, semaines, formateur, indisponibilites=0):
    fin = DEBUT + datetime.timedelta(weeks=semaines) - datetime.timedelta(days=3)
    configurer_periode_principale(formation, date_debut=DEBUT, date_fin=fin)
    FormationModule.objects.create(
        formation=formation,
        module=module,
        volume_horaire=4 * semaines,
        creneau_mode="matin",
        site_nom="Campus INJS Marcory",
        batiment_nom="Bâtiment Central",
        salle_nom="Salle INJS-A",
        date_debut=DEBUT,
        date_fin=fin,
    )
    groupe = Groupe.objects.create(formation=formation, nom="G-PERF", max_auditeurs=25)
    ConfigGroupe.objects.create(
        groupe=groupe,
        matin_actif=True,
        matin_heure_debut=datetime.time(8, 0),
        matin_heure_fin=datetime.time(12, 0),
        soir_actif=False,
    )
    for jour in (0, 2):
        JourCours.objects.create(groupe=groupe, jour=jour)
    for index in range(indisponibilites):
        IndisponibiliteFormateur.objects.create(
            formateur=formateur,
            date_debut=DEBUT + datetime.timedelta(weeks=index),
            date_fin=DEBUT + datetime.timedelta(weeks=index),
            motif=f"Indisponibilité fictive {index}",
        )
    return groupe


@pytest.mark.django_db
def test_previsualisation_cout_ne_depend_pas_du_nombre_de_semaines(
    formation, module_referentiel, formateur_general_planning
):
    """Doubler la fenêtre ne doit pas doubler le nombre de requêtes.

    Une requête par date (indisponibilités, salles, occupations) est le défaut typique
    d'un moteur de planning : invisible sur six semaines, coûteux sur une année.
    """
    service = PlanningService(SeanceRepository())

    groupe_court = _preparer(formation, module_referentiel, semaines=4, formateur=formateur_general_planning)
    with CaptureQueriesContext(connection) as courtes:
        service.previsualiser_pour_groupe(groupe_court.pk)

    formation2 = type(formation).objects.create(
        type_formation=formation.type_formation,
        intitule="Formation test longue",
        vague="Vague 1",
        date_debut=DEBUT,
        date_fin=DEBUT + datetime.timedelta(weeks=12),
    )
    module2 = type(module_referentiel).objects.create(
        titre="Module perf long", specialite=module_referentiel.specialite
    )
    groupe_long = _preparer(formation2, module2, semaines=12, formateur=formateur_general_planning)
    with CaptureQueriesContext(connection) as longues:
        service.previsualiser_pour_groupe(groupe_long.pk)

    n_court, n_long = len(courtes.captured_queries), len(longues.captured_queries)
    assert n_long < n_court * 2, (
        f"coût SQL non constant : {n_court} requêtes pour 4 semaines, {n_long} pour 12 "
        "(une requête par date est probable)"
    )


@pytest.mark.django_db
def test_indisponibilites_ne_coutent_pas_une_requete_par_date(
    formation, module_referentiel, formateur_general_planning
):
    """Déclarer des indisponibilités ne doit pas ajouter une requête par date testée."""
    service = PlanningService(SeanceRepository())

    groupe_sans = _preparer(formation, module_referentiel, semaines=6, formateur=formateur_general_planning)
    with CaptureQueriesContext(connection) as sans:
        service.previsualiser_pour_groupe(groupe_sans.pk)

    formation2 = type(formation).objects.create(
        type_formation=formation.type_formation,
        intitule="Formation test indispos",
        vague="Vague 1",
        date_debut=DEBUT,
        date_fin=DEBUT + datetime.timedelta(weeks=6),
    )
    module2 = type(module_referentiel).objects.create(
        titre="Module perf indispos", specialite=module_referentiel.specialite
    )
    groupe_avec = _preparer(formation2, module2, semaines=6, formateur=formateur_general_planning, indisponibilites=6)
    with CaptureQueriesContext(connection) as avec:
        service.previsualiser_pour_groupe(groupe_avec.pk)

    n_sans, n_avec = len(sans.captured_queries), len(avec.captured_queries)
    assert n_avec - n_sans < 6, (
        f"{n_avec - n_sans} requêtes ajoutées par les indisponibilités ({n_sans} sans) : "
        "le filtre d'indisponibilité est interrogé par date au lieu d'être chargé une fois"
    )


@pytest.mark.django_db
def test_generation_cout_sql_lineaire_borne(formation, module_referentiel, formateur_general_planning):
    """La génération persiste : son coût doit rester borné, pas proportionnel aux dates."""
    service = PlanningService(SeanceRepository())

    groupe_court = _preparer(formation, module_referentiel, semaines=4, formateur=formateur_general_planning)
    with CaptureQueriesContext(connection) as courtes:
        service.generer_pour_groupe(groupe_court.pk)

    formation2 = type(formation).objects.create(
        type_formation=formation.type_formation,
        intitule="Formation test generation",
        vague="Vague 1",
        date_debut=DEBUT,
        date_fin=DEBUT + datetime.timedelta(weeks=12),
    )
    module2 = type(module_referentiel).objects.create(
        titre="Module perf generation", specialite=module_referentiel.specialite
    )
    groupe_long = _preparer(formation2, module2, semaines=12, formateur=formateur_general_planning)
    with CaptureQueriesContext(connection) as longues:
        service.generer_pour_groupe(groupe_long.pk)

    n_court, n_long = len(courtes.captured_queries), len(longues.captured_queries)
    assert n_long < n_court * 3, (
        f"coût SQL de génération non maîtrisé : {n_court} requêtes pour 4 semaines, " f"{n_long} pour 12"
    )
