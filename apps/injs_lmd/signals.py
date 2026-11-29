"""
Signaux légers et non-destructifs de `apps.injs_lmd`.

- Bloque au niveau ORM la suppression physique d'une `Seance` dont le registre est
  verrouillé par un pointage Présences QR (`OUVERTE_EN_COURS`, `DEJA_POINTEE`, `CLOTUREE`).

La synchronisation du snapshot et l'émission des événements sont explicites dans
les services de cycle de vie : ce module ne les déclenche pas lors d'un `save()`.
Le signal ne protège pas toutes les écritures directes ni toutes les suppressions
par cascade.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db.models.signals import pre_delete
from django.dispatch import receiver

from apps.injs_lmd.models import SeancePublicationRegistry
from apps.seances.models import Seance


@receiver(pre_delete, sender=Seance)
def empecher_suppression_seance_pointee(sender, instance: Seance, **kwargs) -> None:
    registre = SeancePublicationRegistry.objects.filter(seance_id=instance.pk).first()
    if registre and registre.est_verrouillee_par_pointage:
        raise ValidationError(
            f"Impossible de supprimer la séance {registre.seance_uuid} ({instance.date} "
            f"{instance.heure_debut:%H:%M}) : elle est déjà ouverte, pointée ou clôturée dans Présences QR."
        )
