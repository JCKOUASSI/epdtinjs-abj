"""Libellés d'en-tête des exports, paramétrables sans modification de code.

Le vocabulaire de l'interface est « Niveau » (décision de terminologie). Un destinataire
institutionnel peut néanmoins exiger un autre intitulé dans un fichier : c'est alors une valeur
de configuration (`EXPORT_LIBELLE_NIVEAU`), pas un changement de code ni une réécriture des
identifiants techniques.
"""

from __future__ import annotations

from django.conf import settings

LIBELLE_NIVEAU_DEFAUT = "Niveau"


def libelle_niveau() -> str:
    """En-tête d'export pour le niveau administratif (paramétrable, défaut « Niveau »)."""
    valeur = (getattr(settings, "EXPORT_LIBELLE_NIVEAU", "") or "").strip()
    return valeur or LIBELLE_NIVEAU_DEFAUT
