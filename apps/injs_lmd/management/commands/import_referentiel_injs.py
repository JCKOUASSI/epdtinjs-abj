"""Commande Django `import_referentiel_injs` (idempotente)."""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from apps.injs_lmd.services.importer import importer_referentiel_officiel_injs


class Command(BaseCommand):
    help = "Importe de manière idempotente le référentiel académique officiel INJS (LMD + hors-LMD)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--json-path",
            type=str,
            default="",
            help="Chemin optionnel vers referentiel_offre_formation.json.",
        )
        parser.add_argument(
            "--annee",
            type=str,
            default="2026-2027",
            help="Code de l'année académique cible (défaut: 2026-2027).",
        )
        parser.add_argument(
            "--no-syget-modules",
            action="store_true",
            help="N'alimente pas automatiquement `referentiels.Module` à partir des ECUE.",
        )

    def handle(self, *args, **options):
        res = importer_referentiel_officiel_injs(
            json_path=options["json_path"] or None,
            annee_code=options["annee"],
            synchroniser_modules_syget=not options["no_syget_modules"],
        )
        self.stdout.write(self.style.SUCCESS("Référentiel officiel INJS importé avec succès :"))
        self.stdout.write(json.dumps(res.as_dict(), ensure_ascii=False, indent=2))
