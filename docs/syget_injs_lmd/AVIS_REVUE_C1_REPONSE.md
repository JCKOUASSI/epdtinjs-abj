# Réponse à l'avis de revue indépendante C1

Avis reçu le 25/11/2026 : **défavorable à l'activation en l'état**. Il est conservé tel quel comme
pièce du dossier ; cette note y répond point par point.

Règle appliquée : une objection recevable donne **un test**, pas un argument. Les objections non
recevables sont dites non recevables, avec la raison.

## Synthèse

| # | Objection | Verdict | Suite donnée |
|---|---|---|---|
| 1 | Revendication périmée pouvant réécrire `APPLIQUE`/`QUARANTAINE` en `LIVRE` | **Confirmée — défaut grave** | comparaison-échange étendue à l'état et à l'échéance du bail ; 3 tests |
| 2 | Acquittement possible sans remise préalable (génération 0) | **Confirmée** | `accuser()` exige une remise active ; 2 tests |
| 3 | Portée des trois verrous plus étroite qu'annoncée | **Confirmée sur la formulation** | documentation corrigée (voie de reprise vs voies historiques) |
| 4 | Quarantaine ne bloquant pas la suite du consommateur | **Confirmée** | suspension de tout le consommateur, `409` explicite côté API ; 3 tests |
| 5 | Test de contrat partiel | **Partiellement confirmée** | contrôle du gestionnaire réel et d'un succès par opération ; limite restante écrite |
| 6 | Purge en échec sur `ProtectedError` (anomalie résolue) | **Confirmée** | purge épargne toute ligne porteuse d'anomalie ; 2 tests |
| 7 | Coût non tranché faute de volumétrie | **Acceptée, non disputée** | reste une décision INJS, pas un correctif |

**Aucune objection n'est rejetée.** Deux méritent d'être soulignées : les points 1 et 2 étaient
des défauts réels que mes propres tests ne pouvaient pas voir, parce qu'ils testaient le cas
séquentiel et jamais l'entrelacement.

## 1. Revendication périmée (défaut grave)

**Ce qui était faux.** L'écriture conditionnelle ne portait que sur `pk` et `bail_generation`.
Or `accuser()` ne modifie **pas** la génération : elle reste donc valide après un acquittement.
Séquence réelle : une remise lit la ligne à la génération 0 ; un acquittement passe (la génération 0
correspond) et écrit `APPLIQUE` ; la remise tente alors sa mise à jour, la génération correspond
toujours, et la ligne repasse `LIVRE` — **l'événement est appliqué puis relivré**. Le relecteur a
raison sur le mécanisme comme sur la gravité.

**Correction.** La fonction `_revendiquer_ligne()` revalide dans la même requête la génération,
l'état (`A_LIVRER`/`LIVRE` uniquement) et l'expiration du bail. `tentatives` est incrémenté en base
(`F()`), plus depuis la valeur lue.

**Tests.** `test_une_revendication_perimee_ne_peut_pas_ecraser_un_acquittement`,
`..._ne_peut_pas_sortir_de_quarantaine`, et un test de non-régression
`test_le_bail_expire_reste_revendicable` qui vérifie que la correction ne bloque pas la reprise
légitime.

## 2. Acquittement sans remise (défaut)

**Ce qui était faux.** `accuser()` contrôlait la génération et l'état terminal, pas le fait qu'une
remise ait eu lieu. Une ligne `A_LIVRER` à la génération `0` pouvait donc être déclarée appliquée :
le consommateur aurait acquitté un événement qu'il n'avait jamais reçu.

**Correction.** Refus (`EtatIncoherent` → `422`) si l'état n'est pas `LIVRE`. La répétition d'un
état terminal reste idempotente, comme avant.

**Tests.** `test_acquittement_sans_revendication_refuse`,
`test_acquittement_refuse_et_l_etat_reste_inchange`.

## 3. Portée des verrous

Objection acceptée sur la formulation, pas sur le code : les voies historiques
(`/api/interop/evenements/`, `/api/interop/outbox/livrer/`) restent servies sans les trois verrous,
parce que le flux historique doit continuer de fonctionner. La spécification et le dossier de revue
distinguent maintenant explicitement les deux voies. L'affirmation « aucun événement n'est servi
sans les trois » aurait été trop large.

## 4. Quarantaine et suite du consommateur

**Ce qui était ambigu.** La spécification disait « la quarantaine suspend la sélection » sans dire
si la suspension portait sur la ligne ou sur le flux. Le code suspendait la ligne seule.

**Correction.** Suspension de **tout le consommateur** : servir les suivants laisserait passer une
file dont l'ordre dépend de l'événement bloqué, et un acquittement du suivant pourrait précéder la
décision humaine sur le précédent. L'API répond `409` avec `code: quarantaine_ouverte`, pour que le
consommateur s'arrête et alerte au lieu de boucler.

**Tests.** `test_une_quarantaine_suspend_toute_la_file`,
`test_la_levee_rend_la_file_a_nouveau_servie`, `test_l_api_repond_409_pendant_la_suspension`.
Le test historique `test_quarantaine_suspend_la_selection_et_conserve_la_trace` a été mis à jour :
il attendait `[]`, il attend maintenant l'exception — c'est un changement de contrat assumé.

## 5. Test de contrat

**Fondé sur deux points.** `http_method_names` contient des méthodes Django par défaut même sans
gestionnaire : un `GET` documenté sur une vue sans `get` passait. Et la recherche des codes était
globale au fichier, pas par opération.

**Correction.** Le test exige désormais un gestionnaire réellement défini et vérifie qu'une réponse
de succès est déclarée **par opération** (24 tests). Il ne compare toujours pas les schémas
complets de requête/réponse : c'est écrit comme limite, pas comme acquis.

## 6. Purge et anomalie résolue

**Ce qui était faux.** La FK `OutboxAnomalie.livraison` est en `PROTECT`. Une livraison `APPLIQUE`
portant une anomalie **résolue** (quarantaine levée) était sélectionnée par la purge, puis la
suppression échouait en `ProtectedError`. Le scénario du relecteur est exact.

**Correction.** Choix explicite : la purge épargne toute ligne porteuse d'une anomalie, résolue ou
non. La trace d'une levée de quarantaine (motif, décideur, horodatage) a une valeur d'audit ; la
détruire pour « faire de la place » serait un mauvais échange. Conséquence assumée : ces lignes ne
sont **jamais** purgées automatiquement, et la purge rend `0` au lieu d'échouer.

**Tests.** `test_purge_ne_leve_pas_protectederror_sur_une_anomalie_resolue`,
`test_purge_supprime_toujours_les_lignes_sans_anomalie`.

## 7. Coût et volumétrie

Non disputé. Les mesures (102 requêtes par page de 100 à 5 000 événements, ~1,6 ms par événement)
sont séquentielles et locales. Sans volumétrie annoncée par INJS, aucune conclusion de
dimensionnement n'est recevable — y compris de ma part.

## Ce que cette réponse ne change pas

- **R-10 reste bloquant** : rien ici ne prouve l'application unique chez le consommateur.
- **L'avis reste défavorable** sur l'état examiné : ces corrections doivent être **re-soumises**,
  pas auto-validées.
- Les courses entre instances, la restauration de production et le déploiement mixte restent
  ouverts.
- Aucune activation, aucun déploiement, aucune fusion n'est demandée ici.

## Pièce à examiner pour la re-soumission

À renvoyer : le **delta** de correction (pas les 110 fichiers), le présent document et les tests
`tests/injs_lmd/test_revue_c1_corrections.py`. Un relecteur qui a déjà lu le lot n'a pas à le
relire ; il doit pouvoir vérifier que sa critique a produit un test.
