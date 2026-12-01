"""Corrections issues de la revue indépendante C1.

Chaque test correspond à une objection précise du relecteur. Le nom du test dit l'objection,
pas la correction : c'est ce qui permet de vérifier plus tard qu'on n'a pas déplacé le problème.

Les trois défauts confirmés :
1. la revendication ne revalidait que la génération, pas l'état ni l'expiration du bail ;
2. l'acquittement ne vérifiait pas qu'une remise était active (génération initiale = 0) ;
3. la purge échouait sur `ProtectedError` dès qu'une anomalie **résolue** protégeait la ligne.
Et un comportement contesté : une quarantaine ne suspendait que sa ligne, pas le consommateur.
"""

from __future__ import annotations

import datetime

import pytest
from django.test import Client

from apps.injs_lmd.models import (
    OutboxAnomalie,
    OutboxConsommateur,
    OutboxLivraison,
    SeancePublicationRegistry,
    SyncOutboxEvent,
)
from apps.injs_lmd.services import reprise_outbox

DEBUT = datetime.datetime(2026, 2, 2, 8, 0, tzinfo=datetime.UTC)


@pytest.fixture
def registre(formation):
    return SeancePublicationRegistry.objects.create(formation=formation, statut="PUBLIEE")


def _evenement(registre, cle) -> SyncOutboxEvent:
    return SyncOutboxEvent.objects.create(
        idempotency_key=cle,
        registre=registre,
        event_type=SyncOutboxEvent.EventType.SEANCE_PUBLIEE,
        payload={"idempotency_key": cle},
    )


@pytest.fixture
def consommateur(db):
    return OutboxConsommateur.objects.create(nom="presences-qr")


@pytest.fixture
def reprise_activee(settings):
    settings.INTEROP_REPRISE_OUTBOX_ACTIVE = True
    settings.INTEROP_REPRISE_CONSOMMATEURS = ["presences-qr"]
    return settings


@pytest.mark.django_db
class TestObjection1RevendicationPerimee:
    """« Une revendication devenue périmée peut réécrire APPLIQUE ou QUARANTAINE en LIVRE. »"""

    def test_une_revendication_perimee_ne_peut_pas_ecraser_un_acquittement(
        self, consommateur, registre, reprise_activee
    ):
        evenement = _evenement(registre, "k-course-acquittement")
        remise = reprise_outbox.revendiquer(consommateur, maintenant=DEBUT)[0]
        # La ligne lue par une revendication concurrente, avant tout acquittement.
        perimee = OutboxLivraison.objects.get(pk=remise.livraison.pk)
        reprise_outbox.accuser(
            consommateur, evenement, etat=OutboxLivraison.Etat.APPLIQUE, generation=1, maintenant=DEBUT
        )

        resultat = reprise_outbox._revendiquer_ligne(
            perimee, instant=DEBUT + datetime.timedelta(minutes=30), fin_bail=DEBUT + datetime.timedelta(hours=1)
        )

        assert resultat is None, "une revendication périmée doit perdre, pas livrer deux fois"
        livraison = OutboxLivraison.objects.get(pk=remise.livraison.pk)
        assert livraison.etat == OutboxLivraison.Etat.APPLIQUE

    def test_une_revendication_perimee_ne_peut_pas_sortir_de_quarantaine(self, consommateur, registre, reprise_activee):
        evenement = _evenement(registre, "k-course-quarantaine")
        remise = reprise_outbox.revendiquer(consommateur, maintenant=DEBUT)[0]
        perimee = OutboxLivraison.objects.get(pk=remise.livraison.pk)
        reprise_outbox.mettre_en_quarantaine(consommateur, evenement, motif="conflit fictif")

        resultat = reprise_outbox._revendiquer_ligne(
            perimee, instant=DEBUT + datetime.timedelta(minutes=30), fin_bail=DEBUT + datetime.timedelta(hours=1)
        )

        assert resultat is None
        assert OutboxLivraison.objects.get(pk=remise.livraison.pk).etat == OutboxLivraison.Etat.QUARANTAINE

    def test_le_bail_expire_reste_revendicable(self, consommateur, registre, reprise_activee):
        """La correction ne doit pas bloquer la reprise légitime d'un bail expiré."""
        _evenement(registre, "k-bail-expire")
        premiere = reprise_outbox.revendiquer(consommateur, maintenant=DEBUT, duree_bail_secondes=60)[0]

        secondes = reprise_outbox.revendiquer(consommateur, maintenant=DEBUT + datetime.timedelta(minutes=5))

        assert [remise.generation for remise in secondes] == [premiere.generation + 1]
        assert secondes[0].evenement.pk == premiere.evenement.pk


@pytest.mark.django_db
class TestObjection2AcquittementSansRemise:
    """« Une ligne A_LIVRER de génération 0 peut être rendue terminale sans remise préalable. »"""

    def test_acquittement_sans_revendication_refuse(self, consommateur, registre, reprise_activee):
        reprise_outbox.declarer_consommateur("presences-qr")
        evenement = _evenement(registre, "k-sans-remise")
        reprise_outbox.revendiquer(consommateur, maintenant=DEBUT)
        livraison = OutboxLivraison.objects.get(consommateur=consommateur, evenement=evenement)
        assert livraison.bail_generation == 1  # la ligne existe à la génération 1 après remise

        # Une nouvelle ligne, jamais remise, reste à la génération 0.
        jamais_remis = _evenement(registre, "k-jamais-remis")
        OutboxLivraison.objects.filter(consommateur=consommateur, evenement=jamais_remis).delete()
        livraison_neuve = OutboxLivraison.objects.create(
            consommateur=consommateur, evenement=jamais_remis, etat=OutboxLivraison.Etat.A_LIVRER
        )
        assert livraison_neuve.bail_generation == 0

        with pytest.raises(reprise_outbox.EtatIncoherent):
            reprise_outbox.accuser(
                consommateur,
                jamais_remis,
                etat=OutboxLivraison.Etat.APPLIQUE,
                generation=0,
                maintenant=DEBUT,
            )

        livraison_neuve.refresh_from_db()
        assert livraison_neuve.etat == OutboxLivraison.Etat.A_LIVRER

    def test_acquittement_refuse_et_l_etat_reste_inchange(self, consommateur, registre, reprise_activee):
        evenement = _evenement(registre, "k-a-livrer-seul")
        OutboxLivraison.objects.create(
            consommateur=consommateur, evenement=evenement, etat=OutboxLivraison.Etat.A_LIVRER
        )

        with pytest.raises(reprise_outbox.EtatIncoherent) as refus:
            reprise_outbox.accuser(
                consommateur, evenement, etat=OutboxLivraison.Etat.REJETE, generation=0, maintenant=DEBUT
            )

        assert "remise active" in str(refus.value)


@pytest.mark.django_db
class TestObjection4QuarantaineSuspendLeConsommateur:
    """« La quarantaine exclut sa ligne mais ne bloque pas les suivantes du même consommateur. »"""

    def test_une_quarantaine_suspend_toute_la_file(self, consommateur, registre, reprise_activee):
        premier = _evenement(registre, "k-bloque")
        _evenement(registre, "k-suivant")
        reprise_outbox.revendiquer(consommateur, maintenant=DEBUT)
        reprise_outbox.mettre_en_quarantaine(consommateur, premier, motif="conflit fictif")

        with pytest.raises(reprise_outbox.QuarantaineOuverte):
            reprise_outbox.revendiquer(consommateur, maintenant=DEBUT + datetime.timedelta(hours=1))

    def test_la_levee_rend_la_file_a_nouveau_servie(self, consommateur, registre, reprise_activee):
        premier = _evenement(registre, "k-bloque-2")
        suivant = _evenement(registre, "k-suivant-2")
        reprise_outbox.declarer_consommateur("presences-qr")
        reprise_outbox.revendiquer(consommateur, maintenant=DEBUT)
        reprise_outbox.mettre_en_quarantaine(consommateur, premier, motif="conflit fictif")

        reprise_outbox.lever_quarantaine(consommateur, premier, motif="arbitrage", decideur="responsable interop")
        remises = reprise_outbox.revendiquer(consommateur, maintenant=DEBUT + datetime.timedelta(hours=1))

        assert {remise.evenement.pk for remise in remises} == {premier.pk, suivant.pk}

    def test_l_api_repond_409_pendant_la_suspension(self, consommateur, registre, reprise_activee):
        evenement = _evenement(registre, "k-api-409")
        reprise_outbox.revendiquer(consommateur, maintenant=DEBUT)
        reprise_outbox.mettre_en_quarantaine(consommateur, evenement, motif="conflit fictif")
        client = Client()
        client.defaults["HTTP_AUTHORIZATION"] = "Bearer " + (reprise_activee.SYGET_INTEROP_API_TOKEN or "")

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(reprise_activee, "SYGET_INTEROP_API_TOKEN", "jeton-fictif")
            reponse = client.get(
                "/api/interop/reprise/evenements/",
                {"consommateur": "presences-qr"},
                HTTP_AUTHORIZATION="Bearer jeton-fictif",
            )

        assert reponse.status_code == 409
        assert reponse.json()["code"] == "quarantaine_ouverte"


@pytest.mark.django_db
class TestObjection6PurgeEtAnomalieResolue:
    """« Une livraison APPLIQUE avec anomalie résolue reste protégée : la purge échoue. »"""

    def test_purge_ne_leve_pas_protectederror_sur_une_anomalie_resolue(self, consommateur, registre, reprise_activee):
        evenement = _evenement(registre, "k-anomalie-resolue")
        reprise_outbox.revendiquer(consommateur, maintenant=DEBUT)
        reprise_outbox.accuser(
            consommateur, evenement, etat=OutboxLivraison.Etat.APPLIQUE, generation=1, maintenant=DEBUT
        )
        livraison = OutboxLivraison.objects.get(consommateur=consommateur, evenement=evenement)
        OutboxAnomalie.objects.create(
            livraison=livraison,
            nature="CONFLIT",
            resolu_le=DEBUT,
            resolu_par="responsable interop",
        )

        supprimes = reprise_outbox.purger_appliques(DEBUT + datetime.timedelta(days=120))

        assert supprimes == 0
        assert OutboxLivraison.objects.filter(
            pk=livraison.pk
        ).exists(), "la trace d'une levée de quarantaine est conservée, pas détruite par la purge"

    def test_purge_supprime_toujours_les_lignes_sans_anomalie(self, consommateur, registre, reprise_activee):
        evenement = _evenement(registre, "k-sans-anomalie")
        reprise_outbox.revendiquer(consommateur, maintenant=DEBUT)
        reprise_outbox.accuser(
            consommateur, evenement, etat=OutboxLivraison.Etat.APPLIQUE, generation=1, maintenant=DEBUT
        )

        supprimes = reprise_outbox.purger_appliques(DEBUT + datetime.timedelta(days=120))

        assert supprimes == 1
        assert not OutboxLivraison.objects.filter(consommateur=consommateur, evenement=evenement).exists()
