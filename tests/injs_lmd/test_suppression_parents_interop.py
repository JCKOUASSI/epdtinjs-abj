"""Blocage connu : destruction d'un parent d'une séance publiée.

Ces tests sont xfail tant que la politique de conservation et la protection des
suppressions de parents ne sont pas implémentées. Une CI verte avec ces xfail ne
signifie pas que les suppressions en cascade sont sûres.
"""

import datetime

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models.deletion import ProtectedError

from apps.groupes.models import Groupe
from apps.injs_lmd.models import SeancePublicationRegistry, SyncOutboxEvent
from apps.injs_lmd.services.sync_presences import publier_seance
from apps.seances.models import Seance


@pytest.mark.django_db
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="Blocage connu : suppression du parent d'une séance publiée sans conservation interop",
)
@pytest.mark.parametrize("parent", ["groupe", "formation"])
def test_suppression_parent_refusee_tant_qu_une_seance_est_publiee(formation, module_referentiel, parent):
    groupe = Groupe.objects.create(formation=formation, nom="PARENT-FICTIF")
    seance = Seance.objects.create(
        groupe=groupe,
        module=module_referentiel,
        date=datetime.date(2099, 1, 5),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )
    registre, evenement = publier_seance(seance)

    # Politique provisoire attendue : refuser plutôt que supprimer silencieusement.
    # Une future politique d'annulation explicite nécessitera d'adapter ce test.
    try:
        (groupe if parent == "groupe" else formation).delete()
    except (PermissionDenied, ProtectedError, ValidationError):
        pass

    assert Groupe.objects.filter(pk=groupe.pk).exists()
    assert Seance.objects.filter(pk=seance.pk).exists()
    assert SeancePublicationRegistry.objects.filter(pk=registre.pk, statut="PUBLIEE", seance_id=seance.pk).exists()
    assert SyncOutboxEvent.objects.filter(pk=evenement.pk).exists()
