"""API de reprise Outbox v1 (B2) — pull sans curseur et acquittement explicite.

Deux exigences guident ces tests : rien ne doit être servi par défaut (drapeau faux), et même
activée, l'API ne s'adresse qu'à des consommateurs nommément autorisés, déclarés et actifs.
"""

from __future__ import annotations

import datetime
import json

import pytest
from django.test import Client
from django.urls import reverse

from apps.injs_lmd.models import (
    OutboxConsommateur,
    OutboxLivraison,
    SeancePublicationRegistry,
    SyncOutboxEvent,
)
from apps.injs_lmd.services import reprise_outbox

DEBUT = datetime.datetime(2026, 1, 5, 8, 0, tzinfo=datetime.UTC)
URL_PULL = "injs_lmd:api_reprise_evenements"


@pytest.fixture
def jeton(settings):
    settings.SYGET_INTEROP_API_TOKEN = "jeton-fictif-reprise"
    return "jeton-fictif-reprise"


@pytest.fixture
def client_api(jeton):
    return Client(HTTP_AUTHORIZATION=f"Bearer {jeton}")


@pytest.fixture
def registre(formation):
    return SeancePublicationRegistry.objects.create(formation=formation, statut="PUBLIEE")


def _evenement(registre, cle: str) -> SyncOutboxEvent:
    return SyncOutboxEvent.objects.create(
        idempotency_key=cle,
        registre=registre,
        event_type=SyncOutboxEvent.EventType.SEANCE_PUBLIEE,
        payload={"idempotency_key": cle},
    )


@pytest.fixture
def actif(settings):
    settings.INTEROP_REPRISE_OUTBOX_ACTIVE = True
    settings.INTEROP_REPRISE_CONSOMMATEURS = ("presences-qr",)
    return settings


@pytest.fixture
def consommateur(actif):
    return OutboxConsommateur.objects.create(nom="presences-qr")


def _expirer_baux() -> None:
    """Simule l'expiration du bail comme le ferait une coupure de l'appelant."""
    from django.utils import timezone

    OutboxLivraison.objects.update(bail_jusqua=timezone.now() - datetime.timedelta(seconds=1))


def _pull(client, **parametres):
    return client.get(reverse(URL_PULL), parametres)


def _accuse(client, evenement, **charge):
    return client.post(
        reverse("injs_lmd:api_reprise_accuse", kwargs={"event_uuid": evenement.event_uuid}),
        data=json.dumps(charge),
        content_type="application/json",
    )


@pytest.mark.django_db
class TestInertieParDefaut:
    def test_pull_refuse_tant_que_la_reprise_n_est_pas_activee(self, client_api, registre, settings):
        settings.INTEROP_REPRISE_CONSOMMATEURS = ("presences-qr",)
        OutboxConsommateur.objects.create(nom="presences-qr")
        _evenement(registre, "k1")

        reponse = _pull(client_api, consommateur="presences-qr")

        assert reponse.status_code == 503
        assert "non activée" in reponse.json()["detail"]
        assert OutboxLivraison.objects.count() == 0

    def test_aucun_consommateur_autorise_par_defaut_meme_active(self, client_api, registre, settings):
        settings.INTEROP_REPRISE_OUTBOX_ACTIVE = True
        OutboxConsommateur.objects.create(nom="presences-qr")
        _evenement(registre, "k1")

        reponse = _pull(client_api, consommateur="presences-qr")

        assert reponse.status_code == 403
        assert OutboxLivraison.objects.count() == 0

    def test_jeton_absent_refuse(self, actif, registre):
        OutboxConsommateur.objects.create(nom="presences-qr")

        reponse = Client().get(reverse(URL_PULL), {"consommateur": "presences-qr"})

        assert reponse.status_code == 401


@pytest.mark.django_db
class TestAutorisationConsommateur:
    def test_consommateur_autorise_mais_non_declare(self, client_api, actif):
        reponse = _pull(client_api, consommateur="presences-qr")

        assert reponse.status_code == 403
        assert "non déclaré" in reponse.json()["detail"]

    def test_consommateur_declare_mais_inactif(self, client_api, actif):
        OutboxConsommateur.objects.create(nom="presences-qr", actif=False)

        reponse = _pull(client_api, consommateur="presences-qr")

        assert reponse.status_code == 403
        assert "inactif" in reponse.json()["detail"]

    def test_nom_de_consommateur_vide(self, client_api, actif):
        reponse = _pull(client_api)

        assert reponse.status_code == 403


@pytest.mark.django_db
class TestPull:
    def test_page_vide_repond_204(self, client_api, consommateur):
        reponse = _pull(client_api, consommateur="presences-qr")

        assert reponse.status_code == 204
        assert not reponse.content

    def test_les_evenements_sont_remis_avec_generation_et_empreinte(self, client_api, consommateur, registre):
        premier = _evenement(registre, "k1")
        _evenement(registre, "k2")

        reponse = _pull(client_api, consommateur="presences-qr")

        assert reponse.status_code == 200
        page = reponse.json()
        assert len(page) == 2
        item = page[0]
        assert item["event_uid"] == str(premier.event_uuid)
        assert item["type"] == SyncOutboxEvent.EventType.SEANCE_PUBLIEE
        assert item["empreinte"] == "k1"
        assert item["generation"] == 1
        assert item["tentatives"] == 1
        assert item["seance_uuid"] == str(registre.seance_uuid)
        assert item["version"] == premier.seance_version

    def test_limite_est_respectee_et_bornee(self, client_api, consommateur, registre, settings):
        settings.INTEROP_REPRISE_LIMITE_MAX = 2
        for index in range(4):
            _evenement(registre, f"k{index}")

        reponse = _pull(client_api, consommateur="presences-qr", limite="50")

        assert reponse.status_code == 200
        assert len(reponse.json()) == 2

    @pytest.mark.parametrize("limite", ["0", "-3", "beaucoup", "1.5"])
    def test_limite_invalide_refusee(self, client_api, consommateur, limite):
        reponse = _pull(client_api, consommateur="presences-qr", limite=limite)

        assert reponse.status_code == 400

    def test_deuxieme_pull_sans_acquittement_remet_les_memes_evenements(self, client_api, consommateur, registre):
        _evenement(registre, "k1")

        premiere = _pull(client_api, consommateur="presences-qr").json()
        _expirer_baux()
        seconde = _pull(client_api, consommateur="presences-qr").json()

        assert [item["event_uid"] for item in premiere] == [item["event_uid"] for item in seconde]
        assert seconde[0]["generation"] == 2
        assert seconde[0]["tentatives"] == 2


@pytest.mark.django_db
class TestAccuse:
    def test_acquittement_applique_retire_l_evenement_du_flux(self, client_api, consommateur, registre):
        evenement = _evenement(registre, "k1")
        page = _pull(client_api, consommateur="presences-qr").json()

        reponse = _accuse(
            client_api,
            evenement,
            consommateur="presences-qr",
            etat="APPLIQUE",
            generation=page[0]["generation"],
        )

        assert reponse.status_code == 200
        assert reponse.json()["etat"] == OutboxLivraison.Etat.APPLIQUE
        assert _pull(client_api, consommateur="presences-qr").status_code == 204

    def test_generation_perimee_refusee_sans_ecraser_l_etat(self, client_api, consommateur, registre):
        evenement = _evenement(registre, "k1")
        _pull(client_api, consommateur="presences-qr")
        _expirer_baux()
        seconde = _pull(client_api, consommateur="presences-qr").json()

        reponse = _accuse(client_api, evenement, consommateur="presences-qr", etat="APPLIQUE", generation=1)

        assert reponse.status_code == 409
        livraison = OutboxLivraison.objects.get(consommateur=consommateur, evenement=evenement)
        assert livraison.etat == OutboxLivraison.Etat.LIVRE
        assert livraison.bail_generation == seconde[0]["generation"]

    def test_etat_terminal_incoherent_refuse(self, client_api, consommateur, registre):
        evenement = _evenement(registre, "k1")
        page = _pull(client_api, consommateur="presences-qr").json()
        generation = page[0]["generation"]
        _accuse(client_api, evenement, consommateur="presences-qr", etat="REJETE", generation=generation)

        reponse = _accuse(client_api, evenement, consommateur="presences-qr", etat="APPLIQUE", generation=generation)

        assert reponse.status_code == 422

    def test_repetition_du_meme_acquittement_est_idempotente(self, client_api, consommateur, registre):
        evenement = _evenement(registre, "k1")
        generation = _pull(client_api, consommateur="presences-qr").json()[0]["generation"]

        premier = _accuse(client_api, evenement, consommateur="presences-qr", etat="APPLIQUE", generation=generation)
        second = _accuse(client_api, evenement, consommateur="presences-qr", etat="APPLIQUE", generation=generation)

        assert (premier.status_code, second.status_code) == (200, 200)

    def test_evenement_inconnu_repond_404(self, client_api, consommateur):
        fantome = type("Fantome", (), {"event_uuid": "00000000-0000-0000-0000-000000000000"})()

        reponse = _accuse(client_api, fantome, consommateur="presences-qr", etat="APPLIQUE", generation=1)

        assert reponse.status_code == 404

    @pytest.mark.parametrize("generation", ["1", None, True, 1.5])
    def test_generation_invalide_refusee(self, client_api, consommateur, registre, generation):
        evenement = _evenement(registre, "k1")

        reponse = _accuse(client_api, evenement, consommateur="presences-qr", etat="APPLIQUE", generation=generation)

        assert reponse.status_code == 400

    def test_consommateur_non_autorise_refuse(self, client_api, actif, registre):
        evenement = _evenement(registre, "k1")

        reponse = _accuse(client_api, evenement, consommateur="inconnu", etat="APPLIQUE", generation=1)

        assert reponse.status_code == 403


@pytest.mark.django_db
class TestConfigurationEtExploitation:
    def test_parametres_par_defaut_inertes(self, settings):
        from django.conf import settings as django_settings

        assert getattr(django_settings, "INTEROP_REPRISE_CONSOMMATEURS", ()) == ()
        assert django_settings.INTEROP_REPRISE_RETENTION_JOURS >= 1

    def test_fenetre_de_retention_suit_la_configuration(self, settings):
        settings.INTEROP_REPRISE_RETENTION_JOURS = 30

        fenetre = reprise_outbox.fenetre_retention(DEBUT)

        assert fenetre == DEBUT - datetime.timedelta(days=30)

    def test_purge_bornee_epargne_quarantaine(self, consommateur, registre):
        ancien_applique = _evenement(registre, "applique-ancien")
        ancien_quarantaine = _evenement(registre, "quarantaine-ancien")
        reprise_outbox.declarer_consommateur("presences-qr")
        reprise_outbox.revendiquer(consommateur, maintenant=DEBUT)
        reprise_outbox.accuser(
            consommateur, ancien_applique, etat=OutboxLivraison.Etat.APPLIQUE, generation=1, maintenant=DEBUT
        )
        reprise_outbox.mettre_en_quarantaine(consommateur, ancien_quarantaine, motif="conflit fictif")

        supprimes = reprise_outbox.purger_selon_reglage(maintenant=DEBUT + datetime.timedelta(days=120))

        assert supprimes == 1
        assert not OutboxLivraison.objects.filter(consommateur=consommateur, evenement=ancien_applique).exists()
        assert OutboxLivraison.objects.filter(consommateur=consommateur, evenement=ancien_quarantaine).exists()

    def test_commande_declare_et_affiche_les_etats(self, consommateur, registre, capsys):
        from django.core.management import call_command

        call_command("reprise_outbox", "--declarer", "presences-qr", "--etats", "presences-qr")

        sortie = capsys.readouterr().out
        assert "déclaré" in sortie
        assert "A_LIVRER" in sortie

    def test_commande_purge_en_simulation_n_efface_rien(self, consommateur, capsys):
        from django.core.management import call_command

        call_command("reprise_outbox", "--purger", "--simulation")

        assert "aucune suppression" in capsys.readouterr().out


@pytest.mark.django_db
class TestSupervisionEtInventaire:
    """Deux sondes d'exploitation : alerte de quarantaine et inventaire des lacunes INJS."""

    def test_alerte_silencieuse_sans_quarantaine(self, consommateur, capsys):
        from django.core.management import call_command

        call_command("reprise_outbox", "--alerte", "presences-qr")

        assert "0 en quarantaine" in capsys.readouterr().out

    def test_alerte_avec_code_de_sortie_2_si_quarantaine(self, consommateur, registre):
        from django.core.management import call_command

        evenement = _evenement(registre, "k-quarantaine")
        reprise_outbox.mettre_en_quarantaine(consommateur, evenement, motif="conflit fictif")

        with pytest.raises(SystemExit) as sortie:
            call_command("reprise_outbox", "--alerte", "presences-qr", "--json")

        assert sortie.value.code == 2

    def test_inventaire_referentiel_signale_les_lacunes(self, db):
        from django.core.management import call_command
        from io import StringIO

        from apps.injs_lmd.models import EcoleRef, FiliereRef, MentionRef
        from apps.injs_lmd.services.importer import importer_referentiel_officiel_injs

        importer_referentiel_officiel_injs(annee_code="2026-2027")
        ecole = EcoleRef.objects.first()
        mention = MentionRef.objects.first()
        FiliereRef.objects.create(
            code="F90",
            sigle="SANS-MAQ",
            libelle="Filière sans maquette",
            ecole=ecole,
            mention=mention,
        )
        sortie = StringIO()

        call_command("inventaire_referentiel_injs", stdout=sortie)

        texte = sortie.getvalue()
        assert "F90" in texte
        assert "lacune" in texte

    def test_inventaire_strict_echoue_s_il_reste_des_lacunes(self, db):
        from django.core.management import call_command
        from io import StringIO

        from apps.injs_lmd.models import EcoleRef, FiliereRef, MentionRef

        ecole = EcoleRef.objects.create(code="EC-T", libelle="École test")
        mention = MentionRef.objects.create(sigle="MEN-T", libelle="Mention test", ecole=ecole)
        FiliereRef.objects.create(code="F91", sigle="VIDE", libelle="Filière vide", ecole=ecole, mention=mention)

        with pytest.raises(SystemExit) as sortie:
            call_command("inventaire_referentiel_injs", "--strict", stdout=StringIO())

        assert sortie.value.code == 1

    def test_inventaire_json_est_exploitable(self, db):
        import json as module_json
        from django.core.management import call_command
        from io import StringIO

        sortie = StringIO()

        call_command("inventaire_referentiel_injs", "--json", stdout=sortie)

        constat = module_json.loads(sortie.getvalue())
        assert set(constat) >= {"filieres", "maquettes", "ue", "ecue", "lacunes"}
