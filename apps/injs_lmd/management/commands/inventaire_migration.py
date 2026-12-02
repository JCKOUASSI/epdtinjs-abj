"""Inventaire avant migration : lecture seule, sans écriture ni inférence sur la cible.

La commande ne modifie rien, n'ouvre aucune connexion réseau et n'écrit aucun fichier.
Elle rassemble ce qu'un responsable doit connaître avant d'appliquer les migrations du
socle : migrations en attente, volumétrie des tables concernées et valeurs qui rendraient
un retour arrière impossible (`injs_lmd.0009` rétrécit un nom de 301 à 160 caractères).

Un inventaire n'est ni une sauvegarde ni une preuve d'intégrité.
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connections
from django.db.migrations.executor import MigrationExecutor
from django.db.models import Count, Max
from django.db.models.functions import Length

LONGUEUR_NOM_SNAPSHOT_APRES_RETOUR_ARRIERE = 160


class Command(BaseCommand):
    help = (
        "Inventorier, en lecture seule, l'état utile avant migration : migrations en attente, "
        "volumétrie et valeurs qui empêcheraient le retour arrière de injs_lmd.0009. "
        "Ne remplace ni une sauvegarde ni une vérification d'intégrité."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--database",
            required=True,
            choices=list(connections),
            help="Alias de base à inventorier explicitement ; vérifier la cible avant exécution.",
        )
        parser.add_argument(
            "--json",
            action="store_true",
            help="Afficher l'inventaire en JSON plutôt qu'en texte lisible.",
        )
        parser.add_argument(
            "--strict",
            action="store_true",
            help="Échouer si un retour arrière de injs_lmd.0009 serait impossible.",
        )

    def handle(self, *args, **options):
        alias = options["database"]
        if not isinstance(alias, str) or alias not in connections:
            raise CommandError("--database doit désigner explicitement une base configurée.")
        connection = connections[alias]

        inventaire = {
            "base": {
                "alias": alias,
                "moteur": connection.vendor,
                "version": self._version_moteur(connection),
            },
            "migrations_en_attente": self._migrations_en_attente(connection),
            "volumetrie": self._volumetrie(alias),
            "nom_snapshot": self._nom_snapshot(alias),
        }
        nom_snapshot = inventaire["nom_snapshot"]
        inventaire["verdict"] = {
            "retour_arriere_0009_possible": nom_snapshot["retour_arriere_possible"],
            "migrations_a_appliquer": len(inventaire["migrations_en_attente"]),
            "reserve": (
                "Résultat local : ni sauvegarde, ni intégrité, ni concurrence applicative vérifiées. "
                "Aucune valeur n'est corrigée automatiquement."
            ),
        }

        if options["json"]:
            self.stdout.write(json.dumps(inventaire, indent=2, ensure_ascii=False))
        else:
            self._afficher(inventaire)

        if options["strict"] and not nom_snapshot["retour_arriere_possible"]:
            raise CommandError(
                "Retour arrière de injs_lmd.0009 impossible : "
                f"{nom_snapshot['valeurs_trop_longues']} valeur(s) dépassent "
                f"{LONGUEUR_NOM_SNAPSHOT_APRES_RETOUR_ARRIERE} caractères. "
                "Décider de leur sort avant toute migration."
            )

    @staticmethod
    def _version_moteur(connection) -> str:
        """Version du moteur, sans exposer ni chaîne de connexion ni identifiants."""
        try:
            return str(connection.Database.version)
        except Exception:  # noqa: BLE001 - l'inventaire ne doit jamais échouer pour cela
            return "inconnue"

    @staticmethod
    def _migrations_en_attente(connection) -> list[str]:
        """Liste les migrations non appliquées, sans les exécuter."""
        executor = MigrationExecutor(connection)
        plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
        return [f"{migration.app_label}.{migration.name}" for migration, _backwards in plan]

    def _volumetrie(self, alias: str) -> dict:
        """Compte les lignes des tables concernées, sans charger leurs contenus."""
        from apps.formations.models import Formation
        from apps.groupes.models import Groupe
        from apps.injs_lmd.models import (
            BailOutboxPrototype,
            ConsommateurOutboxPrototype,
            ReceptionOutboxPrototype,
            SeancePublicationRegistry,
            SyncOutboxEvent,
        )
        from apps.seances.models import Seance

        modeles = {
            "formations": Formation,
            "groupes": Groupe,
            "seances": Seance,
            "registres_publication": SeancePublicationRegistry,
            "evenements_outbox": SyncOutboxEvent,
            "prototype_consommateurs": ConsommateurOutboxPrototype,
            "prototype_receptions": ReceptionOutboxPrototype,
            "prototype_baux": BailOutboxPrototype,
        }
        volumetrie: dict[str, object] = {}
        for cle, modele in modeles.items():
            try:
                volumetrie[cle] = modele.objects.using(alias).aggregate(total=Count("pk"))["total"]
            except DatabaseError as exc:  # table absente = migration non appliquée
                volumetrie[cle] = {"indisponible": type(exc).__name__}
        return volumetrie

    @staticmethod
    def _nom_snapshot(alias: str) -> dict:
        """Mesure la contrainte de longueur du nom de snapshot du registre."""
        from apps.injs_lmd.models import SeancePublicationRegistry

        registres = SeancePublicationRegistry.objects.using(alias)
        try:
            longueur_max = registres.aggregate(maxi=Max(Length("snapshot_formateur_nom")))["maxi"] or 0
            trop_longues = (
                registres.annotate(longueur=Length("snapshot_formateur_nom"))
                .filter(longueur__gt=LONGUEUR_NOM_SNAPSHOT_APRES_RETOUR_ARRIERE)
                .count()
            )
        except DatabaseError as exc:  # table absente ou colonne non migrée
            return {
                "disponible": False,
                "erreur": type(exc).__name__,
                "retour_arriere_possible": True,
                "commentaire": "Table ou colonne absente : aucun retour arrière à préparer.",
            }
        return {
            "disponible": True,
            "longueur_max": longueur_max,
            "valeurs_trop_longues": trop_longues,
            "limite_apres_retour_arriere": LONGUEUR_NOM_SNAPSHOT_APRES_RETOUR_ARRIERE,
            "retour_arriere_possible": trop_longues == 0,
        }

    def _afficher(self, inventaire: dict) -> None:
        base = inventaire["base"]
        self.stdout.write(f"Base : {base['alias']} ({base['moteur']} {base['version']})")
        en_attente = inventaire["migrations_en_attente"]
        self.stdout.write(f"Migrations en attente : {len(en_attente)}")
        for nom in en_attente:
            self.stdout.write(f"  - {nom}")
        self.stdout.write("Volumétrie :")
        for cle, valeur in inventaire["volumetrie"].items():
            self.stdout.write(f"  - {cle} : {valeur}")
        snapshot = inventaire["nom_snapshot"]
        if snapshot["disponible"]:
            self.stdout.write(
                "Nom de snapshot : "
                f"max {snapshot['longueur_max']} caractère(s), "
                f"{snapshot['valeurs_trop_longues']} valeur(s) au-delà de "
                f"{snapshot['limite_apres_retour_arriere']}."
            )
        else:
            self.stdout.write(f"Nom de snapshot : indisponible ({snapshot['erreur']}).")
        verdict = inventaire["verdict"]
        etat = "possible" if verdict["retour_arriere_0009_possible"] else "IMPOSSIBLE"
        self.stdout.write(f"Retour arrière de injs_lmd.0009 : {etat}.")
        self.stdout.write(f"Réserve : {verdict['reserve']}")
