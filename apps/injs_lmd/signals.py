"""Garde-fous non destructifs pour les suppressions ORM interop.

Les registres protègent directement leur formation et leur groupe principal
par les clés étrangères PROTECT. Le signal de groupe couvre aussi les groupes
mutualisés et les registres liés par une séance ; le signal de séance refuse
la suppression directe d'une séance enregistrée. Les références salle et
formateur sont également préservées lorsqu'une séance ou un snapshot enregistré
les utilise. Les services de cycle de vie détachent ou retirent explicitement
le registre avant une suppression autorisée. Ces garde-fous ne protègent ni le
SQL brut ni les autres écritures directes hors protocole.
"""

from __future__ import annotations

from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.db.models.signals import m2m_changed, pre_delete
from django.dispatch import receiver

from apps.formations.models import Formateur
from apps.groupes.models import Groupe
from apps.injs_lmd.models import SeancePublicationRegistry
from apps.parametrage.models import Salle
from apps.seances.models import Seance


@receiver(m2m_changed, sender=SeancePublicationRegistry.groupes_mutualises.through)
def empecher_mutualisation_seance_protegee(sender, instance, action, reverse, pk_set, using, **kwargs) -> None:
    """Protéger la composition de la séance, sans bloquer les membres des groupes.

    Les opérations du gestionnaire M2M sont atomiques : sur PostgreSQL, le
    verrou relit l'état après une éventuelle attente du callback. Les écritures
    directes sur la table de liaison contournent ce signal. Un clear inverse ne
    verrouille pas les relations ajoutées après sa sélection initiale.
    """
    if action not in {"pre_add", "pre_remove", "pre_clear"} or (action != "pre_clear" and not pk_set):
        return
    registres = SeancePublicationRegistry.objects.using(using)
    if reverse:
        ids = (
            list(registres.filter(groupes_mutualises__pk=instance.pk).values_list("pk", flat=True))
            if action == "pre_clear"
            else list(pk_set)
        )
    else:
        ids = [instance.pk]
    verrouilles = registres.select_for_update().filter(pk__in=ids).order_by("pk")
    if any(registre.est_verrouillee_par_pointage for registre in verrouilles):
        raise ValidationError(
            "Modification des groupes mutualisés refusée : une séance est protégée ou en quarantaine."
        )


def _verifier_groupe_avant_suppression(instance: Groupe, using: str) -> None:
    """Préserver aussi les registres mutualisés ou incohérents avec la séance.

    Le collecteur de suppressions appelle ce signal en transaction. Pour les
    séances non encore enregistrées, prendre les verrous de séance puis du
    groupe dans l'ordre du service de première publication, et vérifier à
    nouveau. Ce protocole ne couvre pas les écritures directes hors services.
    """
    registres = SeancePublicationRegistry.objects.using(using).filter(
        Q(groupe_principal_id=instance.pk) | Q(seance__groupe_id=instance.pk) | Q(groupes_mutualises__pk=instance.pk)
    )
    message = "Suppression refusée : un registre de séance est lié à ce groupe ; l'historique doit être conservé."
    if registres.exists():
        raise PermissionDenied(message)

    seances = Seance.objects.using(using).filter(groupe_id=instance.pk)
    ids = list(seances.order_by("pk").values_list("pk", flat=True))
    verrouillees = list(
        Seance.objects.using(using).select_for_update().filter(pk__in=ids).order_by("pk").values_list("pk", flat=True)
    )
    groupe_verrouille = Groupe.objects.using(using).select_for_update().filter(pk=instance.pk).exists()
    if (
        not groupe_verrouille
        or verrouillees != ids
        or list(seances.order_by("pk").values_list("pk", flat=True)) != ids
        or registres.exists()
    ):
        raise PermissionDenied(message)


@receiver(pre_delete, sender=Groupe)
def empecher_suppression_groupe_avec_registre(sender, instance: Groupe, using: str, **kwargs) -> None:
    _verifier_groupe_avant_suppression(instance, using)


def _verifier_seance_avant_suppression(instance: Seance, using: str) -> None:
    """Refuser la suppression directe, y compris si une publication vient de finir."""
    registres = SeancePublicationRegistry.objects.using(using).filter(seance_id=instance.pk)
    message = "Suppression directe refusée : séance enregistrée ou modifiée ; utiliser le cycle de planification."
    if registres.exists():
        raise ValidationError(message)
    # Le service de première publication prend aussi le verrou de séance avant
    # de créer le registre. Vérifier de nouveau après une éventuelle attente.
    verrouillee = Seance.objects.using(using).select_for_update().filter(pk=instance.pk).exists()
    if not verrouillee or registres.exists():
        raise ValidationError(message)


@receiver(pre_delete, sender=Seance)
def empecher_suppression_seance_enregistree(sender, instance: Seance, using: str, **kwargs) -> None:
    _verifier_seance_avant_suppression(instance, using)


def _verifier_reference_avant_suppression(instance, using: str, champ: str, snapshot: str) -> None:
    """Empêcher SET_NULL silencieux et préserver les snapshots détachés.

    Appelé par le collecteur Django dans sa transaction, y compris lors d'une
    cascade site → bâtiment → salle. Sans registre visible, on verrouille les
    séances par PK puis la référence et on relit : une première publication
    concurrente doit prendre le même verrou de séance. Les suppressions sans
    registre gardent leur comportement SET_NULL historique. Ce protocole ne
    prétend pas protéger les écritures directes ou le SQL brut ; les verrous
    de ligne ne sont pas garantis par SQLite.
    """
    registres = SeancePublicationRegistry.objects.using(using).filter(
        Q(**{f"seance__{champ}": instance.pk}) | Q(**{snapshot: instance.pk})
    )
    message = "Suppression refusée : une séance ou un snapshot d'un registre utilise cette référence."
    if registres.exists():
        raise PermissionDenied(message)

    seances = Seance.objects.using(using).filter(**{champ: instance.pk})
    ids = list(seances.order_by("pk").values_list("pk", flat=True))
    verrouillees = list(
        Seance.objects.using(using).select_for_update().filter(pk__in=ids).order_by("pk").values_list("pk", flat=True)
    )
    reference_verrouillee = type(instance).objects.using(using).select_for_update().filter(pk=instance.pk).exists()
    if (
        not reference_verrouillee
        or verrouillees != ids
        or list(seances.order_by("pk").values_list("pk", flat=True)) != ids
        or registres.exists()
    ):
        raise PermissionDenied(message)


@receiver(pre_delete, sender=Salle)
def empecher_suppression_salle_avec_registre(sender, instance: Salle, using: str, **kwargs) -> None:
    _verifier_reference_avant_suppression(instance, using, "salle_id", "snapshot_salle_id")


@receiver(pre_delete, sender=Formateur)
def empecher_suppression_formateur_avec_registre(sender, instance: Formateur, using: str, **kwargs) -> None:
    _verifier_reference_avant_suppression(instance, using, "formateur_referentiel_id", "snapshot_formateur_id")
