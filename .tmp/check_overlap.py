"""Détection des chevauchements de salles entre formations planifiées."""
from collections import defaultdict
from datetime import time

from apps.formations.models import Formation
from apps.seances.models import Seance


def _intervals_overlap(a_start: time, a_end: time, b_start: time, b_end: time) -> bool:
    """Deux intervalles horaires se chevauchent strictement."""
    return a_start < b_end and b_start < a_end


def main() -> None:
    formations = list(Formation.objects.all().order_by("date_debut"))
    print("=" * 80)
    print(f"Formations dans la plateforme : {len(formations)}")
    for f in formations:
        nb_seances = Seance.objects.filter(groupe__formation=f).count()
        print(
            f"  - [{f.id}] {f.intitule} (vague: {f.vague or '-'}) "
            f"| {f.date_debut} -> {f.date_fin} | séances: {nb_seances}"
        )
    print("=" * 80)

    if len(formations) < 2:
        print("Moins de 2 formations : pas de chevauchement possible entre formations.")
        return

    # Construit l'index des séances par (date, site, batiment, salle).
    seances = (
        Seance.objects.select_related("groupe", "groupe__formation", "module")
        .order_by("date", "heure_debut")
    )

    by_room_day: dict[tuple, list] = defaultdict(list)
    for s in seances:
        key = (
            s.date,
            (s.site_nom or "").strip().lower(),
            (s.batiment_nom or "").strip().lower(),
            (s.salle_nom or "").strip().lower(),
        )
        by_room_day[key].append(s)

    conflicts = []
    same_room_diff_formation_same_day = []  # même salle/jour, même créneau ou pas

    for key, lst in by_room_day.items():
        if len(lst) < 2:
            continue
        d, site, bat, salle = key
        if not salle:
            continue  # ignore séances sans salle nommée
        # Compare 2 à 2.
        for i in range(len(lst)):
            for j in range(i + 1, len(lst)):
                a = lst[i]
                b = lst[j]
                fa = a.groupe.formation_id
                fb = b.groupe.formation_id
                if fa == fb:
                    continue  # même formation
                same_room_diff_formation_same_day.append((a, b))
                if _intervals_overlap(a.heure_debut, a.heure_fin, b.heure_debut, b.heure_fin):
                    conflicts.append((a, b))

    print()
    print(f"Cas \"même salle / même jour / formations différentes\" : "
          f"{len(same_room_diff_formation_same_day)}")
    for a, b in same_room_diff_formation_same_day:
        print(
            f"  · {a.date}  salle [{a.site_nom} / {a.batiment_nom} / {a.salle_nom}]\n"
            f"      A: {a.groupe.formation.intitule} — groupe {a.groupe.nom} — "
            f"{a.module.titre} — {a.heure_debut}-{a.heure_fin}\n"
            f"      B: {b.groupe.formation.intitule} — groupe {b.groupe.nom} — "
            f"{b.module.titre} — {b.heure_debut}-{b.heure_fin}"
        )

    print()
    print(f"Chevauchements horaires effectifs (conflit réel) : {len(conflicts)}")
    for a, b in conflicts:
        print(
            f"  ! {a.date}  salle [{a.site_nom} / {a.batiment_nom} / {a.salle_nom}]\n"
            f"      A: {a.groupe.formation.intitule} — groupe {a.groupe.nom} — "
            f"{a.module.titre} — {a.heure_debut}-{a.heure_fin}\n"
            f"      B: {b.groupe.formation.intitule} — groupe {b.groupe.nom} — "
            f"{b.module.titre} — {b.heure_debut}-{b.heure_fin}"
        )

    if not conflicts and not same_room_diff_formation_same_day:
        print()
        print("Aucun cas de partage de salle (même jour) détecté entre les formations.")


main()
