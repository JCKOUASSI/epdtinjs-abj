"""Inventaire local de l'Outbox : lecture seule, sans inférence sur le destinataire."""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError
from django.db import connections
from django.db.models import Count, Q

from apps.injs_lmd.models import SyncOutboxEvent


class Command(BaseCommand):
    help = (
        "Compter les états locaux de l'Outbox sans réseau ni modification. "
        "Ne détermine ni les échanges en vol ni la réception distante."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--database",
            required=True,
            choices=list(connections),
            help="Alias de base à inventorier explicitement ; vérifier la cible et les autorisations avant exécution.",
        )
        parser.add_argument(
            "--max-affiches",
            type=int,
            default=0,
            help="Nombre maximal d'événements détaillés, entre 0 et 500 (défaut : aucun).",
        )

    def handle(self, *args, **options):
        maximum = options["max_affiches"]
        if type(maximum) is not int or not 0 <= maximum <= 500:
            raise CommandError("--max-affiches doit être un entier compris entre 0 et 500.")
        alias = options["database"]
        if not isinstance(alias, str) or alias not in connections:
            raise CommandError("--database doit désigner explicitement une base configurée.")
        evenements = SyncOutboxEvent.objects.using(alias)
        statuts = SyncOutboxEvent.DeliveryStatus
        comptes = evenements.aggregate(
            evenements=Count("pk"),
            pending=Count("pk", filter=Q(statut_livraison=statuts.PENDING)),
            failed=Count("pk", filter=Q(statut_livraison=statuts.FAILED)),
            delivered=Count("pk", filter=Q(statut_livraison=statuts.DELIVERED)),
            statut_autre=Count("pk", filter=~Q(statut_livraison__in=statuts.values)),
            pull_acquittes=Count("pk", filter=Q(consomme_par_pull=True)),
            pull_non_acquittes=Count("pk", filter=Q(consomme_par_pull=False)),
            delivered_non_acquittes_pull=Count(
                "pk", filter=Q(statut_livraison=statuts.DELIVERED, consomme_par_pull=False)
            ),
            acquittes_pull_hors_delivered=Count(
                "pk", filter=Q(consomme_par_pull=True) & ~Q(statut_livraison=statuts.DELIVERED)
            ),
            evenements_avec_tentatives=Count("pk", filter=Q(tentatives__gt=0)),
            pending_avec_tentatives=Count("pk", filter=Q(statut_livraison=statuts.PENDING, tentatives__gt=0)),
            tentatives_au_plafond_ou_plus=Count("pk", filter=Q(tentatives__gte=32767)),
        )
        if maximum:
            # Ne pas charger les payloads, les erreurs ni les clés : même en cas
            # d'état inattendu, l'échantillon ne doit pas exposer leur contenu.
            lignes = list(
                evenements.order_by("pk").values(
                    "pk",
                    "event_uuid",
                    "registre__seance_uuid",
                    "event_type",
                    "seance_version",
                    "statut_livraison",
                    "tentatives",
                    "consomme_par_pull",
                )[: maximum + 1]
            )
            tronques = len(lignes) > maximum
            details = [
                {
                    "id": ligne["pk"],
                    "event_uuid": str(ligne["event_uuid"]),
                    "seance_uuid": str(ligne["registre__seance_uuid"]),
                    "event_type": (
                        ligne["event_type"] if ligne["event_type"] in SyncOutboxEvent.EventType.values else "INCONNU"
                    ),
                    "seance_version": ligne["seance_version"],
                    "statut_livraison": (
                        ligne["statut_livraison"] if ligne["statut_livraison"] in statuts.values else "INCONNU"
                    ),
                    "tentatives": ligne["tentatives"],
                    "consomme_par_pull": ligne["consomme_par_pull"],
                }
                for ligne in lignes[:maximum]
            ]
        else:
            details = []
            tronques = evenements.exists()
        rapport = {
            "base": alias,
            "lecture_non_instantanee": True,
            "barriere_quarantaine": "NON_EVALUEE",
            "observabilite": {
                "transport_en_vol": "INCONNU",
                "reception_distante": "INCONNUE",
                "application_distante": "INCONNUE",
            },
            "comptes": comptes,
            "details_tronques": tronques,
            "details": details,
        }
        # Les agrégats et l'échantillon sont deux lectures distinctes : ils
        # peuvent différer si des écritures ont lieu pendant l'inventaire.
        self.stdout.write(json.dumps(rapport, ensure_ascii=False))
