# Relecture technique des modifications locales — PR #2

## Nature et périmètre

Cette relecture a été effectuée par le même agent que les modifications : **elle n'est pas indépendante et ne constitue pas une approbation GitHub**. Elle porte sur le lot local de sécurisation interop, ses tests, la configuration et les pièces documentaires ajoutées depuis `5c6ec93b055f2e9d60f423486178daa1d445a81f`. Elle ne prétend pas auditer l'intégralité des changements plus anciens de la PR ni le code ou les instances INJS.

## Points examinés et suites

| Point | Constat et décision |
| --- | --- |
| Publication de groupe et individuelle | Un nouvel essai PostgreSQL a reproduit un interblocage entre verrou de groupe et verrou de séance. Les séances sélectionnées sont préverrouillées par identifiant après les registres. Le scénario repasse et vérifie l'unicité du registre et de l'événement pour la séance commune. Cela ne démontre pas l'absence générale d'interblocage. |
| Tests de concurrence en CI | Le job SQLite ignore les 60 cas PostgreSQL. Un job distinct crée un cluster neuf et privé, TCP désactivé, puis lance la suite PostgreSQL et tente l'arrêt/nettoyage ; il ne vise aucun serveur existant. La vérification GitHub porte sur le résultat effectif du job et non sur sa seule définition. |
| Documents et preuves | Les liens directs vers des fichiers uniquement locaux ont été remplacés par des références à un colis historique disponible dans la PR. Les documents du colis reflètent l'état de sa préparation ; les variantes et journaux sont des pièces à lire, pas à exécuter automatiquement. Le répertoire complet de travail et les copies volumineuses restent locaux. |
| Configuration et identités | SQLite/pytest/`manage.py test` usuels sont refusés avec `DJANGO_PRODUCTION=1`. Des aliases d'identifiants externes contradictoires sont refusés et les collisions exactes détectées sont masquées ; il reste des limites de concurrence et de normalisation. Ces règles ne constituent pas une attestation QR. |
| PATCH et administration des séances | La voie PATCH et l'admin permettaient de modifier une séance protégée sans événement. Le PATCH utilise maintenant le service de cycle de vie ; l'admin des séances refuse les écritures dès qu'un registre existe. Des essais locaux et de concurrence ciblés couvrent ces chemins, pas les écritures directes en général. |
| Suppressions et historique | Les cascades destructives groupe/formation, les suppressions directes de séance et les `SET_NULL` silencieux de salle/enseignant ont été reproduits puis protégés localement. `PROTECT` ORM et signaux conservent les registres et certains snapshots ; l'admin historique est en lecture seule. Les cas de première publication et de mutualisation ont été exercés sur PostgreSQL, pas tous les entrelacements. La politique prudente interdit aussi les suppressions associées à un brouillon enregistré. |
| Affectation d'enseignant RUP | La mise à jour directe a été remplacée par une opération transactionnelle avec gardes, snapshot et événement. Un interblocage RUP/suppression d'enseignant a été reproduit puis corrigé pour le scénario et ses deux ordres testés. La sérialisation générale n'est pas établie. |
| Commandes de resynchronisation | Les deux commandes écrivaient sans garde ni événement. Elles vérifient maintenant tout le lot et notifient les modifications publiées en transaction ; les courses testées avec première publication et clôture passent. Le verrouillage d'un lot potentiellement large et les mutations de référentiels restent à examiner. |
| Référentiels dynamiques — **bloquant** | Après clôture, changer le géofencing ou la qualification LMD peut modifier le payload courant sans nouvelle version ni événement : deux `xfail` stricts le reproduisent. Un changement de membre après pointage modifie aussi les attendus courants sans nouvel événement ; son contrat reste à arbitrer. |
| Outbox et régénération | Tests ciblés des mises à jour atomiques, callbacks, registres, rollback et ordres concurrents connus. Les doubles envois restent possibles ; l'ordre, les reprises et l'unicité globale des clés ne sont pas garantis. Le rapprochement des séances régénérées par rang reste heuristique. |

Les résultats détaillés, y compris les défauts reproduits et les conditions de test, figurent dans [Vérifications locales PostgreSQL](VERIFICATIONS_LOCALES_POSTGRESQL.md). Les derniers passages donnent **782 réussis, 60 ignorés, 2 échecs attendus, 82,36 %** sur SQLite et **842 réussis, 2 échecs attendus** sur PostgreSQL 16.2 jetable (deux avertissements par passage). Les échecs attendus signalent les divergences de référentiels dynamiques après clôture. Ce sont des passages distincts sur données fictives, pas un E2E.

## Points à soumettre à un relecteur distinct

1. Examiner en particulier l'ordre et la portée des verrous autour de `publier_planning_groupe`, des premières publications et de la régénération ; les séances ajoutées après la sélection, les écritures directes et de nombreux entrelacements ne sont pas couverts.
2. Valider la politique d'identités, de snapshots et de réconciliation des séances ; `seance_syget_id` peut changer sans nouvel événement après une régénération identique.
3. Revoir avant activation la politique de livraison, d'ordre, de déduplication, de reprise et les responsabilités des consommateurs push/pull.
4. Pour le lanceur V2, utiliser le [mandat distinct](DOSSIER_RELECTURE_INDEPENDANTE_ORACLE_SUPERVISION.md) et sa fiche vierge : l'avis local est défavorable, son exécution de suite reste bloquée et l'oracle ne prouve ni confinement ni exécution de tests.
5. Revoir la politique locale de conservation des parents, références et brouillons, les ordres de verrous et l'atomicité RUP/resynchronisation ; arbitrer et corriger les deux `xfail` sur les référentiels dynamiques et les changements d'attendus. Les administrations de profils, imports et écritures ORM ou SQL directes ne sont pas globalement protégés. Maintenir le blocage d'activation jusqu'au traitement et à la revue.
6. Identifier l'environnement et le récepteur INJS réels, traiter les gardes QR sans les contourner et exécuter un cycle E2E isolé avant toute qualification opérationnelle.

**Statut de la revue indépendante : en attente.** Aucun avis, accord d'exploitation, E2E inter-systèmes ou déploiement de production n'est revendiqué par ce document.
