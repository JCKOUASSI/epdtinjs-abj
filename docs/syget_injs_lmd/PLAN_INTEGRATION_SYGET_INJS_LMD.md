# Quand SYGET sera-t-il raccordé à INJS-LMD ?

> **Réponse courte : aucune date ne peut être engagée aujourd'hui.** Le raccordement n'est
> pas une tâche de développement restante : c'est une **suite de décisions et d'accès qui
> dépendent d'INJS-LMD et de l'exploitation**. Le code est un socle local ; trois conditions
> sur sept (C3, C6, C7) ne peuvent être levées que par INJS, et deux autres (C2, C4)
> attendent un relecteur et une approbation d'architecture. Ce document décrit la séquence,
> les décideurs et ce qui peut avancer sans attendre personne. Il ne fixe pas de calendrier
> et n'autorise aucune mise en service.

## 1. Clarifier ce que « implémenter SYGET dans INJS-LMD » recouvre

Trois choses distinctes sont souvent confondues. Elles n'ont ni les mêmes prérequis ni les
mêmes décideurs.

| # | Objet | Ce que cela veut dire | Prérequis bloquants | Décideur |
|---|---|---|---|---|
| **A** | **Fusion de la PR #2** | Le socle local entre dans la branche principale de ce dépôt | Revue indépendante (condition C2), autorisation explicite | responsable du projet |
| **B** | **SYGET référence des emplois du temps** | Les séances produites par SYGET alimentent Présences QR au lieu de GET INJS APP ([ADR-005](DECISIONS_ARCHITECTURALES.md#adr-005--syget-maître-des-emplois-du-temps-présences-qr-conservé-dans-injs-lmd)) | C2, C3 (récepteur réel + attestation des identités), C4 (reprise Outbox), C6 (environnement isolé), C7 (E2E) | INJS-LMD + exploitation |
| **C** | **Bascule en production** | Les utilisateurs réels travaillent sur le raccordement | A + B + C5 (sauvegarde, fenêtre, inventaire réels) + autorisation écrite | direction INJS + exploitation |

**Fusionner la PR #2 ne raccorde rien.** C'est un point de départ de revue, pas une mise en
service : le dossier de mise en service interdit explicitement de raccorder un service INJS
réel, même en lecture, et d'appliquer les migrations sur une base partagée tant que les
conditions ne sont pas levées.

La question « synchrone avec l'ensemble des fonctionnalités INJS-LMD » est traitée
fonction par fonction dans la
[matrice de synchronisation fonctionnelle](MATRICE_SYNCHRONISATION_FONCTIONNELLE.md) :
elle indique, pour chaque domaine (référentiels, inscriptions, groupes, enseignants,
salles, emploi du temps, publication, pointage, absences, notes), ce que SYGET expose
réellement, ce qu'il ne porte pas, et qui doit trancher.

## 2. La séquence réelle (chemin critique)

Chaque étape a une **condition d'entrée**, une **preuve de sortie** et un **décideur**. On
n'avance pas à la date, on avance quand la preuve existe.

| Étape | Entrée | Travail | Preuve de sortie | Décideur |
|---|---|---|---|---|
| **J1 — Revue** | PR #2 hors brouillon sur autorisation | Relecture indépendante des périmètres, de la sécurité et de la concurrence ([kit de revue](KIT_REVUE_INDEPENDANTE_PERIMETRES.md)) | Avis écrit, dix propriétés vérifiées, risques résiduels acceptés ou corrigés | relecteur désigné |
| **J2 — Accords** | J1 favorable | Confirmation des arbitrages terminologiques (C1), approbation du protocole de reprise Outbox (C4), convention de fuseau horaire, contrat de séances versionné | Décisions écrites signées par INJS, architecture et exploitation | INJS + architecture |
| **J3 — Répétition technique** | J2 | Environnement non productif isolé, base peuplée de données synthétiques, inventaire et sauvegarde réels, migration et retour arrière répétés | Journal de migration, `migrate --check` à 0, retour arrière rejoué, sauvegarde restaurée | exploitation SYGET |
| **J4 — E2E isolé** | J3 + C3 | Publication d'une séance, pointage QR, callback, clôture, annulation et reprogrammation, panne et reprise, deux fuseaux | Parcours §6 du [dossier de mise en service](DOSSIER_MISE_EN_SERVICE.md) exécuté et contresigné par les deux parties | binôme SYGET / INJS |
| **J5 — Bascule** | J4 + C5 | Gel des écritures, migration, contrôles, surveillance d'une journée, retour arrière prêt | Compte rendu de bascule, courbe de surveillance, décision de généralisation | direction INJS |

**Aucune de ces étapes ne peut être datée honnêtement aujourd'hui** : J1 attend une
personne, J3 attend un environnement, J4 attend un récepteur qui n'existe pas encore
(condition C3). Les durées de développement du récepteur QR et de l'attestation des
identités `Participant` sont **hors du périmètre de ce dépôt** et ne sont donc pas
estimables ici.

## 3. Ce qui bloque, nommément

| Blocage | Nature | Pourquoi cela arrête la séquence |
|---|---|---|
| **C3 — récepteur Présences QR et attestation `Participant`** | inexistant côté INJS | sans récepteur, J4 ne peut pas exister ; sans attestation des identités, le chemin QR inspecté refuse la publication |
| **C4 — reprise Outbox (R-10)** | protocole non approuvé | une livraison interrompue peut produire un état divergent ; la spécification v1 est soumise, pas acceptée |
| **C6 — environnement isolé** | non identifié | l'URL communiquée est la production ; on ne teste pas un raccordement sur la production |
| **C7 — E2E** | dépend de C3 et C6 | c'est la preuve qui autorise la bascule |
| **C2 — revue indépendante** | non réalisée | personne n'a encore contredit ni validé les dix propriétés du kit |
| **Contrat de séances** | non accepté | SYGET expose `etudiants_attendus`, les API INJS inspectées parlent `etudiants` : rien ne prouve qu'il s'agit des deux extrémités du même échange |
| **Garde d'identités** | non tranchée | identifiants observés jusqu'à 50 caractères, refusés au-delà de 30/64 sans troncature : c'est un arbitrage métier, pas un correctif |

## 4. Ce qui peut avancer immédiatement, sans INJS

1. **Confirmer C1** (trois arbitrages terminologiques) avec l'INJS/CPFAE — aucun code.
2. **Faire relire** (C2) : le kit est prêt, il ne manque qu'un relecteur.
3. **Faire approuver le protocole de reprise Outbox** (C4) : la spécification v1 est écrite, et la [note d'arbitrage](NOTE_ARBITRAGE_REPRISE_OUTBOX.md) tient en une réunion (options, coûts, recommandation, grille de décision à remplir).
4. **Préparer l'exploitation** (C5) : inventaire en lecture seule, sauvegarde, fenêtre,
   répétition du retour arrière sur une copie.
5. **Réduire le risque de régression** : compléter les tests des modules sensibles et
   garder les suites vertes (aujourd'hui 2 088 tests SQLite, couverture 87,92 %, PostgreSQL jetable complet).
6. **Trancher la répartition temporelle** (décision C2 du 1er décembre) : défauts des trois
   modes, écran éventuel par module, export du rapport de prévisualisation.

> **Attention de vocabulaire.** Deux « C2 » coexistent : la **condition C2** du dossier de
> mise en service désigne la **revue indépendante**, tandis que la **décision C2** du
> 1er décembre désigne la **répartition temporelle des enseignements**. Les documents les
> nomment désormais explicitement.

## 5. Ce qu'une fusion autoriserait — et n'autoriserait pas

**Autoriserait :** une base de code revue, des migrations additives répétées, un socle
d'interopérabilité documenté, des tests qui décrivent les limites connues.

**N'autoriserait pas :** raccorder un service réel, publier des séances vers Présences QR,
appliquer les migrations sur une base partagée, diffuser des exports à des tiers, lever
R-10, ni considérer C3 ou C6 comme réglées.

## 6. Points de décision à porter à l'ordre du jour INJS

1. **Qui relit** (C2) et sous quel délai ? Sans nom, J1 n'existe pas.
2. **Qui développe le récepteur QR** et l'attestation `Participant` (C3), avec quelle cible ?
3. **Quel environnement non productif** est désigné (C6), avec quelles données synthétiques ?
4. **Quel protocole de reprise** est approuvé (C4) : la spécification v1, une variante, ou rien ?
5. **Quelle convention de fuseau** entre `Europe/Paris` (SYGET) et `Africa/Abidjan` (INJS) ?
6. **Quel contrat de séances** fait foi : `etudiants_attendus` ou `etudiants` ?
7. **Quelle politique d'identités** au-delà de 30/64 caractères : refus, allongement, ou mapping ?

Tant que ces sept points sont ouverts, la réponse à « quand ? » reste : **après J1 à J4, et
seulement sur autorisation écrite**. Une date annoncée avant ces réponses serait un
engagement que le dépôt ne peut pas tenir.
