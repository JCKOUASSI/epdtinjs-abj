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

    from apps.parametrage.models import Batiment, ModuleTypeFormation, ModuleTypeFormationNiveau, Salle
    from apps.parametrage.services import choisir_association_niveau, niveau_formation_id
    from apps.referentiels.models import Module

    niveau_id = niveau_formation_id(formation)
    historiques = defaultdict(list)
    for association in ModuleTypeFormation.objects.filter(type_formation_id=formation.type_formation_id):
        historiques[association.module_id].append(association)
    academiques = defaultdict(list)
    for association in ModuleTypeFormationNiveau.objects.filter(type_formation_id=formation.type_formation_id):
        academiques[association.module_id].append(association)

    volumes = []
    for module_id in historiques.keys() | academiques.keys():
        regles_historiques = historiques.get(module_id, [])
        resolution = choisir_association_niveau(
            academiques.get(module_id, []), niveau_id, historique_existe=bool(regles_historiques)
        )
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
    modules_eligibles = {volume["module_id"] for volume in volumes}
    periodes = list(formation.periodes.all())
    return {
        "formation": formation,
        "module_form": module_form,
        "periode_form": periode_form or FormationPeriodeForm(formation=formation),
        "periodes": periodes,
        "modules_catalog_data": list(
            Module.objects.filter(actif=True, pk__in=modules_eligibles).values("id", "titre").order_by("titre")
        ),
        "periodes_data": [
            {
                "id": p.pk,
                "libelle": p.libelle,
                "date_debut": p.date_debut.isoformat(),
                "date_fin": p.date_fin.isoformat(),
                "rythme": p.get_rythme_mensuel_display(),
            }
            for p in periodes
        ],
        "module_volumes_data": volumes,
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
