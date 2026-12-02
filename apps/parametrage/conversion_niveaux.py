"""Conversion ponctuelle et conservatrice des associations génériques historiques.

Cette conversion change la règle métier : « tous grades » n'est pas équivalent à
« tous niveaux ». Elle ne doit être exécutée qu'après validation humaine et
suspension des écritures. Les contrôles ci-dessous sont partiels ; ils ne
remplacent ni un inventaire complet ni une sauvegarde de la base.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

from django.db import connections, transaction
from django.db.migrations.executor import MigrationExecutor

from apps.formations.models import Formation, FormationModule
from apps.injs_lmd.models import SeancePublicationRegistry
from apps.parametrage.models import ModuleTypeFormation, ModuleTypeFormationNiveau
from apps.referentiels.models import Module, TypeFormation
from apps.seances.models import Seance


class ConversionRefusee(ValueError):
    """La conversion ou sa restauration exige un examen administratif."""


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _digest(value: object) -> str:
    return hashlib.sha256(_json_bytes(value)).hexdigest()


def _identite_configuration(alias: str) -> str:
    """Empreinte de configuration sans secrets ; ne prouve pas l'identité du serveur."""
    config = connections[alias].settings_dict
    return _digest({key: str(config.get(key, "")) for key in ("ENGINE", "NAME", "HOST", "PORT", "USER")})


def _usages(alias: str, module_id: int, type_id: int) -> dict[str, int]:
    return {
        "formations_du_type": Formation.objects.using(alias).filter(type_formation_id=type_id).count(),
        "modules_de_formation": FormationModule.objects.using(alias)
        .filter(module_id=module_id, formation__type_formation_id=type_id)
        .count(),
        "seances": Seance.objects.using(alias)
        .filter(module_id=module_id, groupe__formation__type_formation_id=type_id)
        .count(),
        "registres_interop": SeancePublicationRegistry.objects.using(alias)
        .filter(module_id=module_id, formation__type_formation_id=type_id)
        .count(),
    }


def _plan_pour_source(source: ModuleTypeFormation, alias: str) -> dict:
    module_id, type_id = source.module_id, source.type_formation_id
    autres_grades = (
        ModuleTypeFormation.objects.using(alias)
        .filter(module_id=module_id, type_formation_id=type_id)
        .exclude(pk=source.pk)
        .count()
    )
    regles_academiques = (
        ModuleTypeFormationNiveau.objects.using(alias).filter(module_id=module_id, type_formation_id=type_id).count()
    )
    usages = _usages(alias, module_id, type_id)
    blocages = []
    if source.grade_cible != "":
        blocages.append("GRADE_SPECIFIQUE_OU_NON_VIDE")
    if not isinstance(source.volume_horaire_defaut, int) or source.volume_horaire_defaut < 1:
        blocages.append("VOLUME_INVALIDE")
    if autres_grades:
        blocages.append("AUTRES_REGLES_DE_GRADE")
    if regles_academiques:
        blocages.append("REGLES_NIVEAU_OU_SEMESTRE_EXISTANTES")
    if usages["modules_de_formation"]:
        blocages.append("MODULES_DE_FORMATION_EXISTANTS")
    if usages["seances"]:
        blocages.append("SEANCES_EXISTANTES")
    if usages["registres_interop"]:
        blocages.append("REGISTRES_INTEROP_EXISTANTS")
    contenu = {
        "base": alias,
        "identite_configuration": _identite_configuration(alias),
        "source": {
            "id": source.pk,
            "module_id": module_id,
            "module_titre": source.module.titre,
            "module_actif": source.module.actif,
            "type_formation_id": type_id,
            "type_formation_code": source.type_formation.code,
            "type_formation_libelle": source.type_formation.libelle,
            "grade_cible": source.grade_cible,
            "volume_horaire_defaut": source.volume_horaire_defaut,
        },
        "destination_proposee": {
            "niveau": None,
            "semestre": None,
            "volume_horaire_defaut": source.volume_horaire_defaut,
        },
        "autres_regles_de_grade": autres_grades,
        "regles_niveau_ou_semestre": regles_academiques,
        "usages": usages,
        "blocages": blocages,
    }
    return {
        **contenu,
        "applicable": not blocages,
        "empreinte_plan": _digest(contenu),
        "lecture_non_instantanee": True,
        "impact_metier_exhaustif": False,
    }


def analyser_association(association_id: int, *, alias: str) -> dict:
    """Lit un plan sans écriture ; les requêtes ne forment pas un instantané global."""
    source = (
        ModuleTypeFormation.objects.using(alias)
        .select_related("module", "type_formation")
        .filter(pk=association_id)
        .first()
    )
    if source is None:
        raise ConversionRefusee("Association historique introuvable sur la base indiquée.")
    return _plan_pour_source(source, alias)


def _hors_transaction(alias: str) -> None:
    connection = connections[alias]
    if connection.in_atomic_block or not connection.get_autocommit():
        raise ConversionRefusee("Exécutez cette opération hors de toute transaction englobante.")


def _exiger_migrations_appliquees(alias: str) -> None:
    executor = MigrationExecutor(connections[alias])
    if executor.migration_plan(executor.loader.graph.leaf_nodes()):
        raise ConversionRefusee("Des migrations sont en attente sur cette base ; conversion ou restauration refusée.")


def _verrouiller_parents(alias: str, type_id: int, module_id: int) -> tuple[TypeFormation, Module]:
    # Les commandes participantes suivent cet ordre ; les autres écritures ne
    # le garantissent pas. L'exploitation doit rester en maintenance exclusive.
    type_formation = TypeFormation.objects.using(alias).select_for_update().filter(pk=type_id).first()
    if type_formation is None:
        raise ConversionRefusee("Type de formation introuvable.")
    module = Module.objects.using(alias).select_for_update().filter(pk=module_id).first()
    if module is None:
        raise ConversionRefusee("Module introuvable.")
    return type_formation, module


def _ecrire_archive_exclusive(path: str, contenu: dict) -> str:
    """Crée une archive privée sans écraser un fichier existant."""
    donnees = _json_bytes(contenu) + b"\n"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fichier:
            fichier.write(donnees)
            fichier.flush()
            os.fsync(fichier.fileno())
    except OSError as exc:
        raise ConversionRefusee(
            "Impossible de créer l'archive exclusive ; aucune conversion ne doit être supposée."
        ) from exc
    return hashlib.sha256(donnees).hexdigest()


def appliquer_conversion(association_id: int, *, alias: str, empreinte: str, archive: str) -> dict:
    """Convertit une seule association après relecture et archivage, jamais en lot."""
    _hors_transaction(alias)
    if not re.fullmatch(r"[0-9a-f]{64}", empreinte or ""):
        raise ConversionRefusee("Fournissez l'empreinte SHA-256 exacte du plan revu.")
    if not archive:
        raise ConversionRefusee("Un chemin de nouvelle archive est obligatoire.")
    _exiger_migrations_appliquees(alias)
    prelecture = (
        ModuleTypeFormation.objects.using(alias)
        .filter(pk=association_id)
        .values("module_id", "type_formation_id")
        .first()
    )
    if prelecture is None:
        raise ConversionRefusee("Association historique introuvable sur la base indiquée.")

    with transaction.atomic(using=alias):
        _verrouiller_parents(alias, prelecture["type_formation_id"], prelecture["module_id"])
        source = ModuleTypeFormation.objects.using(alias).select_for_update().filter(pk=association_id).first()
        if source is None or (source.module_id, source.type_formation_id) != (
            prelecture["module_id"],
            prelecture["type_formation_id"],
        ):
            raise ConversionRefusee("L'association a changé depuis la lecture initiale.")
        plan = _plan_pour_source(source, alias)
        if plan["empreinte_plan"] != empreinte:
            raise ConversionRefusee("Le plan a changé : analysez-le et faites-le valider à nouveau.")
        if plan["blocages"]:
            raise ConversionRefusee("Conversion refusée : des conflits ou usages exigent un examen manuel.")
        destination = ModuleTypeFormationNiveau.objects.using(alias).create(
            module_id=source.module_id,
            type_formation_id=source.type_formation_id,
            niveau_id=None,
            semestre_id=None,
            volume_horaire_defaut=source.volume_horaire_defaut,
        )
        contenu_archive = {
            "format": 1,
            "operation": "tous_grades_vers_tous_niveaux",
            "base": alias,
            "identite_configuration": plan["identite_configuration"],
            "empreinte_plan": plan["empreinte_plan"],
            "source": plan["source"],
            "destination_id": destination.pk,
            "archive_avant_commit": True,
        }
        empreinte_archive = _ecrire_archive_exclusive(archive, contenu_archive)
        source.delete(using=alias)
    return {
        "applique": True,
        "source_id": association_id,
        "destination_id": destination.pk,
        "archive": archive,
        "empreinte_archive": empreinte_archive,
    }


def _lire_archive(path: str, empreinte: str, alias: str) -> dict:
    if not re.fullmatch(r"[0-9a-f]{64}", empreinte or ""):
        raise ConversionRefusee("Fournissez l'empreinte SHA-256 exacte de l'archive.")
    try:
        with Path(path).open("rb") as fichier:
            donnees = fichier.read(65537)
    except OSError as exc:
        raise ConversionRefusee("Archive illisible.") from exc
    if len(donnees) > 65536 or hashlib.sha256(donnees).hexdigest() != empreinte:
        raise ConversionRefusee("Archive trop grande ou empreinte incorrecte.")
    try:
        contenu = json.loads(donnees)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ConversionRefusee("Archive invalide.") from exc
    if not isinstance(contenu, dict) or (
        type(contenu.get("format")) is not int
        or contenu.get("format") != 1
        or contenu.get("operation") != "tous_grades_vers_tous_niveaux"
        or contenu.get("base") != alias
        or contenu.get("identite_configuration") != _identite_configuration(alias)
        or contenu.get("archive_avant_commit") is not True
    ):
        raise ConversionRefusee("Archive incompatible avec cette base ou cette opération.")
    source = contenu.get("source")
    if not isinstance(source, dict) or source.get("grade_cible") != "":
        raise ConversionRefusee("Source générique absente ou invalide dans l'archive.")
    if (
        not all(
            isinstance(source.get(champ), str)
            for champ in ("module_titre", "type_formation_code", "type_formation_libelle")
        )
        or type(source.get("module_actif")) is not bool
    ):
        raise ConversionRefusee("Référentiels absents ou invalides dans l'archive.")
    for champ in ("id", "module_id", "type_formation_id", "volume_horaire_defaut"):
        if type(source.get(champ)) is not int or source[champ] < 1:
            raise ConversionRefusee("Identifiant ou volume invalide dans l'archive.")
    if type(contenu.get("destination_id")) is not int or contenu["destination_id"] < 1:
        raise ConversionRefusee("Destination invalide dans l'archive.")
    return contenu


def restaurer_conversion(*, alias: str, archive: str, empreinte: str) -> dict:
    """Restaure uniquement si les lignes et les usages sont toujours compatibles."""
    _hors_transaction(alias)
    contenu = _lire_archive(archive, empreinte, alias)
    _exiger_migrations_appliquees(alias)
    source = contenu["source"]
    module_id, type_id = source["module_id"], source["type_formation_id"]
    with transaction.atomic(using=alias):
        type_formation, module = _verrouiller_parents(alias, type_id, module_id)
        if (module.titre, module.actif, type_formation.code, type_formation.libelle) != (
            source["module_titre"],
            source["module_actif"],
            source["type_formation_code"],
            source["type_formation_libelle"],
        ):
            raise ConversionRefusee("Le module ou le type de formation a changé : restauration refusée.")
        destination = (
            ModuleTypeFormationNiveau.objects.using(alias)
            .select_for_update()
            .filter(pk=contenu["destination_id"])
            .first()
        )
        if destination is None or (
            destination.module_id,
            destination.type_formation_id,
            destination.niveau_id,
            destination.semestre_id,
            destination.volume_horaire_defaut,
        ) != (module_id, type_id, None, None, source["volume_horaire_defaut"]):
            raise ConversionRefusee("La destination est absente ou a changé : restauration manuelle à examiner.")
        if ModuleTypeFormation.objects.using(alias).filter(pk=source["id"]).exists():
            raise ConversionRefusee("L'identifiant historique est déjà utilisé.")
        if ModuleTypeFormation.objects.using(alias).filter(module_id=module_id, type_formation_id=type_id).exists():
            raise ConversionRefusee("Une règle de grade existe désormais : restauration refusée.")
        if (
            ModuleTypeFormationNiveau.objects.using(alias)
            .filter(module_id=module_id, type_formation_id=type_id)
            .exclude(pk=destination.pk)
            .exists()
        ):
            raise ConversionRefusee("Une autre règle académique existe désormais : restauration refusée.")
        usages = _usages(alias, module_id, type_id)
        if any(usages[cle] for cle in ("modules_de_formation", "seances", "registres_interop")):
            raise ConversionRefusee("De nouveaux usages existent : restauration manuelle à examiner.")
        ModuleTypeFormation.objects.using(alias).create(
            pk=source["id"],
            module_id=module_id,
            type_formation_id=type_id,
            grade_cible="",
            volume_horaire_defaut=source["volume_horaire_defaut"],
        )
        destination.delete(using=alias)
    return {"restaure": True, "source_id": source["id"], "destination_id": contenu["destination_id"]}
