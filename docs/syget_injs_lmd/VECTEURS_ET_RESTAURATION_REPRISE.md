# Vecteurs de reprise et répétition de restauration (C5)

Deux livrables pour rendre le raccordement vérifiable par un tiers, sans accès à cette instance.

## 1. Vecteurs figés pour le récepteur

Fichier : [`vecteurs_reprise/vecteurs-reprise-v1.json`](vecteurs_reprise/vecteurs-reprise-v1.json)
(regénérable par `manage.py exporter_vecteurs_reprise --sortie <chemin>`).

Cinq scénarios, chacun avec la requête complète et la réponse attendue :

| Vecteur | Ce qu'il vérifie chez le récepteur |
|---|---|
| `remise_nominale` | application de l'effet puis acquittement avec la génération reçue |
| `rejeu_apres_acquittement_perdu` | déduplication par `event_uid` quand l'acquittement s'est perdu |
| `acquittement_generation_perimee` | refus `409` d'un ancien processus |
| `quarantaine_conservee` | absence de remise tant que la quarantaine n'est pas levée |
| `nouvelle_version_de_seance` | la version fait foi, l'ordre n'est pas garanti |

Règle de signature, identique au push : `HMAC-SHA256(secret, json.dumps(corps, sort_keys=True,
ensure_ascii=False).encode("utf-8"))`, en-tête `X-SYGET-Signature: sha256=<hex>`.

> Le secret du fichier est **fictif**. Il sert à vérifier qu'un récepteur recalcule la même
> signature, jamais à authentifier quoi que ce soit.

## 2. Répétition de restauration

Exécution (base SQLite jetable, jamais la base de l'aperçu) :

```bash
PYTHON=/chemin/venv/bin/python bash scripts/repeter_restauration_reprise.sh
```

Déroulé réalisé par `manage.py repeter_restauration_reprise` :

1. amorçage d'un journal de reprise (3 événements, 2 remises, 1 acquitté) ;
2. sauvegarde du fichier par l'API `backup` de SQLite, avec `PRAGMA integrity_check` ;
3. **divergence volontaire** : suppression de tout le journal et d'un événement ;
4. restauration du fichier, puis contrôle d'intégrité ;
5. vérifications : états identiques à l'avant, bail expiré redevenu **revendicable en génération 2**,
   couple `APPLIQUE` toujours exclu.

Compte rendu de l'exécution du 25/11/2026 :

```text
États avant sauvegarde : {A_LIVRER: 1, LIVRE: 1, APPLIQUE: 1}
États après divergence : {A_LIVRER: 0, LIVRE: 0, APPLIQUE: 0}
Restauration vérifiée : {A_LIVRER: 1, LIVRE: 1, APPLIQUE: 1}, bail expiré revendicable
en génération 2, couple APPLIQUE toujours exclu.
```

**Ce que cela prouve :** la sauvegarde/restauration du fichier rend le journal et les baux dans
l'état antérieur, et les règles de revendication restent valables après restauration.
**Ce que cela ne prouve pas :** que la même opération se comporte identiquement sur une instance
PostgreSQL de production, ni que la sauvegarde ait été prise au bon moment sous charge réelle :
ces deux points restent à traiter lors de la préparation d'exploitation (C5/C6).

Par ailleurs, un test vérifie que la commande **refuse une base mémoire** : un exercice qui ne
manipule pas de fichier ne démontrerait rien et ne doit jamais apparaître comme vert.
