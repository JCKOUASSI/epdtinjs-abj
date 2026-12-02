"""Commande Django `reprise_outbox` — exploitation de la reprise Outbox v1 (B2).

Elle ne sert aucun événement : elle déclare l'identité d'un consommateur, affiche ses compteurs
par état et applique la purge bornée. L'activation reste un acte de configuration
(`INTEROP_REPRISE_OUTBOX_ACTIVE` + `INTEROP_REPRISE_CONSOMMATEURS`).
"""

from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.injs_lmd.services.reprise_outbox import (
    archiver_anomalies_resolues,
    consommateurs_autorises,
    declarer_consommateur,
    etats_par_consommateur,
    fenetre_retention,
    purger_selon_reglage,
    reprise_active,
)


class Command(BaseCommand):
    help = "Déclare un consommateur Outbox, affiche ses états ou applique la purge bornée."

    def add_arguments(self, parser):
        parser.add_argument("--declarer", metavar="NOM", help="Déclare (ou met à jour) ce consommateur.")
        parser.add_argument(
            "--jeton-hash",
            default="",
            help="Empreinte du jeton fournie par l'exploitation (jamais le jeton lui-même).",
        )
        parser.add_argument(
            "--inactif",
            action="store_true",
            help="Déclare le consommateur inactif (aucune remise ne lui sera servie).",
        )
        parser.add_argument("--etats", metavar="NOM", help="Affiche les compteurs par état de ce consommateur.")
        parser.add_argument("--purger", action="store_true", help="Applique la purge bornée des APPLIQUE anciens.")
        parser.add_argument(
            "--simulation",
            action="store_true",
            help="Avec --purger : n'efface rien, chiffre seulement la fenêtre retenue.",
        )
        parser.add_argument("--json", action="store_true", help="Sortie JSON (scripts d'exploitation).")
        parser.add_argument(
            "--archiver-anomalies",
            metavar="CHEMIN",
            help=(
                "Avant la purge : exporte en JSON les anomalies résolues antérieures à la fenêtre "
                "de rétention, puis les retire de la base. La trace change de support, elle n'est "
                "pas détruite."
            ),
        )
        parser.add_argument("--lever", metavar="EVENT_UID", help="Lève la quarantaine d'un couple (décision tracée).")
        parser.add_argument("--consommateur", metavar="NOM", help="Consommateur concerné par --lever.")
        parser.add_argument("--motif", default="", help="Motif de la levée (obligatoire avec --lever).")
        parser.add_argument("--decideur", default="", help="Décideur de la levée (obligatoire avec --lever).")
        parser.add_argument(
            "--alerte",
            metavar="NOM",
            help=(
                "Contrôle de supervision : code de sortie 2 si ce consommateur a au moins un couple "
                "en quarantaine ou une anomalie ouverte, 0 sinon. N'écrit rien."
            ),
        )

    def handle(self, *args, **options):
        fait = False
        resultat: dict = {
            "reprise_active": reprise_active(),
            "consommateurs_autorises": list(consommateurs_autorises()),
            "retention_jours": getattr(settings, "INTEROP_REPRISE_RETENTION_JOURS", None),
        }

        if options["declarer"]:
            consommateur = declarer_consommateur(
                options["declarer"],
                actif=not options["inactif"],
                jeton_hash=options["jeton_hash"] or "",
            )
            resultat["declare"] = {"nom": consommateur.nom, "actif": consommateur.actif}
            fait = True

        if options["etats"]:
            from apps.injs_lmd.models import OutboxConsommateur

            consommateur = OutboxConsommateur.objects.filter(nom=options["etats"].strip()).first()
            if consommateur is None:
                raise CommandError(f"Consommateur inconnu : {options['etats']}.")
            resultat["etats"] = etats_par_consommateur(consommateur)
            fait = True

        if options["purger"]:
            resultat["fenetre_retention"] = fenetre_retention().isoformat()
            if options["simulation"]:
                resultat["purges"] = 0
                resultat["simulation"] = True
            else:
                if options["archiver_anomalies"]:
                    resultat["archivage"] = archiver_anomalies_resolues(
                        fenetre_retention(), options["archiver_anomalies"]
                    )
                resultat["purges"] = purger_selon_reglage()
            fait = True

        if options["lever"]:
            resultat["levee"] = self._lever(options)
            fait = True

        alerte = False
        if options["alerte"]:
            alerte = self._alerte(options["alerte"], resultat, options["json"])
            fait = True

        if not fait:
            raise CommandError("Aucune action demandée (--declarer, --etats, --purger, --alerte ou --lever).")

        if options["json"]:
            import json

            self.stdout.write(json.dumps(resultat, ensure_ascii=False))
            if options["alerte"] and alerte:
                raise SystemExit(2)
            return
        if "declare" in resultat:
            self.stdout.write(self.style.SUCCESS(f"Consommateur {resultat['declare']['nom']} déclaré."))
        if "etats" in resultat:
            for etat, nombre in sorted(resultat["etats"].items()):
                self.stdout.write(f"  {etat}: {nombre}")
        if "levee" in resultat:
            self.stdout.write(
                self.style.SUCCESS(
                    f"Quarantaine levée pour {resultat['levee']['consommateur']} / "
                    f"{resultat['levee']['event_uid']} (décideur : {resultat['levee']['decideur']})."
                )
            )
        if "purges" in resultat:
            if resultat.get("simulation"):
                self.stdout.write(f"Fenêtre de rétention : {resultat['fenetre_retention']} (aucune suppression).")
            else:
                if "archivage" in resultat:
                    self.stdout.write(
                        f"{resultat['archivage']['anomalies']} anomalie(s) résolue(s) archivée(s) dans "
                        f"{resultat['archivage']['fichier']}."
                    )
                self.stdout.write(self.style.SUCCESS(f"{resultat['purges']} couple(s) APPLIQUE purgé(s)."))
        if not resultat["reprise_active"]:
            self.stdout.write(self.style.WARNING("Reprise non activée : aucune remise n'est servie par l'API."))
        if options["alerte"] and alerte:
            raise SystemExit(2)

    def _alerte(self, nom: str, resultat: dict, en_json: bool) -> bool:
        """Signale une situation qui demande une décision humaine, sans rien modifier.

        Une quarantaine n'est jamais levée automatiquement : ce contrôle sert à ce que
        l'exploitation l'apprenne par une sonde, pas par un utilisateur mécontent.
        """
        from apps.injs_lmd.models import OutboxAnomalie, OutboxConsommateur, OutboxLivraison

        consommateur = OutboxConsommateur.objects.filter(nom=nom.strip()).first()
        if consommateur is None:
            raise CommandError(f"Consommateur inconnu : {nom}.")
        en_quarantaine = OutboxLivraison.objects.filter(
            consommateur=consommateur, etat=OutboxLivraison.Etat.QUARANTAINE
        ).count()
        anomalies_ouvertes = OutboxAnomalie.objects.filter(
            livraison__consommateur=consommateur, resolu_le__isnull=True
        ).count()
        declenchee = bool(en_quarantaine or anomalies_ouvertes)
        if en_json:
            resultat["alerte"] = {
                "consommateur": consommateur.nom,
                "quarantaine": en_quarantaine,
                "anomalies_ouvertes": anomalies_ouvertes,
                "declenchee": declenchee,
            }
        else:
            niveau = self.style.ERROR if declenchee else self.style.SUCCESS
            self.stdout.write(
                niveau(
                    f"Alerte {consommateur.nom} : {en_quarantaine} en quarantaine, "
                    f"{anomalies_ouvertes} anomalie(s) ouverte(s)."
                )
            )
        return declenchee

    def _lever(self, options) -> dict:
        """Applique une levée tracée ; refuse sans motif, décideur ou consommateur valides."""
        from apps.injs_lmd.models import OutboxConsommateur, SyncOutboxEvent
        from apps.injs_lmd.services.reprise_outbox import (
            EtatIncoherent,
            QuarantaineNonLevable,
            lever_quarantaine,
        )

        nom = (options["consommateur"] or "").strip()
        if not nom:
            raise CommandError("--lever exige --consommateur.")
        consommateur = OutboxConsommateur.objects.filter(nom=nom).first()
        if consommateur is None:
            raise CommandError(f"Consommateur inconnu : {nom}.")
        evenement = SyncOutboxEvent.objects.filter(event_uuid=options["lever"]).first()
        if evenement is None:
            raise CommandError(f"Événement inconnu : {options['lever']}.")
        try:
            livraison = lever_quarantaine(
                consommateur,
                evenement,
                motif=options["motif"],
                decideur=options["decideur"],
            )
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        except (QuarantaineNonLevable, EtatIncoherent) as exc:
            raise CommandError(str(exc)) from exc
        return {
            "consommateur": consommateur.nom,
            "event_uid": str(evenement.event_uuid),
            "etat": livraison.etat,
            "decideur": options["decideur"].strip(),
        }
