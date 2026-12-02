"""Contrôle d'isolement : la couche interop est-elle réellement fermée ?

Une installation « temps 1 » de SYGET ne doit envoyer ni recevoir aucun événement. Ce contrôle
rend cette affirmation **vérifiable** au lieu de la laisser à l'intention de l'exploitant : il
sort en code 1 dès qu'un des verrous est ouvert.

Lecture seule : aucune écriture, aucun appel réseau.
"""

from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.injs_lmd.models import OutboxConsommateur, SyncOutboxEvent

# Réglages qui ouvrent une voie de communication. Tous doivent être absents ou faux.
REGLAGES_SORTANTS = (
    "INJS_LMD_BASE_URL",
    "INJS_LMD_API_TOKEN",
    "PRESENCES_QR_WEBHOOK_URL",
    "PRESENCES_QR_WEBHOOK_SECRET",
)
REGLAGES_ENTRANTS = ("SYGET_INTEROP_API_TOKEN",)


class Command(BaseCommand):
    help = "Vérifie que la couche interop est inactive (installation isolée, sans raccordement)."

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", help="Sortie JSON (scripts d'installation).")

    def handle(self, *args, **options):
        constats: list[dict] = []

        def verifier(nom: str, ferme: bool, detail: str) -> None:
            constats.append({"controle": nom, "isole": bool(ferme), "detail": detail})

        actif = bool(getattr(settings, "INTEROP_REPRISE_OUTBOX_ACTIVE", False))
        verifier(
            "INTEROP_REPRISE_OUTBOX_ACTIVE",
            not actif,
            "faux" if not actif else "vrai : l'API de reprise servirait des événements",
        )

        autorises = tuple(getattr(settings, "INTEROP_REPRISE_CONSOMMATEURS", ()) or ())
        verifier(
            "INTEROP_REPRISE_CONSOMMATEURS",
            not autorises,
            "vide" if not autorises else f"{len(autorises)} consommateur(s) autorisé(s) : {', '.join(autorises)}",
        )

        for nom in REGLAGES_SORTANTS:
            valeur = str(getattr(settings, nom, "") or "").strip()
            verifier(nom, not valeur, "non défini" if not valeur else "défini : un appel sortant est possible")

        for nom in REGLAGES_ENTRANTS:
            valeur = str(getattr(settings, nom, "") or "").strip()
            verifier(nom, not valeur, "non défini" if not valeur else "défini : l'API est appelable de l'extérieur")

        declares = OutboxConsommateur.objects.filter(actif=True).count()
        verifier(
            "consommateurs_declares",
            declares == 0,
            "aucun" if declares == 0 else f"{declares} consommateur(s) déclaré(s) actif(s)",
        )

        en_attente = SyncOutboxEvent.objects.filter(statut_livraison="PENDING").count()
        # Ce n'est pas un défaut d'isolement : un journal qui se remplit sans être lu est normal
        # tant que rien ne consomme. On l'indique pour que l'exploitant le sache.
        constats.append(
            {
                "controle": "evenements_en_attente",
                "isole": True,
                "detail": f"{en_attente} événement(s) en attente de livraison (aucun envoi configuré)",
                "information": True,
            }
        )

        isole = all(constat["isole"] for constat in constats)

        if options["json"]:
            import json

            self.stdout.write(json.dumps({"isole": isole, "constats": constats}, ensure_ascii=False))
            if not isole:
                raise SystemExit(1)
            return

        for constat in constats:
            prefixe = "OK   " if constat["isole"] else "ÉCHEC"
            self.stdout.write(f"{prefixe} {constat['controle']} : {constat['detail']}")
        if isole:
            self.stdout.write(self.style.SUCCESS("Interop fermée : aucun envoi, aucune réception."))
        else:
            self.stderr.write(
                self.style.ERROR(
                    "Interop OUVERTE : cette installation n'est pas isolée. Ne pas la déclarer "
                    "« temps 1 » et ne pas la mettre en service sans accord écrit."
                )
            )
            raise SystemExit(1)
