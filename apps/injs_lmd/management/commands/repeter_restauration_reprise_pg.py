"""Répétition de sauvegarde/restauration de la reprise Outbox sur PostgreSQL.

La commande SQLite copie un fichier : c'est une sauvegarde physique. Sur PostgreSQL, l'exercice
équivalent accessible sans binaire externe est une **sauvegarde logique** (`dumpdata`) suivie
d'une **restauration logique** (`loaddata`) après remise à zéro des seules tables de reprise.

L'exercice est volontairement limité aux tables de reprise : il vérifie ce que la restauration
doit garantir (états, baux, quarantaines), pas l'intégralité du schéma métier.
"""

from __future__ import annotations

import datetime
import os
import tempfile

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, connections

from apps.injs_lmd.models import OutboxAnomalie, OutboxConsommateur, OutboxLivraison, SyncOutboxEvent
from apps.injs_lmd.services import reprise_outbox

from .repeter_restauration_reprise import CONSOMMATEUR
from .repeter_restauration_reprise import Command as CommandSQLite

ETIQUETTES = [
    OutboxConsommateur._meta.label_lower,
    SyncOutboxEvent._meta.label_lower,
    OutboxLivraison._meta.label_lower,
    OutboxAnomalie._meta.label_lower,
]


class Command(BaseCommand):
    help = "Répète une sauvegarde/restauration logique de la reprise Outbox et vérifie le journal (PostgreSQL)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--sauvegarde",
            default="",
            help="Fichier JSON de sauvegarde (défaut : fichier temporaire, effacé en fin d'exercice).",
        )

    def handle(self, *args, **options):
        if connection.vendor != "postgresql":
            raise CommandError(
                "Cette répétition est réservée à PostgreSQL ; sur SQLite, utiliser "
                "repeter_restauration_reprise (sauvegarde physique du fichier)."
            )

        sauvegarde = options["sauvegarde"] or os.path.join(
            tempfile.mkdtemp(prefix="syget-restauration-pg-"), "reprise.json"
        )
        instant = datetime.datetime.now(tz=datetime.UTC)

        from django.conf import settings

        activation_precedente = getattr(settings, reprise_outbox.REGLAGE_ACTIVATION, False)
        settings.INTEROP_REPRISE_OUTBOX_ACTIVE = True
        try:
            self._derouler(sauvegarde, instant)
        finally:
            settings.INTEROP_REPRISE_OUTBOX_ACTIVE = activation_precedente

    def _derouler(self, sauvegarde: str, instant: datetime.datetime) -> None:
        amorcage = CommandSQLite()
        amorcage.stdout = self.stdout
        amorcage.style = self.style

        # 1. Amorçage identique à l'exercice SQLite : mêmes états de départ, donc comparables.
        amorcage._amorcer(instant)
        consommateur = OutboxConsommateur.objects.get(nom=CONSOMMATEUR)
        evenements = list(SyncOutboxEvent.objects.filter(idempotency_key__startswith="repetition-"))
        applique, rejouable = evenements[0], evenements[1]
        reprise_outbox.accuser(
            consommateur, applique, etat=OutboxLivraison.Etat.APPLIQUE, generation=1, maintenant=instant
        )
        OutboxLivraison.objects.filter(consommateur=consommateur, evenement=rejouable).update(
            bail_jusqua=instant - datetime.timedelta(minutes=5)
        )
        etats_avant = amorcage._etats(consommateur)
        self.stdout.write(f"États avant sauvegarde : {etats_avant}")

        # 2. Sauvegarde logique réelle (JSON), limitée aux tables de reprise.
        with open(sauvegarde, "w", encoding="utf-8") as flux:
            call_command("dumpdata", *ETIQUETTES, stdout=flux, indent=None)
        taille = os.path.getsize(sauvegarde)
        if taille == 0:
            raise CommandError("Sauvegarde vide : la restauration ne prouverait rien.")
        self.stdout.write(f"Sauvegarde logique : {sauvegarde} ({taille} octets)")

        # 3. Divergence volontaire : c'est ce que la restauration doit annuler.
        OutboxLivraison.objects.all().delete()
        SyncOutboxEvent.objects.filter(pk=applique.pk).delete()
        self.stdout.write(f"États après divergence : {amorcage._etats(consommateur)}")

        # 4. Restauration logique : vider les tables de reprise puis recharger la sauvegarde.
        connections.close_all()
        with connection.cursor() as curseur:
            curseur.execute(
                "TRUNCATE TABLE injs_lmd_outboxanomalie, injs_lmd_outboxlivraison, "
                "injs_lmd_syncoutboxevent, injs_lmd_outboxconsommateur RESTART IDENTITY CASCADE"
            )
        call_command("loaddata", sauvegarde, verbosity=0)

        # 5. Vérifications : mêmes garanties que l'exercice SQLite, aucune de moins.
        etats_apres = amorcage._etats(consommateur)
        if etats_apres != etats_avant:
            raise CommandError(f"Restauration incohérente : {etats_apres} ≠ {etats_avant}.")
        remises = reprise_outbox.revendiquer(consommateur, maintenant=instant + datetime.timedelta(minutes=10))
        generation = {remise.evenement.pk: remise.generation for remise in remises}
        if generation.get(rejouable.pk) != 2:
            raise CommandError("Un bail expiré n'est pas redevenu revendicable après restauration.")
        if applique.pk in generation:
            raise CommandError("Un couple APPLIQUE a été remis après restauration.")
        self.stdout.write(
            self.style.SUCCESS(
                f"Restauration PostgreSQL vérifiée : {etats_apres}, bail expiré revendicable en "
                f"génération 2, couple APPLIQUE toujours exclu."
            )
        )
