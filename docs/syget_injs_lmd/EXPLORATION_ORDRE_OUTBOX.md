# Exploration locale — ordre de sélection Outbox et événements bloquants

> **Comparaison réservée aux tests, pas une politique retenue.** Aucun raccordement INJS, nouveau protocole, mécanisme de reprise ou traitement réel n'est fourni. La PR reste en brouillon ; **R-10 demeure bloquant**. Ne pas activer, déployer ou fusionner sur la base de ces essais.

## Périmètre et hypothèses

Le [prototype existant](PROTOTYPE_RECEPTIONS_OUTBOX.md) sélectionne au plus un événement visible en repartant du début et en départageant les candidats par ID. Les [nouveaux essais](../../tests/injs_lmd/test_exploration_ordre_outbox.py) substituent temporairement, uniquement dans le test, une requête hypothétique : elle utilise le même filtre, mais place **les événements sans bail conservé pour ce consommateur avant ceux avec un bail**, puis départage chaque classe par ID. La revendication est toujours faite par le service fictif et recontrôle l'état sous verrou. Huit états d'un événement unique ont été comparés avec le filtre du prototype ; cela ne prouve pas l'équivalence de toutes les situations concurrentes.

« Sans bail conservé » ne prouve pas qu'il s'agit d'une première tentative réelle : un bail peut notamment avoir été supprimé ou restauré, et aucune livraison distante n'est vérifiée. Les acquittements des essais sont des déclarations fictives. **La requête alternative n'existe que dans le fichier de test** ; aucun service applicatif, endpoint, migration ou comportement du pull/push n'a été modifié pour l'adopter.

## Résultats des scénarios fictifs

| Situation | Observation limitée aux essais |
|---|---|
| Premier bail expiré et autre événement sans bail | Par ID, le prototype reprend le premier. Avec la priorité hypothétique, un autre consommateur au même état logique sélectionne l'événement sans bail. |
| Nouvelles arrivées continues | Quatre événements sans bail sont ajoutés puis acquittés fictivement : chacun passe avant une reprise expirée, qui garde sa génération initiale. Quand les arrivées s'arrêtent dans ce scénario, la reprise est à nouveau sélectionnée. Le motif peut se répéter ; aucune borne de reprise n'est établie. |
| Plusieurs baux expirés | Dans la même classe, l'ID le plus petit est renouvelé puis artificiellement expiré à répétition ; une autre reprise reste en attente. La priorité aux événements sans bail ne règle donc pas la famine entre reprises. |
| Incohérence ou compteur saturé | Pour chacun des trois états construits, un événement sans bail passe avant l'anomalie ; après son acquittement fictif, l'anomalie provoque un refus répété et bloque une autre reprise. **Retarder la détection ou poursuivre après une anomalie peut être dangereux**, notamment si les événements dépendent les uns des autres. |
| Précontrôle sans coordination | Un contrôle fictif ciblé sur un seul couple ne voit aucune déclaration ; une écriture directe crée ensuite une incohérence avant la sélection. L'événement suivant est malgré tout revendiqué ; le contrôle suivant refuse. Ce n'est pas un test d'une barrière générale, mais un contre-exemple à un simple contrôle non verrouillé. |
| Verrous et visibilité | La requête hypothétique saute une ligne verrouillée, que l'essai retrouve après libération ; deux sélections concurrentes revendiquent deux lignes distinctes ; un petit ID commis tard est retrouvé dans le scénario construit. Aucun de ces cas ne démontre une progression ou un ordre global. |
| Relecture après attente | Une écriture fictive hors protocole rend un bail actif pendant que la sélection attend son verrou. Le recontrôle retourne `None`, bien qu'un autre bail expiré soit éligible ; l'appel suivant le trouve dans cet essai. La quarantaine globale visible reste refusée avant la sélection. |
| Interblocage hors protocole | Une insertion directe concurrente attend la FK de l'événement tandis que la sélection attend l'unicité du bail ; PostgreSQL détecte `40P01` et annule l'une des transactions. Changer l'ordre de sélection n'élimine pas cet interblocage dans le scénario construit. |

Ces résultats **ne s'additionnent pas à une garantie d'équité ou d'exhaustivité**. Les lignes verrouillées peuvent être sautées durablement ; la priorité peut changer après une suppression ou restauration ; la sélection peut attendre sur le bail malgré `SKIP LOCKED`. Le résultat `None` ne prouve pas que la file est vide. Ni ordre par séance, ni dépendances entre séances, ni réception ou application distante ne sont assurés. La course de quarantaine après son dernier contrôle et l'interblocage avec une insertion directe hors protocole décrits dans le [prototype](PROTOTYPE_RECEPTIONS_OUTBOX.md) restent possibles ; aucune reprise automatique n'a été ajoutée.

La requête hypothétique ajoute un classement par sous-requête d'existence. Elle peut exiger un parcours ou un tri coûteux ; aucun plan d'exécution, index adapté, coût en charge ou limite de mémoire n'a été qualifié. Un changement d'ordre ne constitue pas une politique de conservation ni une solution au commit tardif ou aux effets en vol.

## Décisions à préparer, sans les présumer

1. **Progression et capacité.** Convenir des objectifs et des hypothèses de charge, du partage entre premières tentatives et reprises, des délais, quotas, bornes, contre-pressions et alertes. Examiner un état d'ordonnancement durable par consommateur, coordonné entre travailleurs et redémarrages, plutôt qu'un simple ordre fixe ou compteur en mémoire. Cela peut demander une migration et ne doit pas instaurer un curseur définitif par ID.
2. **Événement bloquant.** Décider si, quand et pour quels périmètres une anomalie doit suspendre la livraison ; définir les dépendances par séance et entre séances avant d'autoriser une progression partielle. Préserver les traces, identifier l'autorité de correction, l'alerte et la reprise supervisée ; ne pas effacer ni acquitter silencieusement une anomalie.
3. **Transactions et incidents.** Revoir l'ordre des verrous et les écritures de toutes les versions. Définir les erreurs récupérables et des reprises bornées seulement après rollback confirmé ; distinguer un interblocage d'un résultat de commit inconnu ou d'un effet externe déjà réalisé. Aucun retry général n'est implémenté ici.
4. **Coût, rétention et contrat.** Mesurer les requêtes et la contention sur données synthétiques représentatives ; définir rétention, suppression, restauration, bootstrap et arrêt coordonné des anciens flux. Convenir avec INJS de l'identité authentifiée, de la réception durable, de la déduplication et de l'ordre d'application ; faire une revue indépendante et des essais E2E isolés.

## Vérifications locales

Sur copies privées et données fictives, les **22 cas** de la comparaison ont réussi **trois fois séparément sur PostgreSQL 16.2 jetable**. Un ciblage distinct comprenant l'exploration et les quatre fichiers de tests du prototype donne **107 réussis et 3 ignorés sur PostgreSQL**, et **9 réussis et 101 ignorés sur SQLite** ; les 22 nouveaux cas sont réservés à PostgreSQL. Quatre avertissements Django par moteur, couverture non mesurée pour ces ciblages, serveur PostgreSQL arrêté. Ces passages ne s'additionnent pas et ne remplacent ni la CI ni des tests inter-systèmes. Les [suites complètes du lot précédent](VERIFICATIONS_LOCALES_POSTGRESQL.md) ne comprenaient pas cette nouvelle exploration.
