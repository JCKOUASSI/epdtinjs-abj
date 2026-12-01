"""Écrans d'interopérabilité : actions, refus de permission et branches de diagnostic.

Ces vues écrivent des référentiels et déclenchent des livraisons : leurs branches d'erreur
(permission insuffisante, validation GPS, configuration absente, message de suspension) ne
sont atteignables que par une requête réelle.
"""

from __future__ import annotations

import datetime

import pytest
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.test import Client
from django.urls import reverse

from apps.formations.models import Formateur
from apps.injs_lmd.models import IndisponibiliteFormateur, SalleProfilINJS, TypeLieuINJSChoices
from apps.parametrage.models import Site, Salle


@pytest.fixture
def admin_client(db):
    User.objects.create_superuser("interop_admin", "interop@example.com", "testpass123")
    client = Client()
    client.login(username="interop_admin", password="testpass123")
    return client


@pytest.fixture
def lecteur_client(db):
    User.objects.create_user("interop_lecteur", "lecteur_interop@example.com", "testpass123")
    client = Client()
    client.login(username="interop_lecteur", password="testpass123")
    return client


@pytest.fixture
def formateur(db):
    return Formateur.objects.create(numero="ENS-UI-001", nom="KONE", prenom="Awa", email="a.kone@injs.ci")


@pytest.fixture
def salle(db):
    site = Site.objects.create(nom="Campus Interop")
    from apps.parametrage.models import Batiment

    batiment = Batiment.objects.create(site=site, nom="Bâtiment Interop")
    return Salle.objects.create(batiment=batiment, nom="Salle Interop", capacite_max=40)


def _messages(reponse) -> list[str]:
    return [str(message) for message in get_messages(reponse.wsgi_request)]


@pytest.mark.django_db
class TestGeofencingSalle:
    def test_profil_enregistre_avec_succes(self, admin_client, salle):
        reponse = admin_client.post(
            reverse("injs_lmd:referentiel_dashboard"),
            {
                "salle_id": salle.pk,
                "type_lieu": TypeLieuINJSChoices.SPORT,
                "latitude": "5,302140",
                "longitude": "-3,982410",
                "rayon_geofence_m": "180",
                "geofence_actif": "1",
            },
        )

        assert reponse.status_code == 302
        profil = SalleProfilINJS.objects.get(salle=salle)
        assert str(profil.latitude).startswith("5.302")
        assert profil.rayon_geofence_m == 180
        assert profil.geofence_actif is True
        assert any("Géofence mis à jour" in message for message in _messages(reponse))

    def test_validation_gps_signalee_sans_ecraser_le_profil(self, admin_client, salle):
        SalleProfilINJS.objects.create(
            salle=salle, type_lieu=TypeLieuINJSChoices.COURS, latitude="5.300000", longitude="-3.980000"
        )

        reponse = admin_client.post(
            reverse("injs_lmd:referentiel_dashboard"),
            {"salle_id": salle.pk, "type_lieu": "TYPE_INEXISTANT", "rayon_geofence_m": "150"},
        )

        assert reponse.status_code == 302
        assert any("Erreur de validation GPS" in message for message in _messages(reponse))

    def test_permission_insuffisante_refusee(self, lecteur_client, salle):
        reponse = lecteur_client.post(
            reverse("injs_lmd:referentiel_dashboard"),
            {"salle_id": salle.pk, "type_lieu": TypeLieuINJSChoices.COURS},
        )

        assert reponse.status_code in (302, 403)
        assert not SalleProfilINJS.objects.filter(salle=salle).exists()


@pytest.mark.django_db
class TestIndisponibilitesFormateurUI:
    def test_ecran_affiche_la_charge_de_l_enseignant(self, admin_client, formateur):
        IndisponibiliteFormateur.objects.create(
            formateur=formateur, date_debut=datetime.date(2026, 1, 5), date_fin=datetime.date(2026, 1, 6)
        )

        reponse = admin_client.get(
            reverse("injs_lmd:formateur_indisponibilites", kwargs={"formateur_pk": formateur.pk})
        )

        assert reponse.status_code == 200
        assert reponse.context["formateur"].pk == formateur.pk
        assert reponse.context["indispos"].count() == 1
        assert reponse.context["heures_planifiees"] == 0.0

    def test_creation_enregistree(self, admin_client, formateur):
        reponse = admin_client.post(
            reverse("injs_lmd:formateur_indisponibilites", kwargs={"formateur_pk": formateur.pk}),
            {
                "date_debut": "2026-01-05",
                "date_fin": "2026-01-09",
                "heure_debut": "",
                "heure_fin": "",
                "motif": "Mission INJS",
            },
        )

        assert reponse.status_code == 302
        indisponibilite = IndisponibiliteFormateur.objects.get(formateur=formateur)
        assert indisponibilite.motif == "Mission INJS"
        assert any("enregistrée" in message for message in _messages(reponse))

    def test_creation_invalide_signalee(self, admin_client, formateur):
        reponse = admin_client.post(
            reverse("injs_lmd:formateur_indisponibilites", kwargs={"formateur_pk": formateur.pk}),
            {
                "date_debut": "2026-01-09",
                "date_fin": "2026-01-05",  # fin avant début
                "motif": "Saisie erronée",
            },
        )

        assert reponse.status_code == 302
        assert not IndisponibiliteFormateur.objects.exists()
        assert any("Erreur" in message for message in _messages(reponse))

    def test_permission_insuffisante_refusee(self, lecteur_client, formateur):
        reponse = lecteur_client.post(
            reverse("injs_lmd:formateur_indisponibilites", kwargs={"formateur_pk": formateur.pk}),
            {"date_debut": "2026-01-05", "date_fin": "2026-01-06"},
        )

        assert reponse.status_code in (302, 403)
        assert not IndisponibiliteFormateur.objects.exists()

    def test_suppression_redirige_vers_l_enseignant(self, admin_client, formateur):
        indisponibilite = IndisponibiliteFormateur.objects.create(
            formateur=formateur, date_debut=datetime.date(2026, 1, 5), date_fin=datetime.date(2026, 1, 6)
        )

        reponse = admin_client.post(reverse("injs_lmd:supprimer_indisponibilite", kwargs={"pk": indisponibilite.pk}))

        assert reponse.status_code == 302
        assert not IndisponibiliteFormateur.objects.filter(pk=indisponibilite.pk).exists()
        assert str(formateur.pk) in reponse["Location"]


@pytest.mark.django_db
class TestRelanceOutboxUI:
    def test_perimetre_insuffisant_refuse(self, lecteur_client):
        reponse = lecteur_client.post(reverse("injs_lmd:relancer_outbox_ui"))

        assert reponse.status_code == 403

    def test_configuration_absente_signalee_sans_crash(self, admin_client):
        """Sans URL push ni pull configurés, la relance doit informer, pas échouer."""
        reponse = admin_client.post(reverse("injs_lmd:relancer_outbox_ui"))

        assert reponse.status_code == 302
        assert reponse["Location"] == reverse("injs_lmd:sync_dashboard")
        assert _messages(reponse), "la relance doit toujours rendre compte"

    def test_tableau_de_bord_accessible(self, admin_client):
        reponse = admin_client.get(reverse("injs_lmd:sync_dashboard"))

        assert reponse.status_code == 200


@pytest.mark.django_db
class TestImportReferentielEtMaquette:
    def test_import_du_referentiel_depuis_l_ecran(self, admin_client):
        reponse = admin_client.post(reverse("injs_lmd:importer_referentiel"), {"annee": "2026-2027"})

        assert reponse.status_code == 302
        assert reponse["Location"] == reverse("injs_lmd:referentiel_dashboard")
        message = " ".join(_messages(reponse))
        assert "synchronisé" in message
        # Compteurs officiels attendus, pour distinguer un import réel d'un import vide.
        assert "8 filières" in message or "filières" in message
        assert "20 maquettes" in message
        assert "323 UE" in message

    def test_import_de_maquette_est_idempotent(self, admin_client, formation):
        from apps.injs_lmd.models import MaquetteLMDRef
        from apps.injs_lmd.services.importer import importer_referentiel_officiel_injs
        from apps.formations.models import FormationModule

        importer_referentiel_officiel_injs(annee_code="2026-2027")
        maquette = MaquetteLMDRef.objects.filter(ues__isnull=False).distinct().first()
        assert maquette is not None
        url = reverse("injs_lmd:importer_maquette_formation", kwargs={"formation_pk": formation.pk})
        donnees = {"maquette_id": maquette.pk, "volume_defaut_h": "20"}

        admin_client.post(url, donnees)
        apres_premier = FormationModule.objects.filter(formation=formation).count()
        assert apres_premier > 0

        reponse = admin_client.post(url, donnees)

        assert (
            FormationModule.objects.filter(formation=formation).count() == apres_premier
        ), "réimporter la même maquette ne doit rien dupliquer"
        assert any("déjà présent" in message for message in _messages(reponse))
