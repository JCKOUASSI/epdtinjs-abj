"""
Service complet de cycle de vie des séances SYGET, de calcul des auditeurs attendus
et de synchronisation idempotente vers le module Présences QR (Missions 12, 14 & 15).

Couvre les 19 scénarios obligatoires (S01 à S19) :
- S01 : Création en brouillon (0 événement émis) puis publication (`SEANCE_PUBLIEE`, v1)
- S02 : Payload contractuel complet vers Présences QR
- S03 : Modification d'horaire/date d'une séance publiée non pointée (`SEANCE_MODIFIEE`, même `seance_uuid`, v+1)
- S04 : Changement d'enseignant (`Formateur`)
- S05 : Changement de groupe affecté
- S06 : Changement de salle (+ géofence)
- S07 : Annulation motivée d'une séance publiée non pointée (`SEANCE_ANNULEE` ; invalidation QR distante à vérifier)
- S08 : Dépublication contrôlée d'une séance publiée non pointée (`SEANCE_DEPUBLIEE`)
- S09 : Nouvelle publication après dépublication ou reprogrammation chaînée (`SEANCE_REPROGRAMMEE`)
- S10 : Publication répétée sans doublon local d'événement ; déduplication distante à établir
- S11 : Tolérance aux pannes réseau de Présences QR (Outbox `FAILED` avec trace erreur)
- S12 : Relance des événements en attente/échec au prochain appel (sans garantie d'ordre effectif)
- S13 : Protection d'une séance déjà pointée (`DEJA_POINTEE`) contre suppression / régénération
- S14 : Séance mutualisée multi-groupes (union dédoublonnée des auditeurs attendus)
- S15 : Séance de sous-groupe TD/TP (attendus strictement limités au sous-groupe)
- S16 : Changements de groupe visibles avant pointage ; attendus figés dès le premier signal protecteur
- S17 : Garde-fou pour séance proche du début (fenêtre d'ouverture anticipée <= 10 min)
- S18 : Blocage strict d'une séance en cours (`OUVERTE_EN_COURS`)
- S19 : Protection locale d'une séance clôturée (`CLOTUREE`)
"""

from __future__ import annotations

import copy
import datetime
import hashlib
import hmac
import json
import urllib.error
import urllib.request
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.validators import URLValidator
from django.db import connection, transaction
from django.db.models import Case, F, IntegerField, Q, Subquery, When
from django.utils import timezone

from apps.formations.models import FormationModule
from apps.formations.occurrences import occurrence_pour_date
from apps.groupes.models import Groupe, GroupeAuditeur
from apps.injs_lmd.models import (
    AuditeurProfilLMD,
    ECUERef,
    ExternalEntityMapping,
    FormateurProfilLMD,
    FormationModuleProfilLMD,
    FormationProfilLMD,
    GroupeProfilLMD,
    InstantaneAttendusSeance,
    NotificationPointageEnQuarantaine,
    SalleProfilINJS,
    SeancePublicationRegistry,
    SyncOutboxEvent,
)
from apps.seances.models import Seance

FENETRE_OUVERTURE_ANTICIPEE_MINUTES = 10
FENETRE_TOLERANCE_CLOTURE_MINUTES = 15

# Pour les registres déjà publiés, chacun de ces états doit avoir un événement
# courant. Le brouillon possède un contrôle distinct et plus prudent.
_STATUTS_AVEC_EVENEMENT_COURANT = frozenset(
    {
        SeancePublicationRegistry.StatutPublication.PUBLIEE,
        SeancePublicationRegistry.StatutPublication.MODIFIEE,
        SeancePublicationRegistry.StatutPublication.DEPUBLIEE,
        SeancePublicationRegistry.StatutPublication.ANNULEE,
        SeancePublicationRegistry.StatutPublication.CLOTUREE,
    }
)


class SeanceVerrouilleeError(ValidationError):
    """Levée lorsqu'une opération tente d'altérer une séance proche, en cours, pointée ou clôturée."""


class SelectionPublicationConcurrente(ValidationError):
    """La sélection d'un lot a changé pendant l'acquisition de ses verrous."""

    def __init__(self):
        super().__init__("Les publications du groupe ont changé ; recommencez l'opération.")


class LectureInteropConflit(Exception):
    """L'interop ne peut pas utiliser un historique ou une photographie cohérente."""

    def __init__(self, seance_uuid, message):
        self.seance_uuid = str(seance_uuid)
        super().__init__(message)


class InstantaneClotureIndisponible(LectureInteropConflit):
    """Une clôture ne dispose pas d'un événement cohérent pour la lecture interop."""

    def __init__(self, seance_uuid):
        super().__init__(seance_uuid, "Historique de clôture indisponible ou incohérent ; vérification nécessaire.")


class InstantaneAttendusIndisponible(LectureInteropConflit):
    """Une séance protégée ne possède pas de photographie d'attendus exploitable."""

    def __init__(self, seance_uuid):
        super().__init__(seance_uuid, "Historique des attendus indisponible ou incohérent ; vérification nécessaire.")


class LectureInteropConcurrente(LectureInteropConflit):
    """L'état de la séance a changé pendant la construction d'une lecture."""

    def __init__(self, seance_uuid):
        super().__init__(seance_uuid, "La séance a changé pendant la lecture ; recommencez.")


class HistoriqueBrouillonIncoherent(LectureInteropConflit):
    """Un registre déclaré jamais publié porte des traces ou un état contradictoire."""

    def __init__(self, seance_uuid):
        super().__init__(
            seance_uuid,
            "Opération sur le brouillon refusée : un historique ou un état contradictoire exige une vérification.",
        )


class CleOutboxDejaUtilisee(LectureInteropConflit):
    """Une nouvelle transition réclame une clé d'événement déjà occupée."""

    def __init__(self, seance_uuid):
        super().__init__(
            seance_uuid,
            "Émission Outbox refusée : la clé de cette transition est déjà utilisée ; vérification nécessaire.",
        )


class HistoriquePublicationIncoherent(LectureInteropConflit):
    """Un registre publié ne possède pas un événement courant utilisable."""

    def __init__(self, seance_uuid):
        super().__init__(
            seance_uuid,
            "Opération refusée : historique Outbox indisponible ou incohérent ; vérification nécessaire.",
        )


class PointageEnQuarantaine(LectureInteropConflit):
    """La séance est protégée en attendant l'examen d'un callback contradictoire."""

    def __init__(self, seance_uuid):
        super().__init__(
            seance_uuid,
            "Séance en quarantaine après un callback de pointage incohérent ; vérification nécessaire.",
        )


@dataclass(frozen=True)
class CallbackEnQuarantaine:
    """Résultat distinct d'une transition appliquée, à ne pas transformer en exception dans la transaction."""

    seance_uuid: str


def _construire_cle_logique(formation_id: int, groupe_id: int | None, module_id: int | None, rang: int) -> str:
    return f"F{formation_id}:G{groupe_id or 0}:M{module_id or 0}:R{rang:04d}"


def _empreinte_metier_seance(seance: Seance, registre: SeancePublicationRegistry | None = None) -> dict[str, Any]:
    mutualises_ids = (
        sorted(registre.groupes_mutualises.values_list("pk", flat=True)) if (registre and registre.pk) else []
    )
    return {
        "groupe_id": seance.groupe_id,
        "groupes_mutualises_ids": mutualises_ids,
        "module_id": seance.module_id,
        "date": seance.date.isoformat() if seance.date else "",
        "heure_debut": seance.heure_debut.strftime("%H:%M") if seance.heure_debut else "",
        "heure_fin": seance.heure_fin.strftime("%H:%M") if seance.heure_fin else "",
        "duree_minutes": seance.duree_minutes,
        "site_nom": seance.site_nom or "",
        "batiment_nom": seance.batiment_nom or "",
        "salle_id": seance.salle_id,
        "salle_nom": seance.salle_nom or "",
        "formateur_referentiel_id": seance.formateur_referentiel_id,
        "formateur_numero": seance.formateur_numero or "",
        "formateur_nom": seance.formateur_nom or "",
        "formateur_prenom": seance.formateur_prenom or "",
        "formateur_email": seance.formateur_email or "",
    }


def verifier_seance_modifiable(
    seance_or_registre: Seance | SeancePublicationRegistry,
    *,
    confirmer_seance_proche: bool = False,
    maintenant: datetime.datetime | None = None,
) -> None:
    """
    Applique les garde-fous S13, S17, S18 et S19 avant toute modification ou suppression.
    """
    if isinstance(seance_or_registre, SeancePublicationRegistry):
        registre = SeancePublicationRegistry.objects.filter(pk=seance_or_registre.pk).first() or seance_or_registre
        seance = registre.seance
    else:
        seance = seance_or_registre
        registre = SeancePublicationRegistry.objects.filter(seance_id=seance.pk).first()

    if registre is None:
        return

    if registre.est_en_quarantaine:
        raise SeanceVerrouilleeError(
            "Action refusée : la séance est en quarantaine après un callback de pointage ; vérification nécessaire."
        )

    if (
        registre.statut == SeancePublicationRegistry.StatutPublication.CLOTUREE
        or registre.etat_pointage == SeancePublicationRegistry.EtatPointageExterne.CLOTUREE
    ):
        raise SeanceVerrouilleeError(
            "Action refusée (S19) : cette séance est clôturée et immuable. "
            "Créez une séance de reprogrammation/rattrapage si nécessaire."
        )

    if registre.etat_pointage == SeancePublicationRegistry.EtatPointageExterne.OUVERTE_EN_COURS:
        raise SeanceVerrouilleeError(
            "Action refusée (S18) : cette séance est actuellement ouverte / en cours dans Présences QR."
        )

    if (
        registre.etat_pointage == SeancePublicationRegistry.EtatPointageExterne.DEJA_POINTEE
        or registre.nb_pointages_signales > 0
    ):
        raise SeanceVerrouilleeError(
            "Action refusée (S13) : au moins un pointage a déjà été enregistré sur cette séance dans Présences QR."
        )

    # S17 : garde-fou temporel si la séance publiée démarre dans <= 10 minutes (ou est dans son créneau horaire)
    if registre.statut in {
        SeancePublicationRegistry.StatutPublication.PUBLIEE,
        SeancePublicationRegistry.StatutPublication.MODIFIEE,
    }:
        s_date = seance.date if seance else registre.snapshot_date
        s_debut = seance.heure_debut if seance else registre.snapshot_heure_debut
        s_fin = seance.heure_fin if seance else registre.snapshot_heure_fin
        if s_date and s_debut and s_fin:
            now_dt = maintenant or timezone.localtime()
            tz = timezone.get_current_timezone()
            debut_dt = datetime.datetime.combine(s_date, s_debut)
            fin_dt = datetime.datetime.combine(s_date, s_fin)
            if timezone.is_aware(now_dt):
                debut_dt = timezone.make_aware(debut_dt, tz)
                fin_dt = timezone.make_aware(fin_dt, tz)
            # En plein créneau horaire d'une séance publiée -> considérée en cours (S18)
            if debut_dt <= now_dt <= fin_dt:
                raise SeanceVerrouilleeError(
                    "Action refusée (S18) : l'horaire de cette séance publiée est actuellement en cours."
                )
            ouverture_dt = debut_dt - datetime.timedelta(minutes=FENETRE_OUVERTURE_ANTICIPEE_MINUTES)
            if ouverture_dt <= now_dt < debut_dt and not confirmer_seance_proche:
                raise SeanceVerrouilleeError(
                    "Garde-fou séance imminente (S17) : la séance commence dans moins de "
                    f"{FENETRE_OUVERTURE_ANTICIPEE_MINUTES} minutes. Confirmation explicite requise."
                )


def _identifiants_partages_entre_auditeurs(valeurs, *, champ_profil: str, champ_mapping: str) -> set:
    """Repérer les valeurs exactes liées à plusieurs auditeurs, y compris hors groupe.

    Les lectures ne verrouillent pas les profils : cette détection ne remplace
    pas des contraintes d'unicité ni une réconciliation sérialisée. Les lots
    bornent le nombre de paramètres envoyés à la base.
    """
    proprietaires = defaultdict(set)
    valeurs = list(valeurs)
    mappings_injs = ExternalEntityMapping.objects.filter(
        entity_type=ExternalEntityMapping.EntityType.AUDITEUR,
        source_system=ExternalEntityMapping.SourceSystem.INJS_LMD,
    )
    for debut in range(0, len(valeurs), 500):
        lot = valeurs[debut : debut + 500]
        profils = AuditeurProfilLMD.objects.filter(**{f"{champ_profil}__in": lot}).values_list(
            "auditeur_id", champ_profil
        )
        mappings = mappings_injs.filter(**{f"{champ_mapping}__in": lot}).values_list("syget_id", champ_mapping)
        for proprietaire, valeur in profils:
            proprietaires[valeur].add(proprietaire)
        for proprietaire, valeur in mappings:
            proprietaires[valeur].add(proprietaire)
    return {valeur for valeur, personnes in proprietaires.items() if len(personnes) > 1}


_CHAMPS_ATTENDU = {
    "syget_auditeur_id",
    "matricule",
    "nom",
    "prenom",
    "grade",
    "groupe_syget_id",
    "groupe_nom",
    "niveau_lmd",
    "filiere_code",
    "statut_etudiant",
    "injs_participant_id",
    "dossier_etudiant_uuid",
}


def _liste_attendus_coherente(attendus: Any) -> bool:
    """Contrôles de structure minimaux ; ils n'attestent pas les identités."""
    if not isinstance(attendus, list):
        return False
    ids = set()
    for attendu in attendus:
        if not isinstance(attendu, dict) or not _CHAMPS_ATTENDU.issubset(attendu):
            return False
        identifiant = attendu["syget_auditeur_id"]
        if type(identifiant) is not int or identifiant <= 0 or identifiant in ids:
            return False
        ids.add(identifiant)
    return True


def resoudre_auditeurs_attendus(registre: SeancePublicationRegistry) -> list[dict[str, Any]]:
    """
    Résout de manière exacte et dédoublonnée la liste des auditeurs attendus d'une séance (S14, S15, S16).

    - Dès réception d'une ouverture ou d'un premier pointage, retourne la
      photographie de début de pointage ; après clôture, celle de clôture.
      Si elle manque ou est incohérente, refuse au lieu d'inventer l'historique.
    - Avant ce verrouillage, calcule l'union dédoublonnée des lignes `GroupeAuditeur`
      du `groupe_principal` et des `groupes_mutualises` (pas toute la formation si
      seul un sous-groupe est ciblé). Ces lignes n'ont ni statut actif ni dates :
      les inscriptions ne sont pas filtrées ici.
    - Le repli ne consulte que la source INJS_LMD. Une contradiction profil/mapping
      ou une valeur exacte partagée par plusieurs auditeurs masque les deux identifiants,
      sans modifier les données historiques. Cette lecture ne garantit pas l'unicité
      sous concurrence ; une valeur présente ne constitue pas une attestation QR.

    L'appelant fournit un registre à jour, idéalement verrouillé pour une écriture ;
    les lectures HTTP utilisent `lire_attendus_interop` avec contrôle optimiste.
    """
    if registre.est_en_quarantaine:
        raise PointageEnQuarantaine(registre.seance_uuid)
    cloture = (
        registre.statut == SeancePublicationRegistry.StatutPublication.CLOTUREE
        or registre.etat_pointage == SeancePublicationRegistry.EtatPointageExterne.CLOTUREE
    )
    if cloture or registre.est_protegee_hors_quarantaine:
        motif = "CLOTURE" if cloture else "DEBUT_POINTAGE"
        if registre.pk is None:
            raise InstantaneAttendusIndisponible(registre.seance_uuid)
        photos = list(registre.instantanes_attendus.filter(motif=motif).order_by("pk")[:2])
        if len(photos) != 1:
            raise InstantaneAttendusIndisponible(registre.seance_uuid)
        photo = photos[0]
        attendus = photo.attendus_json
        if (
            photo.version_seance != registre.version
            or not _liste_attendus_coherente(attendus)
            or photo.effectif != len(attendus)
        ):
            raise InstantaneAttendusIndisponible(registre.seance_uuid)
        return copy.deepcopy(attendus)

    # Une photographie de début sans état protégé est contradictoire. Ne pas
    # l'ignorer ni la remplacer par la composition courante du groupe.
    if registre.pk and registre.instantanes_attendus.filter(motif="DEBUT_POINTAGE").exists():
        raise InstantaneAttendusIndisponible(registre.seance_uuid)

    groupe_ids: list[int] = []
    gid_principal = (
        registre.seance.groupe_id if registre.seance_id and registre.seance else registre.groupe_principal_id
    )
    if gid_principal:
        groupe_ids.append(gid_principal)
    if registre.pk:
        for mg_id in registre.groupes_mutualises.values_list("pk", flat=True):
            if mg_id not in groupe_ids:
                groupe_ids.append(mg_id)

    if not groupe_ids:
        return []

    membres = (
        GroupeAuditeur.objects.filter(groupe_id__in=groupe_ids)
        .select_related("auditeur", "groupe")
        .order_by("auditeur__nom", "auditeur__prenom", "auditeur__matricule")
    )
    auditeur_ids = [m.auditeur_id for m in membres]
    profils_map = {
        p.auditeur_id: p
        for p in AuditeurProfilLMD.objects.filter(auditeur_id__in=auditeur_ids).select_related("niveau", "filiere")
    }
    ext_map = {
        m.syget_id: m
        for m in ExternalEntityMapping.objects.filter(
            entity_type=ExternalEntityMapping.EntityType.AUDITEUR,
            source_system=ExternalEntityMapping.SourceSystem.INJS_LMD,
            syget_id__in=auditeur_ids,
        )
    }
    # Les collisions peuvent concerner des personnes absentes de ce groupe.
    # Les deux sources sont comparées entre elles, sans prendre les mappings
    # d'autres systèmes ni révéler les identifiants dans les diagnostics.
    ids_candidats = {p.injs_participant_id for p in profils_map.values() if p.injs_participant_id}
    ids_candidats.update(m.external_id for m in ext_map.values() if m.external_id)
    uuids_candidats = {p.dossier_etudiant_uuid for p in profils_map.values() if p.dossier_etudiant_uuid}
    uuids_candidats.update(m.external_uuid for m in ext_map.values() if m.external_uuid)
    ids_partages = _identifiants_partages_entre_auditeurs(
        ids_candidats, champ_profil="injs_participant_id", champ_mapping="external_id"
    )
    uuids_partages = _identifiants_partages_entre_auditeurs(
        uuids_candidats, champ_profil="dossier_etudiant_uuid", champ_mapping="external_uuid"
    )

    seen: set[int] = set()
    attendus: list[dict[str, Any]] = []
    for ga in membres:
        aud = ga.auditeur
        if aud.pk in seen:
            continue
        seen.add(aud.pk)
        prof = profils_map.get(aud.pk)
        ext = ext_map.get(aud.pk)
        id_profil = prof.injs_participant_id if prof else ""
        id_mapping = ext.external_id if ext else ""
        uuid_profil = prof.dossier_etudiant_uuid if prof else None
        uuid_mapping = ext.external_uuid if ext else None
        contradiction = (
            (id_profil and id_mapping and id_profil != id_mapping)
            or (uuid_profil and uuid_mapping and uuid_profil != uuid_mapping)
            or id_profil in ids_partages
            or id_mapping in ids_partages
            or uuid_profil in uuids_partages
            or uuid_mapping in uuids_partages
        )
        # Ne pas composer ou attribuer une identité à partir d'enregistrements
        # contradictoires ou partagés. L'arbitrage et l'historique restent intacts.
        participant_id = "" if contradiction else (id_profil or id_mapping)
        dossier_uuid = None if contradiction else (uuid_profil or uuid_mapping)
        attendus.append(
            {
                "syget_auditeur_id": aud.pk,
                "matricule": aud.matricule,
                "nom": aud.nom,
                "prenom": aud.prenom,
                "grade": aud.grade,
                "groupe_syget_id": ga.groupe_id,
                "groupe_nom": ga.groupe.nom,
                "niveau_lmd": prof.niveau.code if (prof and prof.niveau_id) else "",
                "filiere_code": prof.filiere.code if (prof and prof.filiere_id) else "",
                "statut_etudiant": prof.statut_etudiant if prof else "INSCRIT",
                "injs_participant_id": participant_id,
                "dossier_etudiant_uuid": str(dossier_uuid) if dossier_uuid else None,
            }
        )
    return attendus


def _formation_module_pour_seance(formation_id: int, module_id: int | None, date):
    """Résout l'occurrence par date ; indique si plusieurs occurrences restent ambiguës."""
    if not module_id:
        return None, False
    occurrences = list(
        FormationModule.objects.filter(formation_id=formation_id, module_id=module_id).select_related(
            "periode__profil_lmd__semestre"
        )
    )
    fm = occurrence_pour_date(occurrences, date)
    return fm, len(occurrences) > 1 and fm is None


def _enrichir_qualification_lmd_registre(registre: SeancePublicationRegistry, seance: Seance) -> None:
    """Relie automatiquement `ue`, `ecue` et `type_seance` à la bonne occurrence."""
    fm, ambigu = _formation_module_pour_seance(seance.groupe.formation_id, seance.module_id, seance.date)
    if ambigu:
        # Conserver les données du registre ; le payload masquera la qualification ambiguë.
        return
    if fm is not None:
        fm_prof = FormationModuleProfilLMD.objects.filter(formation_module=fm).select_related("ue", "ecue").first()
        if fm_prof is not None:
            registre.ue = fm_prof.ue or (fm_prof.ecue.ue if fm_prof.ecue_id else None)
            registre.ecue = fm_prof.ecue
            registre.type_seance = fm_prof.type_seance_par_defaut
            return
    profil_periode = getattr(fm.periode, "profil_lmd", None) if fm else None
    if profil_periode and profil_periode.semestre_id:
        if registre.ue_id and registre.ue.semestre_id != profil_periode.semestre_id:
            registre.ue = None
            registre.ecue = None
        elif registre.ecue_id and registre.ecue.ue.semestre_id != profil_periode.semestre_id:
            registre.ue = None
            registre.ecue = None
    if registre.ecue_id is None and seance.module_id:
        ecues = ECUERef.objects.filter(module_syget_id=seance.module_id).select_related("ue")
        if profil_periode and profil_periode.semestre_id:
            ecues = ecues.filter(ue__semestre_id=profil_periode.semestre_id)
        ecue_auto = ecues.first()
        if ecue_auto is not None:
            registre.ecue = ecue_auto
            registre.ue = ecue_auto.ue


def _cle_logique_disponible(seance: Seance, rang: int) -> str:
    """Éviter une collision visible avec les registres rattachés au groupe.

    L'appelant verrouille le groupe pour sérialiser les choix par ce service sur
    PostgreSQL. Cela ne remplace pas une contrainte face aux écritures directes.
    """
    cles_existantes = set(
        SeancePublicationRegistry.objects.filter(seance__groupe_id=seance.groupe_id).values_list(
            "cle_logique", flat=True
        )
    )
    cle = _construire_cle_logique(seance.groupe.formation_id, seance.groupe_id, seance.module_id, rang)
    if cle in cles_existantes:
        rang = 1
        while cle in cles_existantes:
            cle = _construire_cle_logique(seance.groupe.formation_id, seance.groupe_id, seance.module_id, rang)
            rang += 1
    return cle


def _verrouiller_registre_courant(seance: Seance) -> SeancePublicationRegistry | None:
    """Relire le registre sous verrou, ou verrouiller sa séance avant une création.

    À appeler dans une transaction. La seconde lecture couvre les créations
    concurrentes qui passent par ce protocole ; elle ne verrouille pas une ligne
    absente contre les écritures qui contournent les services.
    """
    registres = SeancePublicationRegistry.objects.select_for_update()
    reg = registres.filter(seance_id=seance.pk).first()
    if reg is None:
        if not Seance.objects.select_for_update().filter(pk=seance.pk).exists():
            raise ValidationError("La séance n'existe plus ; recommencez l'opération.")
        reg = registres.filter(seance_id=seance.pk).first()
    return reg


@transaction.atomic
def synchroniser_snapshot_registre(
    seance: Seance,
    *,
    rang: int = 1,
    registre_existant: SeancePublicationRegistry | None = None,
) -> SeancePublicationRegistry:
    """Crée ou met à jour le registre, en relisant les lignes existantes sous verrou.

    Le verrou est conservé jusqu'à la fin de la transaction de l'appelant. Si
    aucun registre n'existe, verrouille la séance puis cherche à nouveau : cela
    sérialise les créations qui utilisent ce même chemin sur PostgreSQL.
    """
    if registre_existant is not None:
        reg = SeancePublicationRegistry.objects.select_for_update().filter(pk=registre_existant.pk).first()
        if reg is None or reg.seance_id not in (None, seance.pk):
            raise ValidationError("Le registre de la séance a changé ; recommencez l'opération.")
    else:
        reg = _verrouiller_registre_courant(seance)
    if reg and reg.est_en_quarantaine:
        raise PointageEnQuarantaine(reg.seance_uuid)
    if reg and reg.est_protegee_hors_quarantaine:
        raise SeanceVerrouilleeError("Séance ouverte, pointée ou clôturée : mise à jour du registre interdite.")
    # Ne pas réécrire ni publier un registre prétendument neuf qui possède
    # déjà des traces. Le contrôle est effectué après sa relecture sous verrou.
    if reg and (not reg.est_publiee_au_moins_une_fois or reg.statut == reg.StatutPublication.BROUILLON):
        _verifier_brouillon_sans_historique(reg)
    # Même un rejeu de publication ne doit pas synchroniser un registre dont
    # la photo de début contredit l'état non protégé ; l'historique est suspect.
    if reg and reg.instantanes_attendus.filter(motif="DEBUT_POINTAGE").exists():
        raise InstantaneAttendusIndisponible(reg.seance_uuid)
    # Avant d'écraser le snapshot ou d'émettre un événement successeur, vérifier
    # l'événement courant sous le même verrou que les autres transitions. Ce
    # contrôle est partiel : il ne valide ni les versions anciennes ni les
    # écritures directes qui ne prennent pas ce verrou.
    if reg and reg.statut != reg.StatutPublication.BROUILLON:
        # Un statut inconnu ne doit pas contourner ce contrôle.
        _evenement_rejeu_publication(reg)
    # Relire après l'éventuelle attente du verrou, et non depuis l'instance
    # passée par l'appelant qui peut être périmée.
    seance_full = Seance.objects.select_related("groupe__formation", "module", "salle", "formateur_referentiel").get(
        pk=seance.pk
    )
    if reg is None or not reg.cle_logique:
        # Sérialiser l'attribution des clés pour les séances distinctes du même
        # groupe qui utilisent ce service. Aucune contrainte ne protège les
        # écritures directes ou les données historiques contradictoires.
        Groupe.objects.select_for_update().get(pk=seance_full.groupe_id)
    if reg is None:
        reg = SeancePublicationRegistry(
            seance=seance_full,
            formation=seance_full.groupe.formation,
            groupe_principal=seance_full.groupe,
            module=seance_full.module,
            cle_logique=_cle_logique_disponible(seance_full, rang),
            statut=SeancePublicationRegistry.StatutPublication.BROUILLON,
            version=1,
        )
    else:
        reg.seance = seance_full
        reg.formation = seance_full.groupe.formation
        reg.groupe_principal = seance_full.groupe
        reg.module = seance_full.module
        if not reg.cle_logique:
            reg.cle_logique = _cle_logique_disponible(seance_full, rang)

    _enrichir_qualification_lmd_registre(reg, seance_full)
    reg.snapshot_date = seance_full.date
    reg.snapshot_heure_debut = seance_full.heure_debut
    reg.snapshot_heure_fin = seance_full.heure_fin
    reg.snapshot_salle_id = seance_full.salle_id
    reg.snapshot_salle_nom = seance_full.salle_nom or ""
    reg.snapshot_formateur_id = seance_full.formateur_referentiel_id
    reg.snapshot_formateur_numero = seance_full.formateur_numero or ""
    nom_formateur = f"{seance_full.formateur_nom} {seance_full.formateur_prenom}".strip()
    if len(nom_formateur) > reg._meta.get_field("snapshot_formateur_nom").max_length:
        # Certaines anciennes bases SQLite peuvent contenir des champs source
        # hors de leurs limites. Refuser plutôt que tronquer ou planter en PG.
        raise ValidationError("Nom complet du formateur trop long pour le registre interop.")
    reg.snapshot_formateur_nom = nom_formateur
    reg.save()
    return reg


def _snapshot_depuis_evenement_cloture(registre: SeancePublicationRegistry) -> dict[str, Any]:
    """Lire la photographie émise, sans reconstruire l'histoire depuis les référentiels.

    Un registre historique sans événement de clôture exploitable est refusé :
    les champs actuels ou un ancien dernier_payload ne prouvent pas les valeurs
    à la clôture. L'événement et sa copie JSON ne sont jamais modifiés ici.
    """
    erreur = InstantaneClotureIndisponible(registre.seance_uuid)
    if registre.pk is None:
        raise erreur
    evenements = list(
        registre.evenements_sync.filter(event_type=SyncOutboxEvent.EventType.SEANCE_CLOTUREE).order_by("pk")[:2]
    )
    if len(evenements) != 1:
        raise erreur
    evenement = evenements[0]
    payload = evenement.payload
    if not isinstance(payload, dict):
        raise erreur
    attendus = payload.get("attendus")
    if not isinstance(attendus, dict):
        raise erreur
    liste = attendus.get("liste")
    cle_cloture = f"syget:{registre.seance_uuid}:v{registre.version}:SEANCE_CLOTUREE"
    champs_objets = {
        "contexte_academique": {
            "est_cursus_lmd",
            "annee_academique",
            "filiere",
            "parcours",
            "formation",
            "niveau",
            "semestre",
            "ue",
            "ecue",
            "module",
        },
        "programmation": {"date", "heure_debut", "heure_fin", "duree_minutes", "type_seance"},
        "enseignant": {"syget_formateur_id", "numero_badge", "injs_formateur_id", "nom", "prenom", "email"},
        "salle": {
            "syget_salle_id",
            "injs_salle_id",
            "site_nom",
            "batiment_nom",
            "salle_nom",
            "type_lieu",
            "geolocalisation",
        },
        "annulation": {"annulee", "motif", "seance_origine_uuid"},
    }
    if (
        evenement.seance_version != registre.version
        or evenement.idempotency_key != cle_cloture
        or payload.get("idempotency_key") != cle_cloture
        or payload.get("source") != "SYGET-INJS"
        or payload.get("event_type") != "SEANCE_CLOTUREE"
        or payload.get("seance_uuid") != str(registre.seance_uuid)
        or type(payload.get("version")) is not int
        or payload.get("version") != registre.version
        or payload.get("statut") != "CLOTUREE"
        or payload.get("etat_pointage") != "CLOTUREE"
        or "seance_syget_id" not in payload
        or not all(
            isinstance(payload.get(champ), dict) and requis.issubset(payload[champ])
            for champ, requis in champs_objets.items()
        )
        or not isinstance(payload.get("groupes"), list)
        or not all(
            isinstance(groupe, dict)
            and {"syget_groupe_id", "injs_groupe_id", "nom", "type_groupe", "groupe_parent_id"}.issubset(groupe)
            for groupe in payload["groupes"]
        )
        or not isinstance(payload.get("est_mutualisee"), bool)
        or payload["est_mutualisee"] != (len(payload["groupes"]) > 1)
        or not _liste_attendus_coherente(liste)
        or type(attendus.get("effectif")) is not int
        or attendus.get("effectif") != len(liste)
        or attendus.get("endpoint") != f"/api/interop/seances/{registre.seance_uuid}/etudiants-attendus/"
    ):
        raise erreur
    snapshot = copy.deepcopy(payload)
    snapshot["event_type"] = "SNAPSHOT"
    snapshot["idempotency_key"] = f"syget:{registre.seance_uuid}:v{registre.version}:SNAPSHOT"
    return snapshot


def _construire_payload_dynamique(
    registre: SeancePublicationRegistry,
    *,
    event_type: str,
) -> dict[str, Any]:
    """Construire un payload depuis les données visibles à cet instant."""
    seance = registre.seance
    formation = registre.formation
    f_prof = (
        FormationProfilLMD.objects.filter(formation=formation)
        .select_related("annee_academique", "filiere", "parcours", "niveau", "maquette")
        .first()
    )

    semestre_dict = None
    date_seance = seance.date if seance else registre.snapshot_date
    fm, ambigu = _formation_module_pour_seance(formation.pk, registre.module_id, date_seance)
    if fm and fm.periode_id:
        p_prof = getattr(fm.periode, "profil_lmd", None)
        semestre_dict = {
            "periode_syget_id": fm.periode_id,
            "periode_libelle": fm.periode.libelle,
            "numero": p_prof.semestre.numero if (p_prof and p_prof.semestre_id) else None,
            "code": p_prof.semestre.code if (p_prof and p_prof.semestre_id) else "",
            "libelle_lmd": p_prof.semestre.libelle if (p_prof and p_prof.semestre_id) else "",
        }
    elif not ambigu and registre.ue_id and registre.ue.semestre_id:
        semestre_dict = {
            "periode_syget_id": None,
            "periode_libelle": "",
            "numero": registre.ue.semestre.numero,
            "code": registre.ue.semestre.code,
            "libelle_lmd": registre.ue.semestre.libelle,
        }

    # Groupes & sous-groupes
    groupes_objs: list[Groupe] = []
    if seance and seance.groupe_id:
        groupes_objs.append(seance.groupe)
    elif registre.groupe_principal_id:
        groupes_objs.append(registre.groupe_principal)
    if registre.pk:
        for mg in registre.groupes_mutualises.all():
            if all(g.pk != mg.pk for g in groupes_objs):
                groupes_objs.append(mg)

    groupes_payload = []
    for g in groupes_objs:
        gp = GroupeProfilLMD.objects.filter(groupe=g).first()
        groupes_payload.append(
            {
                "syget_groupe_id": g.pk,
                "injs_groupe_id": gp.injs_groupe_id if gp else "",
                "nom": g.nom,
                "type_groupe": gp.type_groupe if gp else "TD",
                "groupe_parent_id": gp.groupe_parent_id if gp else None,
            }
        )

    # Salle & Géofencing
    salle_id = seance.salle_id if seance else registre.snapshot_salle_id
    salle_prof = SalleProfilINJS.objects.filter(salle_id=salle_id).first() if salle_id else None
    geoloc = None
    if salle_prof and salle_prof.a_coordonnees_gps:
        geoloc = {
            "latitude": float(salle_prof.latitude),
            "longitude": float(salle_prof.longitude),
            "rayon_tolerance_m": salle_prof.rayon_geofence_m,
            "actif": salle_prof.geofence_actif,
        }

    # Formateur / Enseignant
    formateur_id = seance.formateur_referentiel_id if seance else registre.snapshot_formateur_id
    form_prof = FormateurProfilLMD.objects.filter(formateur_id=formateur_id).first() if formateur_id else None

    s_date = seance.date if seance else registre.snapshot_date
    s_debut = seance.heure_debut if seance else registre.snapshot_heure_debut
    s_fin = seance.heure_fin if seance else registre.snapshot_heure_fin
    duree = (
        seance.duree_minutes
        if seance
        else (
            int(
                (
                    datetime.datetime.combine(datetime.date.today(), s_fin)
                    - datetime.datetime.combine(datetime.date.today(), s_debut)
                ).total_seconds()
                // 60
            )
            if (s_debut and s_fin)
            else 0
        )
    )

    attendus = resoudre_auditeurs_attendus(registre)
    idempotency_key = f"syget:{registre.seance_uuid}:v{registre.version}:{event_type}"

    return {
        "idempotency_key": idempotency_key,
        "event_type": event_type,
        "source": "SYGET-INJS",
        "seance_uuid": str(registre.seance_uuid),
        "seance_syget_id": seance.pk if seance else None,
        "version": registre.version,
        "statut": registre.statut,
        "etat_pointage": registre.etat_pointage,
        "contexte_academique": {
            "est_cursus_lmd": bool(f_prof and f_prof.est_cursus_lmd),
            "annee_academique": (
                {
                    "syget_id": f_prof.annee_academique_id,
                    "code": f_prof.annee_academique.code,
                    "injs_id": f_prof.annee_academique.injs_external_id,
                }
                if (f_prof and f_prof.annee_academique_id)
                else None
            ),
            "filiere": (
                {
                    "code": f_prof.filiere.code,
                    "sigle": f_prof.filiere.sigle,
                    "libelle": f_prof.filiere.libelle,
                }
                if (f_prof and f_prof.filiere_id)
                else None
            ),
            "parcours": (
                {
                    "code": f_prof.parcours.code,
                    "intitule": f_prof.parcours.intitule,
                }
                if (f_prof and f_prof.parcours_id)
                else None
            ),
            "formation": {
                "syget_id": formation.pk,
                "injs_formation_id": f_prof.injs_formation_id if f_prof else "",
                "intitule": formation.intitule,
                "type_formation": formation.type_formation.code,
                "vague": formation.vague,
            },
            "niveau": (
                {"code": f_prof.niveau.code, "libelle": f_prof.niveau.libelle}
                if (f_prof and f_prof.niveau_id)
                else None
            ),
            "semestre": semestre_dict,
            "ue": (
                {
                    "code_technique": registre.ue.code_technique,
                    "cle_source": registre.ue.cle_source,
                    "intitule": registre.ue.intitule,
                    "credits_ects": registre.ue.credits_ects,
                }
                if registre.ue_id and not ambigu
                else None
            ),
            "ecue": (
                {
                    "code_technique": registre.ecue.code_technique,
                    "intitule": registre.ecue.intitule,
                }
                if registre.ecue_id and not ambigu
                else None
            ),
            "module": (
                {"syget_id": registre.module_id, "titre": registre.module.titre} if registre.module_id else None
            ),
        },
        "programmation": {
            "date": s_date.isoformat() if s_date else None,
            "heure_debut": s_debut.strftime("%H:%M") if s_debut else None,
            "heure_fin": s_fin.strftime("%H:%M") if s_fin else None,
            "duree_minutes": duree,
            "type_seance": registre.type_seance,
        },
        "enseignant": {
            "syget_formateur_id": formateur_id,
            "numero_badge": (seance.formateur_numero if seance else registre.snapshot_formateur_numero) or "",
            "injs_formateur_id": form_prof.injs_formateur_id if form_prof else "",
            "nom": seance.formateur_nom if seance else registre.snapshot_formateur_nom,
            "prenom": seance.formateur_prenom if seance else "",
            "email": seance.formateur_email if seance else "",
        },
        "groupes": groupes_payload,
        "est_mutualisee": len(groupes_payload) > 1,
        "salle": {
            "syget_salle_id": salle_id,
            "injs_salle_id": salle_prof.injs_salle_id if salle_prof else "",
            "site_nom": seance.site_nom if seance else "",
            "batiment_nom": seance.batiment_nom if seance else "",
            "salle_nom": seance.salle_nom if seance else registre.snapshot_salle_nom,
            "type_lieu": salle_prof.type_lieu if salle_prof else "COURS",
            "geolocalisation": geoloc,
        },
        "attendus": {
            "effectif": len(attendus),
            "endpoint": f"/api/interop/seances/{registre.seance_uuid}/etudiants-attendus/",
            "liste": attendus,
        },
        "annulation": {
            "annulee": registre.statut == SeancePublicationRegistry.StatutPublication.ANNULEE,
            "motif": registre.motif_annulation,
            "seance_origine_uuid": str(registre.seance_origine.seance_uuid) if registre.seance_origine_id else None,
        },
    }


def _est_cloture(registre: SeancePublicationRegistry) -> bool:
    return (
        registre.statut == SeancePublicationRegistry.StatutPublication.CLOTUREE
        or registre.etat_pointage == SeancePublicationRegistry.EtatPointageExterne.CLOTUREE
    )


def _etat_pour_lecture(registre: SeancePublicationRegistry):
    if registre.pk is None:
        return None
    return (
        SeancePublicationRegistry.objects.using(registre._state.db or "default")
        .filter(pk=registre.pk)
        .values_list("statut", "etat_pointage", "version", "nb_pointages_signales", "quarantaine_pointage_at")
        .first()
    )


def _lecture_interop_coherente(registre, lire_courant, lire_cloture):
    """Refuser une lecture périmée lors d'un changement de l'état du registre.

    Le contrôle optimiste inclut la quarantaine et couvre aussi la lecture de
    clôture sous READ COMMITTED. Il ne sérialise pas les mutations indépendantes
    des référentiels ou appartenances, ni celles après la dernière vérification.
    """

    def etat_instance():
        return (
            registre.statut,
            registre.etat_pointage,
            registre.version,
            registre.nb_pointages_signales,
            registre.quarantaine_pointage_at,
        )

    def rafraichir():
        try:
            registre.refresh_from_db()
        except SeancePublicationRegistry.DoesNotExist:
            raise LectureInteropConcurrente(registre.seance_uuid) from None

    def refuser_quarantaine():
        if registre.est_en_quarantaine:
            raise PointageEnQuarantaine(registre.seance_uuid)

    def cloture_verifiee():
        avant_cloture = etat_instance()
        resultat = lire_cloture(registre)
        if _etat_pour_lecture(registre) != avant_cloture:
            rafraichir()
            refuser_quarantaine()
            raise LectureInteropConcurrente(registre.seance_uuid)
        # Une notification seule peut être apparue sans modifier l'état du
        # registre : refuser aussi cette anomalie après la construction.
        refuser_quarantaine()
        return resultat

    etat = _etat_pour_lecture(registre)
    if etat is None:
        raise LectureInteropConcurrente(registre.seance_uuid)
    if etat != etat_instance():
        rafraichir()
    refuser_quarantaine()
    if registre.statut == SeancePublicationRegistry.StatutPublication.BROUILLON:
        raise LectureInteropConcurrente(registre.seance_uuid)
    if _est_cloture(registre):
        return cloture_verifiee()

    avant = etat_instance()

    def gerer_changement(apres):
        if apres and apres[4] is not None:
            rafraichir()
            refuser_quarantaine()
        if apres and (
            apres[0] == SeancePublicationRegistry.StatutPublication.CLOTUREE
            or apres[1] == SeancePublicationRegistry.EtatPointageExterne.CLOTUREE
        ):
            rafraichir()
            refuser_quarantaine()
            if _est_cloture(registre):
                return cloture_verifiee()
        raise LectureInteropConcurrente(registre.seance_uuid)

    try:
        resultat = lire_courant(registre)
    except InstantaneAttendusIndisponible:
        # Une ouverture peut avoir commité sa photographie après la lecture du
        # registre : ce n'est pas nécessairement une incohérence historique.
        apres = _etat_pour_lecture(registre)
        if apres != avant:
            return gerer_changement(apres)
        raise
    apres = _etat_pour_lecture(registre)
    if apres != avant:
        return gerer_changement(apres)
    refuser_quarantaine()
    return resultat


def construire_payload_synchronisation(
    registre: SeancePublicationRegistry,
    *,
    event_type: str,
) -> dict[str, Any]:
    """Construire un événement ou consulter la photographie émise à la clôture.

    Un SNAPSHOT clôturé reprend l'événement de clôture existant ou refuse un
    historique manquant/incohérent. Les autres événements sont construits depuis
    les données visibles au moment de leur émission.
    """
    if event_type != "SNAPSHOT":
        return _construire_payload_dynamique(registre, event_type=event_type)
    return _lecture_interop_coherente(
        registre,
        lambda reg: _construire_payload_dynamique(reg, event_type="SNAPSHOT"),
        _snapshot_depuis_evenement_cloture,
    )


def lire_attendus_interop(registre: SeancePublicationRegistry):
    """Lire les attendus courants ou ceux de l'événement de clôture."""

    def courant(reg):
        return reg.statut, reg.version, resoudre_auditeurs_attendus(reg)

    def cloture(reg):
        payload = _snapshot_depuis_evenement_cloture(reg)
        return payload["statut"], payload["version"], payload["attendus"]["liste"]

    return _lecture_interop_coherente(registre, courant, cloture)


@transaction.atomic
def _emettre_evenement_outbox(
    registre: SeancePublicationRegistry,
    event_type: str,
) -> SyncOutboxEvent:
    """Émettre l'événement d'une nouvelle transition, jamais réutiliser sa clé.

    Les rejeux publics sont décidés avant cette fonction. Une clé occupée, même
    par un événement apparemment identique, ne prouve pas que la transition
    courante a été appliquée : refuser sans remplacer l'événement ni le dernier
    payload. L'unicité en base et get_or_create couvrent aussi une insertion
    concurrente qui gagne la clé ; l'appelant doit annuler toute sa transition.
    """
    payload = construire_payload_synchronisation(registre, event_type=event_type)
    evt, cree = SyncOutboxEvent.objects.get_or_create(
        idempotency_key=payload["idempotency_key"],
        defaults={
            "registre": registre,
            "event_type": event_type,
            "seance_version": registre.version,
            "payload": payload,
            "statut_livraison": SyncOutboxEvent.DeliveryStatus.PENDING,
        },
    )
    if not cree:
        raise CleOutboxDejaUtilisee(registre.seance_uuid)
    registre.dernier_payload = payload
    registre.save(update_fields=["dernier_payload", "updated_at"])
    return evt


def _evenement_rejeu_publication(registre: SeancePublicationRegistry) -> SyncOutboxEvent:
    """Contrôler l'événement courant d'un registre publié, sans rien réparer.

    La fonction sert au rejeu des publications actives et, avant d'autres
    transitions, aux registres actifs, dépubliés, annulés ou clôturés. Pour une
    écriture, l'appelant détient le verrou du registre. L'audit peut aussi
    appeler ce contrôle en lecture seule, sans instantané global. Les métadonnées
    et le dernier payload sont vérifiés, pas toute la validité du contenu métier,
    les versions antérieures ou la réception distante.
    """
    erreur = HistoriquePublicationIncoherent(registre.seance_uuid)
    types_admis = {
        SeancePublicationRegistry.StatutPublication.PUBLIEE: {
            SyncOutboxEvent.EventType.SEANCE_PUBLIEE,
            SyncOutboxEvent.EventType.SEANCE_REPROGRAMMEE,
        },
        SeancePublicationRegistry.StatutPublication.MODIFIEE: {SyncOutboxEvent.EventType.SEANCE_MODIFIEE},
        SeancePublicationRegistry.StatutPublication.DEPUBLIEE: {SyncOutboxEvent.EventType.SEANCE_DEPUBLIEE},
        SeancePublicationRegistry.StatutPublication.ANNULEE: {SyncOutboxEvent.EventType.SEANCE_ANNULEE},
        SeancePublicationRegistry.StatutPublication.CLOTUREE: {SyncOutboxEvent.EventType.SEANCE_CLOTUREE},
    }
    if (
        registre.pk is None
        or registre.statut not in types_admis
        or not registre.est_publiee_au_moins_une_fois
        or registre.version < 1
        or registre.etat_pointage not in SeancePublicationRegistry.EtatPointageExterne.values
        or (
            registre.statut == SeancePublicationRegistry.StatutPublication.CLOTUREE
            and registre.etat_pointage != SeancePublicationRegistry.EtatPointageExterne.CLOTUREE
        )
    ):
        raise erreur
    evenements = registre.evenements_sync
    courants = list(evenements.filter(seance_version=registre.version).order_by("pk")[:2])
    if len(courants) != 1 or evenements.filter(seance_version__gt=registre.version).exists():
        raise erreur
    if registre.statut != SeancePublicationRegistry.StatutPublication.CLOTUREE and (
        evenements.filter(event_type=SyncOutboxEvent.EventType.SEANCE_CLOTUREE).exists()
        or registre.instantanes_attendus.filter(motif="CLOTURE").exists()
    ):
        raise erreur
    evenement = courants[0]
    payload = evenement.payload
    cle = f"syget:{registre.seance_uuid}:v{registre.version}:{evenement.event_type}"
    if (
        evenement.event_type not in types_admis[registre.statut]
        or evenement.idempotency_key != cle
        or not isinstance(payload, dict)
        or payload.get("idempotency_key") != cle
        or payload.get("source") != "SYGET-INJS"
        or payload.get("event_type") != evenement.event_type
        or payload.get("seance_uuid") != str(registre.seance_uuid)
        or type(payload.get("version")) is not int
        or payload.get("version") != registre.version
        or payload.get("statut") != registre.statut
        or payload.get("etat_pointage") not in SeancePublicationRegistry.EtatPointageExterne.values
        or "seance_syget_id" not in payload
    ):
        raise erreur
    try:
        # Une égalité Python seule confond notamment True et 1. Comparer les
        # représentations JSON normalisées préserve cette distinction, sans
        # prétendre retrouver les octets envoyés historiquement.
        options = {"sort_keys": True, "separators": (",", ":"), "allow_nan": False}
        identiques = json.dumps(payload, **options) == json.dumps(registre.dernier_payload, **options)
    except (TypeError, ValueError, RecursionError):
        raise erreur from None
    if not identiques:
        raise erreur
    if registre.statut == SeancePublicationRegistry.StatutPublication.CLOTUREE:
        try:
            _snapshot_depuis_evenement_cloture(registre)
        except InstantaneClotureIndisponible:
            raise erreur from None
    return evenement


@transaction.atomic
def publier_seance(
    seance: Seance,
    *,
    actor=None,
    rang: int = 1,
    verifier_acces: Callable[[list[int]], None] | None = None,
) -> tuple[SeancePublicationRegistry, SyncOutboxEvent]:
    """
    Publie une séance SYGET vers Présences QR (S01, S02, S09).
    - Si déjà active, réutilise son événement courant après des contrôles partiels (S10), sans resynchroniser.
      Ce rejeu ne garantit pas l'absence de changement hors protocole ni une réception distante.
    - Après dépublication (`DEPUBLIEE`), incrémente la version et réémet (S09).
    - Si liée à une `seance_origine` annulée, émet `SEANCE_REPROGRAMMEE`, sinon `SEANCE_PUBLIEE`.
    """
    # Relire aussi après l'attente de la séance si le registre était absent :
    # une première publication concurrente peut l'avoir créé entre-temps. Le
    # rejeu doit alors être décidé avant toute synchronisation du snapshot.
    existant = _verrouiller_registre_courant(seance)
    if verifier_acces is not None:
        # Les vues à périmètre limité relisent leurs droits après ce verrou ;
        # les autres appelants restent responsables de leurs propres droits.
        verifier_acces([seance.pk])
    if existant and existant.est_en_quarantaine:
        raise PointageEnQuarantaine(existant.seance_uuid)
    if existant and existant.est_protegee_hors_quarantaine:
        if _est_cloture(existant):
            raise SeanceVerrouilleeError("Séance déjà clôturée : republication interdite.")
        resoudre_auditeurs_attendus(existant)
        if existant.statut not in {
            SeancePublicationRegistry.StatutPublication.PUBLIEE,
            SeancePublicationRegistry.StatutPublication.MODIFIEE,
        }:
            raise SeanceVerrouilleeError("Séance ouverte ou pointée : republication interdite.")
    if existant and existant.statut in {
        SeancePublicationRegistry.StatutPublication.PUBLIEE,
        SeancePublicationRegistry.StatutPublication.MODIFIEE,
    }:
        if (
            not existant.est_protegee_hors_quarantaine
            and existant.instantanes_attendus.filter(motif="DEBUT_POINTAGE").exists()
        ):
            raise InstantaneAttendusIndisponible(existant.seance_uuid)
        return existant, _evenement_rejeu_publication(existant)
    reg = synchroniser_snapshot_registre(seance, rang=rang, registre_existant=existant)
    return _publier_registre_synchronise(reg, actor=actor)


def _publier_registre_synchronise(
    reg: SeancePublicationRegistry, *, actor=None
) -> tuple[SeancePublicationRegistry, SyncOutboxEvent]:
    """Achever la publication après synchronisation et verrouillage dans la même transaction.

    Réservé aux services transactionnels ci-dessus et de reprogrammation. La
    reprogrammation ne rattache l'origine qu'après vérification de la cible et
    ne doit pas la commettre séparément de sa publication et de l'événement.
    """
    now = timezone.now()
    if reg.statut in {
        SeancePublicationRegistry.StatutPublication.PUBLIEE,
        SeancePublicationRegistry.StatutPublication.MODIFIEE,
    }:
        # Ne jamais fabriquer une transition de remplacement si l'historique
        # nécessaire au rejeu est absent ou contradictoire.
        return reg, _evenement_rejeu_publication(reg)

    if reg.est_publiee_au_moins_une_fois:
        reg.version += 1

    reg.statut = SeancePublicationRegistry.StatutPublication.PUBLIEE
    reg.est_publiee_au_moins_une_fois = True
    reg.motif_annulation = ""
    reg.published_at = now
    if actor and getattr(actor, "is_authenticated", False):
        reg.published_by = actor
    reg.save()

    attendus = resoudre_auditeurs_attendus(reg)
    InstantaneAttendusSeance.objects.create(
        registre=reg,
        version_seance=reg.version,
        motif="PUBLICATION",
        effectif=len(attendus),
        attendus_json=attendus,
    )

    evt_type = (
        SyncOutboxEvent.EventType.SEANCE_REPROGRAMMEE
        if reg.seance_origine_id
        else SyncOutboxEvent.EventType.SEANCE_PUBLIEE
    )
    evt = _emettre_evenement_outbox(reg, evt_type)
    return reg, evt


@transaction.atomic
def publier_planning_groupe(
    groupe: Groupe, *, actor=None, verifier_acces: Callable[[list[int]], None] | None = None
) -> list[SyncOutboxEvent]:
    """Publie l'ensemble des séances actives d'un groupe vers Présences QR.

    Si fourni, le contrôle d'accès porte sur la sélection après verrouillage ;
    il ne sérialise pas les changements de rôles ou toutes les écritures directes.
    Les autres appelants doivent appliquer leurs propres autorisations.
    """
    events: list[SyncOutboxEvent] = []
    seances = list(Seance.objects.filter(groupe=groupe).order_by("date", "heure_debut", "pk"))
    ids = [s.pk for s in seances]
    # Même ordre de verrouillage que la préparation de régénération pour les
    # registres déjà existants ; cela ne verrouille pas les lignes absentes.
    registres_verrouilles = dict(
        SeancePublicationRegistry.objects.select_for_update()
        .filter(seance_id__in=ids)
        .order_by("pk")
        .values_list("seance_id", "pk")
    )
    # Une première publication individuelle verrouille la séance avant le
    # groupe. Prendre toutes les séances du lot dans un ordre stable avant de
    # verrouiller ce groupe évite un cycle entre deux séances du même lot.
    # Cela ne verrouille pas les nouvelles séances créées après la sélection.
    list(Seance.objects.select_for_update().filter(pk__in=ids).order_by("pk").values_list("pk", flat=True))
    if verifier_acces is not None:
        # Une publication individuelle a pu créer un registre pendant l'attente
        # d'une séance. Refuser si la sélection a changé : prendre maintenant le
        # nouveau verrou inverserait l'ordre registre -> séance et pourrait se
        # bloquer avec une modification qui détient déjà ce registre.
        registres_actuels = dict(
            SeancePublicationRegistry.objects.filter(seance_id__in=ids).values_list("seance_id", "pk")
        )
        if registres_actuels != registres_verrouilles:
            raise SelectionPublicationConcurrente()
        verifier_acces(ids)
    par_module_rang: dict[int | None, int] = defaultdict(int)
    for s in seances:
        par_module_rang[s.module_id] += 1
        _, evt = publier_seance(s, actor=actor, rang=par_module_rang[s.module_id])
        events.append(evt)
    return events


@transaction.atomic
def enregistrer_modification_seance(
    seance: Seance,
    *,
    empreinte_avant: dict[str, Any] | None = None,
    confirmer_seance_proche: bool = False,
    maintenant: datetime.datetime | None = None,
) -> SyncOutboxEvent | None:
    """
    Met à jour le registre après modification d'une `Seance` (S03, S04, S05, S06, S17, S18, S19).
    - Si la séance est en `BROUILLON` : aucun événement n'est émis vers Présences QR (S01).
    - Si la séance est `PUBLIEE` ou `MODIFIEE` et qu'un champ significatif a changé :
      conserve le même `seance_uuid`, incrémente `version` et émet `SEANCE_MODIFIEE`.
    """
    # Les appelants qui modifient aussi Seance doivent englober sa sauvegarde
    # dans la même transaction et prendre ce verrou avant cette sauvegarde.
    registre_verrouille = SeancePublicationRegistry.objects.select_for_update().filter(seance_id=seance.pk).first()
    verifier_seance_modifiable(
        registre_verrouille or seance,
        confirmer_seance_proche=confirmer_seance_proche,
        maintenant=maintenant,
    )
    reg = synchroniser_snapshot_registre(seance, registre_existant=registre_verrouille)
    if reg.statut not in {
        SeancePublicationRegistry.StatutPublication.PUBLIEE,
        SeancePublicationRegistry.StatutPublication.MODIFIEE,
    }:
        return None

    empreinte_apres = _empreinte_metier_seance(seance, reg)
    if empreinte_avant is not None and empreinte_avant == empreinte_apres:
        return None

    reg.version += 1
    reg.statut = SeancePublicationRegistry.StatutPublication.MODIFIEE
    reg.save(update_fields=["version", "statut", "updated_at"])
    return _emettre_evenement_outbox(reg, SyncOutboxEvent.EventType.SEANCE_MODIFIEE)


@transaction.atomic
def depublier_seance(
    seance_or_registre: Seance | SeancePublicationRegistry,
    *,
    confirmer_seance_proche: bool = False,
    maintenant: datetime.datetime | None = None,
) -> SyncOutboxEvent:
    """Dépublie une séance publiée non pointée, sous le verrou du registre (S08)."""
    # Verrouiller AVANT de lire les garde-fous et utiliser la ligne fraîchement
    # lue : le callback de clôture prend ce même verrou sur PostgreSQL. Un objet
    # fourni par l'appelant peut être périmé même sans concurrence immédiate.
    registres = SeancePublicationRegistry.objects.select_for_update()
    if isinstance(seance_or_registre, SeancePublicationRegistry):
        reg = registres.filter(pk=seance_or_registre.pk).first()
    else:
        reg = registres.filter(seance_id=seance_or_registre.pk).first()
    if reg is None:
        raise ValidationError("Seule une séance actuellement publiée peut être dépubliée.")
    verifier_seance_modifiable(
        reg,
        confirmer_seance_proche=confirmer_seance_proche,
        maintenant=maintenant,
    )
    if not isinstance(seance_or_registre, SeancePublicationRegistry):
        reg = synchroniser_snapshot_registre(seance_or_registre, registre_existant=reg)
    if reg.statut not in {
        SeancePublicationRegistry.StatutPublication.PUBLIEE,
        SeancePublicationRegistry.StatutPublication.MODIFIEE,
    }:
        raise ValidationError("Seule une séance actuellement publiée peut être dépubliée.")
    if isinstance(seance_or_registre, SeancePublicationRegistry):
        # Le chemin avec une Seance a déjà fait ce contrôle dans le synchroniseur.
        _evenement_rejeu_publication(reg)

    reg.version += 1
    reg.statut = SeancePublicationRegistry.StatutPublication.DEPUBLIEE
    reg.save(update_fields=["version", "statut", "updated_at"])
    return _emettre_evenement_outbox(reg, SyncOutboxEvent.EventType.SEANCE_DEPUBLIEE)


def _brouillon_sans_historique(registre: SeancePublicationRegistry) -> bool:
    """Vérifier prudemment les indices qu'un brouillon peut porter une histoire."""
    return not (
        registre.est_publiee_au_moins_une_fois
        or registre.statut != SeancePublicationRegistry.StatutPublication.BROUILLON
        or registre.etat_pointage != SeancePublicationRegistry.EtatPointageExterne.AUCUN
        or registre.nb_pointages_signales != 0
        or registre.quarantaine_pointage_at is not None
        or registre.version != 1
        or registre.dernier_payload != {}
        or registre.published_at is not None
        or registre.published_by_id is not None
        or registre.motif_annulation
        or registre.seance_origine_id is not None
        or registre.reprogrammations.exists()
        or registre.instantanes_attendus.exists()
        or registre.evenements_sync.exists()
        or registre.notifications_pointage_quarantaine.exists()
    )


def _verifier_brouillon_sans_historique(registre: SeancePublicationRegistry) -> None:
    """Refuser une mutation de brouillon suspect sous le verrou du registre.

    Cette vérification ne répare rien et ne protège pas les écritures directes
    hors de ces services. Le verrou doit rester actif jusqu'à la fin de l'opération.
    """
    if not _brouillon_sans_historique(registre):
        raise HistoriqueBrouillonIncoherent(registre.seance_uuid)


@transaction.atomic
def annuler_ou_supprimer_seance(
    seance: Seance,
    *,
    motif: str = "Annulation administrative SYGET",
    confirmer_seance_proche: bool = False,
    maintenant: datetime.datetime | None = None,
) -> tuple[str, SyncOutboxEvent | None]:
    """
    Gère la suppression / annulation d'une séance selon son état de publication (S01, S07, S13, S18, S19) :
    - Si jamais publiée (`BROUILLON` ou aucun registre) : suppression classique SYGET, 0 événement QR.
    - Si déjà publiée (`PUBLIEE`/`MODIFIEE`) et non pointée : **annulation tracée** (`ANNULEE` + motif),
      émission de `SEANCE_ANNULEE` vers Présences QR, puis retrait du créneau actif dans `Seance`
      tout en conservant le `SeancePublicationRegistry` (`SET_NULL`) et son historique complet !
    """
    reg = SeancePublicationRegistry.objects.select_for_update().filter(seance_id=seance.pk).first()
    verifier_seance_modifiable(
        reg or seance,
        confirmer_seance_proche=confirmer_seance_proche,
        maintenant=maintenant,
    )
    if reg is None or not reg.est_publiee_au_moins_une_fois:
        if reg is not None:
            _verifier_brouillon_sans_historique(reg)
            reg.delete()
        seance.delete()
        return "SUPPRIMEE_BROUILLON", None

    reg = synchroniser_snapshot_registre(seance, registre_existant=reg)
    reg.version += 1
    reg.statut = SeancePublicationRegistry.StatutPublication.ANNULEE
    reg.motif_annulation = (motif or "Annulation administrative SYGET").strip()[:255]
    reg.seance = None
    reg.save()
    evt = _emettre_evenement_outbox(reg, SyncOutboxEvent.EventType.SEANCE_ANNULEE)
    seance.delete()
    return "ANNULEE_PUBLIEE", evt


@transaction.atomic
def reprogrammer_seance_annulee(
    registre_annule: SeancePublicationRegistry,
    nouvelle_seance: Seance,
    *,
    actor=None,
) -> tuple[SeancePublicationRegistry, SyncOutboxEvent]:
    """Publie une nouvelle séance, sans réattribuer une identité déjà utilisée (S09)."""
    cible_id = (
        SeancePublicationRegistry.objects.filter(seance_id=nouvelle_seance.pk).values_list("pk", flat=True).first()
    )
    ids = {identifiant for identifiant in (registre_annule.pk, cible_id) if identifiant is not None}
    registres = {
        reg.pk: reg for reg in SeancePublicationRegistry.objects.select_for_update().filter(pk__in=ids).order_by("pk")
    }
    origine = registres.get(registre_annule.pk)
    cible = registres.get(cible_id)
    if (
        origine is None
        or origine.statut != SeancePublicationRegistry.StatutPublication.ANNULEE
        or origine.est_verrouillee_par_pointage
    ):
        raise ValidationError("La reprogrammation requiert une origine annulée et sans pointage protégé.")
    if cible_id is not None and (cible is None or cible.seance_id != nouvelle_seance.pk):
        raise ValidationError("Le registre de la nouvelle séance a changé ; recommencez l'opération.")

    def verifier_nouvelle_cible(reg: SeancePublicationRegistry | None) -> None:
        if reg and (
            reg.pk == origine.pk
            or reg.statut != SeancePublicationRegistry.StatutPublication.BROUILLON
            or reg.est_publiee_au_moins_une_fois
            or reg.est_verrouillee_par_pointage
            or reg.seance_origine_id not in (None, origine.pk)
        ):
            raise ValidationError("La séance de reprogrammation doit être un brouillon non utilisé.")

    verifier_nouvelle_cible(cible)
    # Ne pas créer une nouvelle identité reliée à une annulation dont
    # l'événement courant est déjà contradictoire, après les contrôles habituels.
    _evenement_rejeu_publication(origine)
    nouveau_reg = synchroniser_snapshot_registre(nouvelle_seance, registre_existant=cible)
    # Si une cible est apparue depuis la première lecture, vérifier aussi l'état
    # que le synchroniseur vient de relire sous verrou avant d'écrire l'origine.
    verifier_nouvelle_cible(nouveau_reg)
    # L'origine est ajoutée après le contrôle du brouillon et enregistrée avec
    # sa publication, dans cette même transaction. Un brouillon préexistant
    # portant déjà cette trace reste suspect et est refusé par le synchroniseur.
    nouveau_reg.seance_origine = origine
    return _publier_registre_synchronise(nouveau_reg, actor=actor)


def _mettre_callback_en_quarantaine(
    reg,
    etat_pointage: str,
    nb_pointages: int,
    motif: str,
    *,
    conserver_date_manquante: bool = False,
    historique_outbox_incoherent: bool = False,
) -> CallbackEnQuarantaine:
    """Sous le verrou du registre, conserver le signal sans appliquer sa transition.

    La protection et la trace ne sont durables qu'après commit de la transaction
    englobante. Une erreur d'écriture les annule ensemble. Sans identifiant
    distant, le rejeu du même couple état/compteur ne crée pas de nouvelle ligne.
    Si une notification orpheline préexiste, préserver l'absence de date afin que
    l'audit ne perde pas cette incohérence ; seule la nouvelle trace est ajoutée.
    Le marqueur Outbox peut être ajouté à un couple déjà reçu, sans remplacer
    son motif ni prétendre que cette observation datait de sa première réception.
    """
    if reg.quarantaine_pointage_at is None and not conserver_date_manquante:
        reg.quarantaine_pointage_at = timezone.now()
        reg.save(update_fields=["quarantaine_pointage_at", "updated_at"])
    notification, _ = NotificationPointageEnQuarantaine.objects.get_or_create(
        registre=reg,
        etat_pointage=etat_pointage,
        nb_pointages=nb_pointages,
        defaults={"motif": motif, "historique_outbox_incoherent_observe": historique_outbox_incoherent},
    )
    if historique_outbox_incoherent and not notification.historique_outbox_incoherent_observe:
        notification.historique_outbox_incoherent_observe = True
        notification.save(update_fields=["historique_outbox_incoherent_observe"])
    return CallbackEnQuarantaine(str(reg.seance_uuid))


@transaction.atomic
def notifier_etat_pointage_depuis_presences_qr(
    seance_uuid: str,
    *,
    etat_pointage: str,
    nb_pointages: int = 0,
) -> SeancePublicationRegistry | CallbackEnQuarantaine:
    """Protège une séance dès son ouverture, son premier pointage ou sa clôture.

    Sans numéro de séquence externe, on conserve l'état le plus protecteur et le
    plus grand nombre signalé. Une clôture déjà enregistrée ne crée jamais un
    second instantané ni un second événement, même si une notification arrive
    en retard ou contient un nombre différent.

    Un signal sur un registre jamais publié ou dont l'historique nécessaire est
    contradictoire est conservé en quarantaine, sans appliquer sa transition.
    Le résultat distinct doit être traité comme un conflit, sans lever dans la
    transaction englobante : un rollback annulerait aussi cette protection.
    """
    etats = SeancePublicationRegistry.EtatPointageExterne
    ordre = {
        etats.AUCUN: 0,
        etats.OUVERTE_EN_COURS: 1,
        etats.DEJA_POINTEE: 2,
        etats.CLOTUREE: 3,
    }
    if not isinstance(etat_pointage, str) or etat_pointage not in ordre:
        raise ValidationError("État de pointage invalide.")
    # PositiveIntegerField a une plage portable de 0 à 2**31 - 1, notamment
    # sur PostgreSQL. Un booléen ou un flottant ne représente pas un compteur.
    if isinstance(nb_pointages, bool) or not isinstance(nb_pointages, int) or not 0 <= nb_pointages <= 2**31 - 1:
        raise ValidationError("Le nombre de pointages doit être un entier entre 0 et 2147483647.")

    # Sur PostgreSQL, ce verrou sérialise les notifications concurrentes de la
    # même séance jusqu'à la fin de la transaction (SQLite ne le garantit pas).
    reg = SeancePublicationRegistry.objects.select_for_update().get(seance_uuid=seance_uuid)
    historique_incoherent = False
    if reg.est_publiee_au_moins_une_fois or reg.statut in _STATUTS_AVEC_EVENEMENT_COURANT:
        try:
            if _est_cloture(reg) and reg.statut != reg.StatutPublication.CLOTUREE:
                raise HistoriquePublicationIncoherent(reg.seance_uuid)
            _evenement_rejeu_publication(reg)
        except HistoriquePublicationIncoherent:
            historique_incoherent = True

    def mettre_en_quarantaine(motif, *, conserver_date_manquante=False):
        return _mettre_callback_en_quarantaine(
            reg,
            etat_pointage,
            nb_pointages,
            motif,
            conserver_date_manquante=conserver_date_manquante,
            historique_outbox_incoherent=historique_incoherent,
        )

    if reg.est_en_quarantaine:
        motif = "QUARANTAINE_EXISTANTE"
        if reg.quarantaine_pointage_at is not None and not reg.notifications_pointage_quarantaine.exists():
            # Le nouveau signal rendrait l'absence indétectable par l'inventaire.
            # Consigner l'observation sur CE signal, sans inventer le précédent.
            # Les callbacks participants tiennent le verrou du registre ici.
            motif = NotificationPointageEnQuarantaine.MOTIF_ABSENCE_NOTIFICATION_OBSERVEE
        return mettre_en_quarantaine(motif, conserver_date_manquante=reg.quarantaine_pointage_at is None)
    # Même AUCUN/0 sur un registre jamais publié est contradictoire : l'UUID ne
    # devrait pas encore être connu du destinataire. Ne pas en déduire qu'un
    # pointage est avéré, ni effacer des traces déjà présentes.
    if not reg.est_publiee_au_moins_une_fois:
        return mettre_en_quarantaine("REGISTRE_JAMAIS_PUBLIE")
    if reg.statut == SeancePublicationRegistry.StatutPublication.BROUILLON:
        return mettre_en_quarantaine("BROUILLON_DEJA_PUBLIE")
    if reg.etat_pointage not in ordre:
        return mettre_en_quarantaine("ETAT_ENREGISTRE_INVALIDE")
    if reg.statut not in SeancePublicationRegistry.StatutPublication.values:
        return mettre_en_quarantaine("STATUT_ENREGISTRE_INVALIDE")

    deja_cloturee = _est_cloture(reg)
    # La quarantaine (avec ou sans horodatage) a déjà été contrôlée sous verrou.
    deja_protegee = reg.est_protegee_hors_quarantaine
    if not deja_cloturee and (
        reg.instantanes_attendus.filter(motif="CLOTURE").exists()
        or reg.evenements_sync.filter(event_type=SyncOutboxEvent.EventType.SEANCE_CLOTUREE).exists()
    ):
        return mettre_en_quarantaine("CLOTURE_SANS_ETAT")
    if not deja_protegee and reg.instantanes_attendus.filter(motif="DEBUT_POINTAGE").exists():
        return mettre_en_quarantaine("PHOTO_DEBUT_ORPHELINE")

    premiere_cloture = etat_pointage == etats.CLOTUREE and not deja_cloturee
    debut_pointage = (
        not deja_protegee
        and not premiere_cloture
        and (etat_pointage in {etats.OUVERTE_EN_COURS, etats.DEJA_POINTEE} or nb_pointages > 0)
    )

    # Avec une séance déjà protégée, ne jamais reconstituer un début de
    # pointage à partir des groupes actuels : l'historique peut avoir changé.
    # La clôture directe photographie les attendus visibles à sa réception.
    attendus = None
    try:
        if deja_protegee and not deja_cloturee:
            attendus = resoudre_auditeurs_attendus(reg)
        elif debut_pointage or premiere_cloture:
            attendus = resoudre_auditeurs_attendus(reg)
    except InstantaneAttendusIndisponible:
        # La lecture échoue avant toute autre écriture : consigner le signal et
        # verrouiller, sans reconstituer la photo ni modifier le dernier payload.
        return mettre_en_quarantaine("ATTENDUS_INCOHERENTS")

    if reg.statut in _STATUTS_AVEC_EVENEMENT_COURANT:
        # Un défaut déjà observé reste conservatoire même si une écriture hors
        # protocole le rend invisible entre les deux contrôles. À l'inverse, une
        # seconde lecture peut détecter une contradiction apparue depuis la
        # première, sans constituer une protection contre les écritures directes.
        if not historique_incoherent:
            try:
                if deja_cloturee and reg.statut != reg.StatutPublication.CLOTUREE:
                    raise HistoriquePublicationIncoherent(reg.seance_uuid)
                _evenement_rejeu_publication(reg)
            except HistoriquePublicationIncoherent:
                historique_incoherent = True
        if historique_incoherent:
            # Préserver le diagnostic de collision lorsque la clé de clôture
            # est déjà occupée ; l'ancienne vérification de clôture orpheline
            # et celle des attendus conservent, elles aussi, leur priorité.
            cle_cloture = f"syget:{reg.seance_uuid}:v{reg.version + 1}:SEANCE_CLOTUREE"
            if premiere_cloture and SyncOutboxEvent.objects.filter(idempotency_key=cle_cloture).exists():
                motif = NotificationPointageEnQuarantaine.MOTIF_COLLISION_CLE_OUTBOX
            else:
                motif = NotificationPointageEnQuarantaine.MOTIF_HISTORIQUE_OUTBOX_INCOHERENT
            # Il s'agit d'un callback réellement reçu, pas d'une notification
            # inventée pour une exception issue d'une autre transition.
            return mettre_en_quarantaine(motif)

    try:
        # Isoler TOUTE la transition dans un point de sauvegarde. Une collision
        # peut n'apparaître qu'à l'émission (y compris après une insertion
        # concurrente sur un autre registre) ; on doit annuler la photo et les
        # changements d'état avant d'enregistrer le callback en quarantaine.
        with transaction.atomic():
            if debut_pointage:
                InstantaneAttendusSeance.objects.create(
                    registre=reg,
                    version_seance=reg.version,
                    motif="DEBUT_POINTAGE",
                    effectif=len(attendus),
                    attendus_json=attendus,
                )

            etat_cible = etats.CLOTUREE if deja_cloturee else max((reg.etat_pointage, etat_pointage), key=ordre.get)
            nb_cible = max(reg.nb_pointages_signales, nb_pointages)

            champs_modifies = []
            if reg.etat_pointage != etat_cible:
                reg.etat_pointage = etat_cible
                champs_modifies.append("etat_pointage")
            if reg.nb_pointages_signales != nb_cible:
                reg.nb_pointages_signales = nb_cible
                champs_modifies.append("nb_pointages_signales")
            if (premiere_cloture or deja_cloturee) and reg.statut != reg.StatutPublication.CLOTUREE:
                reg.statut = reg.StatutPublication.CLOTUREE
                champs_modifies.append("statut")

            if premiere_cloture:
                reg.version += 1
                champs_modifies.append("version")

            if champs_modifies:
                reg.save(update_fields=[*champs_modifies, "updated_at"])

            if premiere_cloture:
                InstantaneAttendusSeance.objects.create(
                    registre=reg,
                    version_seance=reg.version,
                    motif="CLOTURE",
                    effectif=len(attendus),
                    attendus_json=attendus,
                )
                _emettre_evenement_outbox(reg, SyncOutboxEvent.EventType.SEANCE_CLOTUREE)
    except CleOutboxDejaUtilisee:
        # Le rollback du point de sauvegarde ne restaure pas l'objet Python.
        # Le verrou obtenu avant le point de sauvegarde reste détenu jusqu'à la
        # fin de la transaction PostgreSQL englobante.
        reg.refresh_from_db()
        return mettre_en_quarantaine(NotificationPointageEnQuarantaine.MOTIF_COLLISION_CLE_OUTBOX)
    return reg


# =============================================================================
# RÉCONCILIATION NON DESTRUCTIVE LORS D'UNE RÉGÉNÉRATION DE GROUPE (M12 / S13)
# =============================================================================


@dataclass(frozen=True)
class _RegistreAReattacher:
    registre: SeancePublicationRegistry
    empreinte_avant: dict[str, Any]


@dataclass
class _RegistresRegeneration:
    a_reattacher: dict[str, _RegistreAReattacher] = field(default_factory=dict)
    cles_reservees: set[str] = field(default_factory=set)


def _exiger_transaction_regeneration() -> None:
    if not transaction.get_connection().in_atomic_block:
        raise transaction.TransactionManagementError(
            "La préparation et la réconciliation doivent partager une transaction de régénération."
        )


def preparer_regeneration_groupe(groupe_id: int) -> tuple[list[Seance], _RegistresRegeneration]:
    """Prépare la régénération sans détacher les séances protégées.

    L'appelant doit conserver la *même* transaction jusqu'après la réconciliation.
    Sur PostgreSQL, les registres existants sont verrouillés par ordre de PK,
    puis les séances sont relues : une clôture ou modification ayant obtenu le
    verrou en premier est ainsi visible. Les lignes absentes ne sont pas verrouillées.
    Des clés logiques dupliquées sont refusées plutôt qu'arbitrées arbitrairement.
    """
    _exiger_transaction_regeneration()
    ids_initiaux = list(Seance.objects.filter(groupe_id=groupe_id).values_list("pk", flat=True))
    registres_par_seance = {
        r.seance_id: r
        for r in SeancePublicationRegistry.objects.select_for_update().filter(seance_id__in=ids_initiaux).order_by("pk")
    }
    # La première lecture des IDs a pu précéder l'attente d'un verrou. Ne pas
    # calculer l'empreinte ou supprimer une séance depuis cet ancien état.
    seances_existantes = list(
        Seance.objects.filter(groupe_id=groupe_id, pk__in=ids_initiaux)
        .select_related("groupe__formation", "module")
        .order_by("date", "heure_debut", "pk")
    )
    compteur_rang: dict[int | None, int] = defaultdict(int)
    cles_vues: set[str] = set()
    lignes = []
    for seance in seances_existantes:
        compteur_rang[seance.module_id] += 1
        reg = registres_par_seance.get(seance.pk)
        cle = ""
        if reg is not None:
            cle = reg.cle_logique or _construire_cle_logique(
                seance.groupe.formation_id, groupe_id, seance.module_id, compteur_rang[seance.module_id]
            )
            if cle in cles_vues:
                raise ValidationError(
                    "Régénération refusée : des clés logiques de séances sont dupliquées ; "
                    "un arbitrage administratif est nécessaire."
                )
            cles_vues.add(cle)
        lignes.append((seance, reg, cle))

    # Contrôler tout le lot AVANT le premier détachement. Si un appelant
    # intercepte un conflit à l'intérieur de sa transaction, les lignes
    # précédentes ne sont ainsi pas laissées dans un état partiellement préparé.
    # L'appelant doit toujours partager une transaction avec la réconciliation
    # et laisser les autres erreurs annuler l'opération complète.
    for _seance, reg, _cle in lignes:
        if reg and reg.est_en_quarantaine:
            raise PointageEnQuarantaine(reg.seance_uuid)
        if reg is None or reg.est_protegee_hors_quarantaine:
            continue
        if not reg.est_publiee_au_moins_une_fois or reg.statut == reg.StatutPublication.BROUILLON:
            _verifier_brouillon_sans_historique(reg)
        if reg.instantanes_attendus.filter(motif="DEBUT_POINTAGE").exists():
            raise InstantaneAttendusIndisponible(reg.seance_uuid)
        if reg.statut != reg.StatutPublication.BROUILLON:
            _evenement_rejeu_publication(reg)

    sanctuarisees: list[Seance] = []
    preparation = _RegistresRegeneration()
    ids_a_supprimer: list[int] = []
    for seance, reg, cle in lignes:
        if reg and reg.est_protegee_hors_quarantaine:
            sanctuarisees.append(seance)
            preparation.cles_reservees.add(cle)
            continue
        if reg is not None:
            empreinte = _empreinte_metier_seance(seance, reg)
            reg.cle_logique = cle
            reg.seance = None
            reg.save(update_fields=["cle_logique", "seance", "updated_at"])
            preparation.a_reattacher[cle] = _RegistreAReattacher(reg, empreinte)
        ids_a_supprimer.append(seance.pk)

    if ids_a_supprimer:
        Seance.objects.filter(pk__in=ids_a_supprimer).delete()
    return sanctuarisees, preparation


def reconcilier_registres_apres_regeneration(
    groupe_id: int,
    nouvelles_seances: Iterable[Seance],
    registres_reconciliables: _RegistresRegeneration,
) -> None:
    """Réattache les registres et émet les changements ou annulations nécessaires.

    Doit être appelé dans la transaction qui a préparé la régénération. Les
    identités sont associées par clé de rang : c'est une heuristique, pas une
    preuve que deux séances correspondent fonctionnellement.
    """
    _exiger_transaction_regeneration()
    seances_triees = sorted(
        list(nouvelles_seances),
        key=lambda x: (x.date, x.heure_debut, x.pk or 0),
    )
    compteur_rang: dict[int | None, int] = defaultdict(int)
    cles_utilisees: set[str] = set()

    for seance in seances_triees:
        if not seance.pk:
            continue
        while True:
            compteur_rang[seance.module_id] += 1
            cle = _construire_cle_logique(
                seance.groupe.formation_id, groupe_id, seance.module_id, compteur_rang[seance.module_id]
            )
            if cle not in registres_reconciliables.cles_reservees:
                break
        ancien = registres_reconciliables.a_reattacher.get(cle)
        if ancien is None:
            synchroniser_snapshot_registre(seance, rang=compteur_rang[seance.module_id])
            continue

        cles_utilisees.add(cle)
        reg = synchroniser_snapshot_registre(
            seance, rang=compteur_rang[seance.module_id], registre_existant=ancien.registre
        )
        if ancien.empreinte_avant != _empreinte_metier_seance(seance, reg) and reg.statut in {
            SeancePublicationRegistry.StatutPublication.PUBLIEE,
            SeancePublicationRegistry.StatutPublication.MODIFIEE,
        }:
            reg.version += 1
            reg.statut = SeancePublicationRegistry.StatutPublication.MODIFIEE
            reg.save(update_fields=["version", "statut", "updated_at"])
            _emettre_evenement_outbox(reg, SyncOutboxEvent.EventType.SEANCE_MODIFIEE)

    for cle, ancien in registres_reconciliables.a_reattacher.items():
        if cle in cles_utilisees:
            continue
        reg_orphelin = ancien.registre
        if reg_orphelin.est_publiee_au_moins_une_fois and reg_orphelin.statut in {
            SeancePublicationRegistry.StatutPublication.PUBLIEE,
            SeancePublicationRegistry.StatutPublication.MODIFIEE,
        }:
            reg_orphelin.version += 1
            reg_orphelin.statut = SeancePublicationRegistry.StatutPublication.ANNULEE
            reg_orphelin.motif_annulation = "Séance retirée lors de la régénération du planning"
            reg_orphelin.save(update_fields=["version", "statut", "motif_annulation", "updated_at"])
            _emettre_evenement_outbox(reg_orphelin, SyncOutboxEvent.EventType.SEANCE_ANNULEE)
        elif not reg_orphelin.est_publiee_au_moins_une_fois:
            _verifier_brouillon_sans_historique(reg_orphelin)
            reg_orphelin.delete()


# =============================================================================
# LIVRAISON WEBHOOK IDEMPOTENTE AVEC TOLÉRANCE AUX PANNES & REPRISE (S10, S11, S12)
# =============================================================================


# Le transport personnalisé reçoit les octets déjà sérialisés et signés, non un dict.
# Il doit les transmettre tels quels, sans modifier le corps ni suivre de redirection.
TransportCallable = Callable[[str, bytes, dict[str, str]], tuple[int, str]]


class InteropConfigurationError(ImproperlyConfigured):
    """Configuration de livraison push absente ou dangereuse."""


class InteropTransactionLivraisonError(RuntimeError):
    """Le push ne peut pas effectuer de transport dans une transaction englobante."""


@dataclass(frozen=True)
class BarriereQuarantaineOutbox:
    """Frontière locale et séance en quarantaine à examiner.

    En suspension globale après un callback, l'événement frontière est
    simplement le premier de l'Outbox : il ne désigne pas forcément cette séance.
    """

    evenement_id: int
    seance_uuid: str
    suspension_globale_collision_cle: bool = False
    suspension_globale_historique_outbox: bool = False

    def as_dict(self) -> dict[str, Any]:
        resultat = {"evenement_id": self.evenement_id, "seance_uuid": self.seance_uuid}
        if self.suspension_globale_collision_cle:
            resultat["suspension_globale_collision_cle"] = True
        if self.suspension_globale_historique_outbox:
            resultat["suspension_globale_historique_outbox"] = True
        return resultat


def premiere_barriere_quarantaine_outbox() -> BarriereQuarantaineOutbox | None:
    """Déterminer une frontière locale sans filtrer par statut ni par curseur.

    Normalement c'est le premier événement d'un registre en quarantaine, même
    lorsque seule une notification orpheline est présente. Après un callback
    associé à une collision de clé ou à l'événement courant d'un registre publié
    incohérent, suspendre dès le premier événement de toute l'Outbox :
    l'événement manquant ou mal attribué peut ne pas appartenir au registre.
    Cela n'annule aucun échange déjà autorisé. Les sous-requêtes partagent une
    même instruction SQL ; elles ne voient pas les quarantaines non commises et
    leur coût reste à mesurer. Sans callback, un refus ne crée pas cette barrière.
    """
    # UNION ALL accepte les doublons sans les charger en mémoire. La sous-requête
    # des causes globales n'est pas corrélée à l'événement : si plusieurs signaux
    # sont présents, celui de plus petit PK désigne une cause à examiner, pas l'unique.
    avec_date = (
        SeancePublicationRegistry.objects.filter(quarantaine_pointage_at__isnull=False)
        .order_by()
        .values_list("pk", flat=True)
    )
    avec_notification = NotificationPointageEnQuarantaine.objects.order_by().values_list("registre_id", flat=True)
    suspects = avec_date.union(avec_notification, all=True)
    causes_globales = NotificationPointageEnQuarantaine.objects.filter(
        Q(
            motif__in=[
                NotificationPointageEnQuarantaine.MOTIF_COLLISION_CLE_OUTBOX,
                NotificationPointageEnQuarantaine.MOTIF_HISTORIQUE_OUTBOX_INCOHERENT,
            ]
        )
        | Q(historique_outbox_incoherent_observe=True)
    ).order_by("pk")
    ligne = (
        SyncOutboxEvent.objects.annotate(
            cible_globale=Subquery(causes_globales.values("registre__seance_uuid")[:1]),
            motif_global=Subquery(causes_globales.values("motif")[:1]),
            historique_observe=Subquery(causes_globales.values("historique_outbox_incoherent_observe")[:1]),
        )
        .filter(Q(registre_id__in=suspects) | Q(cible_globale__isnull=False))
        .order_by("pk")
        .values_list("pk", "registre__seance_uuid", "cible_globale", "motif_global", "historique_observe")
        .first()
    )
    if not ligne:
        return None
    if ligne[2] is not None:
        return BarriereQuarantaineOutbox(
            ligne[0],
            str(ligne[2]),
            suspension_globale_collision_cle=ligne[3] == NotificationPointageEnQuarantaine.MOTIF_COLLISION_CLE_OUTBOX,
            suspension_globale_historique_outbox=(
                bool(ligne[4]) or ligne[3] == NotificationPointageEnQuarantaine.MOTIF_HISTORIQUE_OUTBOX_INCOHERENT
            ),
        )
    return BarriereQuarantaineOutbox(ligne[0], str(ligne[1]))


def _suspendre_livraison_outbox(stats: dict[str, Any], barriere: BarriereQuarantaineOutbox) -> dict[str, Any]:
    # Des tentatives antérieures du lot ont pu aboutir : ne pas prétendre à un rollback.
    stats["suspendue_par_quarantaine"] = True
    stats["barriere_quarantaine"] = barriere.as_dict()
    return stats


def _configuration_livraison_presences_qr(webhook_url: str | None = None) -> tuple[str, str]:
    url = webhook_url if webhook_url is not None else getattr(settings, "PRESENCES_QR_WEBHOOK_URL", "")
    if not isinstance(url, str):
        raise InteropConfigurationError("PRESENCES_QR_WEBHOOK_URL doit être une URL HTTPS.")
    url = url.strip()
    # L'absence d'URL laisse le mode pull disponible sans exiger de secret push.
    if not url:
        return "", ""
    try:
        URLValidator(schemes=["https"])(url)
        parsed = urlsplit(url)
        # L'accès à .port vérifie également la plage numérique autorisée (1–65535).
        port = parsed.port
        if parsed.username is not None or parsed.password is not None or parsed.fragment or port == 0:
            raise ValueError("identifiants, fragment ou port interdits")
    except (ValidationError, ValueError):
        raise InteropConfigurationError(
            "PRESENCES_QR_WEBHOOK_URL doit être une URL HTTPS valide, avec port valide, sans identifiants ni fragment."
        ) from None
    secret = getattr(settings, "PRESENCES_QR_WEBHOOK_SECRET", "")
    if not isinstance(secret, str) or not secret.strip():
        raise InteropConfigurationError(
            "PRESENCES_QR_WEBHOOK_SECRET est obligatoire lorsque PRESENCES_QR_WEBHOOK_URL est configurée."
        )
    if secret == "syget-injs-presences-secret":
        raise InteropConfigurationError(
            "PRESENCES_QR_WEBHOOK_SECRET ne doit pas être l'ancien secret public par défaut ; configurez un secret dédié."
        )
    return url, secret


def diagnostiquer_livraison_presences_qr() -> dict[str, str]:
    """Diagnostic non sensible : ne retourne ni l'URL ni le secret."""
    try:
        url, _ = _configuration_livraison_presences_qr()
    except InteropConfigurationError as exc:
        return {"mode": "erreur", "message": str(exc)}
    return {"mode": "push" if url else "pull", "message": ""}


class _RefuserRedirections(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Ne pas transférer signature/données vers un autre endpoint, ni considérer
        # une redirection POST→GET comme un acquittement du destinataire prévu.
        return None


def _default_http_transport(url: str, body: bytes, headers: dict[str, str]) -> tuple[int, str]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    opener = urllib.request.build_opener(_RefuserRedirections())
    try:
        with opener.open(req, timeout=10) as resp:  # noqa: S310
            return resp.status, ""
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, ""
        finally:
            exc.close()


def livrer_evenements_outbox_vers_presences_qr(
    *,
    webhook_url: str | None = None,
    transport: TransportCallable | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    """
    Sélectionne les événements PENDING ou FAILED par identifiant croissant.

    Une quarantaine arrête le lot à la frontière locale, qui est normalement le
    premier événement du registre suspect et peut devenir le premier de toute
    l'Outbox après collision de clé. Une ligne déjà livrée compte pour la frontière.
    Les essais antérieurs du lot peuvent avoir abouti. Avant chaque tentative,
    le registre est verrouillé et la barrière relue dans une courte transaction.
    Une tentative admise avant la quarantaine peut toujours être en vol ensuite.
    Le transport avec URL est refusé dans une transaction englobante pour ne pas
    garder le verrou pendant le réseau ou expédier des écritures non commises.

    La sélection ne filtre pas next_retry_at et continue après un échec ; aucune
    revendication exclusive n'empêche les doubles envois. L'ordre effectif et la
    déduplication distante ne sont donc pas garantis. Chaque tentative admise est
    comptée atomiquement, avec saturation à 32767 ; un échec tardif ne rétrograde
    pas DELIVERED. Sans URL, aucune tentative n'est faite. Chaque signature HMAC
    porte sur les octets UTF-8 envoyés tels quels par le transport.
    """
    target_url, secret = _configuration_livraison_presences_qr(webhook_url)
    if target_url and not connection.get_autocommit():
        raise InteropTransactionLivraisonError(
            "Livraison push refusée dans une transaction englobante ; relancez après son commit."
        )
    sender = transport or _default_http_transport
    qs = SyncOutboxEvent.objects.filter(
        statut_livraison__in=[
            SyncOutboxEvent.DeliveryStatus.PENDING,
            SyncOutboxEvent.DeliveryStatus.FAILED,
        ]
    ).order_by("id")[:limit]
    stats: dict[str, Any] = {"processed": 0, "delivered": 0, "failed": 0, "skipped_no_url": 0}
    if not target_url:
        stats["skipped_no_url"] = qs.count()
        barriere = premiere_barriere_quarantaine_outbox()
        return _suspendre_livraison_outbox(stats, barriere) if barriere else stats

    eligibles = [SyncOutboxEvent.DeliveryStatus.PENDING, SyncOutboxEvent.DeliveryStatus.FAILED]
    for evt in qs:
        # Prendre le même verrou que le callback, puis relire la barrière. Si le
        # callback de ce registre a commencé, attendre son commit ou rollback.
        # Le verrou est libéré avant le réseau grâce au refus d'un bloc externe.
        with transaction.atomic():
            registre = SeancePublicationRegistry.objects.select_for_update().filter(pk=evt.registre_id).first()
            if registre is None:
                continue
            barriere = premiere_barriere_quarantaine_outbox()
            if barriere and evt.pk >= barriere.evenement_id:
                return _suspendre_livraison_outbox(stats, barriere)
            # L'incrément est atomique mais ne revendique pas la ligne : un autre
            # livreur peut admettre la même tentative après libération du verrou.
            modifie = SyncOutboxEvent.objects.filter(
                pk=evt.pk, registre_id=registre.pk, statut_livraison__in=eligibles
            ).update(
                tentatives=Case(
                    When(tentatives__lt=32767, then=F("tentatives") + 1),
                    default=F("tentatives"),
                    output_field=IntegerField(),
                )
            )
        if not modifie:
            continue  # déjà acquitté ou supprimé depuis la sélection
        try:
            evt.refresh_from_db(fields=["tentatives"])
        except SyncOutboxEvent.DoesNotExist:
            continue
        stats["processed"] += 1
        try:
            # Une seule sérialisation : le HMAC et le POST utilisent le même objet bytes.
            body = json.dumps(evt.payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
            signature = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
            headers = {
                "Content-Type": "application/json; charset=utf-8",
                "X-Idempotency-Key": evt.idempotency_key,
                "X-SYGET-Event-Type": evt.event_type,
                "X-SYGET-Signature": f"sha256={signature}",
            }
            status_code, _ = sender(target_url, body, headers)
            if type(status_code) is not int or not 100 <= status_code <= 599:
                raise ValueError("Code HTTP invalide")
            erreur = "" if 200 <= status_code < 300 else f"HTTP {status_code}"
        except Exception as exc:
            status_code = None
            # Les exceptions peuvent contenir une URL, un secret ou un corps sensible.
            # Ne stocker que leur type, jamais leur texte brut.
            erreur = f"Erreur de préparation ou de transport ({type(exc).__name__})."

        now = timezone.now()
        if not erreur:
            valeurs = {
                "statut_livraison": SyncOutboxEvent.DeliveryStatus.DELIVERED,
                "code_http_dernier": status_code,
                "derniere_erreur": "",
                "delivered_at": now,
                "next_retry_at": None,
            }
            stats["delivered"] += 1
        else:
            valeurs = {
                "statut_livraison": SyncOutboxEvent.DeliveryStatus.FAILED,
                "code_http_dernier": status_code,
                "derniere_erreur": erreur,
                "delivered_at": None,
                "next_retry_at": now + datetime.timedelta(minutes=min(60, 2 ** min(evt.tentatives, 5))),
            }
            stats["failed"] += 1
        # Une autre tentative ou un acquittement pull a pu aboutir pendant le
        # transport. Ne pas rétrograder DELIVERED ni écraser les autres colonnes.
        # Cela ne revendique pas la ligne et n'empêche PAS les doubles envois.
        SyncOutboxEvent.objects.filter(pk=evt.pk, statut_livraison__in=eligibles).update(**valeurs)

    # Une barrière déjà acquittée, hors de la limite ou arrivée pendant le lot
    # doit aussi être visible : les statistiques précédentes restent partielles.
    barriere = premiere_barriere_quarantaine_outbox()
    return _suspendre_livraison_outbox(stats, barriere) if barriere else stats
