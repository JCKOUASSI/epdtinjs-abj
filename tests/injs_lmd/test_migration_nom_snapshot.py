"""Vérifie la migration additive du nom de snapshot sur une base jetable."""

from __future__ import annotations

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

ANCIENNE = ("injs_lmd", "0008_baux_outbox_prototype")
NOUVELLE = ("injs_lmd", "0009_etendre_nom_snapshot_registre")


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_migration_conserve_une_photographie_existante_et_accepte_301_caracteres(formation):
    executor = MigrationExecutor(connection)
    executor.migrate([ANCIENNE])
    try:
        anciens_modeles = executor.loader.project_state([ANCIENNE]).apps
        registre_avant = anciens_modeles.get_model("injs_lmd", "SeancePublicationRegistry")
        historique = registre_avant.objects.create(
            formation_id=formation.pk,
            snapshot_formateur_nom="É" * 160,
            dernier_payload={"preuve": "historique fictif"},
            version=7,
        )
        identifiant, uuid = historique.pk, historique.seance_uuid

        executor = MigrationExecutor(connection)
        executor.migrate([NOUVELLE])
        nouveaux_modeles = executor.loader.project_state([NOUVELLE]).apps
        registre_apres = nouveaux_modeles.get_model("injs_lmd", "SeancePublicationRegistry")
        conserve = registre_apres.objects.get(pk=identifiant)
        assert conserve.seance_uuid == uuid and conserve.version == 7
        assert conserve.snapshot_formateur_nom == "É" * 160
        assert conserve.dernier_payload == {"preuve": "historique fictif"}
        conserve.snapshot_formateur_nom = "É" * 150 + " " + "P" * 150
        conserve.save(update_fields=["snapshot_formateur_nom"])
        conserve.refresh_from_db()
        assert len(conserve.snapshot_formateur_nom) == 301
    finally:
        # Ne pas laisser le schéma de test dans l'ancien état en cas d'échec.
        MigrationExecutor(connection).migrate([NOUVELLE])
