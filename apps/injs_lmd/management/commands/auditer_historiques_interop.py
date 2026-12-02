"""Inventaire non destructif des historiques interop qui nécessitent un arbitrage."""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError
from django.db import connections

from apps.injs_lmd.models import NotificationPointageEnQuarantaine, SeancePublicationRegistry, SyncOutboxEvent
from apps.injs_lmd.services.sync_presences import (
    HistoriquePublicationIncoherent,
    InstantaneAttendusIndisponible,
    InstantaneClotureIndisponible,
    PointageEnQuarantaine,
    _brouillon_sans_historique,
    _est_cloture,
    _evenement_rejeu_publication,
    _snapshot_depuis_evenement_cloture,
    resoudre_auditeurs_attendus,
)


def _conflits(registre: SeancePublicationRegistry) -> list[str]:
    """Ne vérifie que des cohérences locales ; ne reconstruit aucun historique."""
    erreurs = []
    etats = SeancePublicationRegistry.EtatPointageExterne.values
    statuts = SeancePublicationRegistry.StatutPublication.values
    if registre.etat_pointage not in etats:
        erreurs.append("ETAT_POINTAGE_INVALIDE")
    if registre.statut not in statuts:
        erreurs.append("STATUT_PUBLICATION_INVALIDE")
    if not registre.est_publiee_au_moins_une_fois and not _brouillon_sans_historique(registre):
        erreurs.append("REGISTRE_JAMAIS_PUBLIE_NON_VIDE")
    if registre.statut == "BROUILLON" and registre.est_publiee_au_moins_une_fois:
        erreurs.append("BROUILLON_DEJA_PUBLIE")
    if registre.statut in {"PUBLIEE", "MODIFIEE"}:
        try:
            _evenement_rejeu_publication(registre)
        except HistoriquePublicationIncoherent:
            # Pas de payload ni de clé dans le diagnostic. Sans instantané
            # global, une transition intercalée peut produire un faux conflit.
            erreurs.append("EVENEMENT_REJEU_PUBLICATION_INDISPONIBLE_OU_INCOHERENT")
    elif registre.statut in {"DEPUBLIEE", "ANNULEE"}:
        try:
            _evenement_rejeu_publication(registre)
        except HistoriquePublicationIncoherent:
            erreurs.append("EVENEMENT_COURANT_INACTIF_INDISPONIBLE_OU_INCOHERENT")
    en_quarantaine = registre.quarantaine_pointage_at is not None
    signaux = registre.notifications_pointage_quarantaine
    notifications = signaux.exists()
    if en_quarantaine:
        erreurs.append("CALLBACK_POINTAGE_EN_QUARANTAINE")
        if not notifications:
            erreurs.append("QUARANTAINE_SANS_NOTIFICATION")
    elif notifications:
        erreurs.append("NOTIFICATION_QUARANTAINE_SANS_VERROU")
    if (
        notifications
        and signaux.filter(motif=NotificationPointageEnQuarantaine.MOTIF_ABSENCE_NOTIFICATION_OBSERVEE).exists()
    ):
        # Une absence constatée avant un nouveau signal ne signifie pas que ce
        # signal est le premier ni que son contenu reconstitue celui manquant.
        erreurs.append("QUARANTAINE_SANS_NOTIFICATION_OBSERVEE")
    if notifications and signaux.filter(historique_outbox_incoherent_observe=True).exists():
        # Observation sur un callback réel, éventuellement sur un rejeu du
        # même couple après sa première réception ; elle n'est pas rétroactive.
        erreurs.append("HISTORIQUE_OUTBOX_INCOHERENT_OBSERVE")

    if _est_cloture(registre):
        if registre.statut != "CLOTUREE" or registre.etat_pointage != "CLOTUREE":
            erreurs.append("ETATS_CLOTURE_INCOHERENTS")
        if registre.statut == "CLOTUREE":
            try:
                _evenement_rejeu_publication(registre)
            except HistoriquePublicationIncoherent:
                erreurs.append("EVENEMENT_COURANT_CLOTURE_INDISPONIBLE_OU_INCOHERENT")
        try:
            payload = _snapshot_depuis_evenement_cloture(registre)
        except InstantaneClotureIndisponible:
            erreurs.append("EVENEMENT_CLOTURE_INDISPONIBLE_OU_INCOHERENT")
            payload = None
        if not en_quarantaine and not notifications:
            try:
                photo = resoudre_auditeurs_attendus(registre)
            except InstantaneAttendusIndisponible:
                erreurs.append("PHOTO_CLOTURE_INDISPONIBLE_OU_INCOHERENTE")
            except PointageEnQuarantaine:
                # Les lectures ne forment pas un instantané global : signaler
                # plutôt que planter si la quarantaine apparaît entre lectures.
                erreurs.append("QUARANTAINE_APPARUE_PENDANT_AUDIT")
            else:
                if payload is not None and photo != payload["attendus"]["liste"]:
                    erreurs.append("PHOTO_ET_EVENEMENT_CLOTURE_DIFFERENTS")
    elif registre.etat_pointage in {"OUVERTE_EN_COURS", "DEJA_POINTEE"} or registre.nb_pointages_signales > 0:
        if registre.statut not in {"PUBLIEE", "MODIFIEE"}:
            erreurs.append("POINTAGE_SUR_STATUT_NON_ACTIF")
        if not en_quarantaine and not notifications:
            try:
                resoudre_auditeurs_attendus(registre)
            except InstantaneAttendusIndisponible:
                erreurs.append("PHOTO_DEBUT_INDISPONIBLE_OU_INCOHERENTE")
            except PointageEnQuarantaine:
                erreurs.append("QUARANTAINE_APPARUE_PENDANT_AUDIT")
    elif registre.instantanes_attendus.filter(motif="DEBUT_POINTAGE").exists():
        erreurs.append("PHOTO_DEBUT_SANS_ETAT_PROTEGE")

    if not _est_cloture(registre):
        if registre.instantanes_attendus.filter(motif="CLOTURE").exists():
            erreurs.append("PHOTO_CLOTURE_SANS_ETAT_CLOTURE")
        if registre.evenements_sync.filter(event_type=SyncOutboxEvent.EventType.SEANCE_CLOTUREE).exists():
            erreurs.append("EVENEMENT_CLOTURE_SANS_ETAT_CLOTURE")
    return erreurs


class Command(BaseCommand):
    help = (
        "Inventorier sans écrire les incohérences locales d'historiques de séances ; "
        "code de sortie non nul si des conflits sont détectés."
    )

    def add_arguments(self, parser):
        parser.add_argument("--database", default="default", choices=list(connections))
        parser.add_argument(
            "--max-affiches",
            type=int,
            default=100,
            help="Nombre maximum de séances détaillées (0 pour aucune, défaut : 100).",
        )

    def handle(self, *args, **options):
        maximum = options["max_affiches"]
        if maximum < 0:
            raise CommandError("--max-affiches doit être positif ou nul.")
        alias = options["database"]
        verifies = 0
        conflits = 0
        details = []
        for registre in SeancePublicationRegistry.objects.using(alias).order_by("pk").iterator(chunk_size=200):
            verifies += 1
            erreurs = _conflits(registre)
            if erreurs:
                conflits += 1
                if len(details) < maximum:
                    details.append({"seance_uuid": str(registre.seance_uuid), "anomalies": erreurs})
        rapport = {
            "base": alias,
            "registres_examines": verifies,
            "registres_en_conflit": conflits,
            "details_tronques": conflits > len(details),
            "details": details,
        }
        self.stdout.write(json.dumps(rapport, ensure_ascii=False))
        if conflits:
            raise CommandError(
                "Des incohérences interop nécessitent une vérification ; aucune donnée n'a été corrigée."
            )
