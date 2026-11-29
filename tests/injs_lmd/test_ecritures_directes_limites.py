"""Écritures indirectes interop : suppressions de références et resynchronisations.

Toutes les données sont fictives ; les essais de concurrence sont séparés et
réservés au cluster PostgreSQL explicitement jetable.
"""

import datetime
from io import StringIO

import pytest
from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import transaction
from django.test import Client
from django.urls import reverse

from apps.formations.models import Formateur
from apps.groupes.models import Groupe
from apps.injs_lmd.models import InstantaneAttendusSeance, SeancePublicationRegistry
from apps.injs_lmd.services import sync_presences
from apps.injs_lmd.services.sync_presences import (
    annuler_ou_supprimer_seance,
    publier_seance,
    synchroniser_snapshot_registre,
)
from apps.parametrage.models import Batiment, Salle, Site
from apps.seances.models import Seance


@pytest.fixture
def seance_pointee(formation, module_referentiel):
    groupe = Groupe.objects.create(formation=formation, nom="ECRITURES-INDIRECTES-FICTIF")
    site = Site.objects.create(nom="SITE-FICTIF", actif=True)
    batiment = Batiment.objects.create(site=site, nom="BATIMENT-FICTIF", actif=True)
    salle = Salle.objects.create(batiment=batiment, nom="SALLE-FICTIVE", actif=True)
    formateur = Formateur.objects.create(numero="ANCIEN-FICTIF", nom="Ancien", prenom="Enseignant")
    remplacement = Formateur.objects.create(numero="NOUVEAU-FICTIF", nom="Nouveau", prenom="Enseignant")
    seance = Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        date=datetime.date(2099, 1, 5),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
        site_nom="ANCIEN SITE",
        batiment_nom="ANCIEN BATIMENT",
        salle_nom=salle.nom,
        salle=salle,
        formateur_numero=remplacement.numero,
        formateur_referentiel=formateur,
    )
    registre, evenement = publier_seance(seance)
    registre.etat_pointage = "DEJA_POINTEE"
    registre.nb_pointages_signales = 1
    registre.save(update_fields=["etat_pointage", "nb_pointages_signales"])
    return seance, registre, evenement, salle, formateur


def _objet_reference(nom, salle, formateur):
    return {"salle": salle, "batiment": salle.batiment, "site": salle.batiment.site, "formateur": formateur}[nom]


def _deverrouiller(registre):
    registre.etat_pointage = "AUCUN"
    registre.nb_pointages_signales = 0
    registre.save(update_fields=["etat_pointage", "nb_pointages_signales"])


def _executer(commande, seance, **options):
    sortie = StringIO()
    call_command(commande, formation_id=seance.groupe.formation_id, stdout=sortie, **options)
    return sortie.getvalue()


@pytest.mark.django_db
@pytest.mark.parametrize("parent", ["salle", "batiment", "site", "formateur"])
@pytest.mark.parametrize("par_query", [False, True])
def test_suppression_reference_refusee_si_seance_enregistree(seance_pointee, parent, par_query):
    seance, registre, evenement, salle, formateur = seance_pointee
    objet = _objet_reference(parent, salle, formateur)
    identifiant = objet.pk
    with pytest.raises(PermissionDenied, match="registre"):
        with transaction.atomic():
            if par_query:
                type(objet).objects.filter(pk=identifiant).delete()
            else:
                objet.delete()
    seance.refresh_from_db()
    registre.refresh_from_db()
    assert type(objet).objects.filter(pk=identifiant).exists()
    assert seance.salle_id == salle.pk and seance.formateur_referentiel_id == formateur.pk
    assert registre.version == 1 and registre.evenements_sync.filter(pk=evenement.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("parent", ["salle", "batiment", "site", "formateur"])
def test_reference_reste_protegee_apres_annulation_et_detachement(seance_pointee, parent):
    seance, registre, evenement, salle, formateur = seance_pointee
    _deverrouiller(registre)
    mode, annulation = annuler_ou_supprimer_seance(seance, motif="test fictif")
    assert mode == "ANNULEE_PUBLIEE" and annulation is not None
    objet = _objet_reference(parent, salle, formateur)
    with pytest.raises(PermissionDenied, match="registre"):
        with transaction.atomic():
            objet.delete()
    registre.refresh_from_db()
    assert registre.seance_id is None and registre.statut == "ANNULEE"
    assert registre.evenements_sync.filter(pk__in=[evenement.pk, annulation.pk]).count() == 2
    assert type(objet).objects.filter(pk=objet.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("parent", ["salle", "batiment", "site", "formateur"])
def test_reference_d_une_seance_non_enregistree_reste_supprimable(seance_pointee, parent):
    seance, registre, _, salle, formateur = seance_pointee
    registre.delete()  # données fictives uniquement
    objet = _objet_reference(parent, salle, formateur)
    objet.delete()
    seance.refresh_from_db()
    if parent == "formateur":
        assert seance.formateur_referentiel_id is None and seance.salle_id == salle.pk
    else:
        assert seance.salle_id is None and seance.formateur_referentiel_id == formateur.pk
    assert not SeancePublicationRegistry.objects.filter(seance=seance).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("parent", ["salle", "batiment", "site"])
def test_vues_de_parametrage_informent_du_refus(seance_pointee, parent):
    seance, registre, _, salle, formateur = seance_pointee
    objet = _objet_reference(parent, salle, formateur)
    user = get_user_model().objects.create_superuser("references", "references@example.test", "test-password")
    client = Client()
    client.force_login(user)
    reponse = client.post(reverse(f"parametrage:{parent}_delete", kwargs={"pk": objet.pk}))
    assert reponse.status_code == 302
    assert any("registre" in str(message).lower() for message in reponse.wsgi_request._messages)
    assert type(objet).objects.filter(pk=objet.pk).exists()
    seance.refresh_from_db()
    assert seance.salle_id == salle.pk and registre.evenements_sync.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("parent", ["salle", "batiment", "site", "formateur"])
def test_admin_lot_reference_refuse_sans_faux_journal(seance_pointee, parent):
    _, _, _, salle, formateur = seance_pointee
    objet = _objet_reference(parent, salle, formateur)
    app = "formations" if parent == "formateur" else "parametrage"
    user = get_user_model().objects.create_superuser("references_admin", "refs-admin@example.test", "test-password")
    client = Client()
    client.force_login(user)
    reponse = client.post(
        reverse(f"admin:{app}_{parent}_changelist"),
        {"action": "delete_selected", "_selected_action": [str(objet.pk)], "post": "yes"},
    )
    assert reponse.status_code in {200, 403}
    assert type(objet).objects.filter(pk=objet.pk).exists()
    assert not LogEntry.objects.filter(user=user, object_id=str(objet.pk)).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("commande", ["resync_seances_lieux", "resync_seances_formateurs"])
@pytest.mark.parametrize("etat", ["OUVERTE_EN_COURS", "DEJA_POINTEE", "CLOTUREE"])
def test_resynchronisation_refuse_une_seance_protegee(seance_pointee, commande, etat):
    seance, registre, evenement, _, formateur = seance_pointee
    registre.etat_pointage = etat
    registre.nb_pointages_signales = int(etat == "DEJA_POINTEE")
    registre.save(update_fields=["etat_pointage", "nb_pointages_signales"])
    with pytest.raises(CommandError, match="refusée"):
        _executer(commande, seance)
    seance.refresh_from_db()
    registre.refresh_from_db()
    assert (seance.site_nom, seance.batiment_nom, seance.formateur_referentiel_id) == (
        "ANCIEN SITE",
        "ANCIEN BATIMENT",
        formateur.pk,
    )
    assert registre.version == 1 and registre.evenements_sync.filter(pk=evenement.pk).exists()
    assert registre.evenements_sync.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("commande", ["resync_seances_lieux", "resync_seances_formateurs"])
def test_resynchronisation_refuse_photo_debut_orpheline_sans_modification(seance_pointee, commande):
    seance, registre, _, _, formateur = seance_pointee
    _deverrouiller(registre)
    InstantaneAttendusSeance.objects.create(
        registre=registre, version_seance=registre.version, motif="DEBUT_POINTAGE", attendus_json=[], effectif=0
    )
    with pytest.raises(CommandError, match="aucune modification enregistrée"):
        _executer(commande, seance)
    seance.refresh_from_db()
    registre.refresh_from_db()
    assert seance.site_nom == "ANCIEN SITE" and seance.formateur_referentiel_id == formateur.pk
    assert registre.version == 1 and registre.evenements_sync.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("commande", ["resync_seances_lieux", "resync_seances_formateurs"])
def test_resynchronisation_publiee_actualise_snapshot_et_evenement(seance_pointee, commande):
    seance, registre, _, salle, _ = seance_pointee
    _deverrouiller(registre)
    sortie = _executer(commande, seance)
    seance.refresh_from_db()
    registre.refresh_from_db()
    evenement = registre.evenements_sync.get(event_type="SEANCE_MODIFIEE")
    assert "1 séance(s) mises à jour" in sortie
    assert registre.version == 2 and evenement.seance_version == 2
    if commande.endswith("lieux"):
        assert (seance.site_nom, seance.batiment_nom) == (salle.batiment.site.nom, salle.batiment.nom)
        assert evenement.payload["salle"]["site_nom"] == seance.site_nom
        assert evenement.payload["salle"]["batiment_nom"] == seance.batiment_nom
        assert registre.snapshot_salle_id == seance.salle_id
    else:
        nouveau = Formateur.objects.get(numero=seance.formateur_numero)
        assert seance.formateur_referentiel_id == nouveau.pk == registre.snapshot_formateur_id
        assert evenement.payload["enseignant"]["syget_formateur_id"] == nouveau.pk
    _executer(commande, seance)
    registre.refresh_from_db()
    assert registre.version == 2 and registre.evenements_sync.count() == 2


@pytest.mark.django_db
@pytest.mark.parametrize("commande", ["resync_seances_lieux", "resync_seances_formateurs"])
@pytest.mark.parametrize("brouillon", [False, True])
def test_resynchronisation_sans_publication_ne_cree_pas_d_evenement(seance_pointee, commande, brouillon):
    seance, registre, _, salle, formateur = seance_pointee
    registre.delete()  # données fictives uniquement
    if brouillon:
        registre = synchroniser_snapshot_registre(seance)
    _executer(commande, seance)
    seance.refresh_from_db()
    if commande.endswith("lieux"):
        assert seance.site_nom == salle.batiment.site.nom
    else:
        assert seance.formateur_referentiel_id != formateur.pk
    if brouillon:
        registre.refresh_from_db()
        assert registre.version == 1 and not registre.evenements_sync.exists()
        assert registre.snapshot_formateur_id == seance.formateur_referentiel_id
        assert registre.snapshot_salle_id == seance.salle_id
    else:
        assert not SeancePublicationRegistry.objects.filter(seance=seance).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("commande", ["resync_seances_lieux", "resync_seances_formateurs"])
def test_resynchronisation_est_atomique_si_une_seance_du_lot_est_pointee(seance_pointee, commande):
    seance, registre, _, salle, formateur = seance_pointee
    _deverrouiller(registre)
    autre = Seance.objects.create(
        groupe=seance.groupe,
        module=seance.module,
        date=datetime.date(2099, 1, 6),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
        salle_nom=salle.nom,
        salle=salle,
        site_nom="AUTRE SITE",
        formateur_numero=seance.formateur_numero,
        formateur_referentiel=formateur,
    )
    autre_registre, _ = publier_seance(autre)
    autre_registre.etat_pointage = "DEJA_POINTEE"
    autre_registre.nb_pointages_signales = 1
    autre_registre.save(update_fields=["etat_pointage", "nb_pointages_signales"])
    with pytest.raises(CommandError, match="refusée"):
        _executer(commande, seance)
    seance.refresh_from_db()
    autre.refresh_from_db()
    registre.refresh_from_db()
    assert seance.site_nom == "ANCIEN SITE" and autre.site_nom == "AUTRE SITE"
    assert seance.formateur_referentiel_id == autre.formateur_referentiel_id == formateur.pk
    assert registre.version == 1 and registre.evenements_sync.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("commande", ["resync_seances_lieux", "resync_seances_formateurs"])
def test_resynchronisation_simulation_ne_modifie_ni_ne_notifie(seance_pointee, commande):
    seance, registre, _, _, formateur = seance_pointee
    _deverrouiller(registre)
    sortie = _executer(commande, seance, dry_run=True)
    seance.refresh_from_db()
    registre.refresh_from_db()
    assert "[dry-run]" in sortie and "1 séance(s) à mettre à jour" in sortie
    assert seance.site_nom == "ANCIEN SITE" and seance.formateur_referentiel_id == formateur.pk
    assert registre.version == 1 and registre.evenements_sync.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("commande", ["resync_seances_lieux", "resync_seances_formateurs"])
def test_resynchronisation_erreur_evenement_annule_tout(seance_pointee, commande, monkeypatch):
    seance, registre, _, _, formateur = seance_pointee
    _deverrouiller(registre)

    def echouer(*args, **kwargs):
        raise RuntimeError("émission fictive interrompue")

    monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", echouer)
    with pytest.raises(RuntimeError, match="émission fictive"):
        _executer(commande, seance)
    seance.refresh_from_db()
    registre.refresh_from_db()
    assert seance.site_nom == "ANCIEN SITE" and seance.formateur_referentiel_id == formateur.pk
    assert registre.version == 1 and registre.evenements_sync.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("parent", ["salle", "formateur"])
@pytest.mark.parametrize("brouillon", [False, True])
def test_reference_est_preservee_meme_sans_pointage(seance_pointee, parent, brouillon):
    seance, registre, _, salle, formateur = seance_pointee
    if brouillon:
        registre.delete()  # données fictives uniquement
        registre = synchroniser_snapshot_registre(seance)
    else:
        _deverrouiller(registre)
    objet = _objet_reference(parent, salle, formateur)
    with pytest.raises(PermissionDenied, match="registre"):
        with transaction.atomic():
            objet.delete()
    assert type(objet).objects.filter(pk=objet.pk).exists()
    assert SeancePublicationRegistry.objects.filter(pk=registre.pk).exists()


@pytest.mark.django_db
def test_suppression_lot_salles_est_entierement_refusee(seance_pointee):
    _, _, _, salle, _ = seance_pointee
    autre = Salle.objects.create(batiment=salle.batiment, nom="SALLE-LIBRE-FICTIVE")
    with pytest.raises(PermissionDenied, match="registre"):
        with transaction.atomic():
            Salle.objects.filter(pk__in=[salle.pk, autre.pk]).delete()
    assert Salle.objects.filter(pk__in=[salle.pk, autre.pk]).count() == 2


@pytest.mark.django_db
@pytest.mark.parametrize("commande", ["resync_seances_lieux", "resync_seances_formateurs"])
def test_simulation_signale_aussi_une_seance_protegee(seance_pointee, commande):
    seance, registre, _, _, formateur = seance_pointee
    with pytest.raises(CommandError, match="refusée"):
        _executer(commande, seance, dry_run=True)
    seance.refresh_from_db()
    registre.refresh_from_db()
    assert seance.site_nom == "ANCIEN SITE" and seance.formateur_referentiel_id == formateur.pk
    assert registre.version == 1 and registre.evenements_sync.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("commande", ["resync_seances_lieux", "resync_seances_formateurs"])
def test_resynchronisation_sans_changement_n_altere_pas_une_seance_pointee(seance_pointee, commande):
    seance, registre, _, salle, formateur = seance_pointee
    # Montage initial fictif sans changement à proposer dans la commande ciblée.
    Seance.objects.filter(pk=seance.pk).update(
        site_nom=salle.batiment.site.nom,
        batiment_nom=salle.batiment.nom,
        formateur_numero=formateur.numero,
    )
    sortie = _executer(commande, seance)
    registre.refresh_from_db()
    assert "0 séance(s) mises à jour" in sortie
    assert registre.version == 1 and registre.evenements_sync.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("commande", ["resync_seances_lieux", "resync_seances_formateurs"])
def test_resynchronisation_refuse_une_seance_imminente(seance_pointee, commande, monkeypatch):
    from django.utils import timezone

    seance, registre, _, _, formateur = seance_pointee
    _deverrouiller(registre)
    date_test = timezone.make_aware(datetime.datetime(2099, 1, 5, 7, 55))
    monkeypatch.setattr(sync_presences.timezone, "localtime", lambda: date_test)
    with pytest.raises(CommandError, match="imminente"):
        _executer(commande, seance)
    seance.refresh_from_db()
    registre.refresh_from_db()
    assert seance.site_nom == "ANCIEN SITE" and seance.formateur_referentiel_id == formateur.pk
    assert registre.version == 1 and registre.evenements_sync.count() == 1
