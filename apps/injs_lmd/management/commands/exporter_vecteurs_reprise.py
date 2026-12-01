"""Commande Django `exporter_vecteurs_reprise` — jeu de vecteurs pour le récepteur côté INJS."""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from apps.injs_lmd.services.vecteurs_reprise import SECRET_FICTIF_VECTEURS, construire_vecteurs


class Command(BaseCommand):
    help = "Écrit les vecteurs figés de la reprise Outbox (signés avec un secret fictif)."

    def add_arguments(self, parser):
        parser.add_argument("--sortie", default="", help="Chemin du fichier JSON (défaut : sortie standard).")
        parser.add_argument(
            "--recepteur",
            default="presences-qr",
            help="Nom du consommateur inscrit dans les vecteurs (défaut : presences-qr).",
        )

    def handle(self, *args, **options):
        document = {
            "avertissement": (
                "Secret fictif : ne jamais l'utiliser ailleurs. Ces vecteurs servent à vérifier "
                "qu'un récepteur recalcule la même signature et respecte les réponses attendues."
            ),
            "secret_fictif": SECRET_FICTIF_VECTEURS,
            "regle_signature": (
                "HMAC-SHA256(secret, json.dumps(corps, sort_keys=True, ensure_ascii=False)"
                '.encode("utf-8")) puis en-tête X-SYGET-Signature: sha256=<hex>'
            ),
            "consommateur": options["recepteur"],
            "vecteurs": construire_vecteurs(),
        }
        contenu = json.dumps(document, ensure_ascii=False, indent=2)
        if options["sortie"]:
            with open(options["sortie"], "w", encoding="utf-8") as fichier:
                fichier.write(contenu + "\n")
            self.stdout.write(
                self.style.SUCCESS(f"{len(document['vecteurs'])} vecteurs écrits dans {options['sortie']}.")
            )
            return
        self.stdout.write(contenu)
