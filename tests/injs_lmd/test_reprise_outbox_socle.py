"""Socle de reprise Outbox (R-10) — dix comportements de la spécification v1.

La reprise est **inerte** : ces tests l'activent explicitement (`settings.INTEROP_REPRISE_OUTBOX_ACTIVE`)
et vérifient les propriétés du journal, sans toucher au pull existant ni exposer d'API.
"""

from __future__ import annotations

import datetime

import pytest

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


def _evenement(registre, cle: str) -> SyncOutboxEvent:
    return SyncOutboxEvent.objects.create(
        idempotency_key=cle,
        registre=registre,
        event_type=SyncOutboxEvent.EventType.SEANCE_PUBLIEE,
        payload={"idempotency_key": cle},
    )


@pytest.fixture
def consommateur(db):
    return OutboxConsommateur.objects.create(nom="presences-qr-test")


@pytest.fixture
def reprise_activee(settings):
    settings.INTEROP_REPRISE_OUTBOX_ACTIVE = True


@pytest.mark.django_db
def test_reprise_desactivee_par_defaut(consommateur, registre, settings):
    """Aucune remise ne doit être servie tant que l'interrupteur est éteint."""
    _evenement(registre, "k1")

    assert reprise_outbox.reprise_active() is False
    with pytest.raises(reprise_outbox.RepriseDesactivee):
        reprise_outbox.revendiquer(consommateur)
    assert OutboxLivraison.objects.count() == 0


@pytest.mark.django_db
def test_declaration_consommateur_idempotente():
    premier = reprise_outbox.declarer_consommateur("presences-qr", jeton_hash="a" * 64)
    second = reprise_outbox.declarer_consommateur("presences-qr", jeton_hash="b" * 64)

    assert premier.pk == second.pk
    assert OutboxConsommateur.objects.count() == 1
    second.refresh_from_db()
    assert second.jeton_hash == "b" * 64
    with pytest.raises(ValueError):
        reprise_outbox.declarer_consommateur("   ")


@pytest.mark.django_db
def test_revendication_cree_le_journal_et_pose_un_bail(consommateur, registre, reprise_activee):
    evenements = [_evenement(registre, f"k{index}") for index in range(3)]

    remises = reprise_outbox.revendiquer(consommateur, limite=2, maintenant=DEBUT)

    assert [remise.evenement.pk for remise in remises] == [evenements[0].pk, evenements[1].pk]
    assert {remise.generation for remise in remises} == {1}
    assert {remise.livraison.etat for remise in remises} == {OutboxLivraison.Etat.LIVRE}
    assert {remise.tentatives for remise in remises} == {1}
    reste = OutboxLivraison.objects.get(evenement=evenements[2])
    assert reste.etat == OutboxLivraison.Etat.A_LIVRER
    assert reste.tentatives == 0


@pytest.mark.django_db
def test_double_revendication_pendant_le_bail_ne_remet_pas(consommateur, registre, reprise_activee):
    evenements = [_evenement(registre, f"k{index}") for index in range(3)]
    reprise_outbox.revendiquer(consommateur, limite=2, maintenant=DEBUT)

    secondes = reprise_outbox.revendiquer(consommateur, limite=10, maintenant=DEBUT)

    assert [remise.evenement.pk for remise in secondes] == [evenements[2].pk]
    assert OutboxLivraison.objects.filter(tentatives=2).count() == 0


@pytest.mark.django_db
def test_bail_expire_remet_avec_une_generation_superieure(consommateur, registre, reprise_activee):
    evenement = _evenement(registre, "k1")
    premiere = reprise_outbox.revendiquer(consommateur, maintenant=DEBUT, duree_bail_secondes=5)[0]

    seconde = reprise_outbox.revendiquer(
        consommateur, maintenant=DEBUT + datetime.timedelta(seconds=10), duree_bail_secondes=5
    )[0]

    assert seconde.evenement.pk == evenement.pk
    assert premiere.generation == 1
    assert seconde.generation == 2
    assert seconde.tentatives == 2


@pytest.mark.django_db
def test_acquittement_applique_est_terminal(consommateur, registre, reprise_activee):
    evenement = _evenement(registre, "k1")
    remise = reprise_outbox.revendiquer(consommateur, maintenant=DEBUT)[0]

    livraison = reprise_outbox.accuser(
        consommateur, evenement, etat=OutboxLivraison.Etat.APPLIQUE, generation=remise.generation, maintenant=DEBUT
    )

    assert livraison.etat == OutboxLivraison.Etat.APPLIQUE
    assert livraison.bail_jusqua is None
    assert reprise_outbox.revendiquer(consommateur, maintenant=DEBUT) == []
    # Répétition du même état : idempotente. Changement d'état : refusé.
    reprise_outbox.accuser(consommateur, evenement, etat=OutboxLivraison.Etat.APPLIQUE, generation=remise.generation)
    with pytest.raises(reprise_outbox.EtatIncoherent):
        reprise_outbox.accuser(consommateur, evenement, etat=OutboxLivraison.Etat.REJETE, generation=remise.generation)


@pytest.mark.django_db
def test_acquittement_generation_perimee_refuse(consommateur, registre, reprise_activee):
    evenement = _evenement(registre, "k1")
    reprise_outbox.revendiquer(consommateur, maintenant=DEBUT, duree_bail_secondes=5)
    seconde = reprise_outbox.revendiquer(
        consommateur, maintenant=DEBUT + datetime.timedelta(seconds=10), duree_bail_secondes=5
    )[0]

    with pytest.raises(reprise_outbox.GenerationPerimee):
        reprise_outbox.accuser(
            consommateur, evenement, etat=OutboxLivraison.Etat.APPLIQUE, generation=seconde.generation - 1
        )
    assert OutboxLivraison.objects.get().etat == OutboxLivraison.Etat.LIVRE


@pytest.mark.django_db
def test_quarantaine_suspend_la_selection_et_conserve_la_trace(consommateur, registre, reprise_activee):
    evenement = _evenement(registre, "k1")

    livraison = reprise_outbox.mettre_en_quarantaine(
        consommateur, evenement, motif="signal contradictoire fictif", empreinte="abc123"
    )

    assert livraison.etat == OutboxLivraison.Etat.QUARANTAINE
    # Depuis la revue C1, la suspension porte sur **tout** le consommateur et se signale : servir
    # les événements suivants laisserait passer une file dont l'ordre dépend du blocage.
    with pytest.raises(reprise_outbox.QuarantaineOuverte):
        reprise_outbox.revendiquer(consommateur, maintenant=DEBUT)
    anomaly = OutboxAnomalie.objects.get(livraison=livraison)
    assert anomaly.nature == "SIGNAL_CONTRADICTOIRE"
    assert anomaly.empreinte == "abc123"
    assert anomaly.resolu_le is None


@pytest.mark.django_db
def test_pagination_sans_trou_ni_doublon(consommateur, registre, reprise_activee):
    evenements = [_evenement(registre, f"k{index}") for index in range(5)]

    servis: list[int] = []
    for _page in range(5):
        remises = reprise_outbox.revendiquer(consommateur, limite=2, maintenant=DEBUT)
        servis.extend(remise.evenement.pk for remise in remises)
        if not remises:
            break

    assert servis == [evenement.pk for evenement in evenements]
    assert len(set(servis)) == len(servis)


@pytest.mark.django_db
def test_un_evenement_resté_en_arriere_est_remis_sans_curseur(consommateur, registre, reprise_activee):
    """Équivalent du commit tardif : l'état, et non l'identifiant, décide de la remise."""
    anciens = [_evenement(registre, f"k{index}") for index in range(3)]
    for remise in reprise_outbox.revendiquer(consommateur, limite=10, maintenant=DEBUT):
        reprise_outbox.accuser(
            consommateur,
            remise.evenement,
            etat=OutboxLivraison.Etat.APPLIQUE,
            generation=remise.generation,
        )
    # Un événement d'identifiant plus petit resté non appliqué (cas d'un commit tardif).
    retarde = OutboxLivraison.objects.get(evenement=anciens[0], consommateur=consommateur)
    OutboxLivraison.objects.filter(pk=retarde.pk).update(
        etat=OutboxLivraison.Etat.A_LIVRER, accuse_le=None, bail_jusqua=None
    )

    remises = reprise_outbox.revendiquer(consommateur, limite=10, maintenant=DEBUT)

    assert [remise.evenement.pk for remise in remises] == [anciens[0].pk]


@pytest.mark.django_db
def test_consommateur_inactif_n_est_pas_servi(registre, reprise_activee):
    inactif = OutboxConsommateur.objects.create(nom="consommateur-retire", actif=False)
    _evenement(registre, "k1")

    assert reprise_outbox.revendiquer(inactif, maintenant=DEBUT) == []
    assert OutboxLivraison.objects.count() == 0


@pytest.mark.django_db
def test_purge_ne_touche_que_les_appliques_anciens(consommateur, registre, reprise_activee):
    applique = _evenement(registre, "k-applique")
    quarantaine = _evenement(registre, "k-quarantaine")
    avec_anomalie = _evenement(registre, "k-anomalie")
    for evenement in (applique, quarantaine, avec_anomalie):
        reprise_outbox.revendiquer(consommateur, maintenant=DEBUT, duree_bail_secondes=1)
    livraisons = {
        evenement.pk: OutboxLivraison.objects.get(evenement=evenement, consommateur=consommateur)
        for evenement in (applique, quarantaine, avec_anomalie)
    }
    reprise_outbox.accuser(
        consommateur,
        applique,
        etat=OutboxLivraison.Etat.APPLIQUE,
        generation=livraisons[applique.pk].bail_generation,
        maintenant=DEBUT,
    )
    reprise_outbox.accuser(
        consommateur,
        avec_anomalie,
        etat=OutboxLivraison.Etat.APPLIQUE,
        generation=livraisons[avec_anomalie.pk].bail_generation,
        maintenant=DEBUT,
    )
    reprise_outbox.mettre_en_quarantaine(consommateur, quarantaine, motif="conflit fictif")
    OutboxAnomalie.objects.create(livraison=livraisons[avec_anomalie.pk], nature="CONFLIT")

    supprimes = reprise_outbox.purger_appliques(DEBUT + datetime.timedelta(days=90))

    assert supprimes >= 1
    # La clé étrangère vise `event_uuid` : les valeurs comparées sont des UUID, pas des pk.
    restants = set(OutboxLivraison.objects.values_list("evenement_id", flat=True))
    assert applique.event_uuid not in restants, "un APPLIQUE ancien sans anomalie doit partir"
    assert quarantaine.event_uuid in restants, "une quarantaine ne se purge jamais automatiquement"
    assert avec_anomalie.event_uuid in restants, "une anomalie ouverte protège la trace"
