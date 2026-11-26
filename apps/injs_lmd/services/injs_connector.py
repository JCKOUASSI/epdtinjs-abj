"""
Connecteur client d'intégration bidirectionnelle avec `INJS-LMD` (`backend-injs2026`) — Mission 20.

Permet à SYGET-INJS LMD :
1. de fonctionner à 100 % en autonomie locale (base et référentiels propres) ;
2. et, dès que l'URL/jeton d'une instance `INJS-LMD` est configuré (`INJS_LMD_BASE_URL`, `INJS_LMD_API_TOKEN`),
   de synchroniser en lecture/réconciliation sans fusion destructive de base de données :
   - les cohortes / étudiants (`Auditeur` + `AuditeurProfilLMD` + `ExternalEntityMapping`) ;
   - les enseignants (`Formateur` + `FormateurProfilLMD` + `ExternalEntityMapping`) ;
   - les salles et coordonnées GPS (`Salle` + `SalleProfilINJS` + `ExternalEntityMapping`).
"""

from __future__ import annotations

import json
import urllib.request
import uuid
from typing import Any, Callable

from django.conf import settings
from django.db import transaction

from apps.auditeurs.models import Auditeur
from apps.formations.models import Formateur
from apps.injs_lmd.models import (
    AnneeAcademiqueRef,
    AuditeurProfilLMD,
    ExternalEntityMapping,
    FiliereRef,
    FormateurProfilLMD,
    NiveauRef,
    SalleProfilINJS,
    StatutEtudiantINJSChoices,
    TypeLieuINJSChoices,
)
from apps.parametrage.models import Batiment, Salle, Site


class INJSLMDConnectorClient:
    """Client d'intégration sobre, idempotent et sans dépendance bloquante envers `INJS-LMD`."""

    def __init__(
        self,
        base_url: str | None = None,
        api_token: str | None = None,
        fetcher: Callable[[str, dict[str, str]], dict[str, Any]] | None = None,
    ) -> None:
        self.base_url = (base_url or getattr(settings, "INJS_LMD_BASE_URL", "")).rstrip("/")
        self.api_token = api_token or getattr(settings, "INJS_LMD_API_TOKEN", "")
        self._fetcher = fetcher or self._default_fetch

    def _default_fetch(self, url: str, headers: dict[str, str]) -> dict[str, Any]:
        req = urllib.request.Request(url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310
            return json.loads(resp.read().decode("utf-8"))

    @transaction.atomic
    def reconcilier_etudiants(self, records: list[dict[str, Any]]) -> dict[str, int]:
        """Synchronise de façon idempotente des étudiants `INJS-LMD` vers `Auditeur` SYGET."""
        created_count = 0
        updated_count = 0
        for item in records:
            matricule = (item.get("matricule") or "").strip().upper()
            ext_id = str(item.get("id") or item.get("participant_id") or matricule).strip()
            if not matricule:
                continue
            aud, created = Auditeur.objects.update_or_create(
                matricule=matricule,
                defaults={
                    "nom": (item.get("nom") or "").strip().upper() or "INCONNU",
                    "prenom": (item.get("prenom") or "").strip() or "—",
                    "genre": (item.get("sexe") or item.get("genre") or "")[:1],
                    "grade": (item.get("grade") or item.get("niveau_code") or "")[:20],
                    "categorie": (item.get("categorie") or "")[:10],
                    "email": (item.get("email") or "").strip(),
                    "telephone_1": (item.get("telephone") or "")[:20],
                },
            )
            created_count += int(created)
            updated_count += int(not created)

            annee = (
                AnneeAcademiqueRef.objects.filter(code=item["annee_academique"]).first()
                if item.get("annee_academique")
                else None
            )
            filiere = (
                FiliereRef.objects.filter(code=item["filiere_code"]).first()
                if item.get("filiere_code")
                else None
            )
            niveau = (
                NiveauRef.objects.filter(code=item["niveau_code"]).first()
                if item.get("niveau_code")
                else None
            )
            dossier_uuid = None
            if item.get("dossier_uuid"):
                try:
                    dossier_uuid = uuid.UUID(str(item["dossier_uuid"]))
                except ValueError:
                    dossier_uuid = None

            AuditeurProfilLMD.objects.update_or_create(
                auditeur=aud,
                defaults={
                    "annee_academique": annee,
                    "filiere": filiere,
                    "niveau": niveau,
                    "statut_etudiant": item.get("statut_etudiant") or StatutEtudiantINJSChoices.INSCRIT,
                    "sport_specialite": (item.get("sport_specialite") or "")[:80],
                    "injs_participant_id": ext_id,
                    "dossier_etudiant_uuid": dossier_uuid,
                },
            )
            ExternalEntityMapping.objects.update_or_create(
                entity_type=ExternalEntityMapping.EntityType.AUDITEUR,
                source_system=ExternalEntityMapping.SourceSystem.INJS_LMD,
                external_id=ext_id,
                defaults={
                    "syget_id": aud.pk,
                    "external_uuid": dossier_uuid,
                    "code_metier": matricule,
                },
            )
        return {"created": created_count, "updated": updated_count}

    @transaction.atomic
    def reconcilier_enseignants(self, records: list[dict[str, Any]]) -> dict[str, int]:
        """Synchronise de façon idempotente des enseignants `INJS-LMD` vers `Formateur` SYGET par `numerobadge`."""
        created_count = 0
        updated_count = 0
        for item in records:
            numero = (item.get("numerobadge") or item.get("numero") or "").strip().upper()
            ext_id = str(item.get("id") or numero).strip()
            if not numero:
                continue
            formateur, created = Formateur.objects.update_or_create(
                numero=numero,
                defaults={
                    "nom": (item.get("nom") or "").strip().upper() or "INCONNU",
                    "prenom": (item.get("prenom") or "").strip(),
                    "email": (item.get("email") or "").strip(),
                    "telephone": (item.get("telephone") or "")[:30],
                    "organisation": (item.get("organisation") or "INJS Abidjan")[:160],
                },
            )
            created_count += int(created)
            updated_count += int(not created)

            FormateurProfilLMD.objects.update_or_create(
                formateur=formateur,
                defaults={
                    "grade_enseignant": (item.get("grade") or "")[:100],
                    "injs_formateur_id": ext_id,
                    "email": formateur.email,
                    "telephone": formateur.telephone,
                },
            )
            ExternalEntityMapping.objects.update_or_create(
                entity_type=ExternalEntityMapping.EntityType.FORMATEUR,
                source_system=ExternalEntityMapping.SourceSystem.INJS_LMD,
                external_id=ext_id,
                defaults={
                    "syget_id": formateur.pk,
                    "code_metier": numero,
                },
            )
        return {"created": created_count, "updated": updated_count}

    @transaction.atomic
    def reconcilier_salles_et_geofences(self, records: list[dict[str, Any]]) -> dict[str, int]:
        """Synchronise de façon non destructive les salles et leurs coordonnées GPS Présences QR."""
        synced = 0
        for item in records:
            site_nom = (item.get("site_nom") or "Campus INJS Marcory").strip()
            bat_nom = (item.get("batiment_nom") or "Bâtiment Principal").strip()
            salle_nom = (item.get("salle_nom") or item.get("nom") or "").strip()
            ext_id = str(item.get("id") or salle_nom).strip()
            if not salle_nom:
                continue
            site, _ = Site.objects.get_or_create(nom=site_nom, defaults={"actif": True})
            bat, _ = Batiment.objects.get_or_create(site=site, nom=bat_nom, defaults={"actif": True})
            salle = Salle.objects.filter(batiment=bat, nom=salle_nom).first()
            if salle is None:
                salle = Salle.objects.create(
                    batiment=bat,
                    nom=salle_nom,
                    capacite_max=max(1, int(item.get("capacite") or item.get("capacite_max") or 30)),
                    actif=True,
                )
            SalleProfilINJS.objects.update_or_create(
                salle=salle,
                defaults={
                    "type_lieu": item.get("type_lieu") or TypeLieuINJSChoices.COURS,
                    "latitude": item.get("latitude"),
                    "longitude": item.get("longitude"),
                    "rayon_geofence_m": int(item.get("rayon_tolerance_m") or 150),
                    "geofence_actif": True,
                    "injs_salle_id": ext_id,
                },
            )
            ExternalEntityMapping.objects.update_or_create(
                entity_type=ExternalEntityMapping.EntityType.SALLE,
                source_system=ExternalEntityMapping.SourceSystem.INJS_LMD,
                external_id=ext_id,
                defaults={"syget_id": salle.pk, "code_metier": salle_nom},
            )
            synced += 1
        return {"synced": synced}
