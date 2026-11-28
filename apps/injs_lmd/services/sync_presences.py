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
- S16 : Changement effectif de lignes de groupe (attendus courants recalculés, instantané de clôture préservé)
- S17 : Garde-fou pour séance proche du début (fenêtre d'ouverture anticipée <= 10 min)
- S18 : Blocage strict d'une séance en cours (`OUVERTE_EN_COURS`)
- S19 : Protection locale d'une séance clôturée (`CLOTUREE`)
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import urllib.error
import urllib.request
from collections import defaultdict
from typing import Any, Callable, Iterable
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.validators import URLValidator
from django.db import transaction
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
    SalleProfilINJS,
    SeancePublicationRegistry,
    SyncOutboxEvent,
)
from apps.seances.models import Seance

FENETRE_OUVERTURE_ANTICIPEE_MINUTES = 10
FENETRE_TOLERANCE_CLOTURE_MINUTES = 15


class SeanceVerrouilleeError(ValidationError):
    """Levée lorsqu'une opération tente d'altérer une séance proche, en cours, pointée ou clôturée."""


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
        "salle_id": seance.salle_id,
        "salle_nom": (seance.salle_nom or "").strip(),
        "formateur_referentiel_id": seance.formateur_referentiel_id,
        "formateur_numero": (seance.formateur_numero or "").strip(),
        "formateur_nom": (seance.formateur_nom or "").strip(),
        "formateur_prenom": (seance.formateur_prenom or "").strip(),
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


def resoudre_auditeurs_attendus(registre: SeancePublicationRegistry) -> list[dict[str, Any]]:
    """
    Résout de manière exacte et dédoublonnée la liste des auditeurs attendus d'une séance (S14, S15, S16).

    - Si la séance est clôturée et dispose d'un instantané figé (`InstantaneAttendusSeance`),
      retourne cet instantané historique immuable (S16 / S19).
    - Sinon, calcule l'union dédoublonnée des lignes `GroupeAuditeur` du `groupe_principal`
      et des `groupes_mutualises` (pas toute la formation si seul un sous-groupe est ciblé).
      Ces lignes n'ont ni statut actif ni dates : les inscriptions ne sont pas filtrées ici.
    """
    if (
        registre.statut == SeancePublicationRegistry.StatutPublication.CLOTUREE
        or registre.etat_pointage == SeancePublicationRegistry.EtatPointageExterne.CLOTUREE
    ):
        snap_cloture = registre.instantanes_attendus.filter(motif="CLOTURE").first()
        if snap_cloture is not None:
            return list(snap_cloture.attendus_json)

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
            syget_id__in=auditeur_ids,
        )
    }

    seen: set[int] = set()
    attendus: list[dict[str, Any]] = []
    for ga in membres:
        aud = ga.auditeur
        if aud.pk in seen:
            continue
        seen.add(aud.pk)
        prof = profils_map.get(aud.pk)
        ext = ext_map.get(aud.pk)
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
                "injs_participant_id": (
                    prof.injs_participant_id
                    if (prof and prof.injs_participant_id)
                    else (ext.external_id if ext else "")
                ),
                "dossier_etudiant_uuid": (
                    str(prof.dossier_etudiant_uuid)
                    if (prof and prof.dossier_etudiant_uuid)
                    else (str(ext.external_uuid) if (ext and ext.external_uuid) else None)
                ),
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


def synchroniser_snapshot_registre(
    seance: Seance,
    *,
    rang: int = 1,
    registre_existant: SeancePublicationRegistry | None = None,
) -> SeancePublicationRegistry:
    """Crée ou met à jour le `SeancePublicationRegistry` associé à une `Seance` SYGET."""
    seance_full = Seance.objects.select_related("groupe__formation", "module", "salle", "formateur_referentiel").get(
        pk=seance.pk
    )
    reg = registre_existant or SeancePublicationRegistry.objects.filter(seance_id=seance_full.pk).first()
    if reg is None:
        reg = SeancePublicationRegistry(
            seance=seance_full,
            formation=seance_full.groupe.formation,
            groupe_principal=seance_full.groupe,
            module=seance_full.module,
            cle_logique=_construire_cle_logique(
                seance_full.groupe.formation_id,
                seance_full.groupe_id,
                seance_full.module_id,
                rang,
            ),
            statut=SeancePublicationRegistry.StatutPublication.BROUILLON,
            version=1,
        )
    else:
        reg.seance = seance_full
        reg.formation = seance_full.groupe.formation
        reg.groupe_principal = seance_full.groupe
        reg.module = seance_full.module
        if not reg.cle_logique:
            reg.cle_logique = _construire_cle_logique(
                seance_full.groupe.formation_id,
                seance_full.groupe_id,
                seance_full.module_id,
                rang,
            )

    _enrichir_qualification_lmd_registre(reg, seance_full)
    reg.snapshot_date = seance_full.date
    reg.snapshot_heure_debut = seance_full.heure_debut
    reg.snapshot_heure_fin = seance_full.heure_fin
    reg.snapshot_salle_id = seance_full.salle_id
    reg.snapshot_salle_nom = seance_full.salle_nom or ""
    reg.snapshot_formateur_id = seance_full.formateur_referentiel_id
    reg.snapshot_formateur_numero = seance_full.formateur_numero or ""
    reg.snapshot_formateur_nom = f"{seance_full.formateur_nom} {seance_full.formateur_prenom}".strip()
    reg.save()
    return reg


def construire_payload_synchronisation(
    registre: SeancePublicationRegistry,
    *,
    event_type: str,
) -> dict[str, Any]:
    """Construit le payload JSON contractuel complet destiné à Présences QR et INJS-LMD."""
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


def _emettre_evenement_outbox(
    registre: SeancePublicationRegistry,
    event_type: str,
) -> SyncOutboxEvent:
    """Émet de façon strictement idempotente un événement dans `SyncOutboxEvent`."""
    payload = construire_payload_synchronisation(registre, event_type=event_type)
    registre.dernier_payload = payload
    registre.save(update_fields=["dernier_payload", "updated_at"])

    idem_key = payload["idempotency_key"]
    evt, _ = SyncOutboxEvent.objects.get_or_create(
        idempotency_key=idem_key,
        defaults={
            "registre": registre,
            "event_type": event_type,
            "seance_version": registre.version,
            "payload": payload,
            "statut_livraison": SyncOutboxEvent.DeliveryStatus.PENDING,
        },
    )
    return evt


@transaction.atomic
def publier_seance(
    seance: Seance,
    *,
    actor=None,
) -> tuple[SeancePublicationRegistry, SyncOutboxEvent]:
    """
    Publie une séance SYGET vers Présences QR (S01, S02, S09).
    - Si déjà publiée sans changement depuis la dernière publication -> idempotent (S10).
    - Si republiée après dépublication (`DEPUBLIEE`) -> incrémente `version` et émet `SEANCE_PUBLIEE` (S09).
    - Si liée à une `seance_origine` annulée -> émet `SEANCE_REPROGRAMMEE` (S09).
    """
    reg = synchroniser_snapshot_registre(seance)
    if reg.statut == SeancePublicationRegistry.StatutPublication.CLOTUREE:
        raise SeanceVerrouilleeError("Séance déjà clôturée : republication interdite.")

    now = timezone.now()
    if reg.statut in {
        SeancePublicationRegistry.StatutPublication.PUBLIEE,
        SeancePublicationRegistry.StatutPublication.MODIFIEE,
    }:
        # Idempotence S10 : retourner l'événement existant de la version courante sans doublon
        existing_evt = reg.evenements_sync.filter(seance_version=reg.version).order_by("-id").first()
        if existing_evt is not None:
            return reg, existing_evt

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
def publier_planning_groupe(groupe: Groupe, *, actor=None) -> list[SyncOutboxEvent]:
    """Publie l'ensemble des séances actives d'un groupe vers Présences QR."""
    events: list[SyncOutboxEvent] = []
    seances = list(Seance.objects.filter(groupe=groupe).order_by("date", "heure_debut", "pk"))
    par_module_rang: dict[int | None, int] = defaultdict(int)
    for s in seances:
        par_module_rang[s.module_id] += 1
        synchroniser_snapshot_registre(s, rang=par_module_rang[s.module_id])
        _, evt = publier_seance(s, actor=actor)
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
    verifier_seance_modifiable(
        seance,
        confirmer_seance_proche=confirmer_seance_proche,
        maintenant=maintenant,
    )
    reg = synchroniser_snapshot_registre(seance)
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
    """Dépublie proprement une séance publiée n'ayant reçu aucun pointage (S08)."""
    verifier_seance_modifiable(
        seance_or_registre,
        confirmer_seance_proche=confirmer_seance_proche,
        maintenant=maintenant,
    )
    reg = (
        seance_or_registre
        if isinstance(seance_or_registre, SeancePublicationRegistry)
        else synchroniser_snapshot_registre(seance_or_registre)
    )
    if reg.statut not in {
        SeancePublicationRegistry.StatutPublication.PUBLIEE,
        SeancePublicationRegistry.StatutPublication.MODIFIEE,
    }:
        raise ValidationError("Seule une séance actuellement publiée peut être dépubliée.")

    reg.version += 1
    reg.statut = SeancePublicationRegistry.StatutPublication.DEPUBLIEE
    reg.save(update_fields=["version", "statut", "updated_at"])
    return _emettre_evenement_outbox(reg, SyncOutboxEvent.EventType.SEANCE_DEPUBLIEE)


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
    verifier_seance_modifiable(
        seance,
        confirmer_seance_proche=confirmer_seance_proche,
        maintenant=maintenant,
    )
    reg = SeancePublicationRegistry.objects.filter(seance_id=seance.pk).first()
    if reg is None or not reg.est_publiee_au_moins_une_fois:
        if reg is not None:
            reg.delete()
        seance.delete()
        return "SUPPRIMEE_BROUILLON", None

    synchroniser_snapshot_registre(seance, registre_existant=reg)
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
    """Crée et publie une nouvelle séance chaînée à une séance annulée via `seance_origine` (S09)."""
    if registre_annule.statut != SeancePublicationRegistry.StatutPublication.ANNULEE:
        raise ValidationError("La reprogrammation chaînée requiert une séance d'origine au statut ANNULEE.")
    nouveau_reg = synchroniser_snapshot_registre(nouvelle_seance)
    nouveau_reg.seance_origine = registre_annule
    nouveau_reg.save(update_fields=["seance_origine", "updated_at"])
    return publier_seance(nouvelle_seance, actor=actor)


@transaction.atomic
def notifier_etat_pointage_depuis_presences_qr(
    seance_uuid: str,
    *,
    etat_pointage: str,
    nb_pointages: int = 0,
) -> SeancePublicationRegistry:
    """
    Protège une séance dès son ouverture, son premier pointage ou sa clôture.

    Sans numéro de séquence externe, on conserve l'état le plus protecteur et le
    plus grand nombre signalé. Une clôture déjà enregistrée ne crée jamais un
    second instantané ni un second événement, même si une notification arrive
    en retard ou contient un nombre différent.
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
    if reg.etat_pointage not in ordre:
        raise ValidationError("État de pointage enregistré invalide ; vérification administrative nécessaire.")

    deja_cloturee = (
        reg.statut == SeancePublicationRegistry.StatutPublication.CLOTUREE or reg.etat_pointage == etats.CLOTUREE
    )
    premiere_cloture = etat_pointage == etats.CLOTUREE and not deja_cloturee

    # La photographie doit être calculée AVANT que le registre ne soit clôturé.
    attendus_courants = resoudre_auditeurs_attendus(reg) if premiere_cloture else None
    etat_cible = etats.CLOTUREE if deja_cloturee else max((reg.etat_pointage, etat_pointage), key=ordre.get)
    nb_cible = max(reg.nb_pointages_signales, nb_pointages)

    champs_modifies = []
    if reg.etat_pointage != etat_cible:
        reg.etat_pointage = etat_cible
        champs_modifies.append("etat_pointage")
    if reg.nb_pointages_signales != nb_cible:
        reg.nb_pointages_signales = nb_cible
        champs_modifies.append("nb_pointages_signales")
    if (premiere_cloture or deja_cloturee) and reg.statut != SeancePublicationRegistry.StatutPublication.CLOTUREE:
        reg.statut = SeancePublicationRegistry.StatutPublication.CLOTUREE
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
            effectif=len(attendus_courants),
            attendus_json=attendus_courants,
        )
        _emettre_evenement_outbox(reg, SyncOutboxEvent.EventType.SEANCE_CLOTUREE)
    return reg


# =============================================================================
# RÉCONCILIATION NON DESTRUCTIVE LORS D'UNE RÉGÉNÉRATION DE GROUPE (M12 / S13)
# =============================================================================


def preparer_regeneration_groupe(groupe_id: int) -> tuple[list[Seance], dict[str, SeancePublicationRegistry]]:
    """
    Appelée par l'orchestrateur SYGET juste avant la régénération d'un groupe :
    1. Conserve intactes en base toutes les séances **verrouillées par Présences QR**
       (`OUVERTE_EN_COURS`, `DEJA_POINTEE`, `CLOTUREE`) afin qu'elles ne soient jamais écrasées (S13, S18, S19).
    2. Détache proprement (`seance=None`) les registres des séances non pointées qui vont être
       recalculées, et retourne leur table `{cle_logique: registre}` pour réattacher le même `seance_uuid` !
    """
    seances_existantes = list(
        Seance.objects.filter(groupe_id=groupe_id)
        .select_related("groupe__formation", "module")
        .order_by("date", "heure_debut", "pk")
    )
    registres_par_seance = {
        r.seance_id: r
        for r in SeancePublicationRegistry.objects.filter(seance_id__in=[s.pk for s in seances_existantes])
    }

    seances_sanctuarisees: list[Seance] = []
    registres_reconciliables: dict[str, SeancePublicationRegistry] = {}
    ids_a_supprimer: list[int] = []
    compteur_rang: dict[int | None, int] = defaultdict(int)

    for s in seances_existantes:
        compteur_rang[s.module_id] += 1
        rang = compteur_rang[s.module_id]
        reg = registres_par_seance.get(s.pk)
        if reg and reg.est_verrouillee_par_pointage:
            seances_sanctuarisees.append(s)
            continue

        if reg is not None:
            cle = reg.cle_logique or _construire_cle_logique(s.groupe.formation_id, groupe_id, s.module_id, rang)
            reg.cle_logique = cle
            reg.seance = None
            reg.save(update_fields=["cle_logique", "seance", "updated_at"])
            registres_reconciliables[cle] = reg
        ids_a_supprimer.append(s.pk)

    if ids_a_supprimer:
        Seance.objects.filter(pk__in=ids_a_supprimer).delete()

    return seances_sanctuarisees, registres_reconciliables


def reconcilier_registres_apres_regeneration(
    groupe_id: int,
    nouvelles_seances: Iterable[Seance],
    registres_reconciliables: dict[str, SeancePublicationRegistry],
) -> None:
    """
    Réattache les `seance_uuid` existants aux nouvelles séances générées selon leur `cle_logique` :
    - Si une séance publiée a changé d'horaire/salle/formateur lors de la régénération -> émet `SEANCE_MODIFIEE` (v+1).
    - Si un ancien registre publié n'a plus de séance correspondante -> passe en `ANNULEE` et émet `SEANCE_ANNULEE`.
    """
    seances_triees = sorted(
        list(nouvelles_seances),
        key=lambda x: (x.date, x.heure_debut, x.pk or 0),
    )
    # Prendre aussi en compte le rang déjà occupé par d'éventuelles séances sanctuarisées
    seances_sanctuarisees_ids = set(
        SeancePublicationRegistry.objects.filter(
            groupe_principal_id=groupe_id,
            seance__isnull=False,
        )
        .exclude(seance_id__in=[s.pk for s in seances_triees if s.pk])
        .values_list("seance_id", flat=True)
    )
    sanct_par_module: dict[int | None, int] = defaultdict(int)
    if seances_sanctuarisees_ids:
        for mid in Seance.objects.filter(pk__in=seances_sanctuarisees_ids).values_list("module_id", flat=True):
            sanct_par_module[mid] += 1

    compteur_rang: dict[int | None, int] = defaultdict(int, sanct_par_module)
    cles_utilisees: set[str] = set()

    for s in seances_triees:
        if not s.pk:
            continue
        formation_id = s.groupe.formation_id
        compteur_rang[s.module_id] += 1
        cle = _construire_cle_logique(formation_id, groupe_id, s.module_id, compteur_rang[s.module_id])
        ancien_reg = registres_reconciliables.get(cle)
        if ancien_reg is not None:
            cles_utilisees.add(cle)
            avant = {
                "groupe_id": ancien_reg.groupe_principal_id,
                "groupes_mutualises_ids": sorted(ancien_reg.groupes_mutualises.values_list("pk", flat=True)),
                "module_id": ancien_reg.module_id,
                "date": ancien_reg.snapshot_date.isoformat() if ancien_reg.snapshot_date else "",
                "heure_debut": (
                    ancien_reg.snapshot_heure_debut.strftime("%H:%M") if ancien_reg.snapshot_heure_debut else ""
                ),
                "heure_fin": ancien_reg.snapshot_heure_fin.strftime("%H:%M") if ancien_reg.snapshot_heure_fin else "",
                "salle_id": ancien_reg.snapshot_salle_id,
                "salle_nom": (ancien_reg.snapshot_salle_nom or "").strip(),
                "formateur_referentiel_id": ancien_reg.snapshot_formateur_id,
                "formateur_numero": (ancien_reg.snapshot_formateur_numero or "").strip(),
                "formateur_nom": (s.formateur_nom or "").strip(),
                "formateur_prenom": (s.formateur_prenom or "").strip(),
            }
            reg = synchroniser_snapshot_registre(s, rang=compteur_rang[s.module_id], registre_existant=ancien_reg)
            apres = _empreinte_metier_seance(s, reg)
            # Comparer aussi le nom complet snapshot
            nom_complet_apres = f"{s.formateur_nom} {s.formateur_prenom}".strip()
            a_change = (
                avant["date"] != apres["date"]
                or avant["heure_debut"] != apres["heure_debut"]
                or avant["heure_fin"] != apres["heure_fin"]
                or avant["salle_nom"] != apres["salle_nom"]
                or avant["formateur_numero"] != apres["formateur_numero"]
            )
            if a_change and reg.statut in {
                SeancePublicationRegistry.StatutPublication.PUBLIEE,
                SeancePublicationRegistry.StatutPublication.MODIFIEE,
            }:
                reg.version += 1
                reg.statut = SeancePublicationRegistry.StatutPublication.MODIFIEE
                reg.snapshot_formateur_nom = nom_complet_apres
                reg.save(update_fields=["version", "statut", "snapshot_formateur_nom", "updated_at"])
                _emettre_evenement_outbox(reg, SyncOutboxEvent.EventType.SEANCE_MODIFIEE)
        else:
            synchroniser_snapshot_registre(s, rang=compteur_rang[s.module_id])

    # Les registres publiés qui n'ont pas retrouvé de créneau deviennent ANNULEE (jamais orphelins silencieux)
    for cle, reg_orphelin in registres_reconciliables.items():
        if cle in cles_utilisees:
            continue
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
            reg_orphelin.delete()


# =============================================================================
# LIVRAISON WEBHOOK IDEMPOTENTE AVEC TOLÉRANCE AUX PANNES & REPRISE (S10, S11, S12)
# =============================================================================


# Le transport personnalisé reçoit les octets déjà sérialisés et signés, non un dict.
# Il doit les transmettre tels quels, sans modifier le corps ni suivre de redirection.
TransportCallable = Callable[[str, bytes, dict[str, str]], tuple[int, str]]


class InteropConfigurationError(ImproperlyConfigured):
    """Configuration de livraison push absente ou dangereuse."""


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
) -> dict[str, int]:
    """
    Sélectionne les événements PENDING ou FAILED par identifiant croissant.

    La sélection ne filtre pas next_retry_at et les traitements continuent après
    un échec ; aucun verrou de livraison n'est revendiqué. L'ordre effectif et la
    déduplication distante ne sont donc pas garantis par cette fonction.
    Sans URL, le flux pull reste disponible et l'Outbox n'est pas modifiée. En push,
    chaque signature HMAC-SHA256 porte sur les octets UTF-8 envoyés tels quels.
    Un transport injecté doit accepter ces octets, et non un dictionnaire JSON.
    """
    target_url, secret = _configuration_livraison_presences_qr(webhook_url)
    sender = transport or _default_http_transport
    qs = SyncOutboxEvent.objects.filter(
        statut_livraison__in=[
            SyncOutboxEvent.DeliveryStatus.PENDING,
            SyncOutboxEvent.DeliveryStatus.FAILED,
        ]
    ).order_by("id")[:limit]
    stats = {"processed": 0, "delivered": 0, "failed": 0, "skipped_no_url": 0}
    if not target_url:
        stats["skipped_no_url"] = qs.count()
        return stats

    now = timezone.now()
    for evt in qs:
        stats["processed"] += 1
        evt.tentatives += 1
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
            evt.code_http_dernier = status_code
            if 200 <= status_code < 300:
                evt.statut_livraison = SyncOutboxEvent.DeliveryStatus.DELIVERED
                evt.derniere_erreur = ""
                evt.delivered_at = now
                evt.next_retry_at = None
                evt.save()
                stats["delivered"] += 1
            else:
                evt.statut_livraison = SyncOutboxEvent.DeliveryStatus.FAILED
                evt.derniere_erreur = f"HTTP {status_code}"
                evt.delivered_at = None
                evt.next_retry_at = now + datetime.timedelta(minutes=min(60, 2 ** min(evt.tentatives, 5)))
                evt.save()
                stats["failed"] += 1
        except Exception as exc:
            evt.statut_livraison = SyncOutboxEvent.DeliveryStatus.FAILED
            evt.code_http_dernier = None
            # Les exceptions peuvent contenir une URL, un secret ou un corps sensible.
            # Ne stocker que leur type, jamais leur texte brut.
            evt.derniere_erreur = f"Erreur de préparation ou de transport ({type(exc).__name__})."
            evt.delivered_at = None
            evt.next_retry_at = now + datetime.timedelta(minutes=min(60, 2 ** min(evt.tentatives, 5)))
            evt.save()
            stats["failed"] += 1

    return stats
