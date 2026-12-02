# Sauvegarde et restauration de la reprise Outbox sur PostgreSQL — exercice vérifié

Date : 25/11/2026. Environnement : **cluster PostgreSQL privé créé pour l'exercice**, socket Unix
privé, TCP désactivé, base `syget_reprise` détruite avec le cluster. Aucune base existante, aucun
service, aucune donnée de production n'a été lu ni modifié.

## Comment reproduire

```bash
SYGET_TEST_PG_BIN_DIR=/chemin/vers/bin \
PATH=/chemin/vers/bin:$PATH PYTHON=.venv/bin/python \
bash scripts/repeter_restauration_reprise_postgres.sh
```

Le script `initdb` un cluster neuf, crée la base, applique les migrations, exécute
`manage.py repeter_restauration_reprise_pg`, puis arrête et efface le cluster. Il refuse de
s'exécuter en root.

## Ce que l'exercice fait réellement

| Étape | Action | Preuve produite |
|---|---|---|
| 1 | Amorçage de trois événements, deux remises, dont une acquittée `APPLIQUE` | états de départ mesurés |
| 2 | **Sauvegarde logique** (`dumpdata`) des quatre tables de reprise | fichier JSON non vide, taille contrôlée |
| 3 | Divergence volontaire : suppression de toutes les remises et d'un événement | états remis à zéro, mesurés |
| 4 | **Restauration logique** : `TRUNCATE` des tables de reprise puis `loaddata` | chargement sans erreur |
| 5 | Vérifications | états identiques à l'avant, bail expiré revendicable en génération 2, couple `APPLIQUE` toujours exclu |

## Résultat de l'exécution du 25/11/2026

```
États avant sauvegarde : {A_LIVRER: 1, LIVRE: 1, APPLIQUE: 1}
Sauvegarde logique : reprise.json (2 624 octets)
États après divergence : {A_LIVRER: 0, LIVRE: 0, APPLIQUE: 0}
Restauration PostgreSQL vérifiée : {A_LIVRER: 1, LIVRE: 1, APPLIQUE: 1},
  bail expiré revendicable en génération 2, couple APPLIQUE toujours exclu.
```

Aucune correction n'a été nécessaire : le journal de reprise survit à une sauvegarde/restauration
logique complète, y compris les baux générationnés.

## Limites — ce que cet exercice ne prouve pas

1. **Périmètre partiel** : seules les quatre tables de reprise sont sauvegardées et restaurées.
   Cela démontre la restitution de l'état de livraison, **pas** celle du schéma métier complet.
2. **Sauvegarde logique, pas physique** : pas de test de `pg_basebackup`, ni de restauration à un
   instant précis (PITR), ni de reprise après perte du répertoire de données.
3. **Volume réel inconnu** : l'exercice porte sur quelques lignes. La durée d'une restauration en
   production n'est pas mesurée ; elle dépend de la volumétrie que INJS n'a pas encore annoncée.
4. **Pas de restauration pendant une livraison en vol** : l'exercice est séquentiel. Une
   restauration concurrente à des livraisons actives reste non testée (voir la matrice des courses).
5. **Ce n'est pas une procédure d'exploitation validée** : c'est une preuve technique. La
   procédure de sauvegarde de production (fréquence, rétention, lieu de stockage, test de
   restauration périodique) reste à définir avec l'exploitant.

## État de la condition C5

La répétition existe désormais sur les **deux moteurs** : SQLite (copie de fichier, script
historique) et PostgreSQL (sauvegarde logique, nouveau script). La condition C5 est **vérifiée
techniquement pour le journal de reprise**, et **partiellement** pour l'exploitation, puisque la
volumétrie et la procédure de sauvegarde de production ne sont pas décidées.
