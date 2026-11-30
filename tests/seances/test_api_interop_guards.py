"""Protection du cycle de publication lors des PATCH de l'API des séances."""

import datetime
import json

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.groupes.models import Groupe
from apps.injs_lmd.models import InstantaneAttendusSeance, SeancePublicationRegistry, SyncOutboxEvent
from apps.injs_lmd.services import sync_presences
from apps.seances.models import Seance


@pytest.fixture
def seance_api(formation, module_referentiel):
    groupe = Groupe.objects.create(formation=formation, nom="API-GARDE")
    return Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        date=datetime.date(2099, 1, 5),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
        formateur_nom="Initial",
    )


def _patch(client, seance, contenu):
    return client.patch(
        reverse("api_seance_detail", kwargs={"pk": seance.pk}),
        data=json.dumps(contenu),
        content_type="application/json",
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("etat", "nombre"),
    [("OUVERTE_EN_COURS", 0), ("DEJA_POINTEE", 1), ("CLOTUREE", 1), ("AUCUN", 1)],
)
def test_patch_refuse_une_seance_protegee(admin_client, seance_api, etat, nombre):
    registre, _ = sync_presences.publier_seance(seance_api)
    registre.etat_pointage = etat
    registre.nb_pointages_signales = nombre
    registre.save(update_fields=["etat_pointage", "nb_pointages_signales"])

    response = _patch(admin_client, seance_api, {"formateur_nom": "Non autorisé"})

    assert response.status_code == 409
    seance_api.refresh_from_db()
    registre.refresh_from_db()
    assert seance_api.formateur_nom == "Initial"
    assert registre.version == 1
    assert registre.evenements_sync.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("heure_actuelle", [datetime.time(7, 55), datetime.time(8, 30)])
def test_patch_refuse_seance_imminente_ou_en_cours(admin_client, seance_api, monkeypatch, heure_actuelle):
    registre, _ = sync_presences.publier_seance(seance_api)
    instant = timezone.make_aware(datetime.datetime.combine(seance_api.date, heure_actuelle))
    monkeypatch.setattr(sync_presences.timezone, "localtime", lambda *args, **kwargs: instant)

    response = _patch(admin_client, seance_api, {"formateur_nom": "Non autorisé"})

    assert response.status_code == 409
    seance_api.refresh_from_db()
    registre.refresh_from_db()
    assert seance_api.formateur_nom == "Initial"
    assert registre.version == 1 and registre.evenements_sync.count() == 1


@pytest.mark.django_db
def test_patch_refuse_json_non_objet(admin_client, seance_api):
    response = _patch(admin_client, seance_api, ["heure_fin"])

    assert response.status_code == 400
    seance_api.refresh_from_db()
    assert seance_api.heure_fin == datetime.time(10)


@pytest.mark.django_db
@pytest.mark.parametrize("contenu", [{"date": "2099-02-30"}, {"heure_fin": "25:00"}])
def test_patch_date_ou_heure_impossible_ne_modifie_rien(admin_client, seance_api, contenu):
    registre, _ = sync_presences.publier_seance(seance_api)

    response = _patch(admin_client, seance_api, contenu)

    assert response.status_code == 400
    seance_api.refresh_from_db()
    registre.refresh_from_db()
    assert seance_api.date == datetime.date(2099, 1, 5)
    assert seance_api.heure_fin == datetime.time(10)
    assert registre.version == 1 and registre.evenements_sync.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    "champ",
    [
        "site_nom",
        "batiment_nom",
        "salle_nom",
        "formateur_nom",
        "formateur_prenom",
        "formateur_numero",
        "formateur_email",
    ],
)
def test_patch_texte_trop_long_refuse_sans_version_ou_ecriture(admin_client, seance_api, champ):
    registre, publication = sync_presences.publier_seance(seance_api)
    longueur = Seance._meta.get_field(champ).max_length
    avant = getattr(seance_api, champ)

    response = _patch(admin_client, seance_api, {"heure_fin": "11:00", champ: "É" * (longueur + 1)})

    assert response.status_code == 400
    seance_api.refresh_from_db()
    registre.refresh_from_db()
    assert getattr(seance_api, champ) == avant
    assert seance_api.heure_fin == datetime.time(10)
    assert registre.version == 1 and list(registre.evenements_sync.values_list("pk", flat=True)) == [publication.pk]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "valeur", [{"non": "texte"}, ["non", "texte"], "texte\x00cache", "\ud800", 0, 42, -3, True, False, 1.5]
)
def test_patch_texte_non_exploitable_refuse_sans_mutation(admin_client, seance_api, valeur):
    registre, publication = sync_presences.publier_seance(seance_api)

    response = _patch(admin_client, seance_api, {"heure_fin": "11:00", "formateur_nom": valeur})

    assert response.status_code == 400
    seance_api.refresh_from_db()
    registre.refresh_from_db()
    assert seance_api.formateur_nom == "Initial" and seance_api.heure_fin == datetime.time(10)
    assert registre.version == 1 and list(registre.evenements_sync.values_list("pk", flat=True)) == [publication.pk]


@pytest.mark.django_db
def test_patch_nom_complet_aux_limites_des_champs_conserve_snapshot(admin_client, seance_api):
    registre, publication = sync_presences.publier_seance(seance_api)
    # Les deux textes sont valides et ne doivent pas être tronqués dans le registre.
    nom, prenom = "É" * 150, "B" * 150
    response = _patch(admin_client, seance_api, {"formateur_nom": nom, "formateur_prenom": prenom})
    assert response.status_code == 200
    seance_api.refresh_from_db()
    registre.refresh_from_db()
    assert (seance_api.formateur_nom, seance_api.formateur_prenom) == (nom, prenom)
    assert registre.snapshot_formateur_nom == nom + " " + prenom
    assert registre.version == 2 and registre.evenements_sync.count() == 2
    evenement = registre.evenements_sync.exclude(pk=publication.pk).get()
    assert (evenement.payload["enseignant"]["nom"], evenement.payload["enseignant"]["prenom"]) == (nom, prenom)


@pytest.mark.django_db
def test_patch_texte_a_la_limite_et_valeur_nulle_compatibles(admin_client, seance_api):
    registre, _ = sync_presences.publier_seance(seance_api)
    longueur = Seance._meta.get_field("formateur_nom").max_length
    assert _patch(admin_client, seance_api, {"formateur_nom": "É" * longueur}).status_code == 200
    seance_api.refresh_from_db()
    assert seance_api.formateur_nom == "É" * longueur
    assert _patch(admin_client, seance_api, {"formateur_nom": None}).status_code == 200
    seance_api.refresh_from_db()
    registre.refresh_from_db()
    assert seance_api.formateur_nom == ""
    assert registre.version == 3 and registre.evenements_sync.count() == 3


@pytest.mark.django_db
def test_patch_refuse_photo_debut_orpheline_sans_modification(admin_client, seance_api):
    registre, _ = sync_presences.publier_seance(seance_api)
    InstantaneAttendusSeance.objects.create(
        registre=registre, version_seance=registre.version, motif="DEBUT_POINTAGE", attendus_json=[], effectif=0
    )

    response = _patch(admin_client, seance_api, {"heure_fin": "11:00"})

    assert response.status_code == 409
    assert response.json()["seance_uuid"] == str(registre.seance_uuid)
    seance_api.refresh_from_db()
    registre.refresh_from_db()
    assert seance_api.heure_fin == datetime.time(10)
    assert registre.snapshot_heure_fin == datetime.time(10)
    assert registre.version == 1 and registre.evenements_sync.count() == 1


@pytest.mark.django_db
def test_patch_utf8_invalide_recu_comme_erreur_client(admin_client, seance_api):
    response = admin_client.patch(
        reverse("api_seance_detail", kwargs={"pk": seance_api.pk}),
        data=b"\xff",
        content_type="application/json",
    )

    assert response.status_code == 400


@pytest.mark.django_db
def test_patch_seance_publiee_actualise_snapshot_et_emet_une_version(admin_client, seance_api):
    registre, premier = sync_presences.publier_seance(seance_api)
    identifiant = registre.seance_uuid

    response = _patch(admin_client, seance_api, {"heure_fin": "11:00"})

    assert response.status_code == 200
    seance_api.refresh_from_db()
    registre.refresh_from_db()
    assert seance_api.heure_fin == datetime.time(11)
    assert seance_api.duree_minutes == 180
    assert registre.seance_uuid == identifiant and registre.version == 2
    assert registre.snapshot_heure_fin == datetime.time(11)
    evenement = registre.evenements_sync.exclude(pk=premier.pk).get()
    assert evenement.event_type == SyncOutboxEvent.EventType.SEANCE_MODIFIEE
    assert evenement.seance_version == 2
    assert evenement.payload["programmation"]["heure_fin"] == "11:00"


@pytest.mark.django_db
def test_patch_identique_ne_cree_pas_de_version(admin_client, seance_api):
    registre, _ = sync_presences.publier_seance(seance_api)

    response = _patch(admin_client, seance_api, {"heure_fin": "10:00"})

    assert response.status_code == 200
    registre.refresh_from_db()
    assert registre.version == 1
    assert registre.evenements_sync.count() == 1


@pytest.mark.django_db
def test_patch_brouillon_actualise_snapshot_sans_evenement(admin_client, seance_api):
    registre = sync_presences.synchroniser_snapshot_registre(seance_api)

    response = _patch(admin_client, seance_api, {"heure_fin": "11:00"})

    assert response.status_code == 200
    registre.refresh_from_db()
    assert registre.snapshot_heure_fin == datetime.time(11)
    assert registre.version == 1
    assert not registre.evenements_sync.exists()


@pytest.mark.django_db
def test_patch_sans_registre_preserve_le_parcours_historique(admin_client, seance_api):
    response = _patch(admin_client, seance_api, {"heure_fin": "11:00"})

    assert response.status_code == 200
    seance_api.refresh_from_db()
    assert seance_api.heure_fin == datetime.time(11)
    assert not SeancePublicationRegistry.objects.filter(seance_id=seance_api.pk).exists()


@pytest.mark.django_db
def test_echec_evenement_rollback_la_modification_api(admin_client, seance_api, monkeypatch):
    registre, _ = sync_presences.publier_seance(seance_api)

    def echouer(*_args, **_kwargs):
        raise RuntimeError("erreur fictive de création d'événement")

    monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", echouer)
    with pytest.raises(RuntimeError, match="erreur fictive"):
        _patch(admin_client, seance_api, {"heure_fin": "11:00"})

    seance_api.refresh_from_db()
    registre.refresh_from_db()
    assert seance_api.heure_fin == datetime.time(10)
    assert registre.snapshot_heure_fin == datetime.time(10)
    assert registre.version == 1
    assert registre.evenements_sync.count() == 1
