"""Répétition de restauration (C5) : garde-fou, pas de faux vert.

La répétition réelle s'exécute sur une base SQLite fichier jetable via
`scripts/repeter_restauration_reprise.sh` (voir le compte rendu dans les vérifications locales).
Un test en base mémoire ne prouverait rien : cette commande doit donc refuser explicitement.
"""

from __future__ import annotations

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError


@pytest.mark.django_db
def test_la_repetition_refuse_une_base_qui_n_est_pas_un_fichier():
    with pytest.raises(CommandError) as refus:
        call_command("repeter_restauration_reprise")

    assert "fichier" in str(refus.value)
