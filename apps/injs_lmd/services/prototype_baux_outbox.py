"""Baux fictifs pour essais PostgreSQL : aucune API ni livraison réelle.

Les appels réclament un événement identifié ou choisissent un candidat visible.
Ils n'authentifient ni consommateur ni émetteur, ne transportent pas de payload
et n'ordonnent pas les quarantaines ou suppressions hors protocole. Ne pas
raccorder INJS à ce prototype.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.db.models.functions import Now

from apps.injs_lmd.models import BailOutboxPrototype, ReceptionOutboxPrototype, SyncOutboxEvent
from apps.injs_lmd.services.prototype_receptions_outbox import (
    DonneePrototypeInconnue,
    _connexion,
    _consommateur,
    _uuid,
    _verifier_absence_quarantaine,
    _verifier_isolation,
)


class BailDejaActif(RuntimeError):
    """Une autre revendication fictive n'a pas encore expiré."""


class BailPerime(RuntimeError):
    """Génération absente, différente ou expirée au contrôle."""


class EvenementDejaDeclare(RuntimeError):
    """Une réception déclarée empêche une nouvelle revendication."""


class EtatBailIncoherent(RuntimeError):
    """La déclaration et l'état du bail ne concordent pas."""


_GENERATION_MAX = 2**63 - 1


@dataclass(frozen=True)
class GenerationBail:
    identifiant_bail: UUID
    numero: int


@dataclass(frozen=True)
class BailFictif:
    generation: GenerationBail
    expire_le: datetime


@dataclass(frozen=True)
class RevendicationFictive:
    evenement_id: int
    evenement_uuid: UUID
    bail: BailFictif


def _heure_serveur(connexion):
    """Horloge murale du serveur, lue après l'acquisition du verrou événement."""
    with connexion.cursor() as curseur:
        curseur.execute("SELECT clock_timestamp()")
        return curseur.fetchone()[0]


def _verrouiller_evenement(evenement_uuid, database):
    evenement = (
        SyncOutboxEvent.objects.using(database)
        .select_for_update()
        .filter(event_uuid=evenement_uuid)
        .values_list("event_uuid", flat=True)
        .first()
    )
    if evenement is None:
        raise DonneePrototypeInconnue("Événement fictif introuvable.")
    return evenement


def _valider_generation(generation):
    if not isinstance(generation, GenerationBail):
        raise ValueError("Une génération de bail fictif est requise.")
    _uuid(generation.identifiant_bail, "identifiant_bail")
    if type(generation.numero) is not int or not 1 <= generation.numero <= _GENERATION_MAX:
        raise ValueError("Le numéro de génération doit être un entier positif sur 63 bits.")


def _valider_duree(duree_secondes):
    if type(duree_secondes) is not int or not 1 <= duree_secondes <= 300:
        raise ValueError("La durée du bail doit être un entier entre 1 et 300 secondes.")


def _revendiquer_sous_verrou(consommateur, evenement, *, database, connexion, duree_secondes):
    """L'appelant détient déjà le verrou de l'événement, dans sa transaction."""
    baux = BailOutboxPrototype.objects.using(database)
    bail = baux.select_for_update().filter(consommateur=consommateur, evenement_id=evenement).first()
    reception = (
        ReceptionOutboxPrototype.objects.using(database)
        .filter(consommateur=consommateur, evenement_id=evenement)
        .exists()
    )
    if reception:
        if bail is not None and bail.reception_declaree_le is None:
            raise EtatBailIncoherent("Réception présente sans clôture du bail fictif.")
        raise EvenementDejaDeclare("Réception déjà déclarée pour ce consommateur.")
    if bail is not None and bail.reception_declaree_le is not None:
        raise EtatBailIncoherent("Clôture de bail fictif sans déclaration conservée.")
    maintenant = _heure_serveur(connexion)
    if bail is not None and bail.expire_le > maintenant:
        raise BailDejaActif("Bail fictif encore actif.")
    expiration = maintenant + timedelta(seconds=duree_secondes)
    if bail is None:
        bail = baux.create(
            consommateur=consommateur,
            evenement_id=evenement,
            identifiant=uuid4(),
            generation=1,
            expire_le=expiration,
        )
    else:
        if bail.generation >= _GENERATION_MAX:
            raise EtatBailIncoherent("Compteur de génération du bail fictif saturé.")
        bail.generation += 1
        bail.expire_le = expiration
        bail.save(using=database, update_fields=["generation", "expire_le"])
    return BailFictif(
        generation=GenerationBail(identifiant_bail=bail.identifiant, numero=bail.generation), expire_le=expiration
    )


def revendiquer_bail(consommateur_uuid, evenement_uuid, *, database, duree_secondes=60):
    """Réclamer un événement précis sans curseur ni découverte de page.

    Un bail actif ou une réception déclarée interdit une nouvelle revendication.
    Après expiration, le compteur de génération augmente sous verrou. L'UUID et
    le compteur ne sont pas des justificatifs d'identité. Une suppression, une
    restauration ou un accès direct hors protocole peut contourner ces règles.
    """
    _uuid(consommateur_uuid, "consommateur_uuid")
    _uuid(evenement_uuid, "evenement_uuid")
    _valider_duree(duree_secondes)
    connexion = _connexion(database=database)
    with transaction.atomic(using=database):
        _verifier_isolation(connexion)
        consommateur = _consommateur(consommateur_uuid, database)
        _verifier_absence_quarantaine(database=database)
        evenement = _verrouiller_evenement(evenement_uuid, database)
        resultat = _revendiquer_sous_verrou(
            consommateur, evenement, database=database, connexion=connexion, duree_secondes=duree_secondes
        )
        _verifier_absence_quarantaine(database=database)
    return resultat


def _choisir_sous_verrou(consommateur, *, database):
    """Choisir au plus une ligne visible et non verrouillée, sans curseur durable."""
    receptions = ReceptionOutboxPrototype.objects.using(database).filter(
        consommateur_id=consommateur.pk, evenement_id=OuterRef("event_uuid")
    )
    baux_ouverts = BailOutboxPrototype.objects.using(database).filter(
        consommateur_id=consommateur.pk, evenement_id=OuterRef("event_uuid"), reception_declaree_le__isnull=True
    )
    # Now() est l'heure de début de cette instruction PostgreSQL ; la décision
    # de revendication vérifie à nouveau l'horloge et l'état après les verrous.
    baux_actifs = baux_ouverts.filter(expire_le__gt=Now())
    # Conserver comme candidats les deux états contradictoires : réception avec
    # bail ouvert, ou bail clos sans réception. La relecture les refusera.
    return (
        SyncOutboxEvent.objects.using(database)
        .alias(deja_recu=Exists(receptions), bail_ouvert=Exists(baux_ouverts), bail_actif=Exists(baux_actifs))
        .filter(Q(deja_recu=False, bail_actif=False) | Q(deja_recu=True, bail_ouvert=True))
        .select_for_update(skip_locked=True, of=("self",))
        .order_by("pk")
        .values_list("pk", "event_uuid")
        .first()
    )


def revendiquer_prochain(consommateur_uuid, *, database, duree_secondes=60):
    """Choisir et revendiquer au plus un événement fictif dans une transaction.

    On repart du début sans conserver de curseur. Les baux actifs et réceptions
    cohérentes sont écartés ; une incohérence sélectionnée est refusée. Les lignes
    verrouillées sont sautées, puis l'état du candidat est relu sous verrou. Si
    le candidat est devenu actif ou déjà déclaré, ou si rien n'est sélectionné,
    retourner None : cela ne prouve pas que la file est vide. Une incohérence
    constatée est refusée. Aucun ordre global, équité, coût borné, livraison,
    rétention ou révocation d'échange en vol n'est garanti par cette expérience.
    """
    _uuid(consommateur_uuid, "consommateur_uuid")
    _valider_duree(duree_secondes)
    connexion = _connexion(database=database)
    with transaction.atomic(using=database):
        _verifier_isolation(connexion)
        consommateur = _consommateur(consommateur_uuid, database)
        _verifier_absence_quarantaine(database=database)
        candidat = _choisir_sous_verrou(consommateur, database=database)
        resultat = None
        if candidat is not None:
            evenement_id, evenement_uuid = candidat
            try:
                bail = _revendiquer_sous_verrou(
                    consommateur, evenement_uuid, database=database, connexion=connexion, duree_secondes=duree_secondes
                )
            except (BailDejaActif, EvenementDejaDeclare):
                # L'état lu par la sélection peut avoir changé avant sa relecture.
                pass
            else:
                resultat = RevendicationFictive(evenement_id=evenement_id, evenement_uuid=evenement_uuid, bail=bail)
        _verifier_absence_quarantaine(database=database)
    return resultat


def acquitter_bail(consommateur_uuid, evenement_uuid, generation, *, database):
    """Déclarer une réception pour la génération encore valide, ou rejouer son accusé.

    La validité est vérifiée sur l'horloge PostgreSQL après le verrou événement ;
    le commit peut avoir lieu après expiration. Un rejeu de la génération déjà
    déclarée retourne False, même après expiration, tant que les deux traces
    existent. Une autre génération ou un bail expiré avant sa déclaration refuse.
    """
    _uuid(consommateur_uuid, "consommateur_uuid")
    _uuid(evenement_uuid, "evenement_uuid")
    _valider_generation(generation)
    connexion = _connexion(database=database)
    with transaction.atomic(using=database):
        _verifier_isolation(connexion)
        consommateur = _consommateur(consommateur_uuid, database)
        _verifier_absence_quarantaine(database=database)
        evenement = _verrouiller_evenement(evenement_uuid, database)
        bail = (
            BailOutboxPrototype.objects.using(database)
            .select_for_update()
            .filter(consommateur=consommateur, evenement_id=evenement)
            .first()
        )
        if bail is None or bail.identifiant != generation.identifiant_bail or bail.generation != generation.numero:
            raise BailPerime("Génération de bail fictif inconnue ou périmée.")
        receptions = ReceptionOutboxPrototype.objects.using(database)
        reception = receptions.filter(consommateur=consommateur, evenement_id=evenement).exists()
        if bail.reception_declaree_le is not None:
            if not reception:
                raise EtatBailIncoherent("Clôture de bail fictif sans déclaration conservée.")
            cree = False
        else:
            if reception:
                raise EtatBailIncoherent("Réception présente sans clôture du bail fictif.")
            maintenant = _heure_serveur(connexion)
            if bail.expire_le <= maintenant:
                raise BailPerime("Bail fictif expiré avant déclaration.")
            receptions.create(consommateur=consommateur, evenement_id=evenement)
            bail.reception_declaree_le = maintenant
            bail.save(using=database, update_fields=["reception_declaree_le"])
            cree = True
        _verifier_absence_quarantaine(database=database)
    return cree
