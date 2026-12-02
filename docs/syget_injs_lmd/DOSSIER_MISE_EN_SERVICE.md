# Dossier de mise en service — conditions, migration et retour arrière

> **Aucune mise en service n'est autorisée à ce stade.** Ce dossier ne valide rien : il
> rassemble les conditions à lever, la procédure de migration proposée et la répétition
> réellement exécutée le 25/11/2026 sur un cluster PostgreSQL jetable. Il ne remplace ni
> une sauvegarde réelle, ni une revue indépendante, ni un E2E inter-systèmes.

## 1. Objet

La PR #2 est un **socle local** : code, migrations, tests et documentation. Passer de ce
socle à un SYGET raccordé à INJS-LMD suppose de lever sept conditions. Ce dossier donne,
pour chacune, son état, la preuve existante, ce qui manque et qui décide — puis détaille
la seule de ces conditions qui peut être préparée dès maintenant sans dépendre d'INJS :
la migration et son retour arrière (**R-13 / R-18**).

## 2. Conditions de sortie

| # | Condition à lever | État au 25/11/2026 (local, sauf mention) | Preuve disponible | Ce qui manque | Décideur |
|---|---|---|---|---|---|
| **C1** | Lot terminologique accepté | **Implémenté et documenté localement ; acceptation INJS/CPFAE en attente** | [ADR-006](DECISIONS_ARCHITECTURALES.md), [fiche de relecture](FICHE_RELECTURE_TERMINOLOGIE.md) | Confirmation des trois arbitrages (en-têtes d'export, formulation des règles historiques, alias `niveau` à l'import) | INJS / CPFAE |
| **C2** | Revue indépendante (périmètres, sécurité, concurrence) — à ne pas confondre avec la *décision* C2 (répartition temporelle) | Non réalisée ; [kit de revue](KIT_REVUE_INDEPENDANTE_PERIMETRES.md) prêt | [RISQUES.md](RISQUES.md) R-17, kit de revue | Avis écrit d'un relecteur (dix propriétés, matrice à remplir) | relecteur désigné |
| **C3** | Récepteur Présences QR réel + attestation `Participant` | Inexistant | [état interop](ETAT_INTEROP_VERIFICATION.md), [contrat](CONTRAT_RACCORDEMENT_SEANCES_INJS.md) | Implémentation et garde d'identités côté INJS | INJS |
| **C4** | Reprise Outbox (R-10) | Prototype non adopté ; [spécification v1](SPECIFICATION_REPRISE_OUTBOX_V1.md) et [note d'arbitrage](NOTE_ARBITRAGE_REPRISE_OUTBOX.md) soumises à approbation | [PROPOSITION_REPRISE_OUTBOX.md](PROPOSITION_REPRISE_OUTBOX.md), spécification v1, note d'arbitrage | Approbation du protocole, identité des consommateurs, rétention | architecture + exploitation |
| **C5** | Migration et retour arrière (R-13 / R-18) | **Répétés sur base jetable** (§4-5) | Ce dossier | Inventaire et sauvegarde réels, fenêtre d'arrêt | exploitation SYGET |
| **C6** | Environnement de test isolé et convention de fuseau | Non identifié | [ENVIRONNEMENTS_ET_CIBLE_E2E.md](ENVIRONNEMENTS_ET_CIBLE_E2E.md) | Désignation d'une cible non productive | INJS + exploitation |
| **C7** | E2E complet sur données synthétiques | Non exécuté | Parcours écrit (§6) | Exécution et validation des responsables | binôme SYGET / INJS |

Aucune de ces conditions n'est levée par du code supplémentaire : ce sont des accords, des
accès ou des preuves d'exécution.

## 3. Procédure de migration proposée (préproduction puis production)

1. **Inventaire et sauvegarde.** Sauvegarde cohérente de la base, vérification d'intégrité,
   relevé des versions applicatives de part et d'autre.
2. **Inventaire préalable, en lecture seule** (voir §4) :
   `python manage.py inventaire_migration --database default --strict`
   — la commande liste les migrations en attente, la volumétrie des tables concernées et
   échoue si une valeur de `snapshot_formateur_nom` dépasse 160 caractères, ce qui rendrait
   le retour arrière impossible. Elle n'écrit rien et ne remplace pas la sauvegarde.
3. **Gel des écritures** applicatives pendant la fenêtre de migration (aucun planificateur,
   aucun import en cours).
4. **Planification** : `python manage.py migrate --plan`, puis exécution
   `python manage.py migrate --noinput` et conservation du journal.
5. **Contrôles après migration** : `python manage.py migrate --check` (code 0), nombre de
   migrations appliquées, présence des colonnes et index attendus, comptage des lignes
   métier inchangé, ouverture des écrans critiques (formations, groupes, paramétrage, exports).
6. **Reprise des écritures** et surveillance sur une journée avant d'élargir.

## 4. Matrice de réversibilité des migrations du lot

| Migration | Contenu | Retour arrière | Preuve |
|---|---|---|---|
| `auditeurs.0005` | `verbose_name` du champ `grade` | Oui, sans effet sur les données | Aller-retour mesuré, code 0 |
| `formations.0039` | `verbose_name`/`help_text` du programme | Oui | Aller-retour mesuré, code 0 |
| `parametrage.0023` | Libellés du modèle `Grade` et de `grade_cible` | Oui | Aller-retour mesuré, code 0 |
| `parametrage.0024` | `help_text` du mixage auto | Oui | Aller-retour mesuré, code 0 |
| `injs_lmd.0001`–`0005` | Socle académique et quarantaine | Oui, mais destructif pour les données du socle | Non répété individuellement |
| `injs_lmd.0006`–`0008` | Prototype Outbox (baux, réceptions) | Oui, mais **perte des baux et réceptions** | À ne pas exécuter sans décision |
| `injs_lmd.0009` | Nom de snapshot élargi à 301 | **Conditionnel** : échoue si une valeur dépasse 160 | Voir §5, échec reproduit |
| `injs_lmd.0010` | Reprise Outbox v1 : trois tables additives, aucun changement de colonne | Oui, sans effet tant que la reprise est désactivée | 12 tests SQLite et PostgreSQL jetable |

Deux pièges mesurés :

- **PostgreSQL refuse le rétrécissement** avec une valeur trop longue :
  `psycopg2.errors.StringDataRightTruncation: value too long for type character varying(160)`.
  Le retour arrière n'est possible qu'après élagage préalable des valeurs concernées, ce qui
  suppose une décision explicite sur ces données.
- **SQLite ne contrôle pas la longueur** : le même retour arrière y réussit silencieusement.
  Une répétition faite uniquement sur SQLite **rassure à tort** ; la vérification doit être
  faite sur PostgreSQL.

## 5. Répétition exécutée le 25/11/2026

Environnement : cluster PostgreSQL 16 privé, socket Unix, aucune écoute TCP, base `repetition`
créée pour l'occasion, données fictives, cluster détruit à la fin.

| Étape | Résultat mesuré |
|---|---|
| Migration complète depuis zéro | **118 migrations appliquées**, code 0 |
| Inventaire préalable (`inventaire_migration --strict`) sur une base avec une valeur de 301 caractères | échec explicite, aucune écriture |
| Registre avec `snapshot_formateur_nom` de 301 caractères | créé (longueur 301) |
| Retour arrière `injs_lmd.0009` dans cet état | **code 1**, `value too long for type character varying(160)` |
| Valeur ramenée à 100 caractères, nouvelle tentative | **code 0**, `Unapplying injs_lmd.0009… OK` |
| Réapplication `injs_lmd.0009` | **code 0**, `Applying injs_lmd.0009… OK` |
| Aller-retour `parametrage.0023` + `0024` | code 0 |
| Aller-retour `auditeurs.0005` | code 0 |
| Aller-retour `formations.0039` | code 0 |
| `manage.py migrate --check` final | code 0 |
| Même scénario sur SQLite (301 caractères) | retour arrière **accepté** : pas de contrainte de longueur → non concluant |

**Limites.** Aucune base réelle, aucune donnée de production, aucune charge, aucune
concurrence applicative, aucune fenêtre d'arrêt, aucun retour arrière d'une migration du
socle `0001`–`0008`. Ces résultats établissent la mécanique, pas la sûreté d'une bascule.

## 6. Critères du parcours E2E (C7)

1. Planifier dans SYGET puis publier une séance datée et ses affectations.
2. Transmettre la séance et contrôler identité, version, salle, enseignant, groupes, attendus.
3. Générer le QR ; tester entrée, sortie, retard, étudiant non autorisé, absence à la clôture.
4. Clôturer et vérifier le retour d'état ainsi que la protection contre les modifications indues.
5. Tester les erreurs d'authentification, l'idempotence, une panne suivie d'une reprise, les
   fuseaux (`Europe/Paris` / `Africa/Abidjan`) et un parcours hors LMD.

## 7. Interdits tant que C1–C7 ne sont pas levées

- Raccorder SYGET à un service INJS réel, même en lecture.
- Appliquer les migrations sur une base de production ou de préproduction partagée.
- Diffuser des exports à des tiers sans accord sur les en-têtes (`Niveau`).
- Exécuter un retour arrière de `injs_lmd.0006`–`0008` sur une base contenant des baux.
- Sortir la PR #2 du brouillon.

## 7 bis. Reprise Outbox v1 : comment l'activer (et comment ne pas le faire)

Le code est **livré fermé**. Trois verrous, tous indépendants :

| Verrou | Réglage | Valeur par défaut | Effet si fermé |
|---|---|---|---|
| Activation générale | `INTEROP_REPRISE_OUTBOX_ACTIVE` | faux | `GET /api/interop/reprise/evenements/` et `POST …/accuse/` répondent `503` |
| Autorisation par consommateur | `INTEROP_REPRISE_CONSOMMATEURS` (liste séparée par des virgules) | vide | `403`, même drapeau général ouvert |
| Déclaration du consommateur | `manage.py reprise_outbox --declarer <nom>` | aucun consommateur | `403` « non déclaré » |

Paramètres complémentaires : `INTEROP_REPRISE_RETENTION_JOURS` (défaut 90) pour la fenêtre de
purge bornée et `INTEROP_REPRISE_LIMITE_MAX` (défaut 300) pour le plafond de page.

**Procédure d'ouverture (à n'exécuter qu'après accord écrit sur le protocole) :**
1. `manage.py reprise_outbox --declarer presences-qr --jeton-hash <empreinte>` (jamais le jeton en clair) ;
2. vérifier `manage.py reprise_outbox --etats presences-qr` sur une copie ;
3. renseigner `INTEROP_REPRISE_OUTBOX_ACTIVE=1` et `INTEROP_REPRISE_CONSOMMATEURS=presences-qr` dans l'environnement ;
4. contrôler un `GET` avec un consommateur **non listé** : il doit répondre `403` ;
5. surveiller `--etats` : toute croissance de `QUARANTAINE` suspend la remise et exige une décision humaine.

**Procédure de fermeture immédiate :** retirer le nom de `INTEROP_REPRISE_CONSOMMATEURS` (ou
passer le drapeau à faux). Le pull historique reste alors le seul flux, avec son curseur `apres`
et donc son trou d'ordre de commit — c'est un choix d'exploitation à assumer explicitement.

**Ce que cette activation ne donne pas :** ni ordre global, ni application unique côté INJS, ni
levée de R-10. Un acquittement perdu provoque un rejeu assumé.

Voir aussi le bilan de maturité daté : [Sommes-nous prêts à implanter SYGET chez INJS-LMD ?](ETAT_MATURITE_RACCORDEMENT_INJS.md).

## 8. Enchaînement recommandé

> **Installation partielle.** SYGET peut être mis en service **sans** raccordement, l'interop
> restant fermée et vérifiée : voir [FICHE_INSTALLATION_TEMPS_1.md](FICHE_INSTALLATION_TEMPS_1.md).

**C1 puis C5** peuvent avancer sans INJS : la confirmation des libellés et la préparation
d'exploitation (inventaire, sauvegarde, fenêtre). **C3 et C6** dépendent d'INJS ; **C4 et C2**
sont des travaux d'architecture et de revue à planifier avant toute bascule ; **C7** ne se
tente qu'une fois C2 à C6 tenues.

La séquence détaillée — jalons J1 à J5, décideurs, ce qui bloque nommément et les sept
points à porter à l'ordre du jour INJS — est décrite dans
[Quand SYGET sera-t-il raccordé à INJS-LMD ?](PLAN_INTEGRATION_SYGET_INJS_LMD.md).
Ce plan ne fixe volontairement aucun calendrier : aucune date ne peut être engagée avant que
la revue indépendante (C2), le récepteur réel (C3), l'environnement isolé (C6) et le protocole
de reprise (C4) ne soient tranchés.

> **Attention de vocabulaire.** La **condition C2** de ce dossier désigne la **revue
> indépendante**. La **décision C2** du 1er décembre 2026 désigne la **répartition temporelle
> des enseignements**, implémentée dans la PR #2 et documentée dans
> [DECISION_C2_REPARTITION_TEMPORELLE.md](DECISION_C2_REPARTITION_TEMPORELLE.md).
> Les deux sont sans rapport ; les documents les nomment désormais explicitement.
