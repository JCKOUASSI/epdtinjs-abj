"""
Service idempotent d'import et de mapping du référentiel officiel INJS (`referentiel_offre_formation.json`).

Couvre les Missions 6 & 13 :
- Charge les 2 écoles (`ENSEPS`, `ENSEP`), 2 mentions (`STAPS`, `STASE`), 8 filières (`F01`..`F08`),
  5 niveaux actifs LMD (`L1`..`M2`), 10 semestres (`S1`..`S10`), 12 familles de modules,
  20 maquettes LMD par niveau, 323 UE, 397 ECUE, ainsi que les 34 offres hors-LMD (4 concours,
  13 cycles professionnels, 17 formations à la carte).
- Aligne automatiquement et sans destruction :
  - les 12 `FamilleModuleRef` vers `referentiels.Specialite` ;
  - chaque `ECUERef` vers un `referentiels.Module` SYGET (insensible à la casse sur `titre`) ;
  - la table `ExternalEntityMapping` (`source_system=REFERENTIEL_OFFICIEL_INJS`).
- N'invente aucune donnée absente du classeur officiel (trace l'anomalie officielle MS S8).
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from django.db import transaction

from apps.injs_lmd.models import (
    AnneeAcademiqueRef,
    CycleLMDChoices,
    ECUERef,
    EcoleRef,
    ExternalEntityMapping,
    FamilleModuleRef,
    FiliereRef,
    MaquetteLMDRef,
    MentionRef,
    NiveauRef,
    ParcoursRef,
    SemestreRef,
    UniteEnseignementRef,
)
from apps.referentiels.models import Module, Specialite

DEFAULT_REFERENTIEL_JSON = Path(__file__).resolve().parent.parent / "data" / "referentiel_offre_formation.json"


def _slug_code(text: str, max_len: int = 36) -> str:
    norm = unicodedata.normalize("NFKD", text or "")
    ascii_txt = "".join(ch for ch in norm if not unicodedata.combining(ch))
    cleaned = re.sub(r"[^A-Za-z0-9]+", "-", ascii_txt.upper()).strip("-")
    return cleaned[:max_len] or "CODE"


@dataclass
class ImportReferentielResult:
    annee_academique: str
    ecoles: int = 0
    mentions: int = 0
    filieres: int = 0
    niveaux: int = 0
    semestres: int = 0
    familles_modules: int = 0
    parcours_lmd: int = 0
    offres_hors_lmd: int = 0
    maquettes: int = 0
    ues: int = 0
    ecues: int = 0
    modules_syget_lies: int = 0
    mappings_enregistres: int = 0
    anomalies_officielles: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "annee_academique": self.annee_academique,
            "ecoles": self.ecoles,
            "mentions": self.mentions,
            "filieres": self.filieres,
            "niveaux": self.niveaux,
            "semestres": self.semestres,
            "familles_modules": self.familles_modules,
            "parcours_lmd": self.parcours_lmd,
            "offres_hors_lmd": self.offres_hors_lmd,
            "maquettes": self.maquettes,
            "ues": self.ues,
            "ecues": self.ecues,
            "modules_syget_lies": self.modules_syget_lies,
            "mappings_enregistres": self.mappings_enregistres,
            "anomalies_officielles": self.anomalies_officielles,
        }


def _upsert_mapping(
    entity_type: str,
    syget_id: int,
    external_id: str,
    code_metier: str = "",
    metadata: dict[str, Any] | None = None,
    source_system: str = ExternalEntityMapping.SourceSystem.REFERENTIEL_OFFICIEL_INJS,
) -> ExternalEntityMapping:
    obj, _ = ExternalEntityMapping.objects.update_or_create(
        entity_type=entity_type,
        source_system=source_system,
        external_id=external_id,
        defaults={
            "syget_id": syget_id,
            "code_metier": code_metier or external_id,
            "metadata": metadata or {},
        },
    )
    return obj


def _resolve_or_create_syget_module(intitule: str, specialite: Specialite) -> Module:
    clean_title = (intitule or "").strip()[:200]
    existing = Module.objects.filter(titre__iexact=clean_title).first()
    if existing is not None:
        return existing
    return Module.objects.create(titre=clean_title, actif=True, specialite=specialite)


@transaction.atomic
def importer_referentiel_officiel_injs(
    json_path: Path | str | None = None,
    annee_code: str = "2026-2027",
    synchroniser_modules_syget: bool = True,
) -> ImportReferentielResult:
    """Importe de façon déterministe et idempotente l'intégralité du référentiel officiel INJS."""
    source_path = Path(json_path) if json_path else DEFAULT_REFERENTIEL_JSON
    payload = json.loads(source_path.read_text(encoding="utf-8"))

    result = ImportReferentielResult(
        annee_academique=annee_code,
        anomalies_officielles=list(payload.get("anomalies", [])),
    )

    # 1. Année académique par défaut
    annee_obj, _ = AnneeAcademiqueRef.objects.update_or_create(
        code=annee_code,
        defaults={
            "libelle": f"Année académique {annee_code}",
            "est_courante": True,
            "actif": True,
        },
    )
    _upsert_mapping(
        ExternalEntityMapping.EntityType.ANNEE_ACADEMIQUE,
        annee_obj.pk,
        annee_obj.code,
        code_metier=annee_obj.code,
    )
    result.mappings_enregistres += 1

    # 2. Écoles (`ENSEPS`, `ENSEP`) & Mentions (`STAPS`, `STASE`)
    ecoles_libelles = {
        "ENSEPS": "École Normale Supérieure d'Éducation Physique et Sportive",
        "ENSEP": "École Normale Supérieure d'Éducation Permanente",
    }
    ecoles_map: dict[str, EcoleRef] = {}
    for code_ecole, lib_ecole in ecoles_libelles.items():
        ecole_obj, _ = EcoleRef.objects.update_or_create(
            code=code_ecole,
            defaults={"libelle": lib_ecole, "actif": True},
        )
        ecoles_map[code_ecole] = ecole_obj
    result.ecoles = len(ecoles_map)

    mentions_map: dict[str, MentionRef] = {}
    for sigle_mention, mdata in payload.get("mentions", {}).items():
        ecole_obj = ecoles_map[mdata["ecole"]]
        mention_obj, _ = MentionRef.objects.update_or_create(
            sigle=sigle_mention,
            defaults={
                "libelle": mdata["libelle"],
                "domaine": mdata.get("domaine", ""),
                "ecole": ecole_obj,
                "actif": True,
            },
        )
        mentions_map[sigle_mention] = mention_obj
    result.mentions = len(mentions_map)

    # 3. Les 8 Filières officielles (`F01` à `F08`)
    maquettes_raw: dict[str, dict[str, list[dict[str, Any]]]] = payload.get("maquettes", {})
    filieres_by_sigle: dict[str, FiliereRef] = {}
    for fcode, fdata in payload.get("filieres", {}).items():
        mention_obj = mentions_map[fdata["mention"]]
        sigle = fdata["sigle"]
        filiere_obj, _ = FiliereRef.objects.update_or_create(
            code=fcode,
            defaults={
                "sigle": sigle,
                "sigle_source": fdata.get("sigle_source", ""),
                "libelle": fdata["libelle"],
                "rang": int(fdata.get("rang", 1)),
                "ecole": mention_obj.ecole,
                "mention": mention_obj,
                "diplomes_prepares": fdata.get("diplomes", ""),
                "maquette_publiee": sigle in maquettes_raw,
                "actif": True,
            },
        )
        filieres_by_sigle[sigle] = filiere_obj
        _upsert_mapping(
            ExternalEntityMapping.EntityType.FILIERE,
            filiere_obj.pk,
            fcode,
            code_metier=f"{fcode}:{sigle}",
            metadata={"sigle_source": filiere_obj.sigle_source, "maquette_publiee": filiere_obj.maquette_publiee},
        )
        result.mappings_enregistres += 1
    result.filieres = len(filieres_by_sigle)

    # 4. Niveaux LMD (`L1` à `M2`) & Semestres (`S1` à `S10`)
    niveaux_defs = [
        ("L1", "Licence 1", CycleLMDChoices.LICENCE, 1, 60, ""),
        ("L2", "Licence 2", CycleLMDChoices.LICENCE, 2, 60, ""),
        ("L3", "Licence 3", CycleLMDChoices.LICENCE, 3, 60, "Licence professionnelle — 180 crédits (BAC+3)"),
        ("M1", "Master 1", CycleLMDChoices.MASTER, 4, 60, ""),
        ("M2", "Master 2", CycleLMDChoices.MASTER, 5, 60, "Master professionnel — 120 crédits (BAC+5)"),
    ]
    niveaux_map: dict[str, NiveauRef] = {}
    for code_niv, lib_niv, cycle, ordre, ects, sanction in niveaux_defs:
        niv_obj, _ = NiveauRef.objects.update_or_create(
            code=code_niv,
            defaults={
                "libelle": lib_niv,
                "cycle": cycle,
                "ordre": ordre,
                "credits_annuels_ects": ects,
                "sanction_diplome": sanction,
                "actif": True,
            },
        )
        niveaux_map[code_niv] = niv_obj
        _upsert_mapping(ExternalEntityMapping.EntityType.NIVEAU, niv_obj.pk, code_niv, code_metier=code_niv)
        result.mappings_enregistres += 1
    result.niveaux = len(niveaux_map)

    semestres_labels = payload.get("listes", {}).get("Semestre", [])
    semestre_niveau_codes = {
        1: "L1",
        2: "L1",
        3: "L2",
        4: "L2",
        5: "L3",
        6: "L3",
        7: "M1",
        8: "M1",
        9: "M2",
        10: "M2",
    }
    semestres_map: dict[int, SemestreRef] = {}
    for num in range(1, 11):
        code_sem = f"S{num}"
        lib_sem = semestres_labels[num - 1] if len(semestres_labels) >= num else f"Semestre {num}"
        sem_obj, _ = SemestreRef.objects.update_or_create(
            numero=num,
            defaults={
                "code": code_sem,
                "libelle": lib_sem,
                "niveau": niveaux_map[semestre_niveau_codes[num]],
                "credits_cibles_ects": 30,
                "actif": True,
            },
        )
        semestres_map[num] = sem_obj
        _upsert_mapping(ExternalEntityMapping.EntityType.SEMESTRE, sem_obj.pk, code_sem, code_metier=code_sem)
        result.mappings_enregistres += 1
    result.semestres = len(semestres_map)

    # 5. Les 12 Familles de modules + alignement non destructif sur `referentiels.Specialite`
    familles_by_libelle: dict[str, FamilleModuleRef] = {}
    default_specialite: Specialite | None = None
    for fam_code, fam_data in payload.get("familles_modules", {}).items():
        fam_lib = fam_data["libelle"]
        spec_code = f"INJS-{fam_code}"[:50]
        spec_obj = (
            Specialite.objects.filter(code__iexact=spec_code).first()
            or Specialite.objects.filter(libelle__iexact=fam_lib).first()
        )
        if spec_obj is None:
            spec_obj = Specialite.objects.create(code=spec_code, libelle=fam_lib[:200])
        if default_specialite is None:
            default_specialite = spec_obj

        fam_obj, _ = FamilleModuleRef.objects.update_or_create(
            code=fam_code,
            defaults={"libelle": fam_lib, "specialite_syget": spec_obj},
        )
        familles_by_libelle[fam_lib.strip().lower()] = fam_obj
        _upsert_mapping(ExternalEntityMapping.EntityType.FAMILLE_MODULE, fam_obj.pk, fam_code, code_metier=fam_code)
        result.mappings_enregistres += 1
    result.familles_modules = len(familles_by_libelle)

    if default_specialite is None:
        default_specialite, _ = Specialite.objects.get_or_create(
            code="INJS-GENERAL",
            defaults={"libelle": "Enseignement général INJS"},
        )

    # 6. Parcours LMD (Licence & Master pour chacune des 8 filières) + 34 offres hors-LMD
    parcours_lmd_map: dict[tuple[str, str], ParcoursRef] = {}
    for sigle, fil_obj in filieres_by_sigle.items():
        for cycle_key, prefix, duree in (
            (CycleLMDChoices.LICENCE, "LIC", "3 ans (6 semestres — 180 ECTS)"),
            (CycleLMDChoices.MASTER, "MAS", "2 ans (4 semestres — 120 ECTS)"),
        ):
            pcode = f"{prefix}-{fil_obj.code}-{sigle}"
            p_obj, _ = ParcoursRef.objects.update_or_create(
                code=pcode,
                defaults={
                    "intitule": f"{'Licence' if prefix == 'LIC' else 'Master'} pro {fil_obj.mention.sigle} — {fil_obj.libelle}",
                    "nature_cursus": cycle_key,
                    "ecole": fil_obj.ecole,
                    "filiere": fil_obj,
                    "duree_libelle": duree,
                    "actif": True,
                },
            )
            parcours_lmd_map[(sigle, cycle_key)] = p_obj
            result.parcours_lmd += 1

    # 6b. Offres hors-LMD officielles (4 concours + 13 cycles pro + 17 formations à la carte = 34)
    for item in payload.get("concours", []):
        code_c = f"CONC-{item['sigle']}"[:40]
        ParcoursRef.objects.update_or_create(
            code=code_c,
            defaults={
                "intitule": item["concours"],
                "nature_cursus": CycleLMDChoices.CONCOURS_PC,
                "duree_libelle": item.get("duree_grade", ""),
                "conditions_acces": item.get("conditions", ""),
                "categorie": item.get("age", ""),
                "actif": True,
            },
        )
        result.offres_hors_lmd += 1

    for idx, item in enumerate(payload.get("cycles_professionnels", []), start=1):
        ecole_obj = ecoles_map.get(item.get("ecole", ""))
        code_cp = f"CP-{idx:02d}-{_slug_code(item['cycle'], 28)}"[:40]
        ParcoursRef.objects.update_or_create(
            code=code_cp,
            defaults={
                "intitule": item["cycle"],
                "nature_cursus": CycleLMDChoices.CYCLE_PRO,
                "ecole": ecole_obj,
                "duree_libelle": item.get("duree", ""),
                "conditions_acces": item.get("condition", ""),
                "actif": True,
            },
        )
        result.offres_hors_lmd += 1

    for idx, item in enumerate(payload.get("formations_a_la_carte", []), start=1):
        ecole_obj = ecoles_map.get(item.get("ecole", ""))
        code_fac = f"FAC-{idx:02d}-{_slug_code(item['formation'], 27)}"[:40]
        ParcoursRef.objects.update_or_create(
            code=code_fac,
            defaults={
                "intitule": item["formation"],
                "nature_cursus": CycleLMDChoices.FORMATION_CARTE,
                "ecole": ecole_obj,
                "categorie": item.get("categorie", ""),
                "actif": True,
            },
        )
        result.offres_hors_lmd += 1

    # 7. Les 20 Maquettes LMD (4 filières STAPS × 5 niveaux L1..M2), 323 UE et 397 ECUE
    anomalies_index = {
        (a.get("filiere"), int(a.get("semestre"))): a.get("detail", "")
        for a in payload.get("anomalies", [])
        if a.get("filiere") and a.get("semestre")
    }

    modules_lies_ids: set[int] = set()

    for sigle, semestres_dict in maquettes_raw.items():
        fil_obj = filieres_by_sigle[sigle]
        maquettes_par_niveau: dict[str, MaquetteLMDRef] = {}
        for code_niv, niv_obj in niveaux_map.items():
            cycle_key = (
                CycleLMDChoices.LICENCE if code_niv.startswith("L") else CycleLMDChoices.MASTER
            )
            anomalies_niv = []
            for s_num, s_niv in semestre_niveau_codes.items():
                if s_niv == code_niv and (sigle, s_num) in anomalies_index:
                    anomalies_niv.append(anomalies_index[(sigle, s_num)])
            maq_code = f"MAQ-{sigle}-{code_niv}"
            maq_obj, _ = MaquetteLMDRef.objects.update_or_create(
                code=maq_code,
                defaults={
                    "intitule": f"Maquette {fil_obj.libelle} ({sigle}) — {niv_obj.libelle}",
                    "filiere": fil_obj,
                    "parcours": parcours_lmd_map.get((sigle, cycle_key)),
                    "niveau": niv_obj,
                    "annee_academique": annee_obj,
                    "statut": MaquetteLMDRef.StatutChoices.VALIDEE,
                    "anomalie_source": " | ".join(anomalies_niv),
                },
            )
            maquettes_par_niveau[code_niv] = maq_obj
            _upsert_mapping(ExternalEntityMapping.EntityType.MAQUETTE, maq_obj.pk, maq_code, code_metier=maq_code)
            result.mappings_enregistres += 1
            result.maquettes += 1

        for sem_str, ues_list in semestres_dict.items():
            sem_num = int(sem_str)
            sem_obj = semestres_map[sem_num]
            niv_code = semestre_niveau_codes[sem_num]
            maq_obj = maquettes_par_niveau[niv_code]

            for ue_idx, ue_data in enumerate(ues_list, start=1):
                cle_source = ue_data["cle_source"]
                code_ue = f"UE-{sigle}-S{sem_num:02d}-{ue_idx:02d}"
                fam_lib = (ue_data.get("famille") or "").strip().lower()
                fam_obj = familles_by_libelle.get(fam_lib)

                ue_obj, _ = UniteEnseignementRef.objects.update_or_create(
                    cle_source=cle_source,
                    defaults={
                        "code_technique": code_ue,
                        "intitule": ue_data["ue"],
                        "maquette": maq_obj,
                        "filiere": fil_obj,
                        "semestre": sem_obj,
                        "famille": fam_obj,
                        "credits_ects": int(ue_data.get("credits", 0)),
                        "ordre": ue_idx,
                        "reference_source": ue_data.get("source", ""),
                    },
                )
                _upsert_mapping(
                    ExternalEntityMapping.EntityType.UE,
                    ue_obj.pk,
                    cle_source,
                    code_metier=code_ue,
                    metadata={"credits": ue_obj.credits_ects, "semestre": sem_num, "filiere": sigle},
                )
                result.mappings_enregistres += 1
                result.ues += 1

                spec_for_module = (
                    fam_obj.specialite_syget if (fam_obj and fam_obj.specialite_syget_id) else default_specialite
                )
                for ecue_idx, ecue_title in enumerate(ue_data.get("ecues", []), start=1):
                    code_ecue = f"ECUE-{sigle}-S{sem_num:02d}-{ue_idx:02d}-{ecue_idx:02d}"
                    mod_syget = (
                        _resolve_or_create_syget_module(ecue_title, spec_for_module)
                        if synchroniser_modules_syget
                        else None
                    )
                    if mod_syget is not None:
                        modules_lies_ids.add(mod_syget.pk)

                    ecue_obj, _ = ECUERef.objects.update_or_create(
                        code_technique=code_ecue,
                        defaults={
                            "ue": ue_obj,
                            "ordre": ecue_idx,
                            "intitule": ecue_title.strip(),
                            "volume_cm": 0,
                            "volume_td": 0,
                            "volume_tp": 0,
                            "module_syget": mod_syget,
                        },
                    )
                    _upsert_mapping(
                        ExternalEntityMapping.EntityType.ECUE,
                        ecue_obj.pk,
                        code_ecue,
                        code_metier=f"{cle_source}#{ecue_idx}",
                        metadata={
                            "intitule": ecue_obj.intitule,
                            "module_syget_id": mod_syget.pk if mod_syget else None,
                        },
                    )
                    result.mappings_enregistres += 1
                    result.ecues += 1

    result.modules_syget_lies = len(modules_lies_ids)
    return result
