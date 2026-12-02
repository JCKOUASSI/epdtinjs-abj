"""Rattachement prudent d'une séance historique à une occurrence de module."""

from __future__ import annotations


def occurrence_pour_date(occurrences, date):
    """Renvoie l'unique occurrence identifiable, jamais la première d'une liste ambiguë.

    Les séances historiques ne portent pas d'identifiant FormationModule. Lorsqu'un
    module revient plusieurs fois, leurs dates permettent seulement de trancher si
    une seule période contient la date de la séance.
    """
    occurrences = list(occurrences)
    if len(occurrences) == 1:
        return occurrences[0]
    if not date:
        return None
    correspondances = [
        fm
        for fm in occurrences
        if (fm.date_debut or fm.periode.date_debut) <= date <= (fm.date_fin or fm.periode.date_fin)
    ]
    return correspondances[0] if len(correspondances) == 1 else None
