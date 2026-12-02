"""Examiner localement une page derrière un curseur pull, sans effectuer de reprise."""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError
from django.db import connections

from apps.injs_lmd.models import SyncOutboxEvent

MIN_ID = -(2**63)
MAX_ID = 2**63 - 1
MAX_EXAMINES = 5000
MAX_AFFICHES = 100


class Command(BaseCommand):
    help = (
        "Examiner une page de l'Outbox jusqu'à un curseur pull explicite, sans écriture ni réseau. "
        "Ne prouve ni la réception distante ni la sûreté du curseur."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--database",
            required=True,
            choices=list(connections),
            help="Alias explicite ; vérifier la cible et disposer d'une autorisation de lecture.",
        )
        parser.add_argument(
            "--curseur-id",
            required=True,
            type=int,
            help="Curseur pull à examiner, entier de 0 à 9223372036854775807, inclus dans la recherche.",
        )
        parser.add_argument(
            "--apres-page-id",
            type=int,
            default=None,
            help="Lire la page strictement après cet ID ; sans cet argument, commencer au premier ID visible.",
        )
        parser.add_argument(
            "--max-examines",
            type=int,
            default=500,
            help="Nombre maximal de lignes examinées sur cette page, de 1 à 5000 (défaut : 500).",
        )
        parser.add_argument(
            "--max-affiches",
            type=int,
            default=0,
            help="Nombre maximal d'IDs non acquittés à afficher, de 0 à 100 (défaut : aucun).",
        )

    def handle(self, *args, **options):
        alias = options["database"]
        if not isinstance(alias, str) or alias not in connections:
            raise CommandError("--database doit désigner explicitement une base configurée.")
        curseur_id = options["curseur_id"]
        if type(curseur_id) is not int or not 0 <= curseur_id <= MAX_ID:
            raise CommandError("--curseur-id doit être un entier compris entre 0 et 9223372036854775807.")
        apres_page_id = options["apres_page_id"]
        if apres_page_id is not None and (type(apres_page_id) is not int or not MIN_ID <= apres_page_id <= curseur_id):
            raise CommandError("--apres-page-id doit être un entier signé sur 64 bits, inférieur ou égal au curseur.")
        maximum = options["max_examines"]
        if type(maximum) is not int or not 1 <= maximum <= MAX_EXAMINES:
            raise CommandError("--max-examines doit être un entier compris entre 1 et 5000.")
        max_affiches = options["max_affiches"]
        if type(max_affiches) is not int or not 0 <= max_affiches <= MAX_AFFICHES:
            raise CommandError("--max-affiches doit être un entier compris entre 0 et 100.")

        # Lire toutes les lignes de la page, pas seulement les non-acquittées :
        # la borne porte sur le nombre examiné, même si la page n'a aucun candidat.
        # Pas de jointure susceptible de masquer un registre manquant, et aucune
        # charge métier, clé, erreur, UUID ou information de transport sélectionnée.
        evenements = SyncOutboxEvent.objects.using(alias).filter(pk__lte=curseur_id)
        if apres_page_id is not None:
            evenements = evenements.filter(pk__gt=apres_page_id)
        lignes = list(evenements.order_by("pk").values("pk", "consomme_par_pull")[: maximum + 1])
        examinees = lignes[:maximum]
        non_acquittes = [ligne["pk"] for ligne in examinees if ligne["consomme_par_pull"] is False]
        acquittes = sum(ligne["consomme_par_pull"] is True for ligne in examinees)
        inconnus = len(examinees) - len(non_acquittes) - acquittes

        rapport = {
            "base": alias,
            "curseur_id": curseur_id,
            "apres_page_id": apres_page_id,
            "max_examines": maximum,
            "max_affiches": max_affiches,
            "evenements_examines": len(examinees),
            "non_acquittes_pull": len(non_acquittes),
            "acquittes_pull": acquittes,
            "etat_pull_inconnu": inconnus,
            "dernier_id_examine": examinees[-1]["pk"] if examinees else None,
            "autres_lignes_visibles": len(lignes) > maximum,
            "ids_non_acquittes_pull": non_acquittes[:max_affiches],
            "details_tronques": len(non_acquittes) > max_affiches,
            "lecture_non_instantanee": True,
            "exhaustivite_garantie": False,
            "curseur_sur": "INDETERMINE",
            "reprise_autorisee": False,
            "barriere_quarantaine": "NON_EVALUEE",
            "observabilite": {
                "transport_en_vol": "INCONNU",
                "reception_distante": "INCONNUE",
                "application_distante": "INCONNUE",
            },
        }
        # Une page est une seule lecture, mais les pages n'ont pas d'instantané
        # commun garanti. Même les IDs et les résultats de sortie sont sensibles.
        self.stdout.write(json.dumps(rapport, ensure_ascii=False))
        if non_acquittes or inconnus:
            raise CommandError(
                "Au moins un état pull non acquitté ou indéterminé nécessite examen ; aucune reprise n'est autorisée."
            )
