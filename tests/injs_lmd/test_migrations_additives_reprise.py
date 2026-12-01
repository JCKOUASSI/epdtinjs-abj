"""Garde-fous de migration (R-13, R-18) : le lot Outbox doit rester additif.

Ces tests ne remplacent pas une répétition sur base réelle : ils empêchent qu'une migration
ultérieure introduise silencieusement une opération destructive qui casserait le retour arrière
ou un déploiement mixte (ancienne application, nouveau schéma).
"""

from __future__ import annotations

import pytest

from apps.injs_lmd import migrations as paquet_migrations

OPERATIONS_ADDITIVES = {
    "CreateModel",
    "AddField",
    "AddIndex",
    "AddConstraint",
    "AlterModelOptions",
    # Une migration de données réversible ne modifie pas le schéma : sa réversibilité est
    # vérifiée séparément (test_chaque_migration_de_donnees_est_reversible).
    "RunPython",
}

# Exceptions documentées : prototype réservé aux tests (0007) et élargissement de colonne (0009).
EXCEPTIONS = {
    ("0007_proteger_receptions_prototype", "RemoveConstraint", "receptionoutboxprototype"),
    ("0007_proteger_receptions_prototype", "RenameField", "receptionoutboxprototype"),
    ("0007_proteger_receptions_prototype", "AlterField", "receptionoutboxprototype"),
    ("0009_etendre_nom_snapshot_registre", "AlterField", "seancepublicationregistry"),
}


def _migrations_du_lot() -> list:
    noms = sorted(nom for nom in paquet_migrations.__path__ and [] or [])  # placeholder remplacé ci-dessous
    from importlib import import_module
    from pkgutil import iter_modules

    modules = []
    for info in iter_modules(paquet_migrations.__path__):
        if info.name[:4].isdigit() and int(info.name[:4]) >= 4:
            modules.append(import_module(f"apps.injs_lmd.migrations.{info.name}"))
    return modules


def test_aucune_operation_destructive_non_documentee():
    for module in _migrations_du_lot():
        nom_migration = module.__name__.rsplit(".", 1)[1]
        for operation in module.Migration.operations:
            categorie = type(operation).__name__
            if categorie in OPERATIONS_ADDITIVES:
                continue
            modele = getattr(operation, "model_name", "") or ""
            assert (nom_migration, categorie, modele) in EXCEPTIONS, (
                f"{nom_migration}: {categorie} sur {modele} n'est ni additive ni documentée "
                "comme exception ; un retour arrière ou un déploiement mixte pourrait casser."
            )


def test_aucune_suppression_de_modele_ou_de_champ():
    interdites = {"DeleteModel", "RemoveField", "RenameModel"}
    for module in _migrations_du_lot():
        for operation in module.Migration.operations:
            assert type(operation).__name__ not in interdites, (
                f"{module.__name__} supprime ou renomme un modèle/champ : "
                "la conservation des traces est une exigence de R-10."
            )


def test_chaque_migration_de_donnees_est_reversible():
    for module in _migrations_du_lot():
        for operation in module.Migration.operations:
            if type(operation).__name__ == "RunPython":
                assert (
                    operation.reverse_code is not None
                ), f"{module.__name__} exécute du code sans retour arrière déclaré."


def test_les_migrations_de_la_reprise_sont_purement_additives():
    for module in _migrations_du_lot():
        if not module.__name__.rsplit(".", 1)[1].startswith(("0010", "0011")):
            continue
        for operation in module.Migration.operations:
            assert type(operation).__name__ in OPERATIONS_ADDITIVES, (
                f"{module.__name__}: {type(operation).__name__} n'est pas additive alors que "
                "la reprise v1 doit pouvoir être retirée sans effet sur les données métier."
            )


def test_l_elargissement_du_snapshot_ne_reduit_pas_la_colonne():
    from importlib import import_module

    module = import_module("apps.injs_lmd.migrations.0009_etendre_nom_snapshot_registre")
    champs = [operation.field for operation in module.Migration.operations if type(operation).__name__ == "AlterField"]

    assert champs, "la migration 0009 doit élargir le nom de snapshot"
    assert all(
        champ.max_length >= 160 for champ in champs
    ), "un élargissement ne doit jamais réduire la longueur : le retour arrière deviendrait destructif."


@pytest.mark.django_db
def test_le_plan_de_migration_est_lineaire():
    """Aucune migration appliquée en double : un déploiement mixte n'a qu'une cible."""
    from django.db.migrations.executor import MigrationExecutor
    from django.db import connection

    executor = MigrationExecutor(connection)
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    appliquees = [migration.name for migration, _ in plan]
    assert len(appliquees) == len(set(appliquees))
