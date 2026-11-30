"""Borne déterministe de profondeur JSON, indépendante de la version de Python."""

from __future__ import annotations

import pytest

from shared.utils import json_limites
from shared.utils.json_limites import PROFONDEUR_JSON_MAX, profondeur_json_excessive


@pytest.mark.parametrize(
    "payload",
    [
        b'{"site_nom":' + b"[" * 2000 + b"0" + b"]" * 2000 + b"}",
        b"[" * (PROFONDEUR_JSON_MAX + 1) + b"]" * (PROFONDEUR_JSON_MAX + 1),
        b'{"a":' * (PROFONDEUR_JSON_MAX + 1) + b"1" + b"}" * (PROFONDEUR_JSON_MAX + 1),
    ],
)
def test_imbrication_au_dela_de_la_limite_est_refusee(payload):
    assert profondeur_json_excessive(payload)


@pytest.mark.parametrize(
    "payload",
    [
        b'{"site_nom":"Site", "heure_fin":"13:00"}',
        b'{"a":{"b":{"c":[1,2,3]}}}',
        b"[" * PROFONDEUR_JSON_MAX + b"]" * PROFONDEUR_JSON_MAX,
        b"",
    ],
)
def test_imbrication_raisonnable_est_acceptee(payload):
    assert not profondeur_json_excessive(payload)


def test_crochets_dans_une_chaine_ne_comptent_pas():
    payload = b'{"site_nom":"' + b"[" * 500 + b'", "salle_nom":"' + b"{" * 500 + b'"}'
    assert not profondeur_json_excessive(payload)


def test_guillemet_echappe_ne_termine_pas_la_chaine():
    payload = b'{"site_nom":"a\\"' + b"[" * 500 + b'"}'
    assert not profondeur_json_excessive(payload)


def test_limite_configurable_et_valeur_par_defaut():
    assert PROFONDEUR_JSON_MAX == 64
    assert profondeur_json_excessive(b"[[[0]]]", limite=2)
    assert not json_limites.profondeur_json_excessive(b"[[0]]", limite=2)
