"""Commande Django `mesurer_charge_outbox` — essai de charge de la reprise Outbox (A3).

Elle mesure des **durées et un nombre de requêtes** sur un volume donné. Les durées dépendent de
la machine et ne constituent pas une capacité garantie ; les compteurs de requêtes, eux, sont
reproductibles et attrapent la cause réelle des lenteurs (une requête par événement).
"""

from __future__ import annotations

import datetime
import statistics
import time

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.injs_lmd.models import (
    OutboxConsommateur,
    OutboxLivraison,
    SeancePublicationRegistry,
    SyncOutboxEvent,
)
from apps.injs_lmd.services import reprise_outbox

CONSOMMATEUR = "mesure-charge"


class Command(BaseCommand):
    help = "Mesure le coût (durées + requêtes SQL) du pull de reprise à un volume donné."

    def add_arguments(self, parser):
        parser.add_argument("--evenements", type=int, default=5000, help="Nombre d'événements (défaut : 5000).")
        parser.add_argument("--limite", type=int, default=100, help="Taille de page mesurée (défaut : 100).")
        parser.add_argument("--pulls", type=int, default=5, help="Nombre de pages successives mesurées (défaut : 5).")
        parser.add_argument("--json", action="store_true", help="Sortie JSON.")

    def handle(self, *args, **options):
        if connection.vendor != "sqlite":
            # Sur stderr : la sortie standard doit rester un JSON exploitable avec --json.
            self.stderr.write(self.style.WARNING("Mesure sur base non SQLite : durées non comparables à la CI."))
        nombre = max(1, int(options["evenements"]))
        limite = max(1, int(options["limite"]))
        consommateur = self._amorcer(nombre)

        resultats: list[dict] = []
        activation = getattr(settings, reprise_outbox.REGLAGE_ACTIVATION, False)
        settings.INTEROP_REPRISE_OUTBOX_ACTIVE = True
        try:
            resultats.append(self._mesurer("premier_pull_creation_du_journal", consommateur, limite))
            for index in range(2, max(2, options["pulls"]) + 1):
                # Expiration artificielle des baux : on mesure la sélection, pas l'attente.
                OutboxLivraison.objects.filter(consommateur=consommateur, etat=OutboxLivraison.Etat.LIVRE).update(
                    bail_jusqua=datetime.datetime.now(tz=datetime.UTC) - datetime.timedelta(seconds=1)
                )
                resultats.append(self._mesurer(f"pull_{index}", consommateur, limite))
            resultats.append(self._mesurer_accuse(consommateur))
        finally:
            settings.INTEROP_REPRISE_OUTBOX_ACTIVE = activation

        if options["json"]:
            import json

            self.stdout.write(
                json.dumps({"evenements": nombre, "limite": limite, "mesures": resultats}, ensure_ascii=False)
            )
            return
        self.stdout.write(f"Volume : {nombre} événements — page de {limite}")
        for mesure in resultats:
            self.stdout.write(
                f"  {mesure['etape']:<32} {mesure['duree_ms']:>8.1f} ms  "
                f"{mesure['requetes']:>4} requêtes  {mesure['elements']:>4} éléments"
            )
        self.stdout.write(
            self.style.WARNING(
                "Durées indicatives pour cette machine ; elles ne constituent pas une capacité garantie."
            )
        )

    def _amorcer(self, nombre: int) -> OutboxConsommateur:
        from apps.formations.repositories import FormationModuleRepository, FormationRepository
        from apps.formations.services import FormationService
        from apps.parametrage.models import Vague
        from apps.referentiels.models import TypeFormation

        # L'ordre compte : les livraisons protègent les événements (FK `PROTECT`).
        OutboxLivraison.objects.filter(consommateur__nom=CONSOMMATEUR).delete()
        SyncOutboxEvent.objects.filter(idempotency_key__startswith="charge-").delete()
        OutboxConsommateur.objects.update_or_create(nom=CONSOMMATEUR, defaults={"actif": True})

        type_formation, _ = TypeFormation.objects.get_or_create(code="CHG", defaults={"libelle": "Charge"})
        vague, _ = Vague.objects.get_or_create(libelle="Vague charge")
        aujourdhui = datetime.date.today()
        formation = FormationService(FormationRepository(), FormationModuleRepository()).creer(
            type_formation_id=type_formation.pk,
            intitule="Formation de mesure de charge",
            vague=vague.libelle,
            date_debut=aujourdhui,
            date_fin=aujourdhui + datetime.timedelta(days=30),
        )
        registre = SeancePublicationRegistry.objects.create(formation=formation, statut="PUBLIEE")
        SyncOutboxEvent.objects.bulk_create(
            [
                SyncOutboxEvent(
                    idempotency_key=f"charge-{index}",
                    registre=registre,
                    event_type=SyncOutboxEvent.EventType.SEANCE_PUBLIEE,
                    payload={"index": index},
                )
                for index in range(nombre)
            ],
            batch_size=500,
        )
        return OutboxConsommateur.objects.get(nom=CONSOMMATEUR)

    def _mesurer(self, etape: str, consommateur: OutboxConsommateur, limite: int) -> dict:
        with CaptureQueriesContext(connection) as requetes:
            debut = time.perf_counter()
            remises = reprise_outbox.revendiquer(consommateur, limite=limite)
            duree = (time.perf_counter() - debut) * 1000
        return {"etape": etape, "duree_ms": round(duree, 1), "requetes": len(requetes), "elements": len(remises)}

    def _mesurer_accuse(self, consommateur: OutboxConsommateur) -> dict:
        livraison = (
            OutboxLivraison.objects.filter(consommateur=consommateur, etat=OutboxLivraison.Etat.LIVRE)
            .select_related("evenement")
            .first()
        )
        if livraison is None:
            return {"etape": "accuse", "duree_ms": 0.0, "requetes": 0, "elements": 0}
        with CaptureQueriesContext(connection) as requetes:
            debut = time.perf_counter()
            reprise_outbox.accuser(
                consommateur,
                livraison.evenement,
                etat=OutboxLivraison.Etat.APPLIQUE,
                generation=livraison.bail_generation,
            )
            duree = (time.perf_counter() - debut) * 1000
        return {"etape": "accuse", "duree_ms": round(duree, 1), "requetes": len(requetes), "elements": 1}
