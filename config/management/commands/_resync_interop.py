"""Primitives des deux commandes de resynchronisation des séances.

L'appelant maintient une transaction du verrouillage jusqu'à la fin du lot.
Les services concernés utilisent l'ordre registres puis séances. En cas de
première publication apparue pendant l'attente, le lot est refusé plutôt que
de prendre un nouveau verrou de registre après celui d'une séance.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.injs_lmd.models import SeancePublicationRegistry
from apps.injs_lmd.services.sync_presences import (
    _empreinte_metier_seance,
    enregistrer_modification_seance,
    verifier_seance_modifiable,
)
from apps.seances.models import Seance


def verrouiller_selection(selection):
    """Relire les lignes ciblées sous verrou, et refuser une sélection périmée.

    Ces verrous de ligne sont effectifs sur PostgreSQL ; SQLite ne garantit pas
    leur sérialisation. L'absence de nouvelles lignes après la vérification ne
    constitue pas une garantie globale contre les écritures hors protocole.
    """
    if not transaction.get_connection().in_atomic_block:
        raise transaction.TransactionManagementError("La resynchronisation doit rester dans une transaction.")
    ids = list(selection.order_by("pk").values_list("pk", flat=True))
    registres = {
        reg.seance_id: reg
        for reg in SeancePublicationRegistry.objects.select_for_update().filter(seance_id__in=ids).order_by("pk")
    }
    seances = list(Seance.objects.select_for_update().filter(pk__in=ids).order_by("pk"))
    ids_actuels = list(selection.order_by("pk").values_list("pk", flat=True))
    registres_actuels = dict(SeancePublicationRegistry.objects.filter(seance_id__in=ids).values_list("seance_id", "pk"))
    if (
        ids_actuels != ids
        or [seance.pk for seance in seances] != ids
        or registres_actuels != {seance_id: reg.pk for seance_id, reg in registres.items()}
    ):
        raise ValidationError("Les séances ou leurs publications ont changé ; recommencez la resynchronisation.")
    return seances, registres


def appliquer_propositions(propositions, *, dry_run: bool, stdout) -> None:
    """Vérifier tout le lot avant écriture ; notifier chaque changement publié.

    Chaque proposition est un tuple (séance verrouillée, registre éventuel,
    champs à modifier, message de simulation). Les propositions sont déjà
    filtrées pour exclure les modifications sans effet.
    """
    for seance, registre, _valeurs, _message in propositions:
        verifier_seance_modifiable(registre or seance)
    for seance, registre, valeurs, message in propositions:
        if dry_run:
            stdout.write(f"[dry-run] {message}")
            continue
        empreinte = _empreinte_metier_seance(seance, registre) if registre else None
        for champ, valeur in valeurs.items():
            setattr(seance, champ, valeur)
        seance.save(update_fields=list(valeurs))
        if registre:
            enregistrer_modification_seance(seance, empreinte_avant=empreinte)
