"""Examen borné d'un curseur pull : données fictives, aucune reprise réelle."""

from __future__ import annotations

import json
from io import StringIO
from unittest.mock import MagicMock, Mock

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, connection, transaction
from django.test.utils import CaptureQueriesContext

from apps.injs_lmd.models import SeancePublicationRegistry, SyncOutboxEvent


@pytest.fixture
def lignes_fictives(formation):
    registre = SeancePublicationRegistry.objects.create(formation=formation)
    lignes = []
    for numero, (acquitte, statut) in enumerate(
        [(False, "PENDING"), (True, "DELIVERED"), (False, "DELIVERED"), (True, "PENDING"), (False, "FAILED")]
    ):
        lignes.append(
            SyncOutboxEvent.objects.create(
                registre=registre,
                event_type="SEANCE_PUBLIEE",
                seance_version=numero + 1,
                idempotency_key=f"cle-privee-cursor-fictive-{numero}",
                payload={"secret_fictif": "PAYLOAD-NE-PAS-AFFICHER"},
                derniere_erreur="ERREUR-NE-PAS-AFFICHER",
                statut_livraison=statut,
                consomme_par_pull=acquitte,
            )
        )
    return registre, lignes


def _examiner(*, candidats=False, **options):
    sortie = StringIO()
    if candidats:
        with pytest.raises(CommandError, match="non acquitté"):
            call_command("examiner_curseur_outbox_interop", stdout=sortie, **options)
    else:
        call_command("examiner_curseur_outbox_interop", stdout=sortie, **options)
    return json.loads(sortie.getvalue()), sortie.getvalue()


@pytest.mark.django_db
def test_la_cible_et_le_curseur_sont_explicites():
    with pytest.raises(CommandError, match="database"):
        _examiner(curseur_id=1)
    with pytest.raises(CommandError, match="curseur-id"):
        _examiner(database="default")


@pytest.mark.django_db
def test_page_vide_ne_demontre_ni_la_sante_du_curseur_ni_la_reception():
    rapport, _ = _examiner(database="default", curseur_id=0)
    assert rapport["base"] == "default" and rapport["curseur_id"] == 0
    assert rapport["apres_page_id"] is None
    assert rapport["max_examines"] == 500 and rapport["max_affiches"] == 0
    assert rapport["evenements_examines"] == 0 and rapport["non_acquittes_pull"] == 0
    assert rapport["dernier_id_examine"] is None and not rapport["autres_lignes_visibles"]
    assert rapport["ids_non_acquittes_pull"] == [] and not rapport["details_tronques"]
    assert rapport["lecture_non_instantanee"] is True and rapport["exhaustivite_garantie"] is False
    assert rapport["curseur_sur"] == "INDETERMINE" and rapport["reprise_autorisee"] is False
    assert rapport["barriere_quarantaine"] == "NON_EVALUEE"
    assert rapport["observabilite"] == {
        "transport_en_vol": "INCONNU",
        "reception_distante": "INCONNUE",
        "application_distante": "INCONNUE",
    }


@pytest.mark.django_db
def test_une_page_signale_les_candidats_visibles_sans_lire_de_contenu_sensible(lignes_fictives):
    registre, lignes = lignes_fictives
    avant_lignes = list(SyncOutboxEvent.objects.order_by("pk").values())
    avant_registre = SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get()
    with CaptureQueriesContext(connection) as requetes:
        rapport, sortie = _examiner(
            database="default", curseur_id=lignes[4].pk, max_examines=3, max_affiches=1, candidats=True
        )
    assert rapport["evenements_examines"] == 3 and rapport["non_acquittes_pull"] == 2
    assert rapport["acquittes_pull"] == 1
    assert rapport["dernier_id_examine"] == lignes[2].pk and rapport["autres_lignes_visibles"] is True
    assert rapport["ids_non_acquittes_pull"] == [lignes[0].pk] and rapport["details_tronques"] is True
    assert rapport["reprise_autorisee"] is False and rapport["curseur_sur"] == "INDETERMINE"
    assert len(requetes) == 1 and requetes[0]["sql"].lstrip().upper().startswith("SELECT ")
    sql = requetes[0]["sql"].lower()
    assert all(mot not in sql for mot in ("payload", "idempotency_key", "derniere_erreur", "join"))
    for secret in (
        "PAYLOAD-NE-PAS-AFFICHER",
        "ERREUR-NE-PAS-AFFICHER",
        "cle-privee-cursor-fictive",
        str(registre.seance_uuid),
        str(lignes[0].event_uuid),
    ):
        assert secret not in sortie
    assert list(SyncOutboxEvent.objects.order_by("pk").values()) == avant_lignes
    assert SeancePublicationRegistry.objects.filter(pk=registre.pk).values().get() == avant_registre


@pytest.mark.django_db
def test_pagination_bornee_ne_considerer_que_les_ids_jusquau_curseur(lignes_fictives):
    _registre, lignes = lignes_fictives
    premier, _ = _examiner(database="default", curseur_id=lignes[3].pk, max_examines=2, candidats=True)
    assert premier["dernier_id_examine"] == lignes[1].pk
    assert premier["non_acquittes_pull"] == 1 and premier["autres_lignes_visibles"] is True
    second, _ = _examiner(
        database="default", curseur_id=lignes[3].pk, apres_page_id=lignes[1].pk, max_affiches=10, candidats=True
    )
    assert second["evenements_examines"] == 2 and second["non_acquittes_pull"] == 1
    # La ligne DELIVERED mais non acquittée est incluse ; l'outil ne prouve
    # pas si elle a été reçue par push, pull ou aucun des deux.
    assert second["ids_non_acquittes_pull"] == [lignes[2].pk]
    assert second["dernier_id_examine"] == lignes[3].pk and not second["autres_lignes_visibles"]
    dernier, _ = _examiner(database="default", curseur_id=lignes[3].pk, apres_page_id=lignes[3].pk)
    assert dernier["evenements_examines"] == 0 and dernier["dernier_id_examine"] is None
    assert dernier["exhaustivite_garantie"] is False


@pytest.mark.django_db
def test_sans_details_la_liste_des_ids_de_candidats_est_vide(lignes_fictives):
    _registre, lignes = lignes_fictives
    rapport, _ = _examiner(database="default", curseur_id=lignes[-1].pk, candidats=True)
    assert rapport["non_acquittes_pull"] == 3
    assert rapport["ids_non_acquittes_pull"] == [] and rapport["details_tronques"] is True
    # Le dernier ID examiné est toutefois toujours présent, même sans détails.
    assert rapport["dernier_id_examine"] == lignes[-1].pk


@pytest.mark.django_db
def test_les_ids_zero_et_negatifs_sont_visibles_si_aucune_page_initiale_nest_sautee(formation):
    registre = SeancePublicationRegistry.objects.create(formation=formation)
    for pk in [-2, 0]:
        SyncOutboxEvent.objects.create(
            id=pk,
            registre=registre,
            event_type="SEANCE_PUBLIEE",
            idempotency_key=f"cle-entier-fictive-{pk}",
            payload={},
        )
    rapport, _ = _examiner(database="default", curseur_id=0, max_affiches=10, candidats=True)
    assert rapport["ids_non_acquittes_pull"] == [-2, 0]
    assert rapport["dernier_id_examine"] == 0 and not rapport["autres_lignes_visibles"]
    suite, _ = _examiner(database="default", curseur_id=0, apres_page_id=0)
    assert suite["evenements_examines"] == 0 and suite["dernier_id_examine"] is None


@pytest.mark.django_db
@pytest.mark.parametrize(
    "cle,valeur",
    [
        ("database", None),
        ("database", "base-absente"),
        ("curseur_id", -1),
        ("curseur_id", 2**63),
        ("curseur_id", True),
        ("curseur_id", "1"),
        ("apres_page_id", -(2**63) - 1),
        ("apres_page_id", 2**63),
        ("apres_page_id", True),
        ("apres_page_id", 2),  # supérieur au curseur 1
        ("max_examines", 0),
        ("max_examines", 5001),
        ("max_examines", 2.5),
        ("max_examines", True),
        ("max_affiches", -1),
        ("max_affiches", 101),
        ("max_affiches", None),
        ("max_affiches", False),
    ],
)
def test_parametres_invalides_refuses_avant_lecture(cle, valeur):
    from apps.injs_lmd.management.commands.examiner_curseur_outbox_interop import Command

    options = {"database": "default", "curseur_id": 1, "apres_page_id": None, "max_examines": 500, "max_affiches": 0}
    options[cle] = valeur
    with CaptureQueriesContext(connection) as requetes, pytest.raises(CommandError):
        Command(stdout=StringIO()).handle(**options)
    assert len(requetes) == 0


def test_alias_explicite_relaye_au_gestionnaire_sans_se_connecter(monkeypatch):
    from apps.injs_lmd.management.commands import examiner_curseur_outbox_interop as module

    queryset = MagicMock()
    queryset.filter.return_value = queryset
    queryset.order_by.return_value = queryset
    queryset.values.return_value = queryset
    queryset.__getitem__.return_value = []
    utiliser = Mock(return_value=queryset)
    monkeypatch.setattr(module, "connections", {"lecture_fictive": object()})
    monkeypatch.setattr(module.SyncOutboxEvent.objects, "using", utiliser)
    sortie = StringIO()
    module.Command(stdout=sortie).handle(
        database="lecture_fictive", curseur_id=5, apres_page_id=None, max_examines=10, max_affiches=0
    )
    utiliser.assert_called_once_with("lecture_fictive")
    assert json.loads(sortie.getvalue())["base"] == "lecture_fictive"


@pytest.mark.django_db
def test_un_acquittement_global_peut_masquer_un_candidat_pour_un_autre_consommateur(lignes_fictives):
    _registre, lignes = lignes_fictives
    # Le booléen est partagé : même si un autre consommateur n'a jamais lu ces
    # lignes, ce rapport ne peut pas reconstituer sa réception ou son retard.
    SyncOutboxEvent.objects.filter(pk__in=[ligne.pk for ligne in lignes]).update(consomme_par_pull=True)
    rapport, _ = _examiner(database="default", curseur_id=lignes[-1].pk, max_affiches=10)
    assert rapport["non_acquittes_pull"] == 0 and rapport["acquittes_pull"] == 5
    assert rapport["curseur_sur"] == "INDETERMINE" and rapport["reprise_autorisee"] is False
    assert rapport["observabilite"]["reception_distante"] == "INCONNUE"


@pytest.mark.parametrize("etat", [None, 2, "VALEUR-PRIVEE-INCONNUE"])
def test_un_etat_pull_illisible_est_compte_sans_exposer_sa_valeur(monkeypatch, etat):
    """Donnée simulée : une anomalie de conversion ne devient pas un succès silencieux."""
    from apps.injs_lmd.management.commands import examiner_curseur_outbox_interop as module

    queryset = MagicMock()
    queryset.filter.return_value = queryset
    queryset.order_by.return_value = queryset
    queryset.values.return_value = queryset
    queryset.__getitem__.return_value = [{"pk": 7, "consomme_par_pull": etat}]
    monkeypatch.setattr(module, "connections", {"lecture_fictive": object()})
    monkeypatch.setattr(module.SyncOutboxEvent.objects, "using", Mock(return_value=queryset))
    sortie = StringIO()
    with pytest.raises(CommandError, match="indéterminé"):
        module.Command(stdout=sortie).handle(
            database="lecture_fictive", curseur_id=7, apres_page_id=None, max_examines=10, max_affiches=1
        )
    rapport = json.loads(sortie.getvalue())
    assert rapport["evenements_examines"] == 1 and rapport["etat_pull_inconnu"] == 1
    assert rapport["non_acquittes_pull"] == rapport["acquittes_pull"] == 0
    assert rapport["ids_non_acquittes_pull"] == [] and not rapport["details_tronques"]
    assert rapport["reprise_autorisee"] is False
    assert "VALEUR-PRIVEE-INCONNUE" not in sortie.getvalue()


@pytest.mark.django_db
@pytest.mark.parametrize("acquitte", [False, True])
def test_interface_cli_code_de_sortie_et_confidentialite(formation, monkeypatch, acquitte):
    from django.core.management import base

    from apps.injs_lmd.management.commands.examiner_curseur_outbox_interop import Command

    registre = SeancePublicationRegistry.objects.create(formation=formation)
    evenement = SyncOutboxEvent.objects.create(
        registre=registre,
        event_type="SEANCE_PUBLIEE",
        idempotency_key="CLE-PRIVEE-NE-PAS-IMPRIMER",
        payload={"secret": "PAYLOAD-PRIVE-NE-PAS-IMPRIMER"},
        derniere_erreur="ERREUR-PRIVEE-NE-PAS-IMPRIMER",
        consomme_par_pull=acquitte,
    )
    avant = SyncOutboxEvent.objects.filter(pk=evenement.pk).values().get()
    sortie, erreurs = StringIO(), StringIO()
    monkeypatch.setattr(base.connections, "close_all", lambda: None)
    commande = Command(stdout=sortie, stderr=erreurs, no_color=True)
    argv = [
        "manage.py",
        "examiner_curseur_outbox_interop",
        "--database",
        "default",
        "--curseur-id",
        str(evenement.pk),
        "--max-affiches",
        "1",
    ]
    if acquitte:
        commande.run_from_argv(argv)
        assert not erreurs.getvalue()
    else:
        with pytest.raises(SystemExit) as resultat:
            commande.run_from_argv(argv)
        assert resultat.value.code == 1 and "non acquitté" in erreurs.getvalue()
    rapport = json.loads(sortie.getvalue())
    assert rapport["non_acquittes_pull"] == int(not acquitte)
    assert rapport["ids_non_acquittes_pull"] == ([] if acquitte else [evenement.pk])
    assert rapport["reprise_autorisee"] is False and rapport["curseur_sur"] == "INDETERMINE"
    for secret in (
        "CLE-PRIVEE-NE-PAS-IMPRIMER",
        "PAYLOAD-PRIVE-NE-PAS-IMPRIMER",
        "ERREUR-PRIVEE-NE-PAS-IMPRIMER",
        str(registre.seance_uuid),
        str(evenement.event_uuid),
    ):
        assert secret not in sortie.getvalue() and secret not in erreurs.getvalue()
    assert SyncOutboxEvent.objects.filter(pk=evenement.pk).values().get() == avant


@pytest.mark.django_db
def test_loutil_nevalue_ni_ne_leve_la_barriere(lignes_fictives):
    from django.utils import timezone

    from apps.injs_lmd.services.sync_presences import premiere_barriere_quarantaine_outbox

    registre, lignes = lignes_fictives
    SeancePublicationRegistry.objects.filter(pk=registre.pk).update(quarantaine_pointage_at=timezone.now())
    avant = list(SyncOutboxEvent.objects.order_by("pk").values())
    barriere = premiere_barriere_quarantaine_outbox()
    assert barriere is not None and barriere.evenement_id == lignes[0].pk
    rapport, _ = _examiner(database="default", curseur_id=lignes[-1].pk, max_affiches=10, candidats=True)
    # L'examen de table brut n'est pas une page de l'API et n'applique pas sa barrière.
    assert rapport["barriere_quarantaine"] == "NON_EVALUEE"
    assert rapport["ids_non_acquittes_pull"] == [lignes[0].pk, lignes[2].pk, lignes[4].pk]
    assert premiere_barriere_quarantaine_outbox() == barriere
    assert list(SyncOutboxEvent.objects.order_by("pk").values()) == avant
    registre.refresh_from_db()
    assert registre.est_en_quarantaine


@pytest.mark.django_db
def test_extremes_entiers_admis_sans_conclure_sur_la_reprise():
    rapport, _ = _examiner(database="default", curseur_id=2**63 - 1, apres_page_id=-(2**63))
    assert rapport["curseur_id"] == 2**63 - 1 and rapport["apres_page_id"] == -(2**63)
    assert rapport["evenements_examines"] == 0 and rapport["reprise_autorisee"] is False


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_evenement_orphelin_temporaire_nest_pas_masque_par_une_jointure():
    if not connection.features.can_defer_constraint_checks:
        pytest.skip("Cet essai exige une clé étrangère différée par le moteur de test.")
    identifiant = None
    with pytest.raises(RuntimeError, match="rollback fictif"):
        with transaction.atomic():
            ligne = SyncOutboxEvent.objects.create(
                registre_id=2**60,
                event_type="SEANCE_PUBLIEE",
                idempotency_key="cle-orpheline-fictive",
            )
            identifiant = ligne.pk
            rapport, _ = _examiner(database="default", curseur_id=identifiant, max_affiches=1, candidats=True)
            assert rapport["ids_non_acquittes_pull"] == [identifiant]
            raise RuntimeError("rollback fictif")
    assert identifiant is not None and not SyncOutboxEvent.objects.filter(pk=identifiant).exists()


def test_panne_de_lecture_ne_produit_pas_de_rapport_supposant_un_curseur_sain(monkeypatch):
    from apps.injs_lmd.management.commands import examiner_curseur_outbox_interop as module

    monkeypatch.setattr(module, "connections", {"lecture_fictive": object()})
    monkeypatch.setattr(module.SyncOutboxEvent.objects, "using", Mock(side_effect=DatabaseError("panne fictive")))
    sortie = StringIO()
    with pytest.raises(DatabaseError, match="panne fictive"):
        module.Command(stdout=sortie).handle(
            database="lecture_fictive", curseur_id=1, apres_page_id=None, max_examines=10, max_affiches=0
        )
    assert sortie.getvalue() == ""
