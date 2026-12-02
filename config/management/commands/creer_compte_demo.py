"""Commande de gestion : creer_compte_demo.

Crée ou réinitialise **un compte de démonstration** destiné aux environnements de recette et
d'aperçu. Elle existe pour répondre à un besoin concret : sans compte connu, une pile de
recette fraîchement montée est inutilisable — l'écran de connexion refuse tout identifiant.

Garde-fous (testés) :
- refus absolu si `IS_PRODUCTION` est vrai : cette commande ne doit jamais créer de compte
  privilégié sur la production ;
- refus sans `--je-confirme-recette`, pour éviter un lancement accidentel ;
- mot de passe lu dans `DEMO_MOT_DE_PASSE` de préférence (jamais exposé dans la ligne de
  commande, donc jamais visible dans `ps`), longueur minimale contrôlée ;
- le mot de passe n'est **jamais** écrit sur la sortie standard ni dans les journaux.
"""

from __future__ import annotations

import os

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

LONGUEUR_MINIMALE = 10
VARIABLE_MOT_DE_PASSE = "DEMO_MOT_DE_PASSE"


class Command(BaseCommand):
    help = "Crée ou réinitialise un compte de démonstration (recette/aperçu uniquement)."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--identifiant", default="admin", help="Identifiant à créer (défaut : admin)")
        parser.add_argument(
            "--mot-de-passe",
            default=None,
            help=f"Mot de passe ; préférer la variable d'environnement {VARIABLE_MOT_DE_PASSE}",
        )
        parser.add_argument(
            "--je-confirme-recette",
            action="store_true",
            help="Confirme l'exécution hors production (obligatoire)",
        )

    def handle(self, *args, **options) -> None:
        if getattr(settings, "IS_PRODUCTION", False):
            raise CommandError("Refusé : cette commande est interdite en production.")

        if not options["je_confirme_recette"]:
            raise CommandError(
                "Refusé : cette commande crée un compte administrateur de démonstration. "
                "Relancer avec --je-confirme-recette sur un environnement de recette."
            )

        mot_de_passe = options["mot_de_passe"] or os.environ.get(VARIABLE_MOT_DE_PASSE, "")
        if len(mot_de_passe) < LONGUEUR_MINIMALE:
            raise CommandError(
                f"Mot de passe absent ou trop court (minimum {LONGUEUR_MINIMALE} caractères). "
                f"Fournir {VARIABLE_MOT_DE_PASSE} ou --mot-de-passe."
            )

        identifiant = (options["identifiant"] or "").strip()
        if not identifiant:
            raise CommandError("Identifiant vide.")

        utilisateur, cree = get_user_model().objects.get_or_create(username=identifiant)
        utilisateur.set_password(mot_de_passe)
        utilisateur.is_active = True
        utilisateur.is_staff = True
        utilisateur.is_superuser = True
        utilisateur.save()

        if cree:
            self.stdout.write(self.style.SUCCESS(f"Compte de démonstration créé : {identifiant}"))
        else:
            self.stdout.write(self.style.SUCCESS(f"Compte de démonstration réinitialisé : {identifiant}"))
        self.stdout.write("Mot de passe : non affiché (fourni par l'appelant).")
