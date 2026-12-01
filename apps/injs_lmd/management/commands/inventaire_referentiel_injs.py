"""Commande Django `inventaire_referentiel_injs` — lecture seule des lacunes du référentiel.

Certaines maquettes officielles sont incomplètes dans la source INJS (semestre absent, filière
sans maquette, volumes CM/TD/TP à zéro). Cette commande **ne corrige rien** : elle rend ces
lacunes visibles et chiffrées, pour qu'elles soient arbitrées avec INJS au lieu d'être découvertes
en production.
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from apps.injs_lmd.models import ECUERef, FiliereRef, MaquetteLMDRef, SemestreRef, UniteEnseignementRef


class Command(BaseCommand):
    help = "Inventorie (lecture seule) les lacunes du référentiel académique INJS chargé localement."

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", help="Sortie JSON exploitable par un script.")
        parser.add_argument(
            "--strict",
            action="store_true",
            help="Code de sortie 1 si au moins une lacune est constatée (utile en CI ou en pré-vol).",
        )

    def handle(self, *args, **options):
        filieres = list(FiliereRef.objects.order_by("code"))
        maquettes = list(MaquetteLMDRef.objects.select_related("filiere").order_by("code"))
        ues = UniteEnseignementRef.objects.all()
        ecues = ECUERef.objects.all()

        filieres_sans_maquette = [f.code for f in filieres if not f.maquettes.exists()]
        maquettes_sans_ue = [m.code for m in maquettes if not m.ues.exists()]
        ue_sans_ecue = list(ues.filter(ecues__isnull=True).values_list("code_technique", flat=True)[:50])
        ue_sans_semestre = list(ues.filter(semestre__isnull=True).values_list("code_technique", flat=True)[:50])
        ecue_sans_volume = list(
            ecues.filter(volume_cm=0, volume_td=0, volume_tp=0).values_list("code_technique", flat=True)[:50]
        )
        semestres = list(SemestreRef.objects.order_by("numero").values_list("code", flat=True))

        constat = {
            "filieres": len(filieres),
            "maquettes": len(maquettes),
            "ue": ues.count(),
            "ecue": ecues.count(),
            "semestres": semestres,
            "filieres_sans_maquette": filieres_sans_maquette,
            "maquettes_sans_ue": maquettes_sans_ue,
            "ue_sans_ecue": ue_sans_ecue,
            "ue_sans_semestre": ue_sans_semestre,
            "ecue_sans_volume": ecue_sans_volume,
        }
        lacunes = sum(
            len(constat[cle])
            for cle in (
                "filieres_sans_maquette",
                "maquettes_sans_ue",
                "ue_sans_ecue",
                "ue_sans_semestre",
                "ecue_sans_volume",
            )
        )
        constat["lacunes"] = lacunes

        if options["json"]:
            self.stdout.write(json.dumps(constat, ensure_ascii=False))
        else:
            self.stdout.write(
                f"{constat['filieres']} filières, {constat['maquettes']} maquettes, "
                f"{constat['ue']} UE, {constat['ecue']} ECUE, {len(semestres)} semestres."
            )
            self._afficher("Filières sans maquette", filieres_sans_maquette)
            self._afficher("Maquettes sans UE", maquettes_sans_ue)
            self._afficher("UE sans ECUE", ue_sans_ecue)
            self._afficher("UE sans semestre", ue_sans_semestre)
            self._afficher("ECUE sans aucun volume horaire", ecue_sans_volume)
            if lacunes:
                self.stdout.write(
                    self.style.WARNING(
                        f"{lacunes} lacune(s) constatée(s) : elles relèvent de la source officielle INJS, "
                        "pas d'une correction SYGET silencieuse."
                    )
                )
            else:
                self.stdout.write(self.style.SUCCESS("Aucune lacune constatée sur le référentiel chargé."))

        if options["strict"] and lacunes:
            raise SystemExit(1)

    def _afficher(self, titre: str, valeurs) -> None:
        if not valeurs:
            return
        self.stdout.write(f"  {titre} ({len(valeurs)}) : {', '.join(str(valeur) for valeur in valeurs)}")
