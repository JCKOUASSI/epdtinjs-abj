"""Vérification : jours communs et exemples."""
from apps.formations.models import Formation
from apps.seances.models import Seance


for f in Formation.objects.all().order_by("id"):
    dates = list(
        Seance.objects.filter(groupe__formation=f)
        .order_by("date")
        .values_list("date", flat=True)
        .distinct()
    )
    print(f"\nFormation [{f.id}] {f.intitule} : {len(dates)} jours distincts de planning")
    print(f"  premiers jours : {dates[:5]}")
    print(f"  derniers jours : {dates[-5:]}")

formations = list(Formation.objects.all().order_by("id"))
if len(formations) >= 2:
    fa, fb = formations[0], formations[1]
    days_a = set(Seance.objects.filter(groupe__formation=fa).values_list("date", flat=True))
    days_b = set(Seance.objects.filter(groupe__formation=fb).values_list("date", flat=True))
    inter = sorted(days_a & days_b)
    print(f"\nJours en intersection : {len(inter)}")
    print("Exemples :", inter[:10])
