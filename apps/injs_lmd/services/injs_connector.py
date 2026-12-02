"""
Connecteur client de réconciliation INJS-LMD vers SYGET.

Les méthodes étudiants et enseignants traitent un lot atomique à partir d'identifiants
stables. Elles ne collectent pas elles-mêmes les données depuis une instance distante.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
import uuid
from typing import Any, Callable

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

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


class ReconciliationINJSError(ValidationError):
    """Donnée ou correspondance ambiguë : aucune ligne du lot n'est conservée."""


def _refuser_ligne(rang: int, raison: str) -> None:
    raise ReconciliationINJSError(f"Enregistrement n° {rang} : {raison} Lot annulé.")


def _texte(item: dict[str, Any], champ: str, rang: int) -> str:
    valeur = item.get(champ)
    if valeur is None:
        return ""
    if not isinstance(valeur, str):
        _refuser_ligne(rang, f"le champ {champ} doit être du texte.")
    return valeur.strip()


def _verifier_longueur(valeur: str, maximum: int, champ: str, rang: int) -> None:
    if len(valeur) > maximum:
        _refuser_ligne(
            rang,
            f"{champ} dépasse {maximum} caractères ({len(valeur)} reçus) ; aucune troncature n'est effectuée.",
        )


def _texte_modele(item: dict[str, Any], source: str, modele, champ: str, rang: int, *, majuscule=False) -> str:
    valeur = _texte(item, source, rang)
    if majuscule:
        valeur = valeur.upper()
    _verifier_longueur(valeur, modele._meta.get_field(champ).max_length, source, rang)
    return valeur


def _identifiant_metier(item: dict[str, Any], sources: tuple[str, ...], modele, champ: str, rang: int) -> str:
    valeurs = [_texte_modele(item, source, modele, champ, rang, majuscule=True) for source in sources]
    valeurs_non_vides = {valeur for valeur in valeurs if valeur}
    if not valeurs_non_vides:
        _refuser_ligne(rang, f"l'identifiant {sources[0]} est obligatoire.")
    if len(valeurs_non_vides) > 1:
        _refuser_ligne(rang, f"les identifiants {', '.join(sources)} sont contradictoires.")
    return valeurs_non_vides.pop()


def _id_externe_fourni(item: dict[str, Any], sources: tuple[str, ...], rang: int) -> str:
    valeurs = set()
    for source in sources:
        valeur = item.get(source)
        if valeur is None:
            continue
        if isinstance(valeur, bool) or not isinstance(valeur, (str, int, uuid.UUID)):
            _refuser_ligne(rang, f"l'identifiant externe {source} doit être du texte ou un entier.")
        valeur = str(valeur).strip()
        if valeur:
            valeurs.add(valeur)
    if len(valeurs) > 1:
        _refuser_ligne(rang, "les identifiants externes fournis sont contradictoires ; arbitrage requis.")
    return valeurs.pop() if valeurs else ""


def _trouver_personne(modele, champ: str, identifiant: str, rang: int):
    # Les identifiants entrés sont normalisés en majuscules ; réutiliser une ligne
    # historique de casse différente évite de créer un second individu.
    personnes = list(modele.objects.select_for_update().filter(**{f"{champ}__iexact": identifiant})[:2])
    if len(personnes) > 1:
        _refuser_ligne(rang, f"plusieurs personnes portent le même {champ} (casse comprise) ; arbitrage requis.")
    return personnes[0] if personnes else None


def _preparer_identite(
    *,
    personne,
    identifiant: str,
    externe_fourni: str,
    type_entite: str,
    profil_modele,
    relation: str,
    champ_externe: str,
    rang: int,
):
    mappings = ExternalEntityMapping.objects.select_for_update().filter(
        entity_type=type_entite,
        source_system=ExternalEntityMapping.SourceSystem.INJS_LMD,
    )
    profils = profil_modele.objects.select_for_update()
    mapping = mappings.filter(syget_id=personne.pk).first() if personne else None
    profil = profils.filter(**{relation: personne}).first() if personne else None
    id_profil = getattr(profil, champ_externe, "") if profil else ""
    identifiant_externe = externe_fourni or (mapping.external_id if mapping else "") or id_profil or identifiant
    maximum = min(
        profil_modele._meta.get_field(champ_externe).max_length,
        ExternalEntityMapping._meta.get_field("external_id").max_length,
    )
    _verifier_longueur(identifiant_externe, maximum, "identifiant externe", rang)

    if mapping and mapping.external_id != identifiant_externe:
        _refuser_ligne(rang, "un autre identifiant externe est déjà lié à cette personne ; arbitrage requis.")
    if id_profil and id_profil != identifiant_externe:
        _refuser_ligne(rang, "l'identifiant externe du profil est contradictoire ; arbitrage requis.")
    if mapping and mapping.code_metier and mapping.code_metier.strip().upper() != identifiant:
        _refuser_ligne(rang, "l'identifiant métier de la correspondance est contradictoire ; arbitrage requis.")

    autre_mapping = mappings.filter(external_id=identifiant_externe).first()
    if autre_mapping and (personne is None or autre_mapping.syget_id != personne.pk):
        _refuser_ligne(rang, "cet identifiant externe est déjà lié à une autre personne ; arbitrage requis.")
    autres_profils = profils.filter(**{champ_externe: identifiant_externe})
    if personne:
        autres_profils = autres_profils.exclude(**{f"{relation}_id": personne.pk})
    if autres_profils.exists():
        _refuser_ligne(rang, "cet identifiant externe figure déjà dans un autre profil ; arbitrage requis.")
    return identifiant_externe, mapping, profil


def _preparer_dossier(item, personne, profil, mapping, rang: int):
    uuid_profil = profil.dossier_etudiant_uuid if profil else None
    uuid_mapping = mapping.external_uuid if mapping else None
    if uuid_profil and uuid_mapping and uuid_profil != uuid_mapping:
        _refuser_ligne(rang, "les UUID du dossier et de la correspondance sont contradictoires ; arbitrage requis.")
    valeur = _texte(item, "dossier_uuid", rang)
    if not valeur:
        return None
    try:
        dossier_uuid = uuid.UUID(valeur)
    except (ValueError, AttributeError):
        _refuser_ligne(rang, "dossier_uuid n'est pas un UUID valide.")
    if (uuid_profil and uuid_profil != dossier_uuid) or (uuid_mapping and uuid_mapping != dossier_uuid):
        _refuser_ligne(rang, "un autre UUID de dossier est déjà lié à cette personne ; arbitrage requis.")
    autres_profils = AuditeurProfilLMD.objects.select_for_update().filter(dossier_etudiant_uuid=dossier_uuid)
    autres_mappings = ExternalEntityMapping.objects.select_for_update().filter(
        entity_type=ExternalEntityMapping.EntityType.AUDITEUR,
        source_system=ExternalEntityMapping.SourceSystem.INJS_LMD,
        external_uuid=dossier_uuid,
    )
    if personne:
        autres_profils = autres_profils.exclude(auditeur_id=personne.pk)
        autres_mappings = autres_mappings.exclude(syget_id=personne.pk)
    if autres_profils.exists() or autres_mappings.exists():
        _refuser_ligne(rang, "cet UUID de dossier est déjà lié à une autre personne ; arbitrage requis.")
    return dossier_uuid


def _enregistrer_personne(personne, modele, champ: str, identifiant: str, valeurs: dict, defauts: dict, rang: int):
    if personne is None:
        try:
            # Savepoint : le message reste exploitable après une collision concurrente.
            with transaction.atomic():
                personne = modele.objects.create(**{champ: identifiant, **defauts, **valeurs})
        except IntegrityError:
            _refuser_ligne(rang, "identifiant déjà créé simultanément ; vérifier puis relancer.")
        return personne, True
    for nom, valeur in valeurs.items():
        setattr(personne, nom, valeur)
    if valeurs:
        personne.save(update_fields=list(valeurs))
    return personne, False


def _enregistrer_mapping(personne, champ_metier, type_entite, identifiant_externe, mapping, rang, dossier_uuid=None):
    if mapping is None:
        try:
            with transaction.atomic():
                ExternalEntityMapping.objects.create(
                    entity_type=type_entite,
                    source_system=ExternalEntityMapping.SourceSystem.INJS_LMD,
                    syget_id=personne.pk,
                    external_id=identifiant_externe,
                    external_uuid=dossier_uuid,
                    code_metier=getattr(personne, champ_metier),
                )
        except IntegrityError:
            _refuser_ligne(rang, "correspondance créée simultanément ou contradictoire ; vérifier puis relancer.")
        return
    mapping.code_metier = getattr(personne, champ_metier)
    champs = ["code_metier", "synced_at"]
    if dossier_uuid is not None:
        mapping.external_uuid = dossier_uuid
        champs.append("external_uuid")
    mapping.save(update_fields=champs)


def _enregistrer_profil(modele, relation, personne, valeurs, champ_externe, rang):
    profil, cree = modele.objects.get_or_create(**{relation: personne}, defaults=valeurs)
    if cree:
        return
    if getattr(profil, champ_externe) not in ("", valeurs[champ_externe]):
        _refuser_ligne(rang, "identifiant externe du profil modifié simultanément ; vérifier puis relancer.")
    if "dossier_etudiant_uuid" in valeurs and profil.dossier_etudiant_uuid not in (
        None,
        valeurs["dossier_etudiant_uuid"],
    ):
        _refuser_ligne(rang, "UUID de dossier modifié simultanément ; vérifier puis relancer.")
    for nom, valeur in valeurs.items():
        setattr(profil, nom, valeur)
    profil.save(update_fields=list(valeurs))


class INJSLMDConnectorClient:
    """Client de réconciliation sans dépendance bloquante envers `INJS-LMD`."""

    def __init__(
        self,
        base_url: str | None = None,
        api_token: str | None = None,
        fetcher: Callable[[str, dict[str, str]], dict[str, Any]] | None = None,
    ) -> None:
        self.base_url = (base_url if base_url is not None else getattr(settings, "INJS_LMD_BASE_URL", "")).rstrip("/")
        self.api_token = api_token if api_token is not None else getattr(settings, "INJS_LMD_API_TOKEN", "")
        self._fetcher = fetcher or self._default_fetch

    def _default_fetch(self, url: str, headers: dict[str, str]) -> dict[str, Any]:
        # Seuls http et https sont acceptés : `urlopen` accepterait sinon `file:`, ce qui
        # transformerait une base d'URL mal configurée en lecture de fichiers locaux.
        schema = urllib.parse.urlsplit(url).scheme.lower()
        if schema not in {"http", "https"}:
            raise ReconciliationINJSError(
                f"Schéma d'URL refusé pour l'appel INJS-LMD : {schema or '(absent)'} ; http ou https attendu."
            )
        req = urllib.request.Request(url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310
            return json.loads(resp.read().decode("utf-8"))

    @transaction.atomic
    def reconcilier_etudiants(self, records: list[dict[str, Any]]) -> dict[str, int]:
        """Réconcilie par matricule ; les champs absents ou vides ne remplacent pas les données existantes."""
        created_count = updated_count = 0
        for rang, item in enumerate(records, start=1):
            if not isinstance(item, dict):
                _refuser_ligne(rang, "l'enregistrement doit être un objet.")
            matricule = _identifiant_metier(item, ("matricule",), Auditeur, "matricule", rang)
            personne = _trouver_personne(Auditeur, "matricule", matricule, rang)
            ext_id, mapping, profil = _preparer_identite(
                personne=personne,
                identifiant=matricule,
                externe_fourni=_id_externe_fourni(item, ("id", "participant_id"), rang),
                type_entite=ExternalEntityMapping.EntityType.AUDITEUR,
                profil_modele=AuditeurProfilLMD,
                relation="auditeur",
                champ_externe="injs_participant_id",
                rang=rang,
            )
            dossier_uuid = _preparer_dossier(item, personne, profil, mapping, rang)
            valeurs = {}
            for source, champ in (
                ("nom", "nom"),
                ("prenom", "prenom"),
                ("grade", "grade"),
                ("categorie", "categorie"),
                ("email", "email"),
                ("telephone", "telephone_1"),
            ):
                valeur = _texte_modele(item, source, Auditeur, champ, rang, majuscule=source == "nom")
                if valeur:
                    valeurs[champ] = valeur
            genre = _texte(item, "sexe", rang) or _texte(item, "genre", rang)
            if genre:
                genre = genre[:1].upper()
                if genre not in Auditeur.Genre.values:
                    _refuser_ligne(rang, "sexe/genre doit correspondre à M ou F.")
                valeurs["genre"] = genre

            profil_valeurs = {"injs_participant_id": ext_id}
            for source, champ, modele in (
                ("annee_academique", "annee_academique", AnneeAcademiqueRef),
                ("filiere_code", "filiere", FiliereRef),
                ("niveau_code", "niveau", NiveauRef),
            ):
                code = _texte(item, source, rang)
                if code:
                    reference = modele.objects.filter(code=code).first()
                    if reference is None:
                        _refuser_ligne(rang, f"{source} est inconnu ; vérifier ou importer le référentiel.")
                    profil_valeurs[champ] = reference
            statut = _texte(item, "statut_etudiant", rang)
            if statut:
                if statut not in StatutEtudiantINJSChoices.values:
                    _refuser_ligne(rang, "statut_etudiant est inconnu ; vérifier le contrat source.")
                profil_valeurs["statut_etudiant"] = statut
            sport = _texte_modele(item, "sport_specialite", AuditeurProfilLMD, "sport_specialite", rang)
            if sport:
                profil_valeurs["sport_specialite"] = sport
            if dossier_uuid is not None:
                profil_valeurs["dossier_etudiant_uuid"] = dossier_uuid

            # niveau_code ne représente jamais le grade administratif.
            personne, cree = _enregistrer_personne(
                personne, Auditeur, "matricule", matricule, valeurs, {"nom": "INCONNU", "prenom": "—"}, rang
            )
            _enregistrer_mapping(
                personne, "matricule", ExternalEntityMapping.EntityType.AUDITEUR, ext_id, mapping, rang, dossier_uuid
            )
            _enregistrer_profil(AuditeurProfilLMD, "auditeur", personne, profil_valeurs, "injs_participant_id", rang)
            created_count += int(cree)
            updated_count += int(not cree)
        return {"created": created_count, "updated": updated_count}

    @transaction.atomic
    def reconcilier_enseignants(self, records: list[dict[str, Any]]) -> dict[str, int]:
        """Réconcilie par badge sans effacer les champs absents ou vides."""
        created_count = updated_count = 0
        for rang, item in enumerate(records, start=1):
            if not isinstance(item, dict):
                _refuser_ligne(rang, "l'enregistrement doit être un objet.")
            numero = _identifiant_metier(item, ("numerobadge", "numero"), Formateur, "numero", rang)
            personne = _trouver_personne(Formateur, "numero", numero, rang)
            ext_id, mapping, _ = _preparer_identite(
                personne=personne,
                identifiant=numero,
                externe_fourni=_id_externe_fourni(item, ("id",), rang),
                type_entite=ExternalEntityMapping.EntityType.FORMATEUR,
                profil_modele=FormateurProfilLMD,
                relation="formateur",
                champ_externe="injs_formateur_id",
                rang=rang,
            )
            valeurs = {}
            for source, champ in (
                ("nom", "nom"),
                ("prenom", "prenom"),
                ("email", "email"),
                ("telephone", "telephone"),
                ("organisation", "organisation"),
            ):
                valeur = _texte_modele(item, source, Formateur, champ, rang, majuscule=source == "nom")
                if valeur:
                    valeurs[champ] = valeur
            profil_valeurs = {"injs_formateur_id": ext_id}
            grade = _texte_modele(item, "grade", FormateurProfilLMD, "grade_enseignant", rang)
            if grade:
                profil_valeurs["grade_enseignant"] = grade
            for champ in ("email", "telephone"):
                if champ in valeurs:
                    profil_valeurs[champ] = valeurs[champ]
            personne, cree = _enregistrer_personne(
                personne,
                Formateur,
                "numero",
                numero,
                valeurs,
                {"nom": "INCONNU", "prenom": "", "organisation": "INJS Abidjan"},
                rang,
            )
            _enregistrer_mapping(personne, "numero", ExternalEntityMapping.EntityType.FORMATEUR, ext_id, mapping, rang)
            _enregistrer_profil(FormateurProfilLMD, "formateur", personne, profil_valeurs, "injs_formateur_id", rang)
            created_count += int(cree)
            updated_count += int(not cree)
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
