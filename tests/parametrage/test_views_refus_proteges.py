"""Refus protégés du paramétrage (A9) : suppressions interdites et bascules en erreur.

Ces branches ne s'atteignent pas par un formulaire invalide : elles dépendent d'une contrainte de
base (registre lié, salle occupée) ou d'une validation au moment de l'enregistrement. On les
provoque explicitement plutôt que de les laisser non couvertes et non testées.
"""

from __future__ import annotations

import datetime

import pytest
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client
from django.urls import reverse

from apps import parametrage as app_parametrage
from apps.parametrage import views as vues
from apps.parametrage.models import Batiment, JourFerie, PeriodeDisponibiliteSite, Salle, Site


@pytest.fixture
def client_param(db):
    User.objects.create_superuser("param_refus", "param_refus@example.com", "testpass123")
    client = Client()
    client.login(username="param_refus", password="testpass123")
    return client


@pytest.fixture
def site(db):
    return Site.objects.create(nom="Campus Protégé")


@pytest.fixture
def batiment(site):
    return Batiment.objects.create(site=site, nom="Bâtiment Protégé")


def _messages(reponse) -> list[str]:
    return [str(message) for message in get_messages(reponse.wsgi_request)]


class _SuppressionInterdite:
    """Manager factice : la suppression est refusée comme le ferait une contrainte de base.

    Les méthodes neutres imitent un queryset vide : la vue ne doit pas se comporter autrement
    que sur une base où la suppression est protégée.
    """

    def filter(self, *args, **kwargs):
        return self

    def exclude(self, *args, **kwargs):
        return self

    def none(self):
        return self

    def all(self):
        return self

    def exists(self):
        return False

    def count(self):
        return 0

    def first(self):
        return None

    def __iter__(self):
        return iter(())

    def delete(self):
        raise PermissionDenied("suppression refusée par une contrainte")


@pytest.mark.django_db
class TestSuppressionsProtegees:
    def test_suppression_de_site_refusee(self, client_param, site, monkeypatch):
        monkeypatch.setattr(vues.Site, "objects", _SuppressionInterdite())

        reponse = client_param.post(reverse("parametrage:site_delete", kwargs={"pk": site.pk}))

        assert any("Suppression refusée" in message for message in _messages(reponse))

    def test_suppression_de_batiment_refusee(self, client_param, batiment, monkeypatch):
        monkeypatch.setattr(vues.Batiment, "objects", _SuppressionInterdite())

        reponse = client_param.post(reverse("parametrage:batiment_delete", kwargs={"pk": batiment.pk}))

        assert any("Suppression refusée" in message for message in _messages(reponse))

    def test_suppression_de_salle_refusee(self, client_param, batiment, monkeypatch):
        salle = Salle.objects.create(batiment=batiment, nom="Salle protégée", capacite_max=20)
        monkeypatch.setattr(vues.Salle, "objects", _SuppressionInterdite())

        reponse = client_param.post(reverse("parametrage:salle_delete", kwargs={"pk": salle.pk}))

        assert any("Suppression refusée" in message for message in _messages(reponse))


@pytest.mark.django_db
class TestBasculesEnErreur:
    def test_bascule_de_site_en_erreur_est_signalee(self, client_param, site, monkeypatch):
        def _refuser(self, *args, **kwargs):
            raise ValidationError({"actif": ["Une salle de ce site est utilisée par un registre."]})

        monkeypatch.setattr(Site, "save", _refuser)

        reponse = client_param.post(reverse("parametrage:site_toggle_actif", kwargs={"pk": site.pk}))

        message = " ".join(_messages(reponse))
        assert "registre" in message

    def test_bascule_de_batiment_en_erreur_est_signalee(self, client_param, batiment, monkeypatch):
        def _refuser(self, *args, **kwargs):
            raise ValidationError(["Une séance est déjà planifiée dans ce bâtiment."])

        monkeypatch.setattr(Batiment, "save", _refuser)

        reponse = client_param.post(reverse("parametrage:batiment_toggle_actif", kwargs={"pk": batiment.pk}))

        assert "séance" in " ".join(_messages(reponse))


@pytest.mark.django_db
class TestFormulairesRestants:
    def test_periode_de_disponibilite_invalide_signalee(self, client_param, site):
        periode = PeriodeDisponibiliteSite.objects.create(
            site=site, date_debut=datetime.date(2026, 1, 5), date_fin=datetime.date(2026, 1, 30)
        )

        reponse = client_param.post(
            reverse("parametrage:periode_disponibilite_site_update", kwargs={"pk": periode.pk}),
            {"site": site.pk, "date_debut": "", "date_fin": ""},
        )

        assert any("invalide" in message for message in _messages(reponse))

    def test_jour_ferie_en_doublon_signale(self, client_param):
        JourFerie.objects.create(date=datetime.date(2026, 5, 1), libelle="Fête du travail")

        reponse = client_param.post(
            reverse("parametrage:jour_ferie_create"),
            {"date": "2026-05-01", "libelle": "Doublon"},
        )

        assert _messages(reponse), "un jour férié en double doit être signalé"
        assert JourFerie.objects.filter(date=datetime.date(2026, 5, 1)).count() == 1

    def test_app_parametrage_est_importable(self):
        assert app_parametrage is not None
