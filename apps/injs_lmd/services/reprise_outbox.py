"""Reprise Outbox v1 — socle inerte (R-10, spécification `SPECIFICATION_REPRISE_OUTBOX_V1.md`).

Ce module implémente le journal de reprise **sans l'activer** :

- la sélection se fait **par état**, jamais par identifiant, ce qui supprime le trou laissé par
  un événement commis tardivement derrière un curseur `apres` ;
- un bail avec génération empêche deux remises simultanées et refuse un acquittement périmé ;
- une quarantaine suspend le couple sans effacer de trace ;
- la purge ne touche que des couples `APPLIQUE` assez anciens, sans anomalie ouverte.

Tant que `INTEROP_REPRISE_OUTBOX_ACTIVE` n'est pas vrai, :func:`revendiquer` refuse de servir
quoi que ce soit : le pull actuel conserve son curseur et son comportement. Rien n'est exposé en
HTTP à ce stade (B2) : aucun contrat n'est modifié.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import Iterable, Optional

from django.conf import settings
from django.db import transaction
from django.db.models import Exists, F, Q
from django.utils import timezone

from apps.injs_lmd.models import OutboxAnomalie, OutboxConsommateur, OutboxLivraison, SyncOutboxEvent

REGLAGE_ACTIVATION = "INTEROP_REPRISE_OUTBOX_ACTIVE"
REGLAGE_CONSOMMATEURS = "INTEROP_REPRISE_CONSOMMATEURS"
REGLAGE_RETENTION_JOURS = "INTEROP_REPRISE_RETENTION_JOURS"
REGLAGE_LIMITE_MAX = "INTEROP_REPRISE_LIMITE_MAX"
DUREE_BAIL_DEFAUT_SECONDES = 300
LIMITE_PAGE_DEFAUT = 100


class RepriseDesactivee(RuntimeError):
    """La reprise n'est pas activée : aucun consommateur ne doit être servi."""


class GenerationPerimee(RuntimeError):
    """Acquittement d'une génération de bail antérieure (``409`` côté API)."""


class EtatIncoherent(RuntimeError):
    """Acquittement demandé dans un état qui n'a pas de sens (``422`` côté API)."""


class QuarantaineOuverte(RuntimeError):
    """Une anomalie non résolue suspend la sélection de **tout** le consommateur (``409``).

    Suspendre la seule ligne en quarantaine laisserait passer les événements suivants : leur
    ordre relatif n'aurait plus de sens, et un acquittement du suivant pourrait précéder la
    décision humaine sur le précédent. La levée (``lever_quarantaine``) est donc la seule voie
    de reprise.
    """


@dataclass(frozen=True)
class PropositionLivraison:
    """Une remise proposée : l'événement, la génération à acquitter et les octets à livrer."""

    evenement: SyncOutboxEvent
    livraison: OutboxLivraison
    generation: int
    tentatives: int


def reprise_active() -> bool:
    """Vrai si la reprise a été explicitement activée par la configuration."""
    return bool(getattr(settings, REGLAGE_ACTIVATION, False))


def declarer_consommateur(nom: str, *, actif: bool = True, jeton_hash: str = "") -> OutboxConsommateur:
    """Déclare (ou met à jour) un consommateur logique identifié par son nom.

    L'identité doit être authentifiée : l'empreinte du jeton est fournie par l'appelant, ce
    module ne fabrique ni ne vérifie aucun secret.
    """
    nom_propre = (nom or "").strip()
    if not nom_propre:
        raise ValueError("Un consommateur doit avoir un nom.")
    consommateur, _ = OutboxConsommateur.objects.update_or_create(
        nom=nom_propre,
        defaults={"actif": actif, "jeton_hash": (jeton_hash or "").strip()},
    )
    return consommateur


def _maintenant(maintenant: Optional[datetime.datetime]) -> datetime.datetime:
    return maintenant or timezone.now()


def _assurer_journal(consommateur: OutboxConsommateur) -> None:
    """Crée les lignes manquantes du journal pour les événements déjà connus.

    Coût proportionnel au nombre d'événements **nouveaux**, pas à toute la file : les couples
    existants sont relus par leur état, jamais par leur identifiant.
    """
    connus = OutboxLivraison.objects.filter(consommateur=consommateur).values_list("evenement_id", flat=True)
    manquants = SyncOutboxEvent.objects.exclude(event_uuid__in=connus)
    OutboxLivraison.objects.bulk_create(
        [
            OutboxLivraison(consommateur=consommateur, evenement=evenement, etat=OutboxLivraison.Etat.A_LIVRER)
            for evenement in manquants
        ],
        ignore_conflicts=True,
    )


def revendiquer(
    consommateur: OutboxConsommateur,
    *,
    limite: int = LIMITE_PAGE_DEFAUT,
    duree_bail_secondes: int = DUREE_BAIL_DEFAUT_SECONDES,
    maintenant: Optional[datetime.datetime] = None,
) -> list[PropositionLivraison]:
    """Remet les événements non appliqués du consommateur, sans curseur d'identifiant.

    Sélection : couples `A_LIVRER` ou `LIVRE` dont le bail est absent ou expiré. Chaque remise
    incrémente la génération, ce qui rend l'acquittement d'une remise précédente invalide.
    Une remise concurrente perdue (génération modifiée entre-temps) est simplement ignorée.
    """
    if not reprise_active():
        raise RepriseDesactivee(
            "Reprise Outbox désactivée : aucune remise ne doit être servie tant que "
            f"{REGLAGE_ACTIVATION} n'est pas vrai."
        )
    if not consommateur.actif:
        return []

    instant = _maintenant(maintenant)
    fin_bail = instant + datetime.timedelta(seconds=max(1, int(duree_bail_secondes)))
    _assurer_journal(consommateur)

    # Une anomalie non résolue suspend tout le consommateur : servir la suite laisserait passer
    # des événements dont l'ordre dépend de celui qui est bloqué.
    if _quarantaine_ouverte(consommateur).exists():
        raise QuarantaineOuverte(
            "Une anomalie non résolue suspend ce consommateur : aucune remise n'est servie "
            "tant qu'elle n'est pas levée explicitement."
        )

    candidats = list(
        OutboxLivraison.objects.filter(
            consommateur=consommateur,
            etat__in=[OutboxLivraison.Etat.A_LIVRER, OutboxLivraison.Etat.LIVRE],
        )
        .filter(Q(bail_jusqua__isnull=True) | Q(bail_jusqua__lte=instant))
        .select_related("evenement", "evenement__registre")
        .order_by("pk")[: max(1, int(limite)) * 3]
    )

    proposes: list[PropositionLivraison] = []
    for livraison in candidats:
        if len(proposes) >= max(1, int(limite)):
            break
        remise = _revendiquer_ligne(livraison, consommateur=consommateur, instant=instant, fin_bail=fin_bail)
        if remise is None:
            continue  # une autre écriture a gagné : ne pas servir deux fois
        proposes.append(remise)

    if not proposes and _quarantaine_ouverte(consommateur).exists():
        # La barrière s'est fermée entre la vérification initiale et les écritures : on le dit,
        # plutôt que de laisser croire que la file est vide.
        raise QuarantaineOuverte(
            "Une anomalie non résolue suspend ce consommateur : aucune remise n'est servie "
            "tant qu'elle n'est pas levée explicitement."
        )
    return proposes


def _quarantaine_ouverte(consommateur: OutboxConsommateur):
    """Anomalies non résolues du consommateur, sous forme de sous-requête réutilisable."""
    return OutboxAnomalie.objects.filter(resolu_le__isnull=True, livraison__consommateur=consommateur)


def _revendiquer_ligne(
    livraison: OutboxLivraison,
    *,
    consommateur: OutboxConsommateur,
    instant: datetime.datetime,
    fin_bail: datetime.datetime,
) -> Optional[PropositionLivraison]:
    """Réserve **une** ligne par comparaison-échange, ou renvoie ``None`` si elle a bougé.

    L'écriture conditionnelle revalide, dans la même requête, la génération **et** l'état **et**
    l'expiration du bail. La génération seule ne suffirait pas : un acquittement ne l'incrémente
    pas, donc une revendication lue avant un acquittement pourrait réécrire `APPLIQUE` en
    `LIVRE` — c'est-à-dire livrer deux fois. Même raison pour la quarantaine.
    """
    generation_attendue = livraison.bail_generation
    modifies = (
        OutboxLivraison.objects.filter(
            pk=livraison.pk,
            bail_generation=generation_attendue,
            etat__in=[OutboxLivraison.Etat.A_LIVRER, OutboxLivraison.Etat.LIVRE],
        )
        .filter(Q(bail_jusqua__isnull=True) | Q(bail_jusqua__lte=instant))
        .filter(~Exists(_quarantaine_ouverte(consommateur)))
        .update(
            etat=OutboxLivraison.Etat.LIVRE,
            bail_generation=generation_attendue + 1,
            bail_jusqua=fin_bail,
            tentatives=F("tentatives") + 1,
            premiere_lecture_le=livraison.premiere_lecture_le or instant,
        )
    )
    if modifies != 1:
        return None
    # L'état vient d'être écrit avec ces valeurs exactes : les refléter en mémoire évite une
    # requête de relecture par événement servi (mesuré : 302 → 102 requêtes par page de 100).
    livraison.etat = OutboxLivraison.Etat.LIVRE
    livraison.bail_generation = generation_attendue + 1
    livraison.bail_jusqua = fin_bail
    livraison.tentatives = livraison.tentatives + 1
    livraison.premiere_lecture_le = livraison.premiere_lecture_le or instant
    return PropositionLivraison(
        evenement=livraison.evenement,
        livraison=livraison,
        generation=livraison.bail_generation,
        tentatives=livraison.tentatives,
    )


def accuser(
    consommateur: OutboxConsommateur,
    evenement: SyncOutboxEvent,
    *,
    etat: str,
    generation: int,
    motif: str = "",
    maintenant: Optional[datetime.datetime] = None,
) -> OutboxLivraison:
    """Acquitte une remise : ``APPLIQUE`` ou ``REJETE``, avec la génération reçue.

    Un acquittement d'une génération antérieure est refusé (l'effet d'une remise plus récente
    pourrait être écrasé) ; un état terminal ne change plus, sauf répétition du même état, qui
    est idempotente.
    """
    if etat not in (OutboxLivraison.Etat.APPLIQUE, OutboxLivraison.Etat.REJETE):
        raise EtatIncoherent("Seuls APPLIQUE et REJETE peuvent être acquittés.")
    with transaction.atomic():
        livraison = (
            OutboxLivraison.objects.select_for_update().filter(consommateur=consommateur, evenement=evenement).first()
        )
        if livraison is None:
            raise EtatIncoherent("Aucune remise n'existe pour ce couple (événement, consommateur).")
        if int(generation) != livraison.bail_generation:
            raise GenerationPerimee(
                f"Génération {generation} périmée : la remise courante est {livraison.bail_generation}."
            )
        if livraison.etat in OutboxLivraison.ETATS_TERMINAUX:
            if livraison.etat == etat:
                return livraison  # répétition idempotente
            raise EtatIncoherent(f"État terminal {livraison.etat} : {etat} n'est plus acceptable.")
        if livraison.etat != OutboxLivraison.Etat.LIVRE:
            # Sans cette garde, une ligne jamais remise (génération 0) pourrait être déclarée
            # appliquée : le consommateur écrirait un acquittement pour un événement qu'il n'a
            # jamais reçu.
            raise EtatIncoherent(f"Acquittement refusé : aucune remise active pour ce couple (état {livraison.etat}).")

        livraison.etat = etat
        livraison.accuse_le = _maintenant(maintenant)
        livraison.motif = (motif or "")[:2000]
        livraison.bail_jusqua = None
        livraison.save(update_fields=["etat", "accuse_le", "motif", "bail_jusqua"])
    return livraison


def mettre_en_quarantaine(
    consommateur: OutboxConsommateur,
    evenement: SyncOutboxEvent,
    *,
    motif: str,
    nature: str = "SIGNAL_CONTRADICTOIRE",
    empreinte: str = "",
) -> OutboxLivraison:
    """Suspend la sélection du couple et conserve une anomalie ouverte.

    La ligne n'est jamais supprimée : une décision humaine peut la reprendre plus tard.
    """
    _assurer_journal(consommateur)
    with transaction.atomic():
        livraison = OutboxLivraison.objects.select_for_update().get(consommateur=consommateur, evenement=evenement)
        livraison.etat = OutboxLivraison.Etat.QUARANTAINE
        livraison.motif = (motif or "")[:2000]
        livraison.bail_jusqua = None
        livraison.save(update_fields=["etat", "motif", "bail_jusqua"])
        OutboxAnomalie.objects.create(
            livraison=livraison,
            nature=(nature or "SIGNAL_CONTRADICTOIRE")[:64],
            empreinte=(empreinte or "")[:128],
        )
    return livraison


def purger_appliques(avant: datetime.datetime, *, consommateurs: Optional[Iterable[OutboxConsommateur]] = None) -> int:
    """Purge les couples ``APPLIQUE`` antérieurs à ``avant``, sans aucune anomalie.

    Les états ``A_LIVRER``, ``LIVRE``, ``REJETE`` et ``QUARANTAINE`` ne sont **jamais** purgés
    automatiquement : ils portent une trace ou une action attendue.
    """
    # Attention : `exclude(anomalies__resolu_le__isnull=True)` exclurait aussi les lignes
    # sans aucune anomalie (jointure externe). On vise explicitement les couples porteurs
    # d'une anomalie non résolue.
    ouvertes = OutboxAnomalie.objects.filter(resolu_le__isnull=True).values("livraison_id")
    # Une anomalie **résolue** protège aussi la ligne : la FK est en `PROTECT`, et la trace d'une
    # levée de quarantaine a une valeur d'audit. Sans cette exclusion, la purge échouerait sur
    # `ProtectedError` au lieu de simplement conserver la trace.
    avec_anomalie = OutboxAnomalie.objects.values("livraison_id")
    qs = (
        OutboxLivraison.objects.filter(etat=OutboxLivraison.Etat.APPLIQUE, accuse_le__lt=avant)
        .exclude(pk__in=ouvertes)
        .exclude(pk__in=avec_anomalie)
    )
    if consommateurs is not None:
        qs = qs.filter(consommateur__in=list(consommateurs))
    supprimes, _ = qs.distinct().delete()
    return int(supprimes)


def archiver_anomalies_resolues(avant: datetime.datetime, chemin: str) -> dict[str, int | str]:
    """Exporte en JSON les anomalies **résolues** antérieures à ``avant``, puis les supprime.

    La purge épargne toute livraison porteuse d'une anomalie : sans archivage, ces lignes
    croîtraient indéfiniment. L'archivage déplace la trace hors de la base avant de la retirer —
    la décision de levée de quarantaine n'est pas perdue, elle change de support. Le fichier est
    écrit puis renommé atomiquement : une interruption ne laisse pas d'archive partielle.

    Retourne le nombre d'anomalies archivées et le chemin retenu.
    """
    import json
    import os

    anomalies = list(
        OutboxAnomalie.objects.filter(resolu_le__isnull=False, resolu_le__lt=avant)
        .select_related("livraison")
        .order_by("pk")
    )
    lignes = [
        {
            "livraison_id": anomalie.livraison_id,
            "consommateur": anomalie.livraison.consommateur_id,
            "nature": anomalie.nature,
            "empreinte": anomalie.empreinte,
            "constate_le": anomalie.constate_le.isoformat() if anomalie.constate_le else None,
            "resolu_le": anomalie.resolu_le.isoformat() if anomalie.resolu_le else None,
            "resolu_par": getattr(anomalie, "resolu_par", "") or "",
            "motif_resolution": "levée de quarantaine tracée dans le journal de la livraison",
        }
        for anomalie in anomalies
    ]
    temporaire = f"{chemin}.partiel"
    with open(temporaire, "w", encoding="utf-8") as flux:
        json.dump({"anomalies": lignes}, flux, ensure_ascii=False, indent=2)
        flux.write("\n")
    os.replace(temporaire, chemin)

    with transaction.atomic():
        supprimees = OutboxAnomalie.objects.filter(pk__in=[a.pk for a in anomalies]).delete()[0]
    return {"anomalies": len(lignes), "lignes_supprimees": int(supprimees), "fichier": chemin}


def etats_par_consommateur(consommateur: OutboxConsommateur) -> dict[str, int]:
    """Compteur par état, pour la supervision (aucune donnée métier)."""
    compteurs = {etat: 0 for etat in OutboxLivraison.Etat.values}
    for ligne in OutboxLivraison.objects.filter(consommateur=consommateur).values("etat"):
        compteurs[ligne["etat"]] = compteurs.get(ligne["etat"], 0) + 1
    return compteurs


class QuarantaineNonLevable(RuntimeError):
    """Levée demandée sur un couple qui n'est pas en quarantaine (``409`` côté API)."""


class ConsommateurRefuse(LookupError):
    """Consommateur non autorisé, non déclaré ou inactif (``403`` côté API)."""


def consommateurs_autorises() -> tuple[str, ...]:
    """Noms explicitement autorisés par la configuration ; vide par défaut."""
    return tuple(getattr(settings, REGLAGE_CONSOMMATEURS, ()) or ())


def limite_page_max() -> int:
    """Plafond de page, pour qu'un client ne puisse pas demander toute la file."""
    return max(1, int(getattr(settings, REGLAGE_LIMITE_MAX, LIMITE_PAGE_DEFAUT) or LIMITE_PAGE_DEFAUT))


def consommateur_pour_api(nom: str) -> OutboxConsommateur:
    """Résout un consommateur **autorisé et déclaré** à partir d'un nom fourni par un client.

    Trois refus distincts, dans cet ordre : nom absent de la configuration, consommateur non
    déclaré, consommateur déclaré mais inactif. Aucun consommateur n'est créé implicitement par
    une requête : la déclaration reste un acte d'exploitation (commande dédiée).
    """
    nom_propre = (nom or "").strip()
    autorises = consommateurs_autorises()
    if not nom_propre or nom_propre not in autorises:
        raise ConsommateurRefuse("Consommateur non autorisé par la configuration.")
    consommateur = OutboxConsommateur.objects.filter(nom=nom_propre).first()
    if consommateur is None:
        raise ConsommateurRefuse("Consommateur non déclaré sur cette instance.")
    if not consommateur.actif:
        raise ConsommateurRefuse("Consommateur déclaré mais inactif.")
    return consommateur


def fenetre_retention(maintenant: Optional[datetime.datetime] = None) -> datetime.datetime:
    """Date avant laquelle un couple ``APPLIQUE`` devient purgeable, selon la configuration."""
    # Plancher de sécurité : une fenêtre trop courte purgerait des états encore utiles au
    # diagnostic d'un incident. La valeur reste paramétrable au-delà de ce plancher.
    jours = max(7, int(getattr(settings, REGLAGE_RETENTION_JOURS, 90) or 90))
    return _maintenant(maintenant) - datetime.timedelta(days=jours)


def purger_selon_reglage(
    *,
    maintenant: Optional[datetime.datetime] = None,
    consommateurs: Optional[Iterable[OutboxConsommateur]] = None,
) -> int:
    """Purge bornée : uniquement des ``APPLIQUE`` plus anciens que la fenêtre configurée."""
    return purger_appliques(fenetre_retention(maintenant), consommateurs=consommateurs)


def lever_quarantaine(
    consommateur: OutboxConsommateur,
    evenement: SyncOutboxEvent,
    *,
    motif: str,
    decideur: str,
    maintenant: Optional[datetime.datetime] = None,
) -> OutboxLivraison:
    """Lève une quarantaine **sur décision humaine tracée** et remet le couple en attente.

    Aucune levée automatique n'est prévue : un motif et un décideur non vides sont exigés, sinon
    la fonction refuse. Les anomalies ouvertes du couple sont résolues avec le même horodatage et
    le même décideur, ce qui laisse une trace plutôt qu'un effacement.
    """
    motif_propre = (motif or "").strip()
    decideur_propre = (decideur or "").strip()
    if not motif_propre or not decideur_propre:
        raise ValueError("Une levée de quarantaine exige un motif et un décideur identifiés.")
    instant = _maintenant(maintenant)
    with transaction.atomic():
        livraison = (
            OutboxLivraison.objects.select_for_update().filter(consommateur=consommateur, evenement=evenement).first()
        )
        if livraison is None:
            raise EtatIncoherent("Aucune remise n'existe pour ce couple (événement, consommateur).")
        if livraison.etat != OutboxLivraison.Etat.QUARANTAINE:
            raise QuarantaineNonLevable(f"Le couple est en état {livraison.etat}, pas en quarantaine.")
        livraison.etat = OutboxLivraison.Etat.A_LIVRER
        livraison.bail_jusqua = None
        livraison.motif = f"Quarantaine levée par {decideur_propre} : {motif_propre}"[:2000]
        livraison.save(update_fields=["etat", "bail_jusqua", "motif"])
        OutboxAnomalie.objects.filter(livraison=livraison, resolu_le__isnull=True).update(
            resolu_le=instant, resolu_par=decideur_propre[:150]
        )
    return livraison
