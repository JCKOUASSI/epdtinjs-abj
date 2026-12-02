"""Contrôle d'isolement de l'interop (fiche d'installation « temps 1 »).

Le contrôle doit être un vrai garde-fou : il doit dire « fermé » sur une installation neuve, et
« ouvert » dès qu'un des verrous est levé. Un contrôle qui répondrait toujours « fermé » serait
pire que pas de contrôle.
"""

from __future__ import annotations

import json

import pytest
from django.core.management import call_command

from apps.injs_lmd.models import OutboxConsommateur


@pytest.fixture
def reglages_fermes(settings):
    settings.INTEROP_REPRISE_OUTBOX_ACTIVE = False
    settings.INTEROP_REPRISE_CONSOMMATEURS = ()
    for nom in (
        "INJS_LMD_BASE_URL",
        "INJS_LMD_API_TOKEN",
        "PRESENCES_QR_WEBHOOK_URL",
        "PRESENCES_QR_WEBHOOK_SECRET",
        "SYGET_INTEROP_API_TOKEN",
    ):
        setattr(settings, nom, "")
    return settings


@pytest.mark.django_db
class TestVerificationIsolement:
    def test_une_installation_neuve_est_declaree_isolee(self, reglages_fermes, capsys):
        call_command("verifier_isolement_interop")

        sortie = capsys.readouterr().out
        assert "Interop fermée" in sortie

    def test_le_drapeau_d_activation_ouvert_est_signale(self, reglages_fermes, capsys):
        reglages_fermes.INTEROP_REPRISE_OUTBOX_ACTIVE = True

        with pytest.raises(SystemExit) as sortie:
            call_command("verifier_isolement_interop")

        assert sortie.value.code == 1
        assert "Interop OUVERTE" in capsys.readouterr().err

    def test_un_consommateur_autorise_est_signale(self, reglages_fermes):
        reglages_fermes.INTEROP_REPRISE_CONSOMMATEURS = ("presences-qr",)

        with pytest.raises(SystemExit):
            call_command("verifier_isolement_interop")

    def test_une_url_sortante_est_signalee(self, reglages_fermes):
        reglages_fermes.INJS_LMD_BASE_URL = "https://exemple-fictif.invalid"

        with pytest.raises(SystemExit):
            call_command("verifier_isolement_interop")

    def test_un_jeton_entrant_est_signale(self, reglages_fermes):
        reglages_fermes.SYGET_INTEROP_API_TOKEN = "jeton-fictif"

        with pytest.raises(SystemExit):
            call_command("verifier_isolement_interop")

    def test_un_consommateur_declare_est_signale(self, reglages_fermes, db):
        OutboxConsommateur.objects.create(nom="presences-qr", actif=True)

        with pytest.raises(SystemExit):
            call_command("verifier_isolement_interop")

    def test_la_sortie_json_est_analysable(self, reglages_fermes, capsys):
        call_command("verifier_isolement_interop", "--json")

        charge = json.loads(capsys.readouterr().out)
        assert charge["isole"] is True
        assert {constat["controle"] for constat in charge["constats"]} >= {
            "INTEROP_REPRISE_OUTBOX_ACTIVE",
            "INTEROP_REPRISE_CONSOMMATEURS",
            "consommateurs_declares",
        }

    def test_le_controle_n_ecrit_rien(self, reglages_fermes, db):
        from apps.injs_lmd.models import SyncOutboxEvent

        avant = (SyncOutboxEvent.objects.count(), OutboxConsommateur.objects.count())

        call_command("verifier_isolement_interop")

        assert (SyncOutboxEvent.objects.count(), OutboxConsommateur.objects.count()) == avant
