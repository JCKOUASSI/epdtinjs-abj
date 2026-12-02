"""Examiner une page bornée de métadonnées Outbox, sans réparation ni réseau."""

from __future__ import annotations

import json
from collections import Counter
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError
from django.db import connections
from django.db.models import Exists, OuterRef, Subquery

from apps.injs_lmd.models import SeancePublicationRegistry, SyncOutboxEvent

MIN_ID = -(2**63)
MAX_ID = 2**63 - 1
MAX_EXAMINES = 5000
MAX_AFFICHES = 100


def _anomalies(ligne: dict) -> list[str]:
    """Comparer aux conventions locales, sans déduire l'origine ni l'effet distant."""
    anomalies = []
    type_valide = ligne["event_type"] in SyncOutboxEvent.EventType.values
    version_evenement = ligne["seance_version"]
    version_evenement_valide = type(version_evenement) is int and version_evenement >= 1
    if not type_valide:
        anomalies.append("TYPE_EVENEMENT_INCONNU")
    if not version_evenement_valide:
        anomalies.append("VERSION_EVENEMENT_INVALIDE")

    registre_present = ligne["registre_present"]
    registre_uuid = ligne["registre_uuid"]
    version_registre = ligne["registre_version"]
    uuid_valide = registre_present and isinstance(registre_uuid, UUID)
    if not registre_present:
        anomalies.append("REGISTRE_INTROUVABLE")
    else:
        if not uuid_valide:
            anomalies.append("UUID_REGISTRE_INVALIDE")
        version_registre_valide = type(version_registre) is int and version_registre >= 1
        if not version_registre_valide:
            anomalies.append("VERSION_REGISTRE_INVALIDE")
        elif version_evenement_valide and version_evenement > version_registre:
            anomalies.append("VERSION_EVENEMENT_SUPERIEURE_AU_REGISTRE")

    if not (type_valide and version_evenement_valide and uuid_valide):
        # Ne pas inventer une clé attendue avec des métadonnées inutilisables.
        anomalies.append("CLE_NON_VERIFIABLE")
    else:
        cle_attendue = f"syget:{registre_uuid}:v{version_evenement}:{ligne['event_type']}"
        if ligne["idempotency_key"] != cle_attendue:
            anomalies.append("CLE_NON_CONFORME_AUX_METADONNEES")
    return anomalies


class Command(BaseCommand):
    help = (
        "Examiner une page locale de clés Outbox sans écriture ni réseau ; "
        "ne prouve ni la santé de l'historique ni la réception distante."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--database",
            required=True,
            choices=list(connections),
            help="Alias explicite ; vérifier la cible et disposer d'une autorisation de lecture.",
        )
        parser.add_argument(
            "--apres-id",
            type=int,
            default=None,
            help="Examiner les IDs strictement supérieurs ; sans cet argument, commencer au premier ID visible.",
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
            help="Nombre maximal de lignes en anomalie détaillées, de 0 à 100 (défaut : aucune).",
        )

    def handle(self, *args, **options):
        alias = options["database"]
        if not isinstance(alias, str) or alias not in connections:
            raise CommandError("--database doit désigner explicitement une base configurée.")
        apres_id = options["apres_id"]
        if apres_id is not None and (type(apres_id) is not int or not MIN_ID <= apres_id <= MAX_ID):
            raise CommandError("--apres-id doit être un entier signé sur 64 bits.")
        maximum = options["max_examines"]
        if type(maximum) is not int or not 1 <= maximum <= MAX_EXAMINES:
            raise CommandError("--max-examines doit être un entier compris entre 1 et 5000.")
        max_affiches = options["max_affiches"]
        if type(max_affiches) is not int or not 0 <= max_affiches <= MAX_AFFICHES:
            raise CommandError("--max-affiches doit être un entier compris entre 0 et 100.")

        # Des sous-requêtes corrélées évitent un INNER JOIN qui masquerait une
        # ligne orpheline. Elles sont exécutées dans le même SELECT et sur la
        # même connexion que l'Outbox ; elles ne chargent ni payload ni erreur.
        registre = SeancePublicationRegistry.objects.filter(pk=OuterRef("registre_id")).order_by()
        evenements = SyncOutboxEvent.objects.using(alias)
        if apres_id is not None:
            evenements = evenements.filter(pk__gt=apres_id)
        lignes = list(
            evenements.annotate(
                registre_present=Exists(registre),
                registre_uuid=Subquery(registre.values("seance_uuid")[:1]),
                registre_version=Subquery(registre.values("version")[:1]),
            )
            .order_by("pk")
            .values(
                "pk",
                "event_type",
                "seance_version",
                "idempotency_key",
                "registre_present",
                "registre_uuid",
                "registre_version",
            )[: maximum + 1]
        )

        compte_codes = Counter()
        avec_anomalies = 0
        cles_verifiees = 0
        details = []
        examinees = lignes[:maximum]
        for ligne in examinees:
            anomalies = _anomalies(ligne)
            if "CLE_NON_VERIFIABLE" not in anomalies:
                cles_verifiees += 1
            if anomalies:
                avec_anomalies += 1
                compte_codes.update(anomalies)
                if len(details) < max_affiches:
                    details.append({"evenement_id": ligne["pk"], "anomalies": anomalies})

        rapport = {
            "base": alias,
            "apres_id": apres_id,
            "max_examines": maximum,
            "max_affiches": max_affiches,
            "evenements_examines": len(examinees),
            "cles_verifiees": cles_verifiees,
            "evenements_en_anomalie": avec_anomalies,
            "anomalies_par_code": dict(sorted(compte_codes.items())),
            "dernier_id_examine": examinees[-1]["pk"] if examinees else None,
            "autres_lignes_visibles": len(lignes) > maximum,
            "details_tronques": avec_anomalies > len(details),
            "details": details,
            "lecture_non_instantanee": True,
            "exhaustivite_garantie": False,
            "barriere_quarantaine": "NON_EVALUEE",
            "observabilite": {
                "transport_en_vol": "INCONNU",
                "reception_distante": "INCONNUE",
                "application_distante": "INCONNUE",
            },
        }
        # Ce JSON ne contient que des codes et IDs : ni clé, ni UUID, ni
        # payload. Les IDs, erreurs et sorties restent cependant sensibles.
        self.stdout.write(json.dumps(rapport, ensure_ascii=False))
        if avec_anomalies:
            raise CommandError(
                "Des incohérences locales nécessitent une vérification ; aucune donnée n'a été corrigée."
            )
