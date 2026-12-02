"""Prototype local de réceptions par consommateur, réservé aux tests PostgreSQL.

Pas d'API, d'authentification, de réservation dans la lecture ou de vérification
du destinataire. La suspension globale expérimentale ne sérialise pas toutes les
quarantaines. Ce module n'est pas un protocole de livraison et ne doit pas
raccorder INJS.
"""

from __future__ import annotations

import os
from uuid import UUID

from django.conf import settings
from django.db import connections, transaction
from django.db.models import Exists, OuterRef

from apps.injs_lmd.models import (
    BailOutboxPrototype,
    ConsommateurOutboxPrototype,
    NotificationPointageEnQuarantaine,
    ReceptionOutboxPrototype,
    SeancePublicationRegistry,
    SyncOutboxEvent,
)


class PrototypeOutboxDesactive(RuntimeError):
    """Refus hors du contexte fictif explicitement activé."""


class DonneePrototypeInconnue(ValueError):
    """Un consommateur ou événement fictif n'existe pas."""


class PrototypeOutboxQuarantaine(RuntimeError):
    """Suspension conservatrice de tout le prototype pour une quarantaine visible."""


class PrototypeOutboxBailExistant(RuntimeError):
    """La déclaration directe est interdite lorsqu'un bail fictif existe."""


def _connexion(*, database):
    # Double garde contre une utilisation accidentelle : le module de paramètres
    # de test vérifie un cluster privé, mais ces contrôles ne sont pas une
    # frontière de sécurité contre du code Python ou des paramètres falsifiés.
    if (
        getattr(settings, "SYGET_OUTBOX_PROTOTYPE_TEST", False) is not True
        or os.environ.get("DJANGO_SETTINGS_MODULE") != "tests.settings_postgres_jetable"
    ):
        raise PrototypeOutboxDesactive("Prototype réservé aux tests PostgreSQL explicitement activés.")
    if not isinstance(database, str) or database not in connections:
        raise ValueError("Un alias de base explicite est requis.")
    connexion = connections[database]
    if (
        connexion.vendor != "postgresql"
        or not str(connexion.settings_dict["NAME"]).startswith("test_syget_jetable_")
        or connexion.in_atomic_block
        or not connexion.get_autocommit()
    ):
        raise PrototypeOutboxDesactive("Une base PostgreSQL de test et l'autocommit sont requis.")
    return connexion


def _verifier_isolation(connexion):
    with connexion.cursor() as curseur:
        curseur.execute("SHOW transaction_isolation")
        if curseur.fetchone()[0] != "read committed":
            raise PrototypeOutboxDesactive("Le prototype exige l'isolation READ COMMITTED.")


def _verifier_absence_quarantaine(*, database):
    """Suspendre tout le prototype si une trace de quarantaine est visible.

    Une seule instruction SQL examine dates et notifications, y compris une
    notification sans date ou un registre sans événement. Ce contrôle ne prend
    pas un verrou global partagé avec les callbacks et ne révoque rien en vol.
    """
    dates = (
        SeancePublicationRegistry.objects.using(database)
        .filter(quarantaine_pointage_at__isnull=False)
        .order_by()
        .values_list("pk", flat=True)
    )
    signaux = NotificationPointageEnQuarantaine.objects.using(database).order_by().values_list("registre_id", flat=True)
    if dates.union(signaux, all=True).exists():
        raise PrototypeOutboxQuarantaine("Prototype suspendu : une quarantaine est visible.")


def _uuid(valeur, nom):
    if not isinstance(valeur, UUID):
        raise ValueError(f"{nom} doit être un UUID.")
    return valeur


def _consommateur(identifiant, database):
    consommateur = ConsommateurOutboxPrototype.objects.using(database).filter(identifiant=identifiant).first()
    if consommateur is None:
        raise DonneePrototypeInconnue("Consommateur fictif introuvable.")
    return consommateur


def lister_non_recus(consommateur_uuid, *, database, limite=300):
    """Lire une page depuis le début, sans livraison ni réservation des lignes.

    Le résultat est limité et peut répéter une page entière. Aucun curseur n'est
    conservé : un petit ID commis plus tard peut être retrouvé au passage suivant
    seulement si la ligne est conservée et les recherches finissent par l'atteindre.
    Toute quarantaine visible aux contrôles suspend le prototype, mais une
    quarantaine commise après le dernier contrôle peut précéder le retour de la page.
    """
    _uuid(consommateur_uuid, "consommateur_uuid")
    if type(limite) is not int or not 1 <= limite <= 300:
        raise ValueError("La limite doit être un entier compris entre 1 et 300.")
    connexion = _connexion(database=database)
    _verifier_isolation(connexion)
    consommateur = _consommateur(consommateur_uuid, database)
    _verifier_absence_quarantaine(database=database)
    receptions = ReceptionOutboxPrototype.objects.using(database).filter(
        consommateur_id=consommateur.pk, evenement_id=OuterRef("event_uuid")
    )
    page = list(
        SyncOutboxEvent.objects.using(database)
        .annotate(deja_declare=Exists(receptions))
        .filter(deja_declare=False)
        .order_by("pk")
        .values_list("pk", "event_uuid")[:limite]
    )
    _verifier_absence_quarantaine(database=database)
    return page


def declarer_reception(consommateur_uuid, evenement_uuid, *, database):
    """Enregistrer une déclaration fictive et idempotente, sans preuve de réception.

    Aucun appelant n'est authentifié et aucune lecture préalable n'est exigée.
    L'unicité concerne seulement le couple consommateur / UUID d'événement. Le
    verrou et la FK protègent l'événement déclaré dans les scénarios testés, pas
    les événements sans déclaration ni bail ou une suppression/recréation hors protocole.
    Un bail existant interdit cette voie, même expiré ou déjà acquitté : le rejeu
    doit alors utiliser la génération du bail. Une ancienne version ou une
    écriture directe peuvent contourner cette garde. Le contrôle de quarantaine
    n'est pas une sérialisation globale.
    """
    _uuid(consommateur_uuid, "consommateur_uuid")
    _uuid(evenement_uuid, "evenement_uuid")
    connexion = _connexion(database=database)
    with transaction.atomic(using=database):
        _verifier_isolation(connexion)
        consommateur = _consommateur(consommateur_uuid, database)
        _verifier_absence_quarantaine(database=database)
        evenement_verrouille = (
            SyncOutboxEvent.objects.using(database)
            .select_for_update()
            .filter(event_uuid=evenement_uuid)
            .values_list("event_uuid", flat=True)
            .first()
        )
        if evenement_verrouille is None:
            raise DonneePrototypeInconnue("Événement fictif introuvable.")
        if (
            BailOutboxPrototype.objects.using(database)
            .filter(consommateur=consommateur, evenement_id=evenement_verrouille)
            .exists()
        ):
            raise PrototypeOutboxBailExistant("Utiliser le service de bail fictif pour cet événement.")
        _reception, cree = ReceptionOutboxPrototype.objects.using(database).get_or_create(
            consommateur=consommateur, evenement_id=evenement_verrouille
        )
        _verifier_absence_quarantaine(database=database)
    return cree
