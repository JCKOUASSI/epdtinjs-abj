# Tests INJS locaux et parseur hors ligne : résultats relayés

## Niveau de preuve

Ce document consigne un **rapport transmis par l'utilisateur depuis l'espace INJS-LMD**, distinct de ce bac à sable SYGET. Les résultats, les fichiers et les garanties d'isolation décrits ci-dessous n'ont **pas été reproduits ni revus ici**. Le code public INJS que nous avons pu examiner reste celui du commit [`93e439ecc1611bdd9a1351b992b5794ffc67bdd7`](https://github.com/JCKOUASSI/backend-injs2026/tree/93e439ecc1611bdd9a1351b992b5794ffc67bdd7), qui n'établit pas la version déployée.

Le dernier rapport situe le travail sur `arena/8b6a41c1-backend-injs2026`. Il précise que le **HEAD est toujours `93e439ecc1611bdd9a1351b992b5794ffc67bdd7`** : les essais précédents portaient sur un arbre de travail modifié et non commité, sans commit distinct testé ni référence publiée. Le test Présences est modifié ; le parseur, ses tests et les quatre fixtures initiales sont non suivis. Une consultation GitHub depuis SYGET avait répondu `404` pour cette branche et pour le nouveau parseur sur `main`.

Selon ce rapport, un patch local expurgé `syget-offline-review.patch` a été créé ; `git diff --check` et `git apply --check --cached` réussissent. Il n'est **pas présent dans cet espace SYGET** : le fait qu'il soit ouvert dans l'autre espace ne le transfère pas ici, et nous n'en avons ni revu ni appliqué le contenu. Pour une revue indépendante, l'utilisateur peut joindre ici ce patch expurgé, ou fournir un commit et une référence INJS accessibles. Ne transmettre ni secret ni donnée personnelle.

## Dernière étape : arrêt sur HTTP 403

L'espace INJS rapporte que les quatre fixtures initiales ont les empreintes attendues, que leurs chemins sont confinés au dépôt et que les cinq cibles du cycle sont absentes. La récupération par `gh` a échoué avec **HTTP 403 « Resource not accessible by integration »**. Elle n'a pas été répétée : aucune nouvelle fixture n'a été copiée, aucun test de cycle n'a été ajouté et **aucun test n'a été exécuté pendant cette étape**. Ce 403 peut résulter des droits de l'intégration ; l'accès `gh` de l'espace INJS doit être vérifié, sans partager de jeton. L'accès GitHub depuis SYGET ne démontre pas les droits de l'autre espace.

Le rapport indique que l'egress est limité par la politique de la plateforme à des hôtes autorisés excluant la production, et précise que `seccomp` est désactivé et qu'une route par défaut existe. Il s'agit d'une garantie rapportée de cet espace, pas d'une vérification indépendante ni d'une preuve d'isolation d'une cible E2E. Le [transfert des seuls vecteurs fictifs par la conversation](CONSIGNE_TRANSFERT_HORS_LIGNE.md) évite une nouvelle requête GitHub ; il ne remplace pas les contrôles d'isolement avant l'exécution de tests.

## Deux exécutions distinctes

| Exécution | Résultat rapporté | Portée |
| --- | --- | --- |
| Baseline précédente | **105 tests Django INJS réussis, 0 échec, 0 ignoré**, sur SQLite en mémoire au commit `93e439e`. | Dans ce premier rapport, le retard couvert était un statut saisi manuellement, pas le calcul automatique. |
| Nouveau passage Django | **106 réussis, 0 échec, 0 ignoré**, sur SQLite en mémoire. | Il inclut maintenant des tests rapportés du seuil automatique du retard et d'une clôture directement répétée. |
| Nouveau `unittest` pur | **16 tests réussis**, en processus Python séparé. | Contrat signé et simulations en mémoire, sans récepteur connecté établi. |

Les deux passages Django sont des exécutions successives, **pas 211 scénarios indépendants**. Pour le dernier, le détail rapporté est : `presences.test_seances_edt` **32**, `presences.test_seances_edt_mobile` **29**, `edts.tests.test_interop_presences` **14**, `edts.tests.test_qr_v2_phase4` **31**. Ces 31 comprennent 16 cas QR-v2 et 15 cas de phase 3 importés puis également découverts par Django : ne pas les présenter comme 31 scénarios nécessairement distincts.

**Codes de sortie :** les deux processus de test du dernier passage auraient chacun retourné `0`, mais l'outil aurait affiché un statut `1` pour leurs commandes Bash englobantes. Cette divergence n'est pas résolue ici : ne pas affirmer que le statut global de ces commandes était `0`. Rapporter séparément les deux niveaux lors d'une prochaine exécution.

## Ce que le nouveau rapport indique

- Un parseur Python pur `backend/edts/moteur/contrat_syget_pur.py`, ses tests `backend/edts/tests/test_contrat_syget_pur.py` et les quatre fixtures initiales sous `backend/edts/tests/fixtures/syget/` ont été ajoutés. Les tests `backend/presences/test_seances_edt.py` ont été modifiés. Selon le rapport, aucun modèle, migration, endpoint, garde QR ou code du module Présences QR n'a été modifié. Le parseur ajouté est du code INJS, mais son branchement réel et son contenu ne sont pas vérifiés depuis SYGET.
- Le parseur est rapporté comme utilisant la bibliothèque standard et des noms d'en-têtes insensibles à la casse. Les tests couvriraient la signature HMAC des octets exacts des trois vecteurs initiaux, les deux groupes et la modification d'horaire ; ils rejetteraient notamment une altération, des signatures ou en-têtes contradictoires, UUID/version/type invalides, JSON malformé, clés dupliquées et nombres non finis.
- Le rejeu identique, un conflit d'octets pour une même clé et l'arrivée de v2 avant v1 auraient été **simulés en mémoire**. Cette simulation ne démontre pas une boîte de réception durable, un ordre entre processus ou une garantie de concurrence. Une signature valide n'atteste ni les personnes ni leurs appartenances.
- Un scan via l'API INJS locale et une horloge contrôlée donnerait `PRESENT` exactement à début + tolérance, puis `RETARD` **une microseconde plus tard**. Ce résultat rapporté concerne le calcul automatique du chemin testé ; il ne constitue pas un test inter-systèmes.
- Un appel direct répété de clôture sur les mêmes données fictives ne créerait ni absences supplémentaires ni nouvel événement de clôture. Il ne teste ni le lancement du worker planifié ni la propagation des absences individuelles vers SYGET.

Le rapport indique une base SQLite en mémoire, le refus des ouvertures SQLite disque et d'`ATTACH`, un environnement hérité et `load_dotenv` neutralisés, médias et journaux temporaires, cache et courriels isolés, ainsi qu'un filtrage réseau de la sandbox couvrant le code natif. Selon ce rapport, la base et les médias de démonstration n'ont pas été utilisés et aucun serveur, worker ou conteneur n'a été démarré ou arrêté. Ces conditions ne prouvent pas l'isolation d'un futur pont ni d'une autre machine. Le lanceur Python seul n'est pas un bac à sable système.

## Restent non établis

Aucun récepteur SYGET opérationnel dans INJS, attestation des `Participant`, mapping multi-groupes, stockage durable des événements, concurrence PostgreSQL, déclenchement planifié, transmission nominative des absences, client Flutter, navigateur Vite ou E2E entre les applications n'est validé par ces rapports. Les occurrences datées restent bloquées dans le chemin QR du code public inspecté ; ne pas contourner les gardes existantes. L'identité du VPS, sa version effective, sa base et l'existence d'une préproduction restent à inventorier en lecture seule.

Les [vecteurs du cycle SYGET](CONTRAT_RACCORDEMENT_SEANCES_INJS.md#1-octets-et-champs-réellement-produits-par-syget) ajoutent des cas hors ligne de dépublication, republication, annulation et reprogrammation ; ils ne sont pas inclus dans les 16 tests INJS rapportés. Une [consigne de vérification complémentaire](CONSIGNE_CYCLE_ESPACE_INJS.md) permet de poursuivre sans ouvrir de connexion.
