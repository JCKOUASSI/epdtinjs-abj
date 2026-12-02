"""Réaligne les lieux des séances depuis le référentiel de paramétrage."""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from apps.injs_lmd.services.sync_presences import LectureInteropConflit
from apps.seances.models import Seance
from apps.seances.planning.locations import charger_localisations_salles, salle_id_pour_nom
from config.management.commands._resync_interop import appliquer_propositions, verrouiller_selection


class Command(BaseCommand):
    help = (
        "Synchronise les champs lieu des séances avec le référentiel des salles actives "
        "(salle_id, noms site/bâtiment/salle). Le lot est atomique et respecte le cycle interop."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Vérifie et affiche les mises à jour sans les persister.",
        )
        parser.add_argument(
            "--formation-id",
            type=int,
            default=None,
            help="Limiter à une formation (via groupe.formation_id).",
        )

    def handle(self, *args, **options):
        dry_run: bool = options["dry_run"]
        formation_id: int | None = options["formation_id"]
        qs = Seance.objects.filter(Q(salle_nom__gt="") | Q(salle_id__isnull=False))
        if formation_id:
            qs = qs.filter(groupe__formation_id=formation_id)

        try:
            with transaction.atomic():
                seances, registres = verrouiller_selection(qs)
                localisations, salle_ids = charger_localisations_salles()
                propositions = []
                skipped = 0
                for seance in seances:
                    nom_ref = (seance.salle_nom or "").strip()
                    if not nom_ref and seance.salle_id:
                        nom_ref = (seance.salle.nom or "").strip()
                    if not nom_ref:
                        skipped += 1
                        continue

                    loc = localisations.get(nom_ref.upper())
                    new_salle_id = salle_id_pour_nom(nom_ref, salle_ids)
                    if loc:
                        site, batiment, _cap = loc
                        new_site = site or seance.site_nom
                        new_bat = batiment or seance.batiment_nom
                        new_nom = nom_ref
                    else:
                        new_site = seance.site_nom
                        new_bat = seance.batiment_nom
                        new_nom = seance.salle_nom
                        new_salle_id = None

                    valeurs = {
                        "salle_id": new_salle_id,
                        "site_nom": new_site or "",
                        "batiment_nom": new_bat or "",
                        "salle_nom": new_nom or "",
                    }
                    if all(getattr(seance, champ) == valeur for champ, valeur in valeurs.items()):
                        continue
                    msg = (
                        f"Séance pk={seance.pk} groupe={seance.groupe_id} "
                        f"salle_id {seance.salle_id!r} -> {new_salle_id!r} "
                        f"site {seance.site_nom!r} -> {new_site!r}"
                    )
                    propositions.append((seance, registres.get(seance.pk), valeurs, msg))
                appliquer_propositions(propositions, dry_run=dry_run, stdout=self.stdout)
        except ValidationError as exc:
            raise CommandError(
                "Resynchronisation refusée ; aucune modification enregistrée. " + " ".join(exc.messages)
            ) from exc
        except LectureInteropConflit as exc:
            raise CommandError(f"Resynchronisation refusée ; aucune modification enregistrée. {exc}") from exc

        self.stdout.write(
            self.style.SUCCESS(
                f"Terminé : {len(propositions)} séance(s) {'à mettre à jour' if dry_run else 'mises à jour'}, "
                f"{skipped} ignorée(s) sans nom de salle."
            )
        )
