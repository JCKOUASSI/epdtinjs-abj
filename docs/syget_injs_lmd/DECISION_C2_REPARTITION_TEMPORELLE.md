# Décision C2 — Répartition temporelle des enseignements

**Statut :** décision fonctionnelle reçue le 2026-12-01, implémentée localement sur la
branche `arena/e42869d7-epdtinjs-abj`. **Aucune fusion, aucun déploiement** avant le bilan
demandé au point 5 de la consigne de transmission.

## 1. Interprétation retenue

La décision ne demande pas une règle horaire institutionnelle : elle demande que le
générateur cesse de saturer les premiers jours disponibles et considère l'étalement comme
un critère de qualité. Nous l'avons donc implémentée comme **stratégie paramétrable**,
avec un mode régulier par défaut, et non comme une constante du code :

- le volume horaire reste la contrainte dure ;
- l'étalement est une **préférence d'optimisation** appliquée tant que les contraintes
  dures (salles, enseignants, jours actifs, fériés, rythme, plancher inter-formations)
  le permettent ;
- aucune valeur (une séance par semaine, intervalle de N jours…) n'est présentée comme
  une règle officielle INJS : ce sont les valeurs par défaut de chaque mode, surchargeables
  par formation et par module.

## 2. Cause exacte de la concentration constatée

`apps/seances/planning/orchestrator.py` parcourait les jours dans l'ordre chronologique à
partir de `module_date_debut`, en consommant le volume jusqu'à épuisement :

```python
current_date = module_date_debut
while minutes_restants > 0:
    ...  # placement matin puis soir, jusqu'à max_seances_par_jour
    current_date += datetime.timedelta(days=1)
```

Aucune notion de semaine, d'intervalle ou de fenêtre n'intervenait : le premier jour
disponible était toujours le meilleur. Le volume total étant respecté, le défaut était
invisible dans les tests existants.

## 3. Implémentation

### 3.1 Stratégie pure — `apps/seances/planning/repartition.py`

Module sans dépendance Django, donc testable seul :

| Fonction | Rôle |
|---|---|
| `resoudre_regle(...)` | règle effective d'un module (mode du module > mode des paramètres ; plafonds explicites > valeurs du mode) |
| `proposer_dates(dates, nb_seances, regle)` | ordonne les dates : **cibles de répartition d'abord**, puis toutes les autres par ordre chronologique |
| `mesurer_repartition(dates)` | mesure l'étalement obtenu (semaines couvertes, densité, `etale`) |

`proposer_dates` renvoie **exactement** les dates reçues, sans doublon ni perte : si une
date cible est bloquée par une contrainte, la séance glisse sur la date suivante et le
volume reste respecté. C'est ce qui garantit le test 3 (pas de conflit, pas de dépassement).

### 3.2 Modes

| Mode | Plafond/jour du module | Plafond/semaine | Intervalle minimal | Usage |
|---|---|---|---|---|
| `REGULIER` (défaut) | 1 | 1 | 0 jour | enseignements ordinaires |
| `SEMI_INTENSIF` | 2 | 3 | 1 jour | fréquence plus élevée assumée |
| `INTENSIF` | — (plafond du groupe) | — | 0 jour | TP, stages, séminaires : **jamais choisi automatiquement** |

Un module `INTENSIF` n'hérite d'aucun plafond d'un autre mode : le regroupement demandé
n'est bridé que par les créneaux du groupe.

### 3.3 Paramètres (configuration, pas règle INJS)

Ajoutés à `ParametreGeneral` et `ParametreFormation` (migration `parametrage/0025`) :

- `mode_repartition` (`REGULIER` par défaut) ;
- `max_seances_module_par_jour` (0 = valeur du mode) ;
- `max_seances_module_par_semaine` (0 = valeur du mode) ;
- `intervalle_min_jours_module` (0 = valeur du mode).

Surcharge par module : `FormationModule.mode_repartition` (migration `formations/0040`),
vide = suit le paramétrage de la formation. Elle s'édite pour l'instant par
l'administration ou l'ORM ; aucun écran dédié n'a été ajouté (voir §6).

### 3.4 Intégration au moteur

- les dates candidates utiles (jours actifs, hors fériés, hors rythme mensuel) sont
  calculées une fois par module, puis ordonnées par la stratégie ;
- les jours non utilisables restent parcourus **en fin de liste** : les compteurs de
  diagnostic existants (`jour_ferie`, `jour_hors_jours_actifs`, `jour_hors_rythme_mensuel`)
  gardent leur sens, et les messages d'aide ne changent pas ;
- trois compteurs de diagnostic apparaissent si la répartition bride le placement :
  `repartition_plafond_jour`, `repartition_plafond_semaine`, `repartition_intervalle_min`.

## 4. Dégradation et traçabilité

- `mesurer_repartition` alimente chaque ligne de prévisualisation : le rapport expose
  `repartition.regle`, `repartition.nb_semaines_couvertes`, `repartition.max_seances_par_semaine`,
  `repartition.dates_cibles`, `repartition.degrade` et `repartition.raison_degradation`.
- Une répartition insuffisamment étalée produit un `logger.warning`
  `planning repartition insuffisamment etalee …` avec mode, nombre de séances, semaines
  couvertes, densité et raison.
- Un module dont la fenêtre compte moins de cibles que de séances nécessaires est marqué
  `degrade` avec la raison (« N semaines utiles pour M séances »).
- Une solution dégradée **n'est jamais présentée comme conforme** : la ligne de
  prévisualisation garde sa `couverture` et son `reason` d'origine.

## 5. Tests — correspondance avec les exigences

`tests/seances/test_repartition_temporelle.py` (16 tests) :

| Exigence | Test |
|---|---|
| Test 1 — répartition régulière | `test_test1_repartition_24h_sur_six_semaines` : 24 h sur 6 semaines → 6 semaines couvertes, 6 × 4 h |
| Test 2 — pas de concentration | `test_test2_une_seule_seance_du_module_par_jour` (deux créneaux disponibles, 1 séance/jour max) |
| Test 3 — respect des contraintes | `test_test3_etalement_sans_conflit_ni_depassement` : volumes exacts par module, aucun chevauchement groupe/salle |
| Test 4 — mode intensif | `test_test4_mode_intensif_regroupe_sur_les_premiers_jours` : une seule semaine, volume intact |
| Test 5 — fenêtre exploitée | `test_test5_fenetre_exploitee_jusqu_a_la_derniere_semaine` |
| Test 6 — solution impossible | `test_test6_fenetre_trop_courte_produit_une_solution_identifiee` : couverture < 100 %, raison explicite, mode tracé |
| Test 7 — reproductibilité/traçabilité | `test_test7_tracabilite_des_parametres_et_des_cibles` + tests unitaires (`proposer_dates`, `mesurer_repartition`, résolution des modes) |

Un test existant a été **mis à jour** de façon assumée :
`test_generation_override_rythme_groupe_remplace_celui_de_la_formation` attendait les deux
premières semaines disponibles ; le mode régulier place désormais ces deux séances sur la
première et la dernière semaine utile (comportement demandé par la décision).

## 6. Limites assumées

- **Aucun écran dédié** pour `FormationModule.mode_repartition` : la surcharge par module
  passe par l'administration. Le formulaire de création de module n'a pas été modifié pour
  ne pas élargir le lot.
- Le mode régulier étale **par semaine**, pas selon un calendrier pédagogique propre au
  module (progression par chapitre) : ce point relèverait d'une décision INJS.
- Les séances sanctuarisées (pointées, clôturées) ne sont pas redistribuées : elles
  restent, et le volume restant est réparti autour.
- Le résultat dépend des disponibilités réelles (salles, enseignants) : un module peut
  rester concentré si la fenêtre utile est courte. Le rapport le signale.
- Rien n'est publié vers Présences QR par ce lot ; les registres existants sont
  seulement réconciliés comme avant.

## 7. Retour arrière

Le lot est isolé : `apps/seances/planning/repartition.py`, l'ordre de parcours des dates
dans l'orchestrateur, deux migrations additives (`parametrage/0025`, `formations/0040`).
Un `git revert` de ces commits rend l'ancien parcours chronologique ; les colonnes ajoutées
sont nullables ou pourvues de valeurs par défaut, donc sans effet sur les données existantes.

## 8. Points à confirmer avant fusion

1. Les valeurs par défaut des trois modes (1 séance/semaine en régulier) conviennent-elles,
   ou faut-il une valeur validée par l'INJS ?
2. Un module doit-il pouvoir passer en `INTENSIF` sans validation explicite d'un
   responsable (aujourd'hui : uniquement par saisie volontaire) ?
3. Faut-il un écran de saisie du mode par module dans la fiche formation avant la recette ?
4. Le rapport de prévisualisation doit-il devenir un document remis à la direction
   (export) ou rester un affichage interne ?
