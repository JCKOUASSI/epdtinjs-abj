"""Essai de charge (A3) : garde-fou anti-N+1 sur le pull de reprise.

Le temps dépend de la machine et n'est pas asserté. Ce qui est asserté, c'est le **nombre de
requêtes par page** : il doit rester linéaire (un SELECT + une mise à jour conditionnelle par
événement servi), jamais quadratique.
"""

from __future__ import annotations

import json

import pytest
from django.core.management import call_command
from io import StringIO


@pytest.mark.django_db
def test_le_cout_du_pull_reste_lineaire_par_page():
    sortie = StringIO()

    call_command("mesurer_charge_outbox", "--evenements", "120", "--pulls", "2", "--json", stdout=sortie)

    mesures = {mesure["etape"]: mesure for mesure in json.loads(sortie.getvalue())["mesures"]}
    premiere_page = mesures["premier_pull_creation_du_journal"]
    page_suivante = mesures["pull_2"]

    assert premiere_page["elements"] == 100
    # Journal à créer + sélection + une mise à jour conditionnelle par événement servi.
    assert premiere_page["requetes"] <= 100 * 2 + 60
    assert page_suivante["requetes"] <= 100 * 2 + 10
    assert mesures["accuse"]["requetes"] <= 6
