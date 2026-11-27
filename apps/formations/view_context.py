"""Construction de contexte template pour les vues formations."""

from __future__ import annotations

from apps.formations.forms import FormationModuleForm, FormationPeriodeForm
from apps.formations.models import Formation


def build_formation_detail_context(
    formation: Formation,
    module_form: FormationModuleForm,
    *,
    periode_form: FormationPeriodeForm | None = None,
) -> dict:
    """Contexte de la page détail formation."""
    from collections import defaultdict

    from apps.injs_lmd.models import SemestreRef
    from apps.parametrage.models import Batiment, ModuleTypeFormation, ModuleTypeFormationNiveau, Salle
    from apps.parametrage.services import choisir_association_niveau, niveau_formation_id, semestre_periode
    from apps.referentiels.models import Module

    niveau_id = niveau_formation_id(formation)
    historiques = defaultdict(list)
    for association in ModuleTypeFormation.objects.filter(type_formation_id=formation.type_formation_id):
        historiques[association.module_id].append(association)
    academiques = defaultdict(list)
    for association in ModuleTypeFormationNiveau.objects.filter(
        type_formation_id=formation.type_formation_id
    ).select_related("semestre"):
        academiques[association.module_id].append(association)

    modules_actifs = list(
        Module.objects.filter(actif=True, pk__in=historiques.keys() | academiques.keys())
        .values("id", "titre")
        .order_by("titre")
    )
    ids_actifs = {module["id"] for module in modules_actifs}

    def volumes_pour_semestre(semestre):
        volumes = []
        semestre_requis = False
        for module_id in ids_actifs:
            regles_historiques = historiques.get(module_id, [])
            resolution = choisir_association_niveau(
                academiques.get(module_id, []),
                niveau_id,
                historique_existe=bool(regles_historiques),
                semestre=semestre,
            )
            semestre_requis |= resolution.semestre_requis
            if resolution.utilise_niveaux:
                if resolution.association is not None:
                    volumes.append(
                        {
                            "module_id": module_id,
                            "grade_cible": "",
                            "volume_horaire_defaut": resolution.association.volume_horaire_defaut,
                            "niveau_injs": True,
                        }
                    )
            else:
                volumes.extend(
                    {
                        "module_id": module_id,
                        "grade_cible": a.grade_cible,
                        "volume_horaire_defaut": a.volume_horaire_defaut,
                        "niveau_injs": False,
                    }
                    for a in regles_historiques
                )
        volumes.sort(key=lambda item: (item["module_id"], item["grade_cible"]))
        return volumes, semestre_requis

    # Le catalogue union est filtré côté navigateur selon la période réellement choisie.
    # La validation côté serveur refait la résolution pour la même période.
    volumes, _ = volumes_pour_semestre(None)
    periodes = list(formation.periodes.select_related("profil_lmd__semestre__niveau").prefetch_related("modules"))
    volumes_par_periode = {}
    periodes_data = []
    for periode in periodes:
        semestre = semestre_periode(periode)
        volumes_periode, semestre_requis = volumes_pour_semestre(semestre)
        volumes_par_periode[str(periode.pk)] = volumes_periode
        periodes_data.append(
            {
                "id": periode.pk,
                "libelle": periode.libelle,
                "date_debut": periode.date_debut.isoformat(),
                "date_fin": periode.date_fin.isoformat(),
                "rythme": periode.get_rythme_mensuel_display(),
                "semestre": semestre.code if semestre else "",
                "semestre_requis": semestre_requis,
            }
        )
    modules_eligibles = {volume["module_id"] for lignes in volumes_par_periode.values() for volume in lignes}
    if not periodes:
        modules_eligibles.update(volume["module_id"] for volume in volumes)
    return {
        "formation": formation,
        "module_form": module_form,
        "periode_form": periode_form or FormationPeriodeForm(formation=formation),
        "periodes": periodes,
        "semestres": SemestreRef.objects.select_related("niveau").order_by("numero"),
        "modules_catalog_data": [module for module in modules_actifs if module["id"] in modules_eligibles],
        "periodes_data": periodes_data,
        "module_volumes_data": volumes,
        "module_volumes_par_periode_data": volumes_par_periode,
        "semestre_associations_sans_periode": any(p["semestre_requis"] for p in periodes_data),
        "niveau_associations_sans_qualification": bool(academiques) and niveau_id is None,
        "batiments_data": list(
            Batiment.objects.filter(actif=True, site__isnull=False).values("id", "nom", "site_id").order_by("nom")
        ),
        "salles_data": list(
            Salle.objects.filter(actif=True, batiment__isnull=False).values("id", "nom", "batiment_id").order_by("nom")
        ),
    }


def location_json_context() -> dict:
    """Données sites/bâtiments/salles pour les formulaires module (JSON côté client)."""
    from apps.parametrage.models import Batiment, Salle

    return {
        "batiments_data": list(
            Batiment.objects.filter(actif=True, site__isnull=False).values("id", "nom", "site_id").order_by("nom")
        ),
        "salles_data": list(
            Salle.objects.filter(actif=True, batiment__isnull=False).values("id", "nom", "batiment_id").order_by("nom")
        ),
    }
