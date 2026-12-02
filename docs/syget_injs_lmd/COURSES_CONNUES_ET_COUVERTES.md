# Courses concurrentes : ce qui est couvert, ce qui reste ouvert (A12)

État honnête au 25/11/2026. Une course « couverte » signifie qu'un test la provoque et vérifie le
comportement ; elle ne signifie pas que le produit est sérialisé globalement.

## Couvert par des tests

| Course | Comportement vérifié | Où |
|---|---|---|
| Commit tardif derrière un curseur `apres` | l'événement est manqué par le curseur (défaut reproduit) ; la reprise **par état** le remet | `test_reprise_curseur_postgres.py`, socle B1 |
| Deux revendications simultanées | une seule gagne la génération, l'autre est ignorée (fencing) | `test_reprise_outbox_socle.py`, PostgreSQL |
| Acquittement concurrent / périmé | `409`, état inchangé | `test_api_reprise_outbox.py` |
| Résurrection d'un événement supprimé pendant la livraison | refus côté FK / quarantaine | prototype + contrôles |
| Régénération concurrente d'un même groupe | séances protégées conservées, UUID réconciliés | `tests/seances` + courses ciblées PostgreSQL |
| Suppression/purge pendant une revendication | purge bornée, aucune ligne en vol purgée | socle B1 |
| Verrou global tardif, `SKIP LOCKED` | limites caractérisées (documentées, non promises) | exploration Outbox |

## Ouvert, assumé

| Course | Pourquoi ce n'est pas couvert | Conséquence |
|---|---|---|
| Écritures **directes en base** hors protocole applicatif (SQL manuel, autre service) | aucun verrou applicatif ne peut les sérialiser | un état incohérent reste possible ; la quarantaine le rend visible, elle ne l'empêche pas |
| Deux instances SYGET actives sur la même base | déploiement non prévu, non testé | double génération possible : à exclure par l'exploitation |
| Restauration pendant une livraison en vol | nécessite un arrêt coordonné | événements en vol perdus côté récepteur ; rejeu attendu |
| Ordre global des événements | non garanti par conception | la version de séance fait foi, pas l'ordre d'arrivée |
| Charge réelle simultanée (N utilisateurs) | mesure faite en séquentiel (A3) | dimensionnement non prouvé |

## Conclusion

La matrice reste **partielle** : le point A12 du backlog est **partiellement traité** (documenté,
pas fermé). Élargir les courses aux écritures directes suppose un banc multi-connexions dédié qui
n'existe pas encore ; le présenter comme fait serait faux.
