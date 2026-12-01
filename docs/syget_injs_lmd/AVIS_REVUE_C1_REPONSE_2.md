# Réponse au second avis C1 (revue du delta)

Second avis reçu le 25/11/2026 : **état non activable**. Il confirme les corrections de
revendication, de quarantaine et de purge, et retient sept points restants. Réponse point par
point, dans la même règle : une objection recevable donne un test, pas un argument.

## Synthèse

| # | Objection | Verdict | Suite |
|---|---|---|---|
| 1 | R-10 toujours bloquant | **Accepté** | reste bloquant ; aucune prétention contraire |
| 2 | Suspension par quarantaine non atomique | **Confirmée — défaut réel** | barrière `NOT EXISTS` **dans** l'écriture conditionnelle ; 3 tests |
| 3 | Acquittement sans contrôle d'expiration | **Décision prise, testée** | accusé tardif **accepté** tant que la génération est courante |
| 4 | Correction documentaire absente du paquet | **Confirmée — erreur d'empaquetage** | le paquet suivant inclut les documents |
| 5 | Contrat OpenAPI encore partiel | **Partiellement confirmée** | contrôle des codes **produits** par chaque vue ; limite restante écrite |
| 6 | Rétention des traces d'anomalies non définie | **Confirmée** | archivage JSON avant purge (`--archiver-anomalies`) ; 2 tests |
| 7 | Volumétrie indécidable | **Accepté** | décision INJS, pas un correctif |

## 2. Barrière atomique — et un piège rencontré

**L'objection est exacte** : vérifier l'absence d'anomalie, puis sélectionner, puis écrire, laisse
une fenêtre où une anomalie créée entre-temps n'empêche rien.

**Correction** : la barrière entre dans l'écriture conditionnelle elle-même, sous forme de
`NOT EXISTS` dans la même requête `UPDATE` que la génération, l'état et l'échéance du bail. Une
seule instruction, donc atomique par construction, sans verrou applicatif.

**Le piège, à consigner** : ma première tentative était une correction **faussement atomique**. Le
test que j'avais écrit pour la vérifier a échoué, ce qui a révélé que le filtre n'était pas dans
le SQL émis. Une correction qui *ressemble* à une garantie sans en être une est plus dangereuse
qu'une absence de correction : elle décourage la vérification. Deux tests verrouillent maintenant
le point :

- `test_l_ecriture_conditionnelle_porte_le_not_exists` échoue si le `NOT EXISTS` disparaît du SQL ;
- `test_une_anomalie_apparue_apres_la_selection_bloque_encore_l_ecriture` vérifie l'effet métier.

## 3. Acquittement après expiration du bail — décision assumée

**Décision : l'accusé tardif est accepté tant que la génération est courante.**

Raison : la génération est la barrière. Si elle est encore courante, aucune remise plus récente
n'existe ; l'effet chez le consommateur est le dernier connu. Refuser produirait un rejeu — donc
une seconde application — pour cause de lenteur réseau. À l'inverse, dès qu'une nouvelle
revendication incrémente la génération, l'ancien accusé est refusé (`409`), ce qui est déjà testé.

Deux tests fixent ce choix : `test_un_acquittement_tardif_est_accepte_tant_que_la_generation_est_courante`
et `test_un_acquittement_tardif_est_refuse_si_le_bail_a_ete_repris`. Si INJS préfère la lecture
inverse (refus strict après expiration), c'est un changement d'une condition et de deux tests —
mais il faudra alors assumer les rejeux.

## 4. Correction documentaire absente du paquet — erreur reconnue

Le relecteur a raison : le delta livré était limité à `apps/`, `tests/`, `scripts/`, `config/` et
`docs/openapi.yaml`. Les corrections de formulation dans `SPECIFICATION_REPRISE_OUTBOX_V1.md` et
`REVUE_C1.md` **existaient** dans le dépôt, mais n'étaient pas dans le paquet. C'est une erreur
d'empaquetage de ma part : une affirmation de correction qui n'est pas vérifiable dans la pièce
transmise n'aurait pas dû être formulée ainsi. Le paquet suivant inclut les documents.

## 5. Contrat OpenAPI

Ajout d'un contrôle dans le sens inverse : les codes littéralement renvoyés par la classe de vue
(`status=NNN`) doivent être documentés sur le chemin correspondant. Limite, écrite dans le test
lui-même : les codes produits par des fonctions partagées ne sont pas vus, et les schémas complets
de requête/réponse ne sont toujours pas comparés. Ce n'est pas une parité de contrat.

## 6. Rétention des traces

**Le relecteur a raison sur les deux volets** : le choix d'épargner les lignes portant une anomalie
réglait l'échec de purge et créait une croissance sans fin.

**Correction** : `reprise_outbox --purger --archiver-anomalies <fichier>` exporte en JSON les
anomalies résolues plus anciennes que la fenêtre, puis les retire ; les livraisons correspondantes
redeviennent purgeables. Écriture atomique (fichier temporaire puis renommage), donc pas d'archive
partielle en cas d'interruption. La trace n'est pas détruite, elle change de support.

**Ce qui reste à décider, et qui n'est pas de mon ressort** : où est stocké ce fichier, combien de
temps, avec quel chiffrement et quelle responsabilité. C'est écrit dans le mode d'emploi de la purge
comme une charge de l'exploitant, pas comme un acquis.

## 7. Volumétrie

Non disputé. Aucune mesure locale ne remplace la volumétrie cible d'INJS.

## Ce que ces corrections ne changent pas

- **L'état reste non activable** : R-10, la volumétrie, la rétention institutionnelle et les
  accord INJS ne sont pas réglés par du code.
- Aucun déploiement, aucune fusion : la PR reste en brouillon.
- Les courses entre instances et la restauration de production restent ouvertes.
