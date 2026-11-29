# Architecture cible et inventaire préalable aux tests E2E

## Décision fonctionnelle communiquée

- **SYGET devient le module interne de référence pour les emplois du temps d'INJS-LMD**, en remplacement de GET INJS APP pour la conception, la planification et la publication des séances.
- **Présences QR reste le module de présence intégré à INJS-LMD** : génération des QR, pointages, entrées/sorties, retards, absences et clôture. SYGET doit lui transmettre les séances publiées et les informations associées nécessaires : enseignants, groupes, salles et étudiants concernés.
- Une clôture ou un état de pointage doit pouvoir être répercuté vers SYGET selon un contrat à convenir. Le choix push/pull, les contrats et les sources de vérité des **identités, inscriptions et appartenances aux groupes** ne sont pas encore tranchés. Le fait que SYGET transmette un groupe planifié ne décide pas, à lui seul, quel système administre ses membres.
- La substitution de GET INJS APP comme outil de planification **ne signifie pas supprimer ses tables, son historique ou ses interfaces techniques**. Le module de présence peut encore dépendre de modèles hérités : toute transition nécessite une analyse et une migration contrôlée. Aucun retrait ni bascule de production n'est autorisé par cette décision seule.

Cette décision décrit la cible ; elle ne prouve pas que l'intégration est déjà réalisée.

## Ce qui a été observé sans accéder à la production

| Élément | Constat | Capacité de test établie |
| --- | --- | --- |
| [Espace Arena SYGET](https://arena.ai/agent/01a213bc-e89a-7587-9ef0-a5a7e42869d7) | Espace de travail, pas une URL d'application en soi. Dans ce bac à sable, SYGET est en écoute sur le port 8000 avec SQLite. Ses tests Django utilisent une base en mémoire ; l'aperçu utilise une base locale distincte, qu'il ne faut pas présumer jetable. | Tests SYGET locaux possibles ; pas de liaison QR active constatée. |
| [Espace Arena INJS-LMD](https://arena.ai/agent/01a22098-11bb-7b3a-be7a-aa208b6a41c1) | Selon l'audit relayé, branche `arena/8b6a41c1-backend-injs2026` à `93e439e`, Django 8000 et Vite 3000, SQLite locale déjà initialisée en démonstration ; aucun worker ni pont SYGET actif observé. Le [rapport](RAPPORT_INJS_TESTS_LOCAUX.md) indique 106 tests Django puis **21 tests purs** réussis sur des modifications non commitées ; le dernier passage n'a pas relancé Django. Après un HTTP 403, les vecteurs ont été transférés hors ligne selon le rapport ; un diff a été collé et [revu statiquement](REVUE_STATIQUE_PATCH_INJS.md), mais les fichiers de patch originaux restent dans l'autre espace. Pas d'URL d'aperçu exécutable transmise. Rapports non reproduits ici. | Tests synthétiques INJS en processus rapportés ; le dernier `unittest` et sa commande sont rapportés à `0`, contrairement au statut divergent de commandes antérieures. La base d'aperçu n'est pas présumée jetable. Cela ne valide pas l'isolement d'un pont, le worker ou un E2E inter-systèmes. |
| [Application INJS-LMD publique](https://injs.badge-qr-code.pro/) | L'adresse communiquée est, selon le responsable du projet, **la production**. Elle n'a pas été utilisée pour les essais ni modifiée. | Hors périmètre des tests E2E de cette phase. |
| Dépôt public `JCKOUASSI/backend-injs2026` | La branche `main` examinée est au commit [`93e439e`](https://github.com/JCKOUASSI/backend-injs2026/tree/93e439ecc1611bdd9a1351b992b5794ffc67bdd7). Elle comporte le backend `presences`, un [profil Arena](https://github.com/JCKOUASSI/backend-injs2026/blob/93e439ecc1611bdd9a1351b992b5794ffc67bdd7/arena/settings_sandbox.py), une [option SQLite explicite](https://github.com/JCKOUASSI/backend-injs2026/blob/93e439ecc1611bdd9a1351b992b5794ffc67bdd7/backend/config/settings.py#L231-L240) et un sous-arbre `SYGET-INJS/`. Celui-ci ne contient pas le socle interop de la présente branche. Le profil hérite d'abord des réglages généraux : son nom ne suffit pas à prouver l'isolation. | Candidat pour des tests locaux **si** le code et la base effectivement utilisés sont confirmés ; ni la copie SYGET ni la production ni l'autre espace Arena ne sont assimilés à un environnement intégré fonctionnel. |
| Métadonnées GitHub du dépôt INJS-LMD | Le seul environnement GitHub déclaré que nous avons pu lister est `production`. | Aucune préproduction n'a été identifiée par ce moyen ; une instance externe peut néanmoins exister ailleurs. |
| `dossier_trvx/qr-presence-tracking-system` | Projet Next.js distinct avec schéma PostgreSQL propre ; il exige `DATABASE_URL`. Ses dépendances ne sont pas installées ici, aucun PostgreSQL local n'a été observé et aucun récepteur de séances SYGET n'a été identifié dans les routes examinées. Son équivalence avec le module Présences QR institutionnel n'est pas établie. | Ne pas le substituer au module institutionnel pour déclarer un E2E valide. Il n'a pas été démarré ni alimenté. |

Les deux liens Arena identifient des espaces de travail, pas automatiquement des environnements communicants. L'adresse de production fournie est une référence, **pas une cible de test**. Aucun nouvel environnement n'a été créé, aucun script de déploiement ou d'initialisation n'a été exécuté et aucune donnée métier de production n'a été consultée ou modifiée. Le [résultat de l'audit local, ses limites pour le VPS et la procédure d'inventaire en lecture seule](AUDIT_ENVIRONNEMENTS_LECTURE_SEULE.md) sont documentés séparément.

## Précautions avant de réutiliser un environnement existant

1. Réutiliser en priorité l'espace INJS-LMD déjà audité, sans écrire dans sa base de démonstration. Pour des tests inter-systèmes futurs, confirmer l'**URL exécutable de l'aperçu** ou l'URL d'une préproduction existante, la révision réellement chargée et la séparation de la base, des fichiers et services annexes d'avec la production. Ne transmettre aucun secret dans la conversation.
2. Identifier le module Présences QR réellement exécuté et son mode d'authentification. Vérifier que les appels sortants, tâches programmées, courriels et webhooks ne peuvent pas viser la production ; utiliser uniquement des données synthétiques et des comptes de test. Les [tests INJS ciblés avec base en mémoire](CONSIGNE_TESTS_ISOLES_ESPACE_INJS.md) peuvent être préparés après revue locale des effets de bord, mais ne prouvent pas la communication entre espaces.
3. Le profil Arena du code public prévoit un aperçu et un mode SQLite, mais il ne garantit pas à lui seul la cible de la base. Le script `arena/lancer-api.sh` exécute des migrations ; `scripts/start_dev.sh` peut créer des fichiers de configuration, migrer, initialiser des données et démarrer des tâches périodiques. **Ne pas les lancer avant vérification de la configuration et de l'isolement.** La configuration d'aperçu avec auto-connexion est réservée au bac à sable, jamais à la production.
4. Si les deux services s'exécutent dans le même bac à sable, éviter le conflit du port 8000 et utiliser une configuration d'accès/proxy adaptée ; ne pas supposer qu'un `localhost` dans le navigateur désigne le serveur. Ces dispositions ne sont pas encore mises en place.
5. Si aucune préproduction isolée n'existe, proposer d'abord la réutilisation du profil local INJS-LMD avec une base **dédiée et isolée**, après validation de son emplacement et de son code. Ne créer aucun environnement supplémentaire sans besoin confirmé. SQLite peut permettre une première vérification fonctionnelle, mais ne remplace pas les essais de concurrence et de compatibilité PostgreSQL.

## Contrats et obstacles à vérifier avant E2E

L'inspection du code public cité, et non de l'instance déployée, montre que le chemin QR examiné utilise `edts.AffectationCreneau` et les appartenances actives `scolarite.AffectationGroupe`. Dans ce chemin, les occurrences ayant `cle_occurrence_v2` ou `date_seance` sont refusées au badgeage. Il faut vérifier le chemin réellement utilisé, puis concevoir l'adaptation nécessaire **sans remettre GET INJS APP en position de maître de l'emploi du temps**. Les interfaces de lecture EDT existantes ne prouvent pas qu'un récepteur des événements SYGET existe.

À convenir et tester : identifiants stables et conflits, source des inscriptions et groupes, mapping des séances/enseignants/salles, autorisations, format signé ou pull, rejeu/idempotence, accusés de réception, fuseau horaire, reprises, occurrences datées et préservation des formations hors LMD. Le secret et le jeton doivent être distribués par un canal sécurisé, hors Git et hors conversation.

## Parcours E2E cible avec données synthétiques

1. Planifier dans SYGET puis publier une séance datée et ses affectations.
2. Transmettre la séance à Présences QR et contrôler l'identité, la version, la salle, l'enseignant, les groupes et les attendus.
3. Générer le QR ; tester une entrée, une sortie, un retard et un étudiant non autorisé, ainsi que le cas d'une absence calculée à la clôture.
4. Clôturer la séance et vérifier le retour d'état vers SYGET ainsi que la protection contre les modifications non autorisées.
5. Tester les erreurs d'authentification, l'idempotence/rejeu, une panne suivie d'une reprise, les fuseaux et au moins un parcours hors LMD.

Ce plan est à exécuter seulement après identification du véritable récepteur et confirmation écrite que l'environnement et les données de test sont isolés. Aucun résultat E2E inter-systèmes n'est revendiqué à ce stade.
