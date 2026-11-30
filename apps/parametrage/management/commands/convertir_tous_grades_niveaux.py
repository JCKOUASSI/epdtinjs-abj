"""Inventorier, puis convertir ou restaurer une association générique à la fois."""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connections

from apps.parametrage.conversion_niveaux import (
    ConversionRefusee,
    analyser_association,
    appliquer_conversion,
    restaurer_conversion,
)
from apps.parametrage.models import ModuleTypeFormation


class Command(BaseCommand):
    help = (
        "Analyse les règles historiques sans écriture par défaut. Conversion unitaire ou restauration "
        "uniquement après validation, sauvegarde complète et suspension des écritures."
    )

    def add_arguments(self, parser):
        parser.add_argument("--database", required=True, choices=list(connections), help="Alias de base explicite.")
        parser.add_argument("--association", type=int, help="ID de l'association historique à analyser ou convertir.")
        parser.add_argument("--apres-id", type=int, default=0, help="Inventaire : ne lister que les ID supérieurs.")
        parser.add_argument("--max-affiches", type=int, default=20, help="Inventaire : 0 à 100 plans, défaut 20.")
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--appliquer", action="store_true", help="Convertir l'association indiquée après validation.")
        mode.add_argument("--restaurer", metavar="ARCHIVE", help="Restaurer la règle depuis une archive vérifiée.")
        parser.add_argument("--empreinte", help="SHA-256 du plan pour convertir, ou de l'archive pour restaurer.")
        parser.add_argument("--archive", help="Conversion : chemin d'une archive nouvelle qui ne sera pas écrasée.")
        parser.add_argument(
            "--confirmer-impact",
            action="store_true",
            help="Confirmer explicitement que les règles métier peuvent changer et que les écritures sont suspendues.",
        )

    def handle(self, *args, **options):
        alias = options.get("database")
        association_id = options.get("association")
        apres_id = options.get("apres_id", 0)
        maximum = options.get("max_affiches", 20)
        appliquer = options.get("appliquer", False)
        restaurer = options.get("restaurer")
        empreinte = options.get("empreinte")
        archive = options.get("archive")
        confirmer = options.get("confirmer_impact", False)
        if not isinstance(alias, str) or alias not in connections:
            raise CommandError("--database doit désigner explicitement une base configurée.")
        if association_id is not None and (type(association_id) is not int or association_id < 1):
            raise CommandError("--association doit être un entier positif.")
        if type(apres_id) is not int or apres_id < 0 or type(maximum) is not int or not 0 <= maximum <= 100:
            raise CommandError("--apres-id doit être positif ou nul et --max-affiches compris entre 0 et 100.")
        if appliquer and restaurer:
            raise CommandError("Choisissez une conversion ou une restauration, pas les deux.")
        if restaurer and (association_id is not None or archive or apres_id):
            raise CommandError("La restauration ne prend ni --association, ni --archive, ni --apres-id.")
        if appliquer and (association_id is None or not empreinte or not archive or not confirmer or apres_id):
            raise CommandError(
                "Pour convertir : --association, --empreinte, --archive et --confirmer-impact sont obligatoires."
            )
        if restaurer and (not empreinte or not confirmer):
            raise CommandError("Pour restaurer : --empreinte et --confirmer-impact sont obligatoires.")
        if not appliquer and not restaurer and (empreinte or archive or confirmer):
            raise CommandError("L'analyse seule ne prend ni empreinte, ni archive, ni confirmation.")
        if association_id is not None and apres_id:
            raise CommandError("--apres-id est réservé à l'inventaire sans --association.")

        try:
            if appliquer:
                resultat = appliquer_conversion(association_id, alias=alias, empreinte=empreinte, archive=archive)
            elif restaurer:
                resultat = restaurer_conversion(alias=alias, archive=restaurer, empreinte=empreinte)
            elif association_id is not None:
                resultat = {"mode": "analyse_sans_ecriture", "plan": analyser_association(association_id, alias=alias)}
            else:
                candidates = (
                    ModuleTypeFormation.objects.using(alias).filter(grade_cible="", pk__gt=apres_id).order_by("pk")
                )
                total_restant = candidates.count()
                ids = list(candidates.values_list("pk", flat=True)[: maximum + 1])
                affiches = ids[:maximum]
                resultat = {
                    "mode": "inventaire_sans_ecriture",
                    "base": alias,
                    "apres_id": apres_id,
                    "candidats_restants": total_restant,
                    "details_tronques": len(ids) > maximum,
                    "dernier_id_affiche": affiches[-1] if affiches else None,
                    "lecture_non_instantanee": True,
                    "impact_metier_exhaustif": False,
                    "plans": [analyser_association(pk, alias=alias) for pk in affiches],
                }
        except ConversionRefusee as exc:
            raise CommandError(str(exc)) from exc
        except DatabaseError as exc:
            raise CommandError(
                "Échec de base : vérifiez la transaction et l'état réel ; une archive peut exister sans commit."
            ) from exc
        self.stdout.write(json.dumps(resultat, ensure_ascii=False, sort_keys=True))
