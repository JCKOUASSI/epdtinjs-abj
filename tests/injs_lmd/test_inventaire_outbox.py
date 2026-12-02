"""Inventaire local de l'Outbox : lecture seule, sans preuve de réception distante."""

from __future__ import annotations

import json
from io import StringIO
from unittest.mock import Mock

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.injs_lmd.models import SeancePublicationRegistry, SyncOutboxEvent


@pytest.fixture
def evenements_fictifs(formation):
    registre = SeancePublicationRegistry.objects.create(
        formation=formation, statut="PUBLIEE", est_publiee_au_moins_une_fois=True
    )
    combinaisons = [
        ("PENDING", 0, False),
        ("PENDING", 1, False),
        ("PENDING", 32767, False),
        ("FAILED", 1, False),
        ("FAILED", 2, True),  # incohérence fictive obtenue hors protocole
        ("DELIVERED", 1, False),
        ("DELIVERED", 0, True),
        ("ETAT-PRIVE", 0, False),
    ]
    return [
        SyncOutboxEvent.objects.create(
            registre=registre,
            event_type="TYPE-PRIVE" if numero == 7 else "SEANCE_PUBLIEE",
            seance_version=numero + 1,
            idempotency_key=f"cle-privee-fictive-{numero}",
            payload={"donnee_personnelle_fictive": "DONNEE-NE-DOIT-PAS-SORTIR"},
            derniere_erreur="SECRET-NE-DOIT-PAS-SORTIR",
            statut_livraison=statut,
            tentatives=tentatives,
            consomme_par_pull=consomme,
        )
        for numero, (statut, tentatives, consomme) in enumerate(combinaisons)
    ]


def _inventaire(**options):
    sortie = StringIO()
    call_command("inventorier_outbox_interop", stdout=sortie, **options)
    return json.loads(sortie.getvalue()), sortie.getvalue()


@pytest.mark.django_db
def test_inventaire_exige_un_alias_de_base_explicite():
    with pytest.raises(CommandError, match="database"):
        _inventaire()


@pytest.mark.django_db
def test_inventaire_vide_ne_conclut_pas_sur_les_echanges():
    rapport, _ = _inventaire(database="default")
    assert rapport["base"] == "default"
    assert rapport["comptes"]["evenements"] == 0
    assert rapport["details"] == [] and rapport["details_tronques"] is False
    assert rapport["lecture_non_instantanee"] is True
    assert rapport["barriere_quarantaine"] == "NON_EVALUEE"
    assert rapport["observabilite"] == {
        "transport_en_vol": "INCONNU",
        "reception_distante": "INCONNUE",
        "application_distante": "INCONNUE",
    }


@pytest.mark.django_db
def test_inventaire_compte_les_etats_locaux_sans_lire_ni_exposer_le_payload(evenements_fictifs):
    avant = list(SyncOutboxEvent.objects.order_by("pk").values())
    with CaptureQueriesContext(connection) as requetes:
        rapport, sortie = _inventaire(database="default", max_affiches=500)
    assert rapport["comptes"] == {
        "evenements": 8,
        "pending": 3,
        "failed": 2,
        "delivered": 2,
        "statut_autre": 1,
        "pull_acquittes": 2,
        "pull_non_acquittes": 6,
        "delivered_non_acquittes_pull": 1,
        "acquittes_pull_hors_delivered": 1,
        "evenements_avec_tentatives": 5,
        "pending_avec_tentatives": 2,
        "tentatives_au_plafond_ou_plus": 1,
    }
    assert len(rapport["details"]) == 8 and rapport["details_tronques"] is False
    assert [item["id"] for item in rapport["details"]] == [evt.pk for evt in evenements_fictifs]
    assert rapport["details"][-1]["event_type"] == "INCONNU"
    assert rapport["details"][-1]["statut_livraison"] == "INCONNU"
    assert all(item["seance_uuid"] == str(evenements_fictifs[0].registre.seance_uuid) for item in rapport["details"])
    for valeur in [
        "DONNEE-NE-DOIT-PAS-SORTIR",
        "SECRET-NE-DOIT-PAS-SORTIR",
        "cle-privee-fictive",
        "ETAT-PRIVE",
        "TYPE-PRIVE",
    ]:
        assert valeur not in sortie
    assert all(q["sql"].lstrip().upper().startswith("SELECT ") for q in requetes)
    assert all("payload" not in q["sql"].lower() and "derniere_erreur" not in q["sql"].lower() for q in requetes)
    assert list(SyncOutboxEvent.objects.order_by("pk").values()) == avant


@pytest.mark.django_db
def test_details_sont_desactives_par_defaut_et_bornes_par_id(evenements_fictifs):
    sans_details, sortie = _inventaire(database="default")
    assert sans_details["details"] == [] and sans_details["details_tronques"] is True
    assert str(evenements_fictifs[0].event_uuid) not in sortie
    limite, _ = _inventaire(database="default", max_affiches=2)
    assert [item["id"] for item in limite["details"]] == [e.pk for e in evenements_fictifs[:2]]
    assert limite["details_tronques"] is True and limite["comptes"]["evenements"] == 8


@pytest.mark.django_db
@pytest.mark.parametrize("maximum", [-1, 501, 10**9])
def test_inventaire_refuse_une_borne_de_details_invalide_avant_lecture(maximum):
    with CaptureQueriesContext(connection) as requetes, pytest.raises(CommandError, match="max-affiches"):
        _inventaire(database="default", max_affiches=maximum)
    assert len(requetes) == 0


@pytest.mark.django_db
@pytest.mark.parametrize("alias", [None, "", "base-absente"])
def test_refuse_aussi_un_alias_invalide_en_appel_programmatique(alias):
    from apps.injs_lmd.management.commands.inventorier_outbox_interop import Command

    with CaptureQueriesContext(connection) as requetes, pytest.raises(CommandError, match="database"):
        Command(stdout=StringIO()).handle(database=alias, max_affiches=0)
    assert len(requetes) == 0


@pytest.mark.django_db
@pytest.mark.parametrize("maximum", [True, 2.5, "2", None])
def test_refuse_aussi_une_borne_non_entiere_en_appel_programmatique(maximum):
    from apps.injs_lmd.management.commands.inventorier_outbox_interop import Command

    with CaptureQueriesContext(connection) as requetes, pytest.raises(CommandError, match="max-affiches"):
        Command(stdout=StringIO()).handle(database="default", max_affiches=maximum)
    assert len(requetes) == 0


def test_inventaire_utilise_lalias_explicite_avec_un_gestionnaire_simule(monkeypatch):
    """Contrôle du routage de la commande, sans prétendre tester deux bases réelles."""
    from apps.injs_lmd.management.commands import inventorier_outbox_interop as module

    queryset = Mock()
    queryset.aggregate.return_value = {"evenements": 0}
    queryset.exists.return_value = False
    utiliser = Mock(return_value=queryset)
    monkeypatch.setattr(module, "connections", {"lecture_fictive": object()})
    monkeypatch.setattr(module.SyncOutboxEvent.objects, "using", utiliser)
    sortie = StringIO()
    module.Command(stdout=sortie).handle(database="lecture_fictive", max_affiches=0)
    utiliser.assert_called_once_with("lecture_fictive")
    queryset.aggregate.assert_called_once()
    queryset.exists.assert_called_once()
    assert json.loads(sortie.getvalue())["base"] == "lecture_fictive"


@pytest.mark.django_db
def test_inventaire_nevalue_ni_ne_leve_la_barriere_de_quarantaine(evenements_fictifs):
    from django.utils import timezone

    from apps.injs_lmd.services.sync_presences import premiere_barriere_quarantaine_outbox

    registre = evenements_fictifs[0].registre
    SeancePublicationRegistry.objects.filter(pk=registre.pk).update(quarantaine_pointage_at=timezone.now())
    barriere = premiere_barriere_quarantaine_outbox()
    assert barriere is not None and barriere.evenement_id == evenements_fictifs[0].pk
    avant = list(SyncOutboxEvent.objects.order_by("pk").values())
    rapport, _ = _inventaire(database="default", max_affiches=2)
    assert rapport["barriere_quarantaine"] == "NON_EVALUEE"
    assert premiere_barriere_quarantaine_outbox() == barriere
    assert list(SyncOutboxEvent.objects.order_by("pk").values()) == avant
    registre.refresh_from_db()
    assert registre.est_en_quarantaine
