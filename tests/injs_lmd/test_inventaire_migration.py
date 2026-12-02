"""Tests de la commande d'inventaire avant migration (lecture seule)."""

import json
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError


def _inventaire(*, strict: bool = False):
    sortie = StringIO()
    call_command(
        "inventaire_migration",
        database="default",
        json=True,
        strict=strict,
        stdout=sortie,
    )
    return json.loads(sortie.getvalue())


@pytest.mark.django_db
def test_inventaire_migration_decrit_une_base_a_jour():
    """Sur une base migrée et vide, l'inventaire est complet et sans alerte."""
    inventaire = _inventaire()

    assert inventaire["base"]["alias"] == "default"
    assert inventaire["base"]["moteur"]
    assert inventaire["migrations_en_attente"] == []
    assert inventaire["volumetrie"]["formations"] == 0
    assert inventaire["nom_snapshot"]["disponible"] is True
    assert inventaire["nom_snapshot"]["valeurs_trop_longues"] == 0
    assert inventaire["verdict"]["retour_arriere_0009_possible"] is True


@pytest.mark.django_db
def test_inventaire_migration_signale_une_valeur_bloquante(formation):
    """Un nom de snapshot de 301 caractères rend le retour arrière impossible."""
    from apps.injs_lmd.models import SeancePublicationRegistry

    SeancePublicationRegistry.objects.create(
        formation=formation,
        snapshot_formateur_nom="x" * 301,
        cle_logique="inventaire:1",
    )

    inventaire = _inventaire()

    assert inventaire["volumetrie"]["registres_publication"] == 1
    assert inventaire["nom_snapshot"]["longueur_max"] == 301
    assert inventaire["nom_snapshot"]["valeurs_trop_longues"] == 1
    assert inventaire["verdict"]["retour_arriere_0009_possible"] is False


@pytest.mark.django_db
def test_inventaire_migration_strict_echoue_sur_une_valeur_bloquante(formation):
    """Le mode --strict transforme l'alerte en échec explicite."""
    from apps.injs_lmd.models import SeancePublicationRegistry

    SeancePublicationRegistry.objects.create(
        formation=formation,
        snapshot_formateur_nom="y" * 301,
        cle_logique="inventaire:2",
    )

    with pytest.raises(CommandError) as erreur:
        _inventaire(strict=True)

    assert "Retour arrière de injs_lmd.0009 impossible" in str(erreur.value)


@pytest.mark.django_db
def test_inventaire_migration_accepte_un_nom_de_100_caracteres(formation):
    """Une valeur sous la limite garde le retour arrière possible, même en --strict."""
    from apps.injs_lmd.models import SeancePublicationRegistry

    SeancePublicationRegistry.objects.create(
        formation=formation,
        snapshot_formateur_nom="z" * 100,
        cle_logique="inventaire:3",
    )

    inventaire = _inventaire(strict=True)

    assert inventaire["nom_snapshot"]["longueur_max"] == 100
    assert inventaire["verdict"]["retour_arriere_0009_possible"] is True


@pytest.mark.django_db
def test_inventaire_migration_ne_modifie_rien(formation):
    """La commande ne crée, ne met à jour ni ne supprime aucune ligne."""
    from apps.injs_lmd.models import SeancePublicationRegistry

    SeancePublicationRegistry.objects.create(
        formation=formation,
        snapshot_formateur_nom="w" * 20,
        cle_logique="inventaire:4",
    )
    avant = SeancePublicationRegistry.objects.values_list("pk", "snapshot_formateur_nom", "cle_logique")

    _inventaire()

    apres = SeancePublicationRegistry.objects.values_list("pk", "snapshot_formateur_nom", "cle_logique")
    assert list(avant) == list(apres)
