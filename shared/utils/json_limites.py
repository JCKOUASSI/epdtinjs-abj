"""
Bornes explicites pour les corps JSON reçus par les API.

Le refus d'un JSON trop imbriqué ne doit pas dépendre de la profondeur de
récursion du décodeur : selon la version de Python, ``json.loads`` peut lever
``RecursionError``, renvoyer une structure profonde ou échouer autrement. Ces
fonctions appliquent une limite déterministe, avant tout décodage, sur les
octets bruts de la requête.

Les scans sont linéaires et respectent les chaînes JSON (guillemets échappés),
afin de ne pas compter un crochet présent dans une valeur textuelle.
"""

from __future__ import annotations

PROFONDEUR_JSON_MAX = 64


def profondeur_json_excessive(payload: bytes, *, limite: int = PROFONDEUR_JSON_MAX) -> bool:
    """True si l'imbrication des objets/tableaux dépasse ``limite``.

    Le corps n'est pas validé ici : un JSON invalide reste traité par le
    décodeur de l'appelant. Seule la profondeur est bornée.
    """
    profondeur = 0
    dans_chaine = False
    echappe = False
    for octet in payload:
        if dans_chaine:
            if echappe:
                echappe = False
            elif octet == 0x5C:  # antislash
                echappe = True
            elif octet == 0x22:  # guillemet
                dans_chaine = False
            continue
        if octet == 0x22:
            dans_chaine = True
        elif octet in (0x5B, 0x7B):  # [ ou {
            profondeur += 1
            if profondeur > limite:
                return True
        elif octet in (0x5D, 0x7D):  # ] ou }
            profondeur -= 1
    return False
