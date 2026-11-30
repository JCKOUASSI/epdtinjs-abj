"""Baux fictifs pour essais PostgreSQL : aucune API ni livraison réelle.

Un appel réclame un événement déjà identifié. Il n'authentifie ni consommateur
ni émetteur, ne transporte pas de payload et n'ordonne pas les quarantaines ou
les suppressions hors protocole. Ne pas raccorder INJS à ce prototype.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from django.db import transaction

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


def revendiquer_bail(consommateur_uuid, evenement_uuid, *, database, duree_secondes=60):
    """Réclamer un événement précis sans curseur ni découverte de page.

    Un bail actif ou une réception déclarée interdit une nouvelle revendication.
    Après expiration, le compteur de génération augmente sous verrou. L'UUID et
    le compteur ne sont pas des justificatifs d'identité. Une suppression, une
    restauration ou un accès direct hors protocole peut contourner ces règles.
    """
    _uuid(consommateur_uuid, "consommateur_uuid")
    _uuid(evenement_uuid, "evenement_uuid")
    if type(duree_secondes) is not int or not 1 <= duree_secondes <= 300:
        raise ValueError("La durée du bail doit être un entier entre 1 et 300 secondes.")
    connexion = _connexion(database=database)
    with transaction.atomic(using=database):
        _verifier_isolation(connexion)
        consommateur = _consommateur(consommateur_uuid, database)
        _verifier_absence_quarantaine(database=database)
        evenement = _verrouiller_evenement(evenement_uuid, database)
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
        _verifier_absence_quarantaine(database=database)
        resultat = BailFictif(
            generation=GenerationBail(identifiant_bail=bail.identifiant, numero=bail.generation), expire_le=expiration
        )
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
