"""Vue détaillée du partage de salle entre les 2 formations."""
from collections import defaultdict
from datetime import date

from apps.formations.models import Formation
from apps.seances.models import Seance


formations = list(Formation.objects.all().order_by("date_debut"))
print(f"Nombre de formations : {len(formations)}")
for f in formations:
    print(f"  - [{f.id}] {f.intitule} ({f.vague}) : {f.date_debut} -> {f.date_fin}")

print()

# 1) Jours communs ayant au moins une séance pour chaque formation.
days_per_f: dict[int, set[date]] = {}
rooms_per_f_day: dict[tuple[int, date], set[tuple]] = defaultdict(set)
seances_empty_room = defaultdict(int)
total_seances = defaultdict(int)
for s in Seance.objects.select_related("groupe").iterator():
    fid = s.groupe.formation_id
    days_per_f.setdefault(fid, set()).add(s.date)
    room = (
        (s.site_nom or "").strip().lower(),
        (s.batiment_nom or "").strip().lower(),
        (s.salle_nom or "").strip().lower(),
    )
    total_seances[fid] += 1
    if not any(room):
        seances_empty_room[fid] += 1
    rooms_per_f_day[(fid, s.date)].add(room)

for fid, total in total_seances.items():
    print(f"  Formation {fid} : {total} séances, dont {seances_empty_room[fid]} sans salle renseignée")

if len(days_per_f) < 2:
    print("Pas assez de formations avec séances.")
else:
    f_ids = list(days_per_f.keys())
    fa, fb = f_ids[0], f_ids[1]
    common_days = sorted(days_per_f[fa] & days_per_f[fb])
    print(f"\nJours où les 2 formations ont des séances : {len(common_days)}")
    # Cherche les salles partagées par jour
    shared_rows = []
    for d in common_days:
        rooms_a = rooms_per_f_day[(fa, d)]
        rooms_b = rooms_per_f_day[(fb, d)]
        shared = {r for r in rooms_a & rooms_b if any(r)}
        if shared:
            shared_rows.append((d, shared))

    print(f"Jours où une SALLE EST PARTAGÉE entre les 2 formations : {len(shared_rows)}")
    for d, shared in shared_rows[:50]:
        for site, bat, salle in sorted(shared):
            print(f"  - {d}  [{site} / {bat} / {salle}]")

    # Aperçu des salles utilisées par chaque formation
    rooms_a_all = {r for (f, _d), rs in rooms_per_f_day.items() if f == fa for r in rs if any(r)}
    rooms_b_all = {r for (f, _d), rs in rooms_per_f_day.items() if f == fb for r in rs if any(r)}
    print(f"\nNb salles distinctes utilisées par formation {fa} : {len(rooms_a_all)}")
    print(f"Nb salles distinctes utilisées par formation {fb} : {len(rooms_b_all)}")
    inter = rooms_a_all & rooms_b_all
    print(f"Salles utilisées par LES DEUX formations (sur toute la période) : {len(inter)}")
    for site, bat, salle in sorted(inter)[:30]:
        print(f"  · {site} / {bat} / {salle}")
