# Revue du delta seulement — second avis, 25/11/2026

> **Pièce conservée telle que reçue.** Réponse : [AVIS_REVUE_C1_REPONSE_2.md](AVIS_REVUE_C1_REPONSE_2.md).

## Revue du delta seulement

Les trois empreintes et tailles du manifeste correspondent aux fichiers reçus. Le delta fait
**25 769 octets**, **540 lignes**, SHA-256 `a37c6b668c2b863fb6c6bccdab32db348a5d4aa72132defd929cba585fe8ca8f`,
et contient six chemins sans chemin absolu ni `..`.

Je n'ai pas relu le lot initial, appliqué le delta ni exécuté de tests. Les commits annoncés pour
sa base et sa tête ne sont pas présents dans le dépôt courant, qui est un autre dépôt ; je ne peux
donc pas vérifier l'application du delta sur sa base déclarée.

### Corrections confirmées dans le delta

- **Revendication périmée : traitée au niveau de l'écriture conditionnelle.** La comparaison-échange
  vérifie maintenant génération, état et expiration ; le compteur de tentatives utilise `F()`. Le
  cas d'un bail expiré reste revendicable dans le test ajouté.
- **Acquittement sans remise : partiellement traité.** L'acquittement exige désormais l'état
  `LIVRE`, ce qui ferme le cas `A_LIVRER` en génération 0.
- **Quarantaine séquentielle : traitée.** Une anomalie ouverte bloque maintenant les revendications
  de tout le consommateur et l'API renvoie un `409` explicite. Les tests ajoutés couvrent la
  suspension et la reprise après levée.
- **Purge et `ProtectedError` : traitées techniquement.** La purge exclut désormais toute livraison
  ayant une anomalie. Cela conserve la trace, mais ces lignes ne seront jamais purgées
  automatiquement : le problème d'erreur est réglé, pas la politique de rétention correspondante.
- **Contrat OpenAPI : partiellement traité.** Le test vérifie maintenant un gestionnaire réel et au
  moins un succès par opération.

### Ce qui reste non traité ou insuffisamment démontré

1. **R-10 reste bloquant.** Le delta ne prouve toujours pas l'application unique côté consommateur.
   Après expiration du bail, un événement déjà appliqué mais non acquitté peut être remis ;
   l'idempotence durable du récepteur et le traitement atomique de son effet avec son accusé
   restent à établir.
2. **La suspension globale par quarantaine n'est pas atomique avec une revendication concurrente.**
   `revendiquer()` vérifie l'existence d'anomalies ouvertes, puis sélectionne et met à jour des
   lignes. Si une quarantaine est créée après cette vérification mais avant la mise à jour d'un
   événement ultérieur, cette revendication peut encore le servir. Les tests ajoutés vérifient des
   séquences, pas cette course entre la vérification globale et la revendication.
3. **L'acquittement ne vérifie pas l'expiration du bail.** La nouvelle garde exige `LIVRE`, mais ne
   vérifie pas que `bail_jusqua` est encore dans le futur. Un détenteur de la génération courante
   peut donc acquitter après l'expiration, tant qu'aucune nouvelle revendication n'a incrémenté la
   génération. À arbitrer selon la sémantique voulue du bail ; le test ajouté couvre l'absence de
   remise, pas l'accusé tardif.
4. **La correction documentaire sur la portée des verrous n'est pas vérifiable dans ce delta.** Le
   patch ne modifie ni la spécification de reprise ni le dossier de revue ; la note de réponse
   affirme que cette formulation a été corrigée, mais les fichiers correspondants ne sont pas dans
   les six chemins du delta. Le changement OpenAPI décrit le `409` de quarantaine, pas la
   distinction entre nouvelle reprise et voies historiques.
5. **Le contrôle OpenAPI reste limité.** Le nouveau test améliore le contrôle, mais ne compare
   toujours pas les schémas complets de requête/réponse ni les codes réellement produits par chaque
   opération. Le test de succès par opération n'établit pas la parité complète du contrat.
6. **La rétention des traces d'anomalies reste à définir.** Le choix d'épargner toute livraison avec
   anomalie évite l'échec de purge, mais entraîne une croissance potentiellement illimitée pour ces
   lignes. Il faut une politique explicite d'archivage/rétention et des responsabilités
   opérationnelles.
7. **Volumétrie et coût restent indécidables sans cible INJS.** Le delta ne fournit pas de
   volumétrie annoncée ; les mesures locales séquentielles ne suffisent pas à valider le
   dimensionnement.

L'état reste donc **non activable** : le delta corrige plusieurs défauts précis, mais R-10, la course
autour de la barrière globale, la sémantique d'acquittement après expiration et les décisions de
rétention/volumétrie demeurent à résoudre ou à faire arbitrer. Aucun fichier du dépôt n'a été
modifié.
