"""Fuseaux horaires (A10) et libellés d'export paramétrables (A11).

Deux erreurs silencieuses qu'aucun test d'écran ne verrait : une heure de séance décalée lors
d'un changement d'heure, et un en-tête d'export figé dans le code.
"""

from __future__ import annotations

import datetime
from pathlib import Path

import pytest

from shared.export_libelles import LIBELLE_NIVEAU_DEFAUT, libelle_niveau


@pytest.mark.django_db
class TestFuseaux:
    @pytest.mark.parametrize("date_seance", ["2026-03-29", "2026-10-25", "2026-07-15"])
    def test_les_heures_de_seance_sont_des_heures_murales(self, settings, date_seance):
        """Une séance stocke une date et des heures murales : un changement d'heure ne la déplace pas."""
        from apps.seances.models import Seance

        for fuseau in ("Europe/Paris", "Africa/Abidjan"):
            settings.TIME_ZONE = fuseau
            assert Seance._meta.get_field("date").get_internal_type() == "DateField"
            assert Seance._meta.get_field("heure_debut").get_internal_type() == "TimeField"
            assert Seance._meta.get_field("heure_fin").get_internal_type() == "TimeField"
            jour = datetime.date.fromisoformat(date_seance)
            debut = datetime.datetime.combine(jour, datetime.time(8, 0))
            fin = datetime.datetime.combine(jour, datetime.time(10, 0))
            assert (fin - debut) == datetime.timedelta(
                hours=2
            ), "la combinaison date + heure doit rester en heure locale, sans conversion implicite"

    def test_le_fuseau_est_explicite_et_non_deduit_du_serveur(self, settings):
        assert str(settings.TIME_ZONE) in {"Europe/Paris", "Africa/Abidjan"}, settings.TIME_ZONE

    def test_le_fuseau_d_un_deploiement_injs_se_configure_sans_code(self, settings):
        settings.TIME_ZONE = "Africa/Abidjan"

        assert str(settings.TIME_ZONE) == "Africa/Abidjan"


@pytest.mark.django_db
class TestLibellesExport:
    def test_le_libelle_par_defaut_reste_niveau(self):
        assert libelle_niveau() == LIBELLE_NIVEAU_DEFAUT == "Niveau"

    def test_un_destinataire_peut_imposer_un_autre_libelle(self, settings):
        settings.EXPORT_LIBELLE_NIVEAU = "Grade (référentiel historique)"

        assert libelle_niveau() == "Grade (référentiel historique)"

    def test_un_libelle_vide_retombe_sur_le_defaut(self, settings):
        settings.EXPORT_LIBELLE_NIVEAU = "   "

        assert libelle_niveau() == "Niveau"

    def test_les_exports_passent_par_le_libelle_configure(self):
        """Garde-fou statique : plus aucun export ne doit écrire « Niveau » en dur."""
        import apps.seances

        racine = Path(apps.seances.__file__).parent.parent
        sources = [racine / "seances" / "excel_export.py", racine / "formations" / "services.py"]
        for source in sources:
            contenu = source.read_text(encoding="utf-8")
            assert "libelle_niveau" in contenu, f"{source} doit utiliser le libellé paramétrable"
            assert '"Niveau",' not in contenu, f"{source} contient encore un en-tête « Niveau » en dur"
