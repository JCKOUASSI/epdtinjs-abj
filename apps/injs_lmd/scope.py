"""Périmètre des registres et photographies interop pour les sessions humaines.

Le jeton inter-applicatif reste global et n'utilise pas ces filtres. La visibilité
sur une formation ne suffit pas pour modifier une formation dont on ne voit
qu'un module. Les photographies anciennes sont contrôlées sans les réécrire.
"""

from __future__ import annotations

from django.db.models import Q, QuerySet
from django.http import Http404

from apps.groupes.models import Groupe
from apps.injs_lmd.models import SeancePublicationRegistry
from shared.formations_scope import (
    module_rup_id_pour_utilisateur,
    queryset_formations,
    queryset_formations_entieres,
    queryset_groupes,
    queryset_seances,
    utilisateur_est_gestionnaire,
    utilisateur_est_rup,
    utilisateur_voit_toutes_les_formations,
)


def queryset_registres_session(user, *, base: QuerySet | None = None, ecriture: bool = False) -> QuerySet:
    """Registres visibles ou modifiables par une session, sans filtrer le flux Outbox.

    Un rattachement actuel incohérent ou à un groupe hors périmètre ne confère
    pas de droit. La validation des groupes *historiques* d'un payload est
    effectuée séparément après sa lecture cohérente.
    """
    qs = base if base is not None else SeancePublicationRegistry.objects.all()
    if utilisateur_voit_toutes_les_formations(user):
        return qs
    formations = queryset_formations_entieres(user) if ecriture else queryset_formations(user)
    groupes = Groupe.objects.filter(formation_id__in=formations.values("pk")) if ecriture else queryset_groupes(user)
    seances = (
        queryset_seances(user).filter(groupe__formation_id__in=formations.values("pk"))
        if ecriture
        else queryset_seances(user)
    )
    qs = qs.filter(formation_id__in=formations.values("pk"))
    if not ecriture:
        filtre = Q(pk__in=[])
        if utilisateur_est_gestionnaire(user):
            filtre |= Q(formation__responsable_id=user.pk)
        if utilisateur_est_rup(user):
            module_id = module_rup_id_pour_utilisateur(user)
            if module_id:
                filtre |= Q(module_id=module_id)
        qs = qs.filter(filtre)
    groupes_hors_perimetre = Groupe.objects.exclude(pk__in=groupes.values("pk"))
    return (
        qs.filter(Q(seance__isnull=True) | Q(seance_id__in=seances.values("pk")))
        .filter(Q(groupe_principal__isnull=True) | Q(groupe_principal_id__in=groupes.values("pk")))
        .exclude(groupes_mutualises__in=groupes_hors_perimetre)
    )


def verrouiller_registre_session(user, *, seance_uuid):
    """Sous transaction, relire le droit d'écriture après verrouillage du registre.

    Les mutations M2M via leur gestionnaire prennent ce même verrou sur
    PostgreSQL. Les changements de rôles ou de formations et les écritures
    directes hors de ce protocole ne sont pas sérialisés par ce contrôle.
    """
    registre = SeancePublicationRegistry.objects.select_for_update().filter(seance_uuid=seance_uuid).first()
    if registre is None or not queryset_registres_session(user, ecriture=True).filter(pk=registre.pk).exists():
        return None
    return registre


def registres_autorises_pour_seances(user, seances: QuerySet) -> bool:
    """Ne pas modifier un lot contenant un registre actuel hors du périmètre d'écriture."""
    if utilisateur_voit_toutes_les_formations(user):
        return True
    accessibles = queryset_registres_session(user, ecriture=True).values("pk")
    return (
        not SeancePublicationRegistry.objects.filter(seance_id__in=seances.values("pk"))
        .exclude(pk__in=accessibles)
        .exists()
    )


def exiger_seances_pour_session(user, seance_ids: list[int], *, groupe_id: int | None = None) -> None:
    """Vérifier un lot déjà verrouillé par le service, sans autoriser une séance déplacée."""
    from apps.seances.models import Seance

    formation_ids = queryset_formations_entieres(user).values("pk")
    if groupe_id is not None and not Groupe.objects.filter(pk=groupe_id, formation_id__in=formation_ids).exists():
        raise Http404
    ids = set(seance_ids)
    seances = Seance.objects.filter(pk__in=ids)
    if (
        seances.count() != len(ids)
        or seances.exclude(groupe__formation_id__in=formation_ids).exists()
        or (groupe_id is not None and seances.exclude(groupe_id=groupe_id).exists())
        or not registres_autorises_pour_seances(user, seances)
    ):
        raise Http404


def photos_accessibles_session(user, paires: list[tuple[SeancePublicationRegistry, dict]]) -> list[dict]:
    """Ne retourner que les photos dont tous les groupes historiques restent accessibles.

    Le contrat est indivisible : ne pas masquer des participants à l'intérieur
    d'une photo et prétendre qu'elle est complète. Les structures absentes ou
    ambiguës sont refusées pour les sessions à périmètre partiel. Un seul accès
    en base résout les groupes de toutes les photos de la page.
    """
    if utilisateur_voit_toutes_les_formations(user):
        return [payload for _registre, payload in paires]
    # La lecture cohérente peut rafraîchir le registre après une modification.
    # Revérifier son périmètre et ses rattachements avant de retourner la photo.
    etats_accessibles = {
        pk: (formation_id, module_id)
        for pk, formation_id, module_id in queryset_registres_session(user)
        .filter(pk__in=[registre.pk for registre, _payload in paires])
        .values_list("pk", "formation_id", "module_id")
    }
    candidates = []
    tous_groupes: set[int] = set()
    for registre, payload in paires:
        if etats_accessibles.get(registre.pk) != (registre.formation_id, registre.module_id):
            continue
        contexte = payload.get("contexte_academique")
        if not isinstance(contexte, dict):
            continue
        formation = contexte.get("formation")
        module = contexte.get("module")
        if (
            not isinstance(formation, dict)
            or type(formation.get("syget_id")) is not int
            or formation["syget_id"] != registre.formation_id
        ):
            continue
        if registre.module_id is None:
            if module is not None:
                continue
        elif (
            not isinstance(module, dict)
            or type(module.get("syget_id")) is not int
            or module["syget_id"] != registre.module_id
        ):
            continue
        groupes = payload.get("groupes")
        attendus = payload.get("attendus")
        if (
            not isinstance(groupes, list)
            or not isinstance(attendus, dict)
            or not isinstance(attendus.get("liste"), list)
        ):
            continue
        groupes_photo = set()
        groupes_a_verifier = set()
        for groupe in groupes:
            if not isinstance(groupe, dict):
                break
            groupe_id = groupe.get("syget_groupe_id")
            parent_id = groupe.get("groupe_parent_id")
            if type(groupe_id) is not int or groupe_id <= 0 or "groupe_parent_id" not in groupe:
                break
            if parent_id is not None and (type(parent_id) is not int or parent_id <= 0):
                break
            groupes_photo.add(groupe_id)
            groupes_a_verifier.add(groupe_id)
            if parent_id is not None:
                groupes_a_verifier.add(parent_id)
        else:
            if not all(
                isinstance(attendu, dict)
                and type(attendu.get("groupe_syget_id")) is int
                and attendu["groupe_syget_id"] in groupes_photo
                for attendu in attendus["liste"]
            ):
                continue
            candidates.append((payload, groupes_a_verifier))
            tous_groupes.update(groupes_a_verifier)
    autorises = set(queryset_groupes(user).filter(pk__in=tous_groupes).values_list("pk", flat=True))
    return [payload for payload, groupes in candidates if groupes <= autorises]
