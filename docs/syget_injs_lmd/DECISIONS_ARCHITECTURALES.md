# DÉCISIONS ARCHITECTURALES (ADR — SYGET-INJS LMD)

## ADR-001 : Préservation intégrale du cœur SYGET et extension par application dédiée `apps.injs_lmd`
- **Contexte :** SYGET est déjà opérationnel, testé (336 tests, 78 % de couverture) et validé par ses 6 menus métier.
- **Décision :** Aucune réécriture ni suppression de modèle existant. Toutes les capacités LMD, le registre de publication UUID et l'Outbox Présences QR sont logés dans une nouvelle application Django découplée `apps.injs_lmd` reliée aux modèles SYGET par clés étrangères/OneToOne optionnelles et signaux/services explicites.
- **Conséquence :** 100 % de rétrocompatibilité pour les formations continues / hors-LMD et fonctionnement autonome garanti sans dépendance bloquante envers le serveur `INJS-LMD`.

## ADR-002 : Conservation des calendriers SYGET comme calendriers de référence
- **Contexte :** Règle institutionnelle §8 du Prompt Maître.
- **Décision :** `FormationPeriode`, `RythmeMensuel`, `ConfigGroupe`, `JourCours`, `JourFerie` et `PeriodeDisponibiliteSite` demeurent les seules structures pilotant les dates de génération. Un `Semestre` LMD (`S1`..`S10`) se mappe sur une `FormationPeriode` sans jamais forcer ni remplacer ses dates validées.

## ADR-003 : Granularité `ECUE → Module SYGET` avec regroupement `UE` parent
- **Contexte :** Dans INJS-LMD, une `UE` contient 1 à $N$ `ECUE` (323 UE pour 397 ECUE), et les volumes CM/TD/TP ainsi que les pointages LMD (`Pointage.ecue_lmd`) portent sur l'`ECUE`.
- **Décision :** Chaque `ECUE` correspond à un `referentiels.Module` planifiable dans SYGET, rattaché à son `UE` parente dans l'adaptateur LMD. Pour les formations sans ECUE (cycles pro, formations à la carte), `Module` reste autonome.

## ADR-004 : Identité immuable `seance_uuid` et protection absolue des séances pointées
- **Contexte :** L'orchestrateur SYGET supprime et recrée les `Seance` d'un groupe lors d'une régénération, ce qui briserait les liens avec Présences QR.
- **Décision :** Toute `Seance` reçoit un registre `SeanceRegistre` porteur d'un `uuid` permanent et d'une clé logique de réconciliation. Lors d'une régénération :
  1. Les séances `DEJA_POINTEE`, `OUVERTE_EN_COURS` ou `CLOTUREE` sont **sanctuarisées** (conservées intactes et soustraites du volume horaire restant à planifier, leurs créneaux étant marqués occupés) ;
  2. Les séances non pointées retrouvent leur `seance_uuid` par réconciliation déterministe, incrémentent leur `version` si l'horaire/salle/formateur a changé, et émettent `SEANCE_MODIFIEE` (ou `SEANCE_ANNULEE` si supprimées).

## ADR-005 : SYGET maître des emplois du temps, Présences QR conservé dans INJS-LMD

- **Statut :** décision cible communiquée par le responsable du projet ; l'intégration opérationnelle n'est pas encore validée.
- **Décision :** SYGET remplace GET INJS APP comme module de référence pour la conception, la planification et la publication des emplois du temps d'INJS-LMD. Les séances publiées et leurs informations associées (enseignants, groupes, salles et étudiants concernés) doivent être transmises au module Présences QR conservé dans INJS-LMD. Présences QR conserve la génération des QR, les pointages, retards, absences, entrées/sorties et la clôture ; le retour d'état vers SYGET doit être défini.
- **Frontières à préciser :** l'échange n'arrête pas encore les sources de vérité des identités, inscriptions et appartenances aux groupes, ni les contrats, le transport ou les règles de synchronisation. Ces points doivent être convenus avec les responsables des systèmes.
- **Transition :** remplacer GET INJS APP comme outil de référence n'autorise pas à supprimer ses données, tables ou interfaces : certaines peuvent être encore nécessaires aux présences et à l'historique. Prévoir un plan de compatibilité et de migration avant toute bascule.
- **Tests :** l'URL publique communiquée correspond à la production et n'est pas une cible E2E. Identifier d'abord un aperçu local ou une préproduction déjà existante avec une base isolée et des données synthétiques ; ne créer aucun environnement supplémentaire sans besoin confirmé. Voir [Inventaire des environnements et parcours E2E](ENVIRONNEMENTS_ET_CIBLE_E2E.md).

## ADR-006 : Vocabulaire d'interface « Niveau » et identifiants techniques `grade` conservés

- **Statut :** décision de conception appliquée localement ; formulation et en-têtes d'export à confirmer par l'INJS avant diffusion. Aucune conversion de données n'est engagée.
- **Contexte :** la demande utilisateur est de parler de « Niveau »/« Niveaux » partout, alors que le modèle porte le champ historique `grade` (niveau administratif A3, A4, B3…), que les mêmes écrans côtoient les niveaux académiques INJS-LMD (L1–M2) et que des fichiers d'export sont déjà consommés en aval. Renommer les champs, modèles, URL ou permissions imposerait une migration de schéma, des redirections et la reprise des droits, sans bénéfice utilisateur.
- **Décision :**
  1. Les libellés affichés passent à **Niveau** / **Niveaux** (listes, fiches, formulaires, groupes, formations, messages, aide, administration).
  2. Les anciennes règles d'association du paramétrage s'affichent **« Niveau administratif … (historique) »**, les règles académiques **« Niveau … »** : la distinction reste visible (risque R-15).
  3. Les en-têtes d'export deviennent `Niveau`, `Niveau-Groupe` (Excel) et `NIVEAU` (PDF/DOCX) ; noms de fichiers et de feuilles inchangés.
  4. L'import Excel accepte `niveau`/`niveaux` comme alias de la colonne `grade`, qui reste valide.
  5. Champs, modèle `Grade`, URL `/parametrage/grades/…`, permissions, clés d'API, valeurs stockées et contrat OpenAPI sont **inchangés** ; les migrations générées ne touchent que `verbose_name`/`help_text`.
- **Conséquences :** aucun changement de schéma ni de données ; un consommateur qui lit les exports **par libellé d'en-tête** doit être prévenu (retour arrière possible par `git revert` des commits du lot) ; un consommateur qui lit par position n'est pas affecté ; la formulation « niveau administratif » lève l'ambiguïté avec les niveaux académiques sans renommer le référentiel INJS. Détail et procédure : [GUIDE_TERMINOLOGIE_UI.md](GUIDE_TERMINOLOGIE_UI.md) et [FICHE_RELECTURE_TERMINOLOGIE.md](FICHE_RELECTURE_TERMINOLOGIE.md).

## ADR-007 : Répartition temporelle des enseignements (décision C2)

- **Statut :** décision fonctionnelle transmise le 2026-12-01, implémentée localement ; bilan attendu avant fusion et déploiement.
- **Contexte :** l'orchestrateur parcourait les jours dans l'ordre chronologique à partir du début de la fenêtre du module et consommait le volume jusqu'à épuisement. Le volume horaire était respecté, mais un module de 24 h pouvait être planifié sur les trois premiers jours d'une fenêtre de six semaines.
- **Décision :**
  1. Le mode de répartition devient une **stratégie paramétrable** ; le mode `REGULIER` est le défaut et répartit les séances sur la fenêtre (une séance par semaine au plus, une par jour).
  2. Deux autres modes existent : `SEMI_INTENSIF` (plusieurs séances par semaine, plafonnées) et `INTENSIF` (regroupement autorisé), ce dernier n'étant **jamais** choisi automatiquement.
  3. Les plafonds (par jour, par semaine, intervalle minimal) et le mode sont des paramètres de configuration (`ParametreGeneral`/`ParametreFormation`), surchargeables par module (`FormationModule.mode_repartition`). Aucune valeur n'est présentée comme une règle officielle INJS.
  4. L'étalement reste une préférence : les contraintes dures (salles, enseignants, jours actifs, fériés, rythme, priorité entre formations, volume) restent prioritaires. Une répartition dégradée est mesurée, journalisée et signalée dans la prévisualisation.
- **Conséquences :** le parcours des dates part désormais des cibles de répartition ; les jours non utilisables restent parcourus en fin de liste, donc les compteurs et messages de diagnostic existants sont conservés. Un test existant a été mis à jour (deux séances sur trois semaines utiles occupent désormais la première et la dernière). Détail : [DECISION_C2_REPARTITION_TEMPORELLE.md](DECISION_C2_REPARTITION_TEMPORELLE.md).
