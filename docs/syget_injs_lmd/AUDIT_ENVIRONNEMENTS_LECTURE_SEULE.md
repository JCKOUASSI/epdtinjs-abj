# Audit ciblé local / VPS avant les tests E2E

## Statut : environnement E2E non confirmé

La cible fonctionnelle demeure : **SYGET pilote les emplois du temps**, Présences QR reste dans INJS-LMD pour les présences et GET INJS APP n'est plus le parcours fonctionnel de référence des emplois du temps. Les données et interfaces techniques historiques ne sont pas supprimées pour autant.

## Constat de l'audit réalisé

| Périmètre | Observations vérifiées | Limites |
| --- | --- | --- |
| Bac à sable SYGET | Le seul dépôt Git détecté sous `/home/user` à la profondeur inspectée est `epdtinjs-abj`. Lors de l'inventaire, sa branche était `arena/e42869d7-epdtinjs-abj` au commit `a9fbb61aa7d26d39dba0a4ff970dd590a7ddaaec`. SYGET écoute sur le port 8000. Ses processus indiquent `DJANGO_USE_SQLITE=1` ; les réglages sélectionnent la base locale `test.sqlite3`. | Il s'agit du bac à sable SYGET, pas de l'espace Arena INJS-LMD. Cette base d'aperçu ne doit pas être présumée jetable. |
| Backend INJS-LMD dans le bac à sable SYGET | Aucun autre `manage.py` INJS-LMD ni dépôt correspondant n'a été trouvé dans les chemins inspectés ; aucun processus PostgreSQL ou serveur PostgreSQL à l'écoute n'a été observé. Docker, Podman et les clients PostgreSQL ne sont pas installés ici. | Recherche limitée à l'espace SYGET, distinct de l'espace INJS. |
| Espace Arena INJS-LMD — **rapport relayé par l'utilisateur** | Branche `arena/8b6a41c1-backend-injs2026`, commit `93e439ecc1611bdd9a1351b992b5794ffc67bdd7`, suivi Git propre ; Django sur 8000 et Vite sur 3000. Le processus utiliserait `USE_SQLITE=1` et `backend/db.sqlite3` local, déjà initialisé en démonstration avant l'audit. Aucun worker ni application Flutter observé, ni pont SYGET actif établi. | Résultat rapporté depuis un espace inaccessible au présent bac à sable, non revérifié ici. Aucun test E2E ni inspection SQL n'a été réalisé pendant cet audit. Aucun endpoint exécutable ni identité du VPS n'a été transmis. La séparation de cette SQLite d'avec PostgreSQL déclaré ne prouve pas l'isolement des services sortants ou d'un futur pont. |
| Code public INJS-LMD | `main` examiné au commit [`93e439e`](https://github.com/JCKOUASSI/backend-injs2026/tree/93e439ecc1611bdd9a1351b992b5794ffc67bdd7). Les réglages utilisent PostgreSQL par défaut et proposent SQLite explicitement pour le développement ; le profil Arena est un overlay. Le dépôt contient également un sous-arbre `SYGET-INJS/`, qui est une copie de code et non une preuve de service actif. | La concordance du code source public avec le service réellement exécuté et la base effective du VPS n'est pas établie par le seul dépôt. |
| GitHub / VPS | Le seul environnement GitHub déclaré est `production`. Les métadonnées des dernières exécutions du workflow VPS montrent des échecs lors de la préparation ou de la vérification SSH ; les journaux détaillés n'étaient pas accessibles depuis ce bac à sable. | Les métadonnées ne déterminent ni la cause précise de ces échecs, ni l'état actuel du VPS, ni la présence d'une préproduction externe. |

L'accès SSH au VPS n'est pas établi depuis ce bac à sable et sa sortie réseau ne permet pas une connexion directe au serveur. L'inspection des métadonnées d'accès Actions a été refusée par les permissions GitHub actuelles (HTTP 403). Le domaine public de production n'a pas été appelé et aucune action distante n'a été déclenchée. **La branche, le commit en cours d'exécution et l'identité de la base PostgreSQL du VPS restent inconnus.**

### Copie SYGET déjà présente dans le dépôt INJS-LMD

Au commit public INJS `93e439e`, `SYGET-INJS/` contient 298 fichiers. La comparaison des blobs avec le SYGET de cette branche au commit `3032999` trouve 234 fichiers identiques et 64 différents parmi ces 298 chemins communs. En particulier, cette copie ne contient pas `apps/injs_lmd/`, le connecteur ni l'Outbox sécurisée de la présente branche. Les points de démarrage INJS examinés (`arena/lancer-api.sh`, `arena/lancer-front.sh`, `scripts/start_dev.sh` et les Compose INJS) ne mentionnent pas ce sous-arbre ; cela ne démontre pas son absence dans tous les déploiements.

**Ne pas considérer cette copie comme la version SYGET intégrée et validée.** Son propre `docker-compose.yml` définit une base PostgreSQL, une application et un processus périodique, et utilise le port 8000 : le lancer créerait des ressources et pourrait entrer en conflit avec l'aperçu INJS. Ne pas le démarrer ni copier ou écraser des fichiers sans avoir vérifié l'instance existante, ses données et une stratégie de mise à jour compatible.

Le workflow public de déploiement INJS-LMD possède un mode `inventaire`, mais il cible l'environnement GitHub `production`, émet notamment des requêtes HTTP de santé vers le domaine public et autorise la lecture même si l'empreinte SSH n'a pas été indépendamment épinglée. Il peut aussi conserver des métadonnées d'infrastructure dans ses journaux et artefacts. Il n'a pas été lancé pour cet audit ; avant tout usage, un administrateur doit vérifier indépendamment l'identité du VPS, ses protections et la diffusion des journaux. Ne pas utiliser les modes de déploiement ou de modification pour cet inventaire.

L'[audit demandé à l'espace INJS](CONSIGNE_AUDIT_ESPACE_INJS.md) a été relayé par l'utilisateur ; son résultat est résumé ci-dessus. L'utilisateur a ensuite rapporté **105 tests INJS locaux**, puis **106 tests Django et 16 tests purs réussis**. Après le transfert hors ligne des vecteurs, des passages successifs rapportent **21, 24, 25 puis 27 tests purs réussis**, sans relancer Django ; le [dernier patch reçu](REVUE_STATIQUE_PATCH_INJS_FINAL_SIMULATIONS.md) a été comparé statiquement ; ses 27 tests extraits puis 37 tests d'une [correction distincte](SIMULATIONS_CONFLITS_ORIGINE_INJS.md) ont réussi ensuite sur des copies synthétiques ici. Les rapports décrivent notamment SQLite en mémoire, médias et journaux temporaires et exclusion réseau de la production ; `backend/db.sqlite3` n'aurait pas été utilisé. Les anciens processus auraient retourné `0` tandis que l'outil affichait `1` pour leurs commandes englobantes ; le dernier `unittest` et sa commande sont rapportés à `0`. Ces résultats et conditions sont **rapportés depuis l'autre espace** ; son arbre et son isolation ne sont pas revérifiés ici. Ensuite, les 25 tests purs extraits puis 38 tests d'un [patch distinct](SIMULATIONS_HORS_LIGNE_INJS.md) ont réussi sur une [copie synthétique aux protections incomplètes](AUDIT_CONFINEMENT_TESTS_SYNTHETIQUES.md) de ce bac à sable, sans Django ni base. Voir le [détail et les limites](RAPPORT_INJS_TESTS_LOCAUX.md). Ces essais ne valident **pas** un environnement inter-systèmes ni l'isolation d'un pont futur.

## Inventaire reproductible sur le VPS existant

Le script [`scripts/audit_injs_lecture_seule.py`](../../scripts/audit_injs_lecture_seule.py) (Python 3.7 ou supérieur, bibliothèque standard) est destiné à être **revu puis exécuté par un administrateur** disposant d'un accès autorisé au VPS, avec une identité SSH vérifiée indépendamment. Il ne doit pas être utilisé pour prendre le contrôle d'un serveur non identifié.

Il se limite à `git rev-parse` / `git symbolic-ref` sans verrou facultatif, `docker context inspect`, `docker ps -a` et `docker inspect` : **pas de SQL, `docker exec`, démarrage, migration, test, appel au domaine public, déploiement, copie de base ou modification de configuration**. Il refuse l'inspection Docker si `DOCKER_HOST` ou `DOCKER_CONTEXT` est défini, ou si le contexte ne montre pas de socket Unix local ; un administrateur doit néanmoins vérifier la cible réelle du démon. Les valeurs pertinentes des environnements Docker sont analysées en mémoire pour générer des pseudonymes ; les mots de passe et URL de connexion ne sont pas affichés. Comme toute inspection Docker, elle nécessite des droits importants sur le démon Docker et peut laisser des traces d'accès dans les journaux système.

Le chemin `/opt/injs/injs-lmd` ci-dessous provient du workflow public : son existence sur le VPS actuel n'est pas prouvée. Les conteneurs portant l'ancien nom `epdtcpfae` de la copie SYGET sont désormais inclus dans les candidats. Un administrateur peut indiquer plusieurs chemins de clones réels et des conteneurs supplémentaires dont les noms ne permettent pas leur détection automatique :

```bash
# Sur le VPS, après avoir revu le script ou depuis une copie locale autorisée :
python3 -B scripts/audit_injs_lecture_seule.py \
  --repo /opt/injs/injs-lmd \
  --repo /chemin/vers/un/autre/clone \
  --conteneur nom-du-backend-a-verifier
```

Ces chemins et ce nom de conteneur supplémentaires sont des exemples : ne les fournir que s'ils sont connus. Le script ne recherche pas récursivement les clones et ne sait pas découvrir toutes les installations systemd, bases externes ou images PostgreSQL personnalisées. Sans option, il examine seulement le clone `/opt/injs/injs-lmd` et les candidats Docker détectés par leur nom ou image. Un code de sortie `0` signifie que les lectures demandées ont abouti, **pas** que l'isolation est validée ; `2` signale un résultat incomplet, un contexte Docker non vérifié ou une erreur d'arguments. En cas de refus du contexte, l'administrateur doit en vérifier la cible et choisir un contexte local autorisé avant de relancer ; ne pas contourner le contrôle aveuglément.

Si le script est sur le poste d'administration plutôt que sur le VPS, un opérateur peut le transmettre sur l'entrée standard d'une connexion SSH **déjà configurée et vérifiée**, sans installer le script sur le VPS :

```bash
# « vps-injs » doit être un alias SSH existant et vérifié par l'administrateur.
ssh -T vps-injs 'python3 -B - --repo /opt/injs/injs-lmd' \
  < scripts/audit_injs_lecture_seule.py
```

Ne pas désactiver la vérification de clé hôte. Ne pas publier de fichier `.env`, sortie `docker inspect` brute, mots de passe, jetons, clés privées, URL de connexion ou données métier. Même si les bases, hôtes, ports, réseaux et sources de montage sont pseudonymisés dans le rapport, les **noms de conteneurs et images, projets Compose, chemins Git et commits restent visibles** : l'administrateur doit relire le rapport et masquer les métadonnées qu'il ne souhaite pas partager.

## Comment lire les résultats

- Une branche et un commit sont ceux du **clone inspecté** ; le script ne vérifie pas les modifications locales de ce clone. Une révision OCI, un SHA d'image et un tag ressemblant à un commit sont des indices distincts : aucun ne prouve à lui seul quelle image sert effectivement l'application publique. Confirmer le routage et la provenance avec les métadonnées de déploiement.
- Les libellés `hôte-1`, `base-1`, `réseau-1`, `montage-1`, etc. n'ont de sens **que dans une même exécution**. Ils indiquent l'égalité des valeurs déclarées observées, pas l'identité réelle d'un serveur : le même alias Docker peut désigner des services différents sur des réseaux distincts ; des alias différents peuvent aussi désigner la même base. Les montages regroupés ne sont pas nécessairement des données PostgreSQL.
- Une variable d'environnement n'établit pas à elle seule la configuration chargée par l'application. Les réglages par défaut, fichiers montés, services externes et différences entre conteneurs peuvent modifier la cible. Une absence de variable n'établit pas une absence de connexion.
- Des noms de bases ou des volumes différents ne suffisent pas à établir une isolation acceptable : vérifier les cibles effectivement utilisées, les rôles et droits, le stockage, les sauvegardes/restaurations, les fichiers partagés, les files/tâches, courriels et webhooks. Demander au responsable de la base de qualifier le résultat : **même base**, **même cluster avec bases distinctes**, **clusters distincts**, ou **inconnu**. Ne transmettre aucun identifiant de connexion.
- Même avec une base distincte, ne pas démarrer les tests avant validation explicite de l'isolation des services et de l'usage de données synthétiques. Aucune opération ne doit modifier les données de production.
