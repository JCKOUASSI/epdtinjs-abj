"""Blocage connu : affectation d'enseignant qui contourne le cycle interop.

Les xfail sont stricts et documentent un risque non corrigé ; ils ne constituent
pas un feu vert à l'activation de l'interopérabilité.
"""

import datetime

import pytest
from django.core.exceptions import PermissionDenied, ValidationError

from apps.formations.views import _appliquer_formateur_aux_seances
from apps.groupes.models import Groupe
from apps.injs_lmd.models import SyncOutboxEvent
from apps.injs_lmd.services.sync_presences import publier_seance
from apps.seances.models import Seance


@pytest.fixture
def seance_publiee(formation, module_referentiel):
    groupe = Groupe.objects.create(formation=formation, nom="RUP-INTEROP-FICTIF")
    seance = Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        date=datetime.date(2099, 1, 5),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
        formateur_nom="Initial",
    )
    registre, _ = publier_seance(seance)
    return seance, registre


def _affecter(seance, formateur):
    try:
        _appliquer_formateur_aux_seances(seance.groupe_id, seance.module_id, formateur)
    except (PermissionDenied, ValidationError):
        pass


@pytest.mark.django_db
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="Blocage connu : affectation RUP modifie une séance pointée",
)
def test_affectation_ne_modifie_pas_une_seance_pointee(seance_publiee, formateur_general_planning):
    seance, registre = seance_publiee
    registre.etat_pointage = "DEJA_POINTEE"
    registre.nb_pointages_signales = 1
    registre.save(update_fields=["etat_pointage", "nb_pointages_signales"])

    _affecter(seance, formateur_general_planning)

    seance.refresh_from_db()
    registre.refresh_from_db()
    assert seance.formateur_nom == "Initial"
    assert registre.version == 1 and registre.evenements_sync.count() == 1


@pytest.mark.django_db
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="Blocage connu : affectation RUP ne produit pas d'événement pour une séance publiée",
)
def test_affectation_publiee_est_refusee_ou_notifiee(seance_publiee, formateur_general_planning):
    seance, registre = seance_publiee

    _affecter(seance, formateur_general_planning)

    seance.refresh_from_db()
    registre.refresh_from_db()
    if seance.formateur_nom == "Initial":
        assert registre.version == 1 and registre.evenements_sync.count() == 1
    else:
        assert registre.version == 2
        assert registre.evenements_sync.filter(event_type=SyncOutboxEvent.EventType.SEANCE_MODIFIEE).exists()
