"""Commande Django `repeter_restauration_reprise` — exercice de restauration (condition C5).

Elle **exige une base SQLite fichier jetable** : une base en mémoire ne peut pas être restaurée,
et prétendre le contraire serait la pire des répétitions. Le déroulé est : amorçage d'un journal
de reprise, sauvegarde du fichier, divergence volontaire, restauration, puis vérification que les
états reviennent et que les baux expirés redeviennent revendicables.
"""

from __future__ import annotations

import datetime
import shutil
import sqlite3

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, connections

from apps.injs_lmd.models import (
    OutboxConsommateur,
    OutboxLivraison,
    SeancePublicationRegistry,
    SyncOutboxEvent,
)
from apps.injs_lmd.services import reprise_outbox

CONSOMMATEUR = "repetition-restauration"


class Command(BaseCommand):
    help = "Répète une sauvegarde/restauration SQLite et vérifie le journal de reprise (base jetable)."

    def add_arguments(self, parser):
        parser.add_argument("--sauvegarde", default="", help="Chemin de la sauvegarde (défaut : <base>.sauvegarde).")

    def handle(self, *args, **options):
        if connection.vendor != "sqlite":
            raise CommandError("Répétition disponible uniquement sur SQLite.")
        chemin = str(connection.settings_dict["NAME"])
        if not chemin or chemin == ":memory:" or chemin.startswith("file:"):
            raise CommandError(
                "La base courante n'est pas un fichier : une restauration n'aurait aucun sens. "
                "Définir DJANGO_SQLITE_PATH vers une base jetable."
            )

        sauvegarde = options["sauvegarde"] or f"{chemin}.sauvegarde"
        instant = datetime.datetime.now(tz=datetime.UTC)

        # L'exercice a besoin de remises réelles : l'activation est faite ici, explicitement,
        # et retirée à la fin pour ne laisser aucun état inattendu derrière soi.
        activation_precedente = getattr(settings, reprise_outbox.REGLAGE_ACTIVATION, False)
        settings.INTEROP_REPRISE_OUTBOX_ACTIVE = True
        try:
            self._derouler(chemin, sauvegarde, instant)
        finally:
            settings.INTEROP_REPRISE_OUTBOX_ACTIVE = activation_precedente

    def _derouler(self, chemin: str, sauvegarde: str, instant: datetime.datetime) -> None:

        # 1. Amorçage : trois événements, deux remises, dont une acquittée.
        self._amorcer(instant)
        consommateur = OutboxConsommateur.objects.get(nom=CONSOMMATEUR)
        evenements = list(SyncOutboxEvent.objects.filter(idempotency_key__startswith="repetition-"))
        applique, rejouable = evenements[0], evenements[1]
        reprise_outbox.accuser(
            consommateur, applique, etat=OutboxLivraison.Etat.APPLIQUE, generation=1, maintenant=instant
        )
        OutboxLivraison.objects.filter(consommateur=consommateur, evenement=rejouable).update(
            bail_jusqua=instant - datetime.timedelta(minutes=5)
        )
        etats_avant = self._etats(consommateur)
        self.stdout.write(f"États avant sauvegarde : {etats_avant}")

        # 2. Sauvegarde réelle du fichier, avec contrôle d'intégrité.
        with sqlite3.connect(chemin) as source, sqlite3.connect(sauvegarde) as cible:
            source.backup(cible)
        self._attendre_integrite(sauvegarde, "sauvegarde")

        # 3. Divergence volontaire : c'est ce que la restauration doit annuler.
        OutboxLivraison.objects.all().delete()
        SyncOutboxEvent.objects.filter(pk=applique.pk).delete()
        self.stdout.write(f"États après divergence : {self._etats(consommateur)}")

        # 4. Restauration.
        connections.close_all()
        shutil.copyfile(sauvegarde, chemin)
        for suffixe in ("-wal", "-shm", "-journal"):
            reste = f"{chemin}{suffixe}"
            try:
                shutil.os.remove(reste)
            except FileNotFoundError:
                continue
        self._attendre_integrite(chemin, "base restaurée")

        # 5. Vérifications.
        etats_apres = self._etats(consommateur)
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
                f"Restauration vérifiée : {etats_apres}, bail expiré revendicable en génération 2, "
                f"couple APPLIQUE toujours exclu. Sauvegarde conservée : {sauvegarde}"
            )
        )

    def _amorcer(self, instant: datetime.datetime) -> None:
        from apps.formations.repositories import FormationModuleRepository, FormationRepository
        from apps.formations.services import FormationService
        from apps.parametrage.models import Vague
        from apps.referentiels.models import TypeFormation

        OutboxConsommateur.objects.update_or_create(nom=CONSOMMATEUR, defaults={"actif": True})
        SyncOutboxEvent.objects.filter(idempotency_key__startswith="repetition-").delete()
        if SyncOutboxEvent.objects.filter(idempotency_key__startswith="repetition-").exists():
            return

        type_formation, _ = TypeFormation.objects.get_or_create(code="REP", defaults={"libelle": "Répétition"})
        vague, _ = Vague.objects.get_or_create(libelle="Vague répétition")
        formation = FormationService(FormationRepository(), FormationModuleRepository()).creer(
            type_formation_id=type_formation.pk,
            intitule="Formation de répétition",
            vague=vague.libelle,
            date_debut=instant.date(),
            date_fin=instant.date() + datetime.timedelta(days=30),
        )
        registre = SeancePublicationRegistry.objects.create(formation=formation, statut="PUBLIEE")
        for index in range(3):
            SyncOutboxEvent.objects.create(
                idempotency_key=f"repetition-{index}",
                registre=registre,
                event_type=SyncOutboxEvent.EventType.SEANCE_PUBLIEE,
                payload={"idempotency_key": f"repetition-{index}"},
            )
        consommateur = OutboxConsommateur.objects.get(nom=CONSOMMATEUR)
        reprise_outbox.revendiquer(consommateur, limite=2, maintenant=instant)

    def _etats(self, consommateur) -> dict[str, int]:
        return {
            etat: OutboxLivraison.objects.filter(consommateur=consommateur, etat=etat).count()
            for etat in (OutboxLivraison.Etat.A_LIVRER, OutboxLivraison.Etat.LIVRE, OutboxLivraison.Etat.APPLIQUE)
        }

    def _attendre_integrite(self, chemin: str, libelle: str) -> None:
        with sqlite3.connect(chemin) as base:
            resultat = base.execute("PRAGMA integrity_check").fetchone()[0]
        if resultat != "ok":
            raise CommandError(f"Intégrité {libelle} en échec : {resultat}.")
