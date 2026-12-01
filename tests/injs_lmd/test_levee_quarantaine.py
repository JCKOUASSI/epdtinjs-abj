"""Levée de quarantaine (A7) : une décision humaine, tracée, jamais automatique."""

from __future__ import annotations

import datetime

import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.injs_lmd.models import (
    OutboxAnomalie,
    OutboxConsommateur,
    OutboxLivraison,
    SeancePublicationRegistry,
    SyncOutboxEvent,
)
from apps.injs_lmd.services import reprise_outbox

DEBUT = datetime.datetime(2026, 1, 5, 8, 0, tzinfo=datetime.UTC)


@pytest.fixture
def registre(formation):
    return SeancePublicationRegistry.objects.create(formation=formation, statut="PUBLIEE")


@pytest.fixture
def evenement(registre):
    return SyncOutboxEvent.objects.create(
        idempotency_key="k-levee",
        registre=registre,
        event_type=SyncOutboxEvent.EventType.SEANCE_PUBLIEE,
        payload={"idempotency_key": "k-levee"},
    )


@pytest.fixture
def consommateur(db):
    return OutboxConsommateur.objects.create(nom="presences-qr")


@pytest.fixture
def en_quarantaine(consommateur, evenement):
    return reprise_outbox.mettre_en_quarantaine(consommateur, evenement, motif="conflit fictif")


@pytest.mark.django_db
class TestLeveeDeQuarantaine:
    def test_levee_tracee_remet_le_couple_en_attente(self, consommateur, evenement, en_quarantaine, settings):
        settings.INTEROP_REPRISE_OUTBOX_ACTIVE = True

        livraison = reprise_outbox.lever_quarantaine(
            consommateur, evenement, motif="conflit arbitré avec INJS", decideur="responsable interop"
        )

        assert livraison.etat == OutboxLivraison.Etat.A_LIVRER
        assert "responsable interop" in livraison.motif
        anomalies = OutboxAnomalie.objects.filter(livraison=livraison)
        assert anomalies.count() == 1
        assert anomalies.first().resolu_le is not None
        assert anomalies.first().resolu_par == "responsable interop"
        assert len(reprise_outbox.revendiquer(consommateur, maintenant=DEBUT)) == 1

    @pytest.mark.parametrize("motif,decideur", [("", "resp"), ("motif seul", ""), ("  ", "  ")])
    def test_sans_motif_ou_decideur_la_levee_est_refusee(
        self, consommateur, evenement, en_quarantaine, motif, decideur
    ):
        with pytest.raises(ValueError):
            reprise_outbox.lever_quarantaine(consommateur, evenement, motif=motif, decideur=decideur)

        assert OutboxLivraison.objects.get(consommateur=consommateur, evenement=evenement).etat == (
            OutboxLivraison.Etat.QUARANTAINE
        )

    def test_levee_refusee_si_le_couple_n_est_pas_en_quarantaine(self, consommateur, evenement, registre, settings):
        settings.INTEROP_REPRISE_OUTBOX_ACTIVE = True
        autre = SyncOutboxEvent.objects.create(
            idempotency_key="k-normal",
            registre=registre,
            event_type=SyncOutboxEvent.EventType.SEANCE_PUBLIEE,
            payload={},
        )
        reprise_outbox.revendiquer(consommateur, limite=10, maintenant=DEBUT)

        with pytest.raises(reprise_outbox.QuarantaineNonLevable):
            reprise_outbox.lever_quarantaine(consommateur, autre, motif="motif", decideur="resp")

    def test_levee_refusee_si_aucune_remise_n_existe(self, consommateur, evenement):
        with pytest.raises(reprise_outbox.EtatIncoherent):
            reprise_outbox.lever_quarantaine(consommateur, evenement, motif="motif", decideur="resp")


@pytest.mark.django_db
class TestCommandeDeLevee:
    def test_la_commande_exige_un_decideur(self, consommateur, evenement, en_quarantaine, capsys):
        with pytest.raises(CommandError):
            call_command("reprise_outbox", "--lever", str(evenement.event_uuid), "--consommateur", "presences-qr")

    def test_la_commande_leve_et_trace(self, consommateur, evenement, en_quarantaine, capsys):
        call_command(
            "reprise_outbox",
            "--lever",
            str(evenement.event_uuid),
            "--consommateur",
            "presences-qr",
            "--motif",
            "arbitrage du 25/11",
            "--decideur",
            "responsable interop",
        )

        sortie = capsys.readouterr().out
        assert "Quarantaine levée" in sortie
        assert "responsable interop" in sortie
        assert OutboxLivraison.objects.get(consommateur=consommateur, evenement=evenement).etat == (
            OutboxLivraison.Etat.A_LIVRER
        )

    def test_evenement_inconnu_refuse(self, consommateur, capsys):
        with pytest.raises(CommandError):
            call_command(
                "reprise_outbox",
                "--lever",
                "00000000-0000-0000-0000-000000000000",
                "--consommateur",
                "presences-qr",
                "--motif",
                "m",
                "--decideur",
                "d",
            )
