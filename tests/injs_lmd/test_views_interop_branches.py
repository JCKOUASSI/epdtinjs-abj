"""Branches rares des écrans d'interopérabilité.

Complète `test_views_interop_ui.py` : refus internes lorsqu'un profil dispose de la permission
de **lecture** mais pas de celle d'écriture, rattachement d'un semestre à une période de
formation, et comptes rendus de relance Outbox selon les statistiques de livraison.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Permission, User
from django.contrib.messages import get_messages
from django.test import Client
from django.urls import reverse

from apps.parametrage.models import Batiment, Salle, Site


@pytest.fixture
def admin_client(db):
    User.objects.create_superuser("branches_admin", "branches@example.com", "testpass123")
    client = Client()
    client.login(username="branches_admin", password="testpass123")
    return client


@pytest.fixture
def lecteur_metier_client(db):
    """Profil de lecture : permissions de consultation seulement, pas d'écriture."""
    user = User.objects.create_user("branches_lecteur", "branches_lecteur@example.com", "testpass123")
    for app_label, codename in [
        ("parametrage", "view_parametregeneral"),
        ("formations", "view_formateur"),
    ]:
        user.user_permissions.add(Permission.objects.get(content_type__app_label=app_label, codename=codename))
    client = Client()
    client.login(username="branches_lecteur", password="testpass123")
    return client


@pytest.fixture
def salle(db):
    site = Site.objects.create(nom="Campus Branches")
    batiment = Batiment.objects.create(site=site, nom="Bâtiment Branches")
    return Salle.objects.create(batiment=batiment, nom="Salle Branches", capacite_max=30)


@pytest.fixture
def formateur(db):
    from apps.formations.models import Formateur

    return Formateur.objects.create(numero="ENS-BR-001", nom="DIALLO", prenom="Fatou", email="f.diallo@injs.ci")


def _messages(reponse) -> list[str]:
    return [str(message) for message in get_messages(reponse.wsgi_request)]


@pytest.mark.django_db
class TestRefusInternes:
    """Un profil peut ouvrir l'écran (lecture) sans pouvoir y écrire."""

    def test_geofencing_refuse_a_la_lecture_seule(self, lecteur_metier_client, salle):
        from apps.injs_lmd.models import SalleProfilINJS

        reponse = lecteur_metier_client.post(
            reverse("injs_lmd:referentiel_dashboard"),
            {"salle_id": salle.pk, "latitude": "5.30", "longitude": "-3.98", "rayon_geofence_m": "150"},
        )

        assert reponse.status_code == 302
        assert "Permission insuffisante" in " ".join(_messages(reponse))
        assert not SalleProfilINJS.objects.exists()

    def test_indisponibilite_refusee_a_la_lecture_seule(self, lecteur_metier_client, formateur):
        from apps.injs_lmd.models import IndisponibiliteFormateur

        reponse = lecteur_metier_client.post(
            reverse("injs_lmd:formateur_indisponibilites", kwargs={"formateur_pk": formateur.pk}),
            {"date_debut": "2026-01-05", "date_fin": "2026-01-06", "motif": "Mission"},
        )

        assert reponse.status_code == 302
        assert "Permission insuffisante" in " ".join(_messages(reponse))
        assert not IndisponibiliteFormateur.objects.exists()


@pytest.mark.django_db
class TestRattachementSemestrePeriode:
    def test_l_import_d_une_maquette_rattache_la_periode_au_semestre(self, admin_client, formation):
        """Sans ce rattachement, les périodes SYGET ignorent le semestre INJS qu'elles portent."""
        from apps.formations.models import FormationPeriode
        from apps.injs_lmd.models import MaquetteLMDRef, PeriodeProfilLMD
        from apps.injs_lmd.services.importer import importer_referentiel_officiel_injs

        importer_referentiel_officiel_injs(annee_code="2026-2027")
        ue = (
            MaquetteLMDRef.objects.filter(ues__isnull=False)
            .distinct()
            .first()
            .ues.select_related("semestre")
            .filter(semestre__isnull=False)
            .first()
        )
        assert ue is not None
        periode = FormationPeriode.objects.filter(formation=formation).order_by("ordre").first()
        assert periode is not None

        reponse = admin_client.post(
            reverse("injs_lmd:importer_maquette_formation", kwargs={"formation_pk": formation.pk}),
            {
                "maquette_id": ue.maquette_id,
                "semestre_id": str(ue.semestre_id),
                "periode_id": str(periode.pk),
                "volume_defaut_h": "20",
            },
        )

        assert reponse.status_code == 302
        profil = PeriodeProfilLMD.objects.get(periode=periode)
        assert profil.semestre_id == ue.semestre_id


@pytest.mark.django_db
class TestComptesRendusDeRelance:
    """La relance Outbox doit dire ce qui s'est réellement passé, sans embellir l'état."""

    def test_echecs_signales(self, admin_client, monkeypatch):
        from apps.injs_lmd import views as vues

        monkeypatch.setattr(
            vues,
            "livrer_evenements_outbox_vers_presences_qr",
            lambda: {"delivered": 0, "failed": 2, "skipped_no_url": 0, "suspendue_par_quarantaine": False},
        )
        monkeypatch.setattr(vues, "diagnostiquer_livraison_presences_qr", lambda: {"mode": "push"})

        reponse = admin_client.post(reverse("injs_lmd:relancer_outbox_ui"))

        message = " ".join(_messages(reponse))
        assert "2 en échec" in message
        assert "à reprendre" in message

    def test_relance_sans_echec(self, admin_client, monkeypatch):
        from apps.injs_lmd import views as vues

        monkeypatch.setattr(
            vues,
            "livrer_evenements_outbox_vers_presences_qr",
            lambda: {"delivered": 3, "failed": 0, "skipped_no_url": 0, "suspendue_par_quarantaine": False},
        )
        monkeypatch.setattr(vues, "diagnostiquer_livraison_presences_qr", lambda: {"mode": "push"})

        reponse = admin_client.post(reverse("injs_lmd:relancer_outbox_ui"))

        message = " ".join(_messages(reponse))
        assert "3 livré(s)" in message
        assert "échec" not in message

    def test_suspension_globale_apres_historique_incoherent(self, admin_client, monkeypatch):
        from apps.injs_lmd import views as vues

        monkeypatch.setattr(
            vues,
            "livrer_evenements_outbox_vers_presences_qr",
            lambda: {
                "delivered": 1,
                "failed": 1,
                "skipped_no_url": 0,
                "suspendue_par_quarantaine": True,
                "barriere_quarantaine": {
                    "evenement_id": 12,
                    "seance_uuid": "a" * 36,
                    "suspension_globale_historique_outbox": True,
                },
            },
        )

        reponse = admin_client.post(reverse("injs_lmd:relancer_outbox_ui"))

        message = " ".join(_messages(reponse))
        assert "historique incohérent" in message
        assert "quarantaine" in message


@pytest.mark.django_db
def test_import_maquette_cree_le_module_manquant_d_une_ecue(admin_client, formation):
    """Une ECUE officielle sans module SYGET doit en obtenir un, sans dupliquer les suivantes."""
    from apps.injs_lmd.models import ECUERef, MaquetteLMDRef
    from apps.injs_lmd.services.importer import importer_referentiel_officiel_injs
    from apps.referentiels.models import Module

    importer_referentiel_officiel_injs(annee_code="2026-2027")
    ecue = ECUERef.objects.filter(module_syget__isnull=False).first()
    assert ecue is not None
    titre_attendu = ecue.intitule[:200]
    ecue.module_syget = None
    ecue.save(update_fields=["module_syget"])
    Module.objects.filter(titre__iexact=titre_attendu).delete()
    maquette = MaquetteLMDRef.objects.filter(ues__ecues=ecue).distinct().first()
    assert maquette is not None

    reponse = admin_client.post(
        reverse("injs_lmd:importer_maquette_formation", kwargs={"formation_pk": formation.pk}),
        {"maquette_id": maquette.pk, "volume_defaut_h": "20"},
    )

    assert reponse.status_code == 302
    ecue.refresh_from_db()
    assert ecue.module_syget is not None
    assert ecue.module_syget.titre == titre_attendu
