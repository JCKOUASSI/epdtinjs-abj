"""Garde-fous de `creer_compte_demo` : la commande ne doit jamais servir en production."""

from __future__ import annotations

import pytest
from django.contrib.auth import authenticate, get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError

from config.management.commands.creer_compte_demo import VARIABLE_MOT_DE_PASSE

MDP = "Syget-Demo-2026"


@pytest.mark.django_db
def test_refus_en_production(monkeypatch):
    monkeypatch.setattr("config.management.commands.creer_compte_demo.settings.IS_PRODUCTION", True, raising=False)
    with pytest.raises(CommandError, match="interdite en production"):
        call_command("creer_compte_demo", je_confirme_recette=True)
    assert not get_user_model().objects.filter(username="admin").exists()


@pytest.mark.django_db
def test_refus_sans_confirmation():
    with pytest.raises(CommandError, match="je-confirme-recette"):
        call_command("creer_compte_demo")
    assert not get_user_model().objects.exists()


@pytest.mark.django_db
def test_refus_sans_mot_de_passe(monkeypatch):
    monkeypatch.delenv(VARIABLE_MOT_DE_PASSE, raising=False)
    with pytest.raises(CommandError, match="trop court"):
        call_command("creer_compte_demo", je_confirme_recette=True)
    assert not get_user_model().objects.exists()


@pytest.mark.django_db
def test_creation_puis_reinitialisation(monkeypatch, capsys):
    monkeypatch.setenv(VARIABLE_MOT_DE_PASSE, MDP)
    call_command("creer_compte_demo", je_confirme_recette=True, identifiant="admin")

    utilisateur = get_user_model().objects.get(username="admin")
    assert utilisateur.is_superuser and utilisateur.is_staff and utilisateur.is_active
    assert authenticate(username="admin", password=MDP) is not None

    # Le mot de passe ne doit jamais apparaître sur la sortie.
    sortie = capsys.readouterr().out
    assert MDP not in sortie

    monkeypatch.setenv(VARIABLE_MOT_DE_PASSE, "Autre-Mot-De-Passe-2026")
    call_command("creer_compte_demo", je_confirme_recette=True, identifiant="admin")
    assert get_user_model().objects.filter(username="admin").count() == 1
    assert authenticate(username="admin", password="Autre-Mot-De-Passe-2026") is not None
