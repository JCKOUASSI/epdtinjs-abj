# Relecture technique des modifications locales — PR #2

## Nature et périmètre

Cette relecture a été effectuée par le même agent que les modifications : **elle n'est pas indépendante et ne constitue pas une approbation GitHub**. Elle porte sur le lot local de sécurisation interop, ses tests, la configuration et les pièces documentaires ajoutées depuis `5c6ec93b055f2e9d60f423486178daa1d445a81f`. Elle ne prétend pas auditer l'intégralité des changements plus anciens de la PR ni le code ou les instances INJS.

## Points examinés et suites

| Point | Constat et décision |
| --- | --- |
| Publication de groupe et individuelle | Un nouvel essai PostgreSQL a reproduit un interblocage entre verrou de groupe et verrou de séance. Les séances sélectionnées sont préverrouillées par identifiant après les registres. Le scénario repasse et vérifie l'unicité du registre et de l'événement pour la séance commune. Cela ne démontre pas l'absence générale d'interblocage. |
| Tests de concurrence en CI | Le job SQLite ignore les 19 cas PostgreSQL. Un job distinct crée un cluster neuf et privé, TCP désactivé, puis lance la suite PostgreSQL et tente l'arrêt/nettoyage ; il ne vise aucun serveur existant. La vérification GitHub porte sur le résultat effectif du job et non sur sa seule définition. |
| Documents et preuves | Les liens directs vers des fichiers uniquement locaux ont été remplacés par des références à un colis historique disponible dans la PR. Les documents du colis reflètent l'état de sa préparation ; les variantes et journaux sont des pièces à lire, pas à exécuter automatiquement. Le répertoire complet de travail et les copies volumineuses restent locaux. |
| Configuration et identités | SQLite/pytest/`manage.py test` usuels sont refusés avec `DJANGO_PRODUCTION=1`. Des aliases d'identifiants externes contradictoires sont refusés et les collisions exactes détectées sont masquées ; il reste des limites de concurrence et de normalisation. Ces règles ne constituent pas une attestation QR. |
| Outbox et régénération | Tests ciblés des mises à jour atomiques, callbacks, registres, rollback et ordres concurrents connus. Les doubles envois restent possibles ; l'ordre, les reprises et l'unicité globale des clés ne sont pas garantis. Le rapprochement des séances régénérées par rang reste heuristique. |

Les résultats détaillés, y compris l'échec initial reproduit et les conditions de test, figurent dans [Vérifications locales PostgreSQL](VERIFICATIONS_LOCALES_POSTGRESQL.md). Les suites locales finales exécutées sur les modifications applicatives donnaient **661 réussis, 19 ignorés, 81,84 %** sur SQLite et **680 réussis** sur PostgreSQL 16.2 jetable (deux avertissements par passage). Ce sont des passages distincts sur données fictives, pas un E2E.

## Points à soumettre à un relecteur distinct

1. Examiner en particulier l'ordre et la portée des verrous autour de `publier_planning_groupe`, des premières publications et de la régénération ; les séances ajoutées après la sélection, les écritures directes et de nombreux entrelacements ne sont pas couverts.
2. Valider la politique d'identités, de snapshots et de réconciliation des séances ; `seance_syget_id` peut changer sans nouvel événement après une régénération identique.
3. Revoir avant activation la politique de livraison, d'ordre, de déduplication, de reprise et les responsabilités des consommateurs push/pull.
4. Pour le lanceur V2, utiliser le [mandat distinct](DOSSIER_RELECTURE_INDEPENDANTE_ORACLE_SUPERVISION.md) et sa fiche vierge : l'avis local est défavorable, son exécution de suite reste bloquée et l'oracle ne prouve ni confinement ni exécution de tests.
5. Identifier l'environnement et le récepteur INJS réels, traiter les gardes QR sans les contourner et exécuter un cycle E2E isolé avant toute qualification opérationnelle.

**Statut de la revue indépendante : en attente.** Aucun avis, accord d'exploitation, E2E inter-systèmes ou déploiement de production n'est revendiqué par ce document.
