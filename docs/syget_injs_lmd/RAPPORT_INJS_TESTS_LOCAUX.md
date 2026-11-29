# Tests INJS locaux et parseur hors ligne : résultats relayés

## Niveau de preuve

Ce document consigne un **rapport transmis par l'utilisateur depuis l'espace INJS-LMD**, distinct de ce bac à sable SYGET. Les résultats, les fichiers et les garanties d'isolation décrits ci-dessous n'ont **pas été reproduits ni revus ici**. Le code public INJS que nous avons pu examiner reste celui du commit [`93e439ecc1611bdd9a1351b992b5794ffc67bdd7`](https://github.com/JCKOUASSI/backend-injs2026/tree/93e439ecc1611bdd9a1351b992b5794ffc67bdd7), qui n'établit pas la version déployée.

Le dernier rapport situe le travail sur `arena/8b6a41c1-backend-injs2026`. Il précise que le **HEAD est toujours `93e439ecc1611bdd9a1351b992b5794ffc67bdd7`** : les essais précédents portaient sur un arbre de travail modifié et non commité, sans commit distinct testé ni référence publiée. Le test Présences est modifié ; le parseur, ses tests et les quatre fixtures initiales sont non suivis. Une consultation GitHub depuis SYGET avait répondu `404` pour cette branche et pour le nouveau parseur sur `main`.

Selon les rapports, un patch local expurgé `syget-offline-review.patch` a été créé ; `git diff --check` et `git apply --check --cached` avaient réussi. Après l'étape de cycle, ce patch serait resté inchangé, avec le SHA-256 **rapporté** `a8dc86224cef903d7c7b59a9c2e610ebd31d542d060aaf41767d48bffaf023b1`. Il n'est **pas présent dans cet espace SYGET** : le fait qu'il soit présenté dans l'autre espace ne le transfère pas ici, et nous n'en avons ni vérifié l'empreinte ni revu ou appliqué le contenu. Comme il date d'avant les tests de cycle, il ne contient pas les cinq nouveaux tests. Pour revoir le parseur et les 21 tests, joindre ici ce patch expurgé **et** `backend/edts/tests/test_contrat_syget_pur.py` dans son état effectivement testé, ou fournir une référence INJS accessible correspondant à cet arbre. Les cinq nouvelles fixtures existent déjà côté SYGET avec leurs empreintes connues. Ne transmettre ni secret ni donnée personnelle.

## Transfert hors ligne après l'arrêt HTTP 403

L'espace INJS rapporte d'abord que la récupération par `gh` a échoué avec **HTTP 403 « Resource not accessible by integration »**. Elle n'a pas été répétée et aucun test n'avait été exécuté **pendant cette étape de blocage**. Ce 403 peut résulter des droits de l'intégration ; l'accès `gh` de l'espace INJS doit être vérifié, sans partager de jeton. L'accès GitHub depuis SYGET ne démontre pas les droits de l'autre espace.

Un rapport ultérieur indique que le [paquet fictif transmis par la conversation](CONSIGNE_TRANSFERT_HORS_LIGNE.md) a été décodé sans réseau, que les cinq empreintes de contenu et quatre signatures HMAC ont été vérifiées, et que les cinq nouvelles fixtures ont été créées en mode exclusif `xb` sans écraser les quatre initiales. Les nouveaux fichiers et le test pur modifié n'ont pas été revus ici. **Seul le `unittest` pur a été relancé**, avec 21 tests réussis, 0 échec et 0 ignoré ; le processus et sa commande englobante auraient tous deux retourné `0`. Aucun Django, test de production ou E2E n'a été exécuté durant cette dernière étape.

Le rapport indique que l'egress est limité par la politique de la plateforme à des hôtes autorisés excluant la production, et précise que `seccomp` est désactivé et qu'une route par défaut existe. Il s'agit d'une garantie rapportée de cet espace, pas d'une vérification indépendante ni d'une preuve d'isolation d'une cible E2E. Le [transfert des seuls vecteurs fictifs par la conversation](CONSIGNE_TRANSFERT_HORS_LIGNE.md) évite une nouvelle requête GitHub ; il ne remplace pas les contrôles d'isolement avant l'exécution de tests.

## Exécutions successives distinctes

| Exécution | Résultat rapporté | Portée |
| --- | --- | --- |
| Baseline précédente | **105 tests Django INJS réussis, 0 échec, 0 ignoré**, sur SQLite en mémoire au commit `93e439e`. | Dans ce premier rapport, le retard couvert était un statut saisi manuellement, pas le calcul automatique. |
| Passage Django suivant | **106 réussis, 0 échec, 0 ignoré**, sur SQLite en mémoire. | Il inclut des tests rapportés du seuil automatique du retard et d'une clôture directement répétée. |
| Premier `unittest` pur | **16 tests réussis**, en processus séparé. | Contrat signé et simulations en mémoire sur les vecteurs initiaux. |
| Dernier `unittest` pur | **21 réussis, 0 échec, 0 ignoré**, processus `0`, commande englobante `0`. | Les 16 précédents plus cinq tests rapportés sur le cycle alternatif ; pas de nouveau passage Django. |

Les deux passages Django sont des exécutions successives, **pas 211 scénarios indépendants**. Les 16 puis 21 tests purs sont aussi deux passages successifs, pas 37 tests indépendants. Le dernier passage Django se détaille en `presences.test_seances_edt` **32**, `presences.test_seances_edt_mobile` **29**, `edts.tests.test_interop_presences` **14**, `edts.tests.test_qr_v2_phase4` **31**. Ces 31 comprennent 16 cas QR-v2 et 15 cas de phase 3 importés puis également découverts par Django : ne pas les présenter comme 31 scénarios nécessairement distincts.

**Codes de sortie :** au passage précédent, les deux processus auraient retourné `0`, mais l'outil aurait affiché `1` pour leurs commandes Bash englobantes. Cette divergence historique n'est pas résolue ici. Dans le dernier passage pur uniquement, le processus et la commande englobante sont rapportés à `0` ; cela ne modifie pas rétroactivement les statuts précédents.

## Ce que le nouveau rapport indique

- Un parseur Python pur `backend/edts/moteur/contrat_syget_pur.py`, ses tests `backend/edts/tests/test_contrat_syget_pur.py` et les quatre fixtures initiales sous `backend/edts/tests/fixtures/syget/` ont été ajoutés. Les tests `backend/presences/test_seances_edt.py` ont été modifiés. Selon le rapport, aucun modèle, migration, endpoint, garde QR ou code du module Présences QR n'a été modifié. Le parseur ajouté est du code INJS, mais son branchement réel et son contenu ne sont pas vérifiés depuis SYGET.
- Le parseur est rapporté comme utilisant la bibliothèque standard et des noms d'en-têtes insensibles à la casse. Les tests couvriraient la signature HMAC des octets exacts des trois vecteurs initiaux, les deux groupes et la modification d'horaire ; ils rejetteraient notamment une altération, des signatures ou en-têtes contradictoires, UUID/version/type invalides, JSON malformé, clés dupliquées et nombres non finis.
- Le rejeu identique, un conflit d'octets pour une même clé et l'arrivée de v2 avant v1 auraient été **simulés en mémoire**. Les cinq nouveaux tests rapportés couvrent dépublication, republication, annulation et reprogrammation, valeurs nulles ou vides, histoires alternatives, conflit de version avec clés différentes et attente de l'origine annulée. Ces simulations ne démontrent pas une boîte de réception durable, un ordre entre processus ou une garantie de concurrence. Une signature valide n'atteste ni les personnes ni leurs appartenances.
- Un scan via l'API INJS locale et une horloge contrôlée donnerait `PRESENT` exactement à début + tolérance, puis `RETARD` **une microseconde plus tard**. Ce résultat rapporté concerne le calcul automatique du chemin testé ; il ne constitue pas un test inter-systèmes.
- Un appel direct répété de clôture sur les mêmes données fictives ne créerait ni absences supplémentaires ni nouvel événement de clôture. Il ne teste ni le lancement du worker planifié ni la propagation des absences individuelles vers SYGET.

Le rapport indique une base SQLite en mémoire, le refus des ouvertures SQLite disque et d'`ATTACH`, un environnement hérité et `load_dotenv` neutralisés, médias et journaux temporaires, cache et courriels isolés, ainsi qu'un filtrage réseau de la sandbox couvrant le code natif. Selon ce rapport, la base et les médias de démonstration n'ont pas été utilisés et aucun serveur, worker ou conteneur n'a été démarré ou arrêté. Ces conditions ne prouvent pas l'isolation d'un futur pont ni d'une autre machine. Le lanceur Python seul n'est pas un bac à sable système.

## Restent non établis

Aucun récepteur SYGET opérationnel dans INJS, attestation des `Participant`, mapping multi-groupes, stockage durable des événements, concurrence PostgreSQL, déclenchement planifié, transmission nominative des absences, client Flutter, navigateur Vite ou E2E entre les applications n'est validé par ces rapports. Les occurrences datées restent bloquées dans le chemin QR du code public inspecté ; ne pas contourner les gardes existantes. L'identité du VPS, sa version effective, sa base et l'existence d'une préproduction restent à inventorier en lecture seule.

Les [vecteurs du cycle SYGET](CONTRAT_RACCORDEMENT_SEANCES_INJS.md#1-octets-et-champs-réellement-produits-par-syget), absents du premier passage de 16 tests, sont désormais inclus dans les **21 tests purs rapportés**. Aucun de ces résultats ne prouve une connexion. La prochaine étape est d'obtenir le patch et le fichier de test actuel pour revue indépendante, sans refaire le transfert déjà rapporté ni accéder à la production.
