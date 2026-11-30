"""Prototype local de réceptions par consommateur, réservé aux tests PostgreSQL.

Pas d'API, d'authentification, de bail, de vérification du destinataire ou de
prise en compte de la quarantaine. Ce module n'est pas un protocole de livraison
et ne doit pas être utilisé pour raccorder INJS ou reprendre des échanges.
"""

from __future__ import annotations

import os
from uuid import UUID

from django.conf import settings
from django.db import connections, transaction
from django.db.models import Exists, OuterRef

from apps.injs_lmd.models import ConsommateurOutboxPrototype, ReceptionOutboxPrototype, SyncOutboxEvent


class PrototypeOutboxDesactive(RuntimeError):
    """Refus hors du contexte fictif explicitement activé."""


class DonneePrototypeInconnue(ValueError):
    """Un consommateur ou événement fictif n'existe pas."""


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
    """
    _uuid(consommateur_uuid, "consommateur_uuid")
    if type(limite) is not int or not 1 <= limite <= 300:
        raise ValueError("La limite doit être un entier compris entre 1 et 300.")
    connexion = _connexion(database=database)
    _verifier_isolation(connexion)
    consommateur = _consommateur(consommateur_uuid, database)
    receptions = ReceptionOutboxPrototype.objects.using(database).filter(
        consommateur_id=consommateur.pk, evenement_uuid=OuterRef("event_uuid")
    )
    return list(
        SyncOutboxEvent.objects.using(database)
        .annotate(deja_declare=Exists(receptions))
        .filter(deja_declare=False)
        .order_by("pk")
        .values_list("pk", "event_uuid")[:limite]
    )


def declarer_reception(consommateur_uuid, evenement_uuid, *, database):
    """Enregistrer une déclaration fictive et idempotente, sans preuve de réception.

    Aucun appelant n'est authentifié et aucune lecture préalable n'est exigée.
    L'unicité en base concerne seulement le couple consommateur / UUID d'événement.
    La vérification de présence et l'enregistrement ne protègent pas d'une
    suppression concurrente de l'événement.
    """
    _uuid(consommateur_uuid, "consommateur_uuid")
    _uuid(evenement_uuid, "evenement_uuid")
    connexion = _connexion(database=database)
    with transaction.atomic(using=database):
        _verifier_isolation(connexion)
        consommateur = _consommateur(consommateur_uuid, database)
        if not SyncOutboxEvent.objects.using(database).filter(event_uuid=evenement_uuid).exists():
            raise DonneePrototypeInconnue("Événement fictif introuvable.")
        _reception, cree = ReceptionOutboxPrototype.objects.using(database).get_or_create(
            consommateur=consommateur, evenement_uuid=evenement_uuid
        )
    return cree
