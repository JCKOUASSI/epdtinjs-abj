"""Examen borné des clés Outbox, sur données fictives et sans correction."""

from __future__ import annotations

import json
from io import StringIO
from unittest.mock import Mock

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext

from apps.injs_lmd.models import SeancePublicationRegistry, SyncOutboxEvent
from apps.injs_lmd.services.sync_presences import CleOutboxDejaUtilisee, _emettre_evenement_outbox


@pytest.mark.django_db
def test_inventaire_existant_ne_releve_pas_la_cle_dune_autre_seance(formation):
    """Caractérisation préalable : un inventaire de statuts ne détecte pas cette clé occupée."""
    cible = SeancePublicationRegistry.objects.create(formation=formation)
    autre = SeancePublicationRegistry.objects.create(formation=formation)
    cle = f"syget:{cible.seance_uuid}:v{cible.version}:SEANCE_PUBLIEE"
    ligne = SyncOutboxEvent.objects.create(
        registre=autre,
        event_type="SEANCE_MODIFIEE",
        seance_version=cible.version,
        idempotency_key=cle,
        payload={"donnee_privee_fictive": "NE-PAS-EXPOSER"},
    )
    avant = SyncOutboxEvent.objects.filter(pk=ligne.pk).values().get()
    sortie = StringIO()
    with CaptureQueriesContext(connection) as requetes:
        call_command("inventorier_outbox_interop", database="default", stdout=sortie)
    rapport = json.loads(sortie.getvalue())
    assert rapport["comptes"]["evenements"] == 1
    assert "anomalies_par_code" not in rapport
    assert all("idempotency_key" not in requete["sql"].lower() for requete in requetes)
    assert cle not in sortie.getvalue() and "NE-PAS-EXPOSER" not in sortie.getvalue()
    with pytest.raises(CleOutboxDejaUtilisee):
        _emettre_evenement_outbox(cible, "SEANCE_PUBLIEE")
    assert SyncOutboxEvent.objects.filter(pk=ligne.pk).values().get() == avant


@pytest.fixture
def lignes_fictives(formation):
    cible = SeancePublicationRegistry.objects.create(formation=formation, version=2)
    autre = SeancePublicationRegistry.objects.create(formation=formation, version=5)

    def ajouter(registre, version, event_type, cle):
        return SyncOutboxEvent.objects.create(
            registre=registre,
            seance_version=version,
            event_type=event_type,
            idempotency_key=cle,
            payload={"donnee_privee_fictive": "PAYLOAD-NE-DOIT-PAS-SORTIR"},
            derniere_erreur="ERREUR-NE-DOIT-PAS-SORTIR",
        )

    valide = ajouter(cible, 1, "SEANCE_PUBLIEE", f"syget:{cible.seance_uuid}:v1:SEANCE_PUBLIEE")
    collision = ajouter(autre, 3, "SEANCE_CLOTUREE", f"syget:{cible.seance_uuid}:v3:SEANCE_CLOTUREE")
    futur = ajouter(cible, 3, "SEANCE_MODIFIEE", f"syget:{cible.seance_uuid}:v3:SEANCE_MODIFIEE")
    type_inconnu = ajouter(cible, 1, "TYPE-PRIVE-FICTIF", "CLE-PRIVEE-FICTIVE-NE-PAS-SORTIR")
    version_zero = ajouter(cible, 0, "SEANCE_ANNULEE", "cle-zero-fictive")
    return cible, autre, [valide, collision, futur, type_inconnu, version_zero]


def _examiner(*, erreur=False, **options):
    sortie = StringIO()
    if erreur:
        with pytest.raises(CommandError, match="incohérences"):
            call_command("examiner_cles_outbox_interop", stdout=sortie, **options)
    else:
        call_command("examiner_cles_outbox_interop", stdout=sortie, **options)
    return json.loads(sortie.getvalue()), sortie.getvalue()


@pytest.mark.django_db
def test_alias_explicite_requis():
    with pytest.raises(CommandError, match="database"):
        _examiner()


@pytest.mark.django_db
def test_page_vide_ne_conclut_pas_sur_les_autres_pages_ou_le_destinataire():
    rapport, _ = _examiner(database="default")
    assert rapport["base"] == "default"
    assert rapport["evenements_examines"] == rapport["evenements_en_anomalie"] == rapport["cles_verifiees"] == 0
    assert rapport["apres_id"] is None and rapport["max_examines"] == 500 and rapport["max_affiches"] == 0
    assert rapport["dernier_id_examine"] is None and not rapport["autres_lignes_visibles"]
    assert rapport["details"] == [] and not rapport["details_tronques"]
    assert rapport["lecture_non_instantanee"] is True and rapport["exhaustivite_garantie"] is False
    assert rapport["barriere_quarantaine"] == "NON_EVALUEE"
    assert rapport["observabilite"] == {
        "transport_en_vol": "INCONNU",
        "reception_distante": "INCONNUE",
        "application_distante": "INCONNUE",
    }


@pytest.mark.django_db
def test_examine_une_page_sans_modifier_ni_exposer_cles_payloads_ou_uuid(lignes_fictives):
    from apps.injs_lmd.services.sync_presences import premiere_barriere_quarantaine_outbox

    cible, autre, lignes = lignes_fictives
    avant_evenements = list(SyncOutboxEvent.objects.order_by("pk").values())
    avant_registres = list(SeancePublicationRegistry.objects.order_by("pk").values())
    assert premiere_barriere_quarantaine_outbox() is None
    with CaptureQueriesContext(connection) as requetes:
        rapport, sortie = _examiner(database="default", max_affiches=10, erreur=True)

    assert rapport["evenements_examines"] == 5 and rapport["cles_verifiees"] == 3
    assert rapport["evenements_en_anomalie"] == 4
    assert rapport["anomalies_par_code"] == {
        "CLE_NON_CONFORME_AUX_METADONNEES": 1,
        "CLE_NON_VERIFIABLE": 2,
        "TYPE_EVENEMENT_INCONNU": 1,
        "VERSION_EVENEMENT_INVALIDE": 1,
        "VERSION_EVENEMENT_SUPERIEURE_AU_REGISTRE": 1,
    }
    assert rapport["details"] == [
        {"evenement_id": lignes[1].pk, "anomalies": ["CLE_NON_CONFORME_AUX_METADONNEES"]},
        {"evenement_id": lignes[2].pk, "anomalies": ["VERSION_EVENEMENT_SUPERIEURE_AU_REGISTRE"]},
        {"evenement_id": lignes[3].pk, "anomalies": ["TYPE_EVENEMENT_INCONNU", "CLE_NON_VERIFIABLE"]},
        {"evenement_id": lignes[4].pk, "anomalies": ["VERSION_EVENEMENT_INVALIDE", "CLE_NON_VERIFIABLE"]},
    ]
    for secret in [
        "PAYLOAD-NE-DOIT-PAS-SORTIR",
        "ERREUR-NE-DOIT-PAS-SORTIR",
        "CLE-PRIVEE-FICTIVE-NE-PAS-SORTIR",
        "TYPE-PRIVE-FICTIF",
        str(cible.seance_uuid),
        str(autre.seance_uuid),
        *[ligne.idempotency_key for ligne in lignes],
    ]:
        assert secret not in sortie
    assert len(requetes) == 1 and requetes[0]["sql"].lstrip().upper().startswith("SELECT ")
    assert "idempotency_key" in requetes[0]["sql"].lower()
    assert "payload" not in requetes[0]["sql"].lower() and "derniere_erreur" not in requetes[0]["sql"].lower()
    assert list(SyncOutboxEvent.objects.order_by("pk").values()) == avant_evenements
    assert list(SeancePublicationRegistry.objects.order_by("pk").values()) == avant_registres
    assert premiere_barriere_quarantaine_outbox() is None  # l'examen ne suspend pas les livraisons


@pytest.mark.django_db
def test_pagination_et_details_sont_bornes_sans_promettre_un_instantane(lignes_fictives):
    _cible, _autre, lignes = lignes_fictives
    premier, _ = _examiner(database="default", max_examines=2, max_affiches=1, erreur=True)
    assert premier["evenements_examines"] == 2 and premier["dernier_id_examine"] == lignes[1].pk
    assert premier["autres_lignes_visibles"] is True and premier["exhaustivite_garantie"] is False
    assert [item["evenement_id"] for item in premier["details"]] == [lignes[1].pk]
    second, _ = _examiner(database="default", apres_id=premier["dernier_id_examine"], max_examines=2, erreur=True)
    assert second["evenements_examines"] == 2 and second["dernier_id_examine"] == lignes[3].pk
    assert second["evenements_en_anomalie"] == 2 and second["autres_lignes_visibles"] is True
    assert second["details"] == [] and second["details_tronques"] is True
    dernier, _ = _examiner(database="default", apres_id=second["dernier_id_examine"], max_examines=2, erreur=True)
    assert dernier["evenements_examines"] == 1 and dernier["dernier_id_examine"] == lignes[4].pk
    assert dernier["autres_lignes_visibles"] is False and dernier["exhaustivite_garantie"] is False
    vide, _ = _examiner(database="default", apres_id=dernier["dernier_id_examine"])
    assert vide["evenements_examines"] == 0 and vide["dernier_id_examine"] is None


@pytest.mark.django_db
def test_une_cle_canonique_occupant_la_transition_reste_un_angle_mort(formation):
    """La cohérence de la clé avec la ligne ne garantit pas que son emploi est légitime."""
    registre = SeancePublicationRegistry.objects.create(formation=formation)
    ligne = SyncOutboxEvent.objects.create(
        registre=registre,
        event_type="SEANCE_PUBLIEE",
        seance_version=registre.version,
        idempotency_key=f"syget:{registre.seance_uuid}:v{registre.version}:SEANCE_PUBLIEE",
        payload={"historique_fictif": "contradictoire"},
    )
    avant = SyncOutboxEvent.objects.filter(pk=ligne.pk).values().get()
    rapport, _ = _examiner(database="default", max_affiches=10)
    assert rapport["evenements_en_anomalie"] == 0 and rapport["exhaustivite_garantie"] is False
    with pytest.raises(CleOutboxDejaUtilisee):
        _emettre_evenement_outbox(registre, "SEANCE_PUBLIEE")
    assert SyncOutboxEvent.objects.filter(pk=ligne.pk).values().get() == avant


@pytest.mark.django_db
@pytest.mark.parametrize(
    "options, message",
    [
        ({"database": "default", "apres_id": -(2**63) - 1}, "apres-id"),
        ({"database": "default", "apres_id": 2**63}, "apres-id"),
        ({"database": "default", "max_examines": 0}, "max-examines"),
        ({"database": "default", "max_examines": 5001}, "max-examines"),
        ({"database": "default", "max_affiches": -1}, "max-affiches"),
        ({"database": "default", "max_affiches": 101}, "max-affiches"),
    ],
)
def test_bornes_invalides_refusees_avant_lecture(options, message):
    with CaptureQueriesContext(connection) as requetes, pytest.raises(CommandError, match=message):
        _examiner(**options)
    assert len(requetes) == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "cle, valeur",
    [
        ("database", None),
        ("database", "base-absente"),
        ("apres_id", True),
        ("apres_id", "1"),
        ("max_examines", 2.5),
        ("max_examines", True),
        ("max_affiches", None),
        ("max_affiches", False),
    ],
)
def test_appel_programmatique_invalide_refuse_avant_lecture(cle, valeur):
    from apps.injs_lmd.management.commands.examiner_cles_outbox_interop import Command

    options = {"database": "default", "apres_id": None, "max_examines": 500, "max_affiches": 0}
    options[cle] = valeur
    with CaptureQueriesContext(connection) as requetes, pytest.raises(CommandError):
        Command(stdout=StringIO()).handle(**options)
    assert len(requetes) == 0


def test_registre_absent_et_metadonnees_invalides_sont_des_codes_sans_valeurs_brutes():
    from apps.injs_lmd.management.commands.examiner_cles_outbox_interop import _anomalies

    ligne = {
        "registre_present": False,
        "registre_uuid": None,
        "registre_version": None,
        "event_type": "TYPE-PRIVE",
        "seance_version": 0,
        "idempotency_key": "CLE-PRIVEE",
    }
    assert _anomalies(ligne) == [
        "TYPE_EVENEMENT_INCONNU",
        "VERSION_EVENEMENT_INVALIDE",
        "REGISTRE_INTROUVABLE",
        "CLE_NON_VERIFIABLE",
    ]
    ligne.update(registre_present=True, event_type="SEANCE_PUBLIEE", seance_version=1, registre_version=0)
    assert _anomalies(ligne) == ["UUID_REGISTRE_INVALIDE", "VERSION_REGISTRE_INVALIDE", "CLE_NON_VERIFIABLE"]


@pytest.mark.django_db
def test_evenements_canoniques_de_tous_les_types_connus_ne_sont_pas_signales(formation):
    registre = SeancePublicationRegistry.objects.create(formation=formation, version=2)
    lignes = [
        SyncOutboxEvent.objects.create(
            registre=registre,
            event_type=event_type,
            seance_version=1,
            idempotency_key=f"syget:{registre.seance_uuid}:v1:{event_type}",
        )
        for event_type in SyncOutboxEvent.EventType.values
    ]
    rapport, _ = _examiner(database="default", max_affiches=100)
    assert rapport["evenements_examines"] == rapport["cles_verifiees"] == len(lignes)
    assert rapport["evenements_en_anomalie"] == 0 and rapport["details"] == []
    # Les types multiples pour une même version sont pourtant contradictoires :
    # le contrôle des chaînes n'examine pas l'histoire ou la légitimité métier.
    assert rapport["exhaustivite_garantie"] is False


@pytest.mark.django_db
def test_version_de_registre_invalide_et_cle_non_conforme_sont_deux_codes(formation):
    registre = SeancePublicationRegistry.objects.create(formation=formation, version=0)
    ligne = SyncOutboxEvent.objects.create(
        registre=registre,
        event_type="SEANCE_PUBLIEE",
        seance_version=1,
        idempotency_key="cle-differente-fictive",
    )
    rapport, _ = _examiner(database="default", max_affiches=1, erreur=True)
    assert rapport["cles_verifiees"] == 1 and rapport["evenements_en_anomalie"] == 1
    assert rapport["details"] == [
        {
            "evenement_id": ligne.pk,
            "anomalies": ["VERSION_REGISTRE_INVALIDE", "CLE_NON_CONFORME_AUX_METADONNEES"],
        }
    ]
    assert sum(rapport["anomalies_par_code"].values()) == 2


@pytest.mark.django_db
def test_ids_zero_et_negatifs_ne_sont_pas_ignores_au_debut(formation):
    registre = SeancePublicationRegistry.objects.create(formation=formation)
    for identifiant, event_type in [(-1, "SEANCE_PUBLIEE"), (0, "SEANCE_MODIFIEE")]:
        SyncOutboxEvent.objects.create(
            pk=identifiant,
            registre=registre,
            event_type=event_type,
            seance_version=1,
            idempotency_key=f"syget:{registre.seance_uuid}:v1:{event_type}",
        )
    positif = SyncOutboxEvent.objects.create(
        registre=registre,
        event_type="SEANCE_ANNULEE",
        seance_version=1,
        idempotency_key=f"syget:{registre.seance_uuid}:v1:SEANCE_ANNULEE",
    )
    assert positif.pk > 0
    debut, _ = _examiner(database="default", max_examines=2)
    assert debut["evenements_examines"] == 2 and debut["dernier_id_examine"] == 0
    assert debut["autres_lignes_visibles"] is True
    fin, _ = _examiner(database="default", apres_id=0)
    assert fin["evenements_examines"] == 1 and fin["dernier_id_examine"] == positif.pk
    depuis_negatif, _ = _examiner(database="default", apres_id=-1)
    assert depuis_negatif["evenements_examines"] == 2 and depuis_negatif["dernier_id_examine"] == positif.pk


@pytest.mark.django_db
@pytest.mark.parametrize("anomalie", [False, True])
def test_interface_cli_et_code_de_sortie_ne_divulguent_pas_la_cle(formation, monkeypatch, anomalie):
    from django.core.management import base

    from apps.injs_lmd.management.commands.examiner_cles_outbox_interop import Command

    registre = SeancePublicationRegistry.objects.create(formation=formation)
    cle = "CLE-PRIVEE-NE-PAS-IMPRIMER" if anomalie else f"syget:{registre.seance_uuid}:v1:SEANCE_PUBLIEE"
    ligne = SyncOutboxEvent.objects.create(
        registre=registre,
        event_type="SEANCE_PUBLIEE",
        seance_version=1,
        idempotency_key=cle,
        payload={"secret": "PAYLOAD-PRIVE-NE-PAS-IMPRIMER"},
    )
    avant = SyncOutboxEvent.objects.filter(pk=ligne.pk).values().get()
    sortie, erreurs = StringIO(), StringIO()
    # run_from_argv ferme normalement toutes les connexions ; conserver celle de
    # la transaction de test sans modifier la logique de la commande.
    monkeypatch.setattr(base.connections, "close_all", lambda: None)
    commande = Command(stdout=sortie, stderr=erreurs, no_color=True)
    argv = ["manage.py", "examiner_cles_outbox_interop", "--database", "default", "--max-affiches", "1"]
    if anomalie:
        with pytest.raises(SystemExit) as resultat:
            commande.run_from_argv(argv)
        assert resultat.value.code == 1 and "incohérences" in erreurs.getvalue()
    else:
        commande.run_from_argv(argv)
    rapport = json.loads(sortie.getvalue())
    assert rapport["evenements_en_anomalie"] == int(anomalie)
    assert rapport["cles_verifiees"] == 1
    for secret in [cle, str(registre.seance_uuid), "PAYLOAD-PRIVE-NE-PAS-IMPRIMER"]:
        assert secret not in sortie.getvalue() and secret not in erreurs.getvalue()
    assert SyncOutboxEvent.objects.filter(pk=ligne.pk).values().get() == avant


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_evenement_orphelin_nest_pas_masque_par_une_jointure_interne():
    """Un insert artificiel temporaire viole une FK différée puis est annulé."""
    if not connection.features.can_defer_constraint_checks:
        pytest.skip("Cet essai exige une clé étrangère différée par le moteur de test.")
    identifiant = None
    with pytest.raises(RuntimeError, match="rollback fictif"):
        with transaction.atomic():
            ligne = SyncOutboxEvent.objects.create(
                registre_id=2**60,
                event_type="SEANCE_PUBLIEE",
                seance_version=1,
                idempotency_key="cle-orpheline-fictive",
            )
            identifiant = ligne.pk
            rapport, _ = _examiner(database="default", max_affiches=5, erreur=True)
            assert rapport["evenements_examines"] == rapport["evenements_en_anomalie"] == 1
            assert rapport["cles_verifiees"] == 0
            assert rapport["details"] == [
                {"evenement_id": identifiant, "anomalies": ["REGISTRE_INTROUVABLE", "CLE_NON_VERIFIABLE"]}
            ]
            raise RuntimeError("rollback fictif")
    assert identifiant is not None and not SyncOutboxEvent.objects.filter(pk=identifiant).exists()


@pytest.mark.parametrize("apres_id", [None, -1])
def test_alias_explicite_utilise_pour_la_requete_avec_un_gestionnaire_simule(monkeypatch, apres_id):
    """Test du routage, sans prétendre reproduire deux bases réelles."""
    from apps.injs_lmd.management.commands import examiner_cles_outbox_interop as module

    queryset = Mock()
    queryset.filter.return_value = queryset
    queryset.annotate.return_value = queryset
    queryset.order_by.return_value = queryset
    queryset.values.return_value = []
    utiliser = Mock(return_value=queryset)
    monkeypatch.setattr(module, "connections", {"lecture_fictive": object()})
    monkeypatch.setattr(module.SyncOutboxEvent.objects, "using", utiliser)
    sortie = StringIO()
    module.Command(stdout=sortie).handle(
        database="lecture_fictive", apres_id=apres_id, max_examines=500, max_affiches=0
    )
    utiliser.assert_called_once_with("lecture_fictive")
    if apres_id is None:
        queryset.filter.assert_not_called()
    else:
        queryset.filter.assert_called_once_with(pk__gt=apres_id)
    assert json.loads(sortie.getvalue())["base"] == "lecture_fictive"
