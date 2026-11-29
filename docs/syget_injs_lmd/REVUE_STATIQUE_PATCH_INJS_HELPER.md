# Revue statique du patch INJS du helper

> **Revue historique du patch `2676e48…`.** Depuis cette revue, ses 25 tests purs ont été exécutés sur une extraction synthétique distincte ; une correction séparée a ensuite été testée avec 38 tests purs. Voir le [résultat des simulations et ses limites](SIMULATIONS_HORS_LIGNE_INJS.md). Les constats ci-dessous décrivent le patch antérieur, pas le nouveau helper.

## Réception et niveau de preuve

L'utilisateur a transmis dans la conversation sept blocs Base64 du patch compressé en gzip. Les six premiers comportent chacun 2 400 caractères. Après concaténation dans l'ordre, décodage Base64 strict et décompression, la copie locale non versionnée `artifacts/interop_injs/syget-offline-review-helper.patch` mesure **66 242 octets** ; son SHA-256 calculé ici est exactement **`2676e48ffba50501e2424928094bbf3924169cbe42bd4ab01441f63221f5c051`**, égal à l'empreinte annoncée. La correspondance assure l'intégrité par rapport à l'empreinte communiquée, pas l'identité de l'arbre effectivement testé ni une provenance indépendante. Les anciennes copies locales n'ont pas été modifiées.

Le patch contient bien les **12 chemins** annoncés : une modification de `backend/presences/test_seances_edt.py`, le **nouveau fichier** `backend/edts/moteur/contrat_syget_pur.py`, le nouveau `backend/edts/tests/test_contrat_syget_pur.py` et les neuf fixtures et manifestes sous `backend/edts/tests/fixtures/syget/`. Le parseur est donc inclus et n'a pas à préexister à la base. Il est situé hors du répertoire de tests ; aucune modification de modèle, migration, endpoint ou garde QR ne figure dans ces sections.

Les 11 préfixes de blobs des nouveaux fichiers concordent avec leur contenu. Les neuf fixtures et manifestes sont identiques octet pour octet aux copies synthétiques SYGET ; les SHA-256 et HMAC fictifs des sept corps concordent avec les manifestes. Dans ce patch décodé, `cloture.json` porte bien l'entier `module.syget_id` **`900001`**. L'utilisateur indique que les fichiers bruts des trois patchs antérieurs portent aussi cette valeur ; ces originaux n'ont pas été hachés ici.

Le seul fichier source différent de la reconstitution précédente `aa4b4376…` est `backend/edts/tests/test_contrat_syget_pur.py` : les 11 autres sections de diff, y compris le parseur, le test Présences et les neuf fixtures, sont identiques. L'AST du nouveau fichier présente **25 méthodes `test_`**, au lieu de 24 dans la reconstitution précédente ; ce décompte ne prouve pas leur réussite. Les **25 tests purs réussis, 0 échec, 0 ignoré**, avec processus et commande englobante à `0`, étaient à ce stade un résultat **rapporté par l'utilisateur**. Les mêmes tests extraits du patch ont ensuite réussi ici sur une [copie synthétique aux protections incomplètes](AUDIT_CONFINEMENT_TESTS_SYNTHETIQUES.md), distincte de l'arbre de travail INJS. Le premier essai ayant révélé le contournement reste documenté dans le [rapport](RAPPORT_INJS_TESTS_LOCAUX.md).

## Contrôle d'applicabilité limité, sans application

L'arbre public complet du commit INJS `93e439ecc1611bdd9a1351b992b5794ffc67bdd7` a été consulté en lecture seule : le blob de `backend/presences/test_seances_edt.py` est `b29cfc5c6ed157804b6bef9dd179c7f1e98c12f0`, identique à la copie locale en cache, et les 11 chemins ajoutés sont absents de cet arbre. Leurs parents existants sont des répertoires Git. Sur une copie temporaire ne contenant que ce fichier de base, `git apply --check` a accepté les 12 sections ; le fichier de contexte et l'unique fichier du répertoire sont restés inchangés. Ce contrôle n'est **pas** un `--check --cached` sur l'index INJS réel et ne garantit pas la compatibilité avec un arbre de travail modifié. À ce stade, le patch n'avait pas été appliqué et aucun de ses tests n'avait été exécuté ici ; les essais ultérieurs sont décrits séparément.

L'utilisateur rapporte depuis une application de ce patch sur une copie synthétique *sparse* de `93e439e` dans l'autre espace, suivie d'une comparaison réussie avec les fichiers de l'arbre de travail alors comparé. Ces contrôles sont rapportés, non reproduits ici. Le [patch INJS ultérieur `2c7869…`](REVUE_STATIQUE_PATCH_INJS_FINAL_SIMULATIONS.md) a été reçu et comparé statiquement ; ses 27 tests purs extraits ont ensuite réussi sur une [copie synthétique distincte](SIMULATIONS_CONFLITS_ORIGINE_INJS.md), sans vérifier l'autre espace.

## Correction visible : troisième v2 dans la boîte de test

Dans `_BoiteMemoireDeTest.recevoir` (lignes 58–101 du fichier de tests inclus), une version déjà présente dans `conflits_versions` est désormais vérifiée avant le chemin d'application directe : une troisième v2 de clé distincte est ajoutée aux preuves du conflit, son empreinte est conservée et une exception est levée sans remplacer l'événement en attente ni produire d'effet. Le test aux lignes 426–498 décrit la séquence modification v2 → dépublication v2 contradictoire → publication v1 → troisième v2 et vérifie le maintien du blocage. Cette conclusion résulte d'une **lecture statique**.

Le rejeu exact de la dépublication contradictoire renvoie toujours `REJEU_IDENTIQUE`, et le test vérifie qu'il ne débloque pas le conflit. Ce libellé ne distingue pas, à lui seul, une réception appliquée d'une réception en attente ou conflictuelle ; il ne doit pas être transposé en accusé `2xx` d'application ou d'acceptation d'une future inbox.

## Deux points distincts à clarifier

### L'annulation v2 n'exerce pas le helper d'origine

Le nouveau test aux lignes 500–531 construit une publication v1 puis une annulation synthétique v2 et les remet à **`_BoiteMemoireDeTest`**. Il vérifie les effets et la version dans cette boîte, mais n'exerce **pas** `_ReprogrammationOrigineMemoireDeTest` ni le déblocage d'une reprogrammation en attente.

Ce second helper, lignes 109–170, est inchangé depuis `aa4b…` : il ne place une origine dans `annulees_resolues` que si l'historique est exactement publication → dépublication → republication → annulation. Par lecture statique, une publication v1 suivie d'une annulation v2 peut être observée dans ce helper sans satisfaire cette condition ; une reprogrammation liée à cette origine resterait en attente. Il s'agit d'une limite de **simulation**, non d'un défaut démontré d'un récepteur de production. La politique de résolution, les règles de bootstrap et les autres historiques légitimes restent à convenir avant de généraliser ce test.

### Même clé, octets différents pendant une attente

Le test existant aux lignes 402–413 vérifie le rejet d'octets différents pour une même clé **après** application de la publication. Il ne couvre pas ce cas lorsque la première version est en attente. Par lecture statique, si une modification v2 est en attente puis qu'un second corps v2 correctement signé a la même clé mais des octets différents, `recevoir` lève bien une exception, mais ne renseigne pas `conflits_versions` pour cette contradiction. Sans autre conflit, l'arrivée ultérieure de v1 draine et applique la première v2. Par exemple, un espace JSON final et une signature fictive recalculée suffisent à produire des octets différents tout en conservant la même enveloppe. Ce scénario n'avait pas été exécuté lors de cette revue ; il a ensuite été reproduit dans la baseline synthétique.

L'utilisateur a proposé de bloquer toute application automatique de cette version et de conserver les deux empreintes jusqu'à une résolution explicite ; ces hypothèses ont ensuite été [testées dans un nouveau patch](SIMULATIONS_HORS_LIGNE_INJS.md), sans accord métier ou inter-systèmes établi. Dans tous les cas, cette classe est une simulation éphémère : elle ne démontre ni traçabilité durable des contradictions, ni transaction, ni comportement d'un endpoint.

## Hypothèses proposées pour de futurs tests synthétiques

Lors de l'étape de proposition, l'utilisateur a décrit les règles suivantes sans modifier de code ni exécuter de test. Elles restent des **hypothèses de simulation**, pas une décision métier ni un contrat inter-systèmes approuvé. Le feu vert ultérieur a permis leur mise en œuvre et leur test dans une copie synthétique, décrits dans le [rapport distinct](SIMULATIONS_HORS_LIGNE_INJS.md).

1. **Origine annulée.** Une annulation ne résout l'origine que si elle s'insère dans une séquence authentifiée, contiguë et traitée à partir de v1. Une publication v1 suivie d'une annulation v2 peut résoudre l'origine **uniquement si l'annulation directe est autorisée par le contrat métier**. Une v2 reçue avant v1 reste en attente ; une v4 isolée ne prouve pas le traitement des versions précédentes. Le parcours v1 publication → v2 dépublication → v3 republication → v4 annulation reste une alternative, pas l'unique voie par défaut.
2. **Même clé, corps différents.** Deux corps différents pour une même clé, même correctement signés, constituent un conflit. Préserver l'événement initial en attente et les empreintes des deux corps, sans choisir entre eux ; bloquer la version, même après l'arrivée des versions précédentes. Le rejeu exact de l'un ou l'autre est reconnu comme répétition sans débloquer ni résoudre le conflit. Une résolution ultérieure doit être explicite, jamais automatique dans la simulation.

À titre de comparaison, le code SYGET actuel initialise un nouveau registre en version 1 ; sa première publication conserve cette version et l'annulation suivante l'incrémente, sous réserve des garde-fous de modification et sans événement intermédiaire. La lecture de `publier_seance` et `annuler_ou_supprimer_seance` montre donc que le chemin v1 → v2 peut être produit localement. Ce constat n'est ni un essai supplémentaire, ni une autorisation métier, ni une preuve que le récepteur distant accepte cette transition. Une signature de test ne prouve pas davantage les identités ou les droits.

**Scénarios proposés, non exécutés dans cette étape :**

- Exercer le helper **d'origine** avec publication v1 → annulation v2 et une reprogrammation liée en attente ; ne résoudre et débloquer que dans la branche hypothétique où la transition directe est autorisée. Dans la branche où elle ne l'est pas, ne pas résoudre l'origine ; le statut exact de refus ou d'attente reste à convenir.
- Recevoir l'annulation v2 avant v1 : conserver l'attente et ne pas débloquer la reprogrammation ; après arrivée et traitement contigu de v1, résoudre uniquement si la transition est autorisée et qu'aucun conflit ne bloque la version. Une annulation v4 isolée et le parcours alternatif v1–v4 doivent aussi être couverts.
- Recevoir une v2 en attente puis un second corps correctement signé de même clé et d'octets différents, par exemple avec un espace final et une signature fictive recalculée. Vérifier les deux empreintes, l'absence d'écrasement et d'effet v2, y compris après réception de v1. Rejouer exactement chacun des deux corps et vérifier que le conflit persiste sans effet supplémentaire ni résolution implicite.

Ces scénarios étaient alors des propositions non exécutées ; ils ont depuis été exercés dans le [nouveau patch synthétique](SIMULATIONS_HORS_LIGNE_INJS.md). Ils ne prouvent aucune inbox durable. Le comportement HTTP, la quarantaine persistante, les droits de résolution, la reprise initiale et la concurrence restent à concevoir séparément.

## Limites de taille et suite

Le parseur, identique à celui de `aa4b…`, conserve le plafond **262 144 octets** et la profondeur maximale de **64 conteneurs**. Le test SYGET déjà exécuté dans une base SQLite de test en mémoire a produit un corps fictif Outbox de **267 169 octets pour 900 attendus**, soit **5 025 octets** de plus ; son transport simulait `202` et aucun parseur INJS ni réseau n'était impliqué. Ce n'est pas un seuil universel d'effectif. Ne pas changer le plafond avant accord entre les parties sur la taille et le traitement des charges légitimes plus grandes. Les bornes exactes proposées dans la [revue précédente](REVUE_STATIQUE_PATCH_INJS_CORRECTIONS.md#3-bornes-à-convenir-et-à-tester-précisément) ne sont pas reproduites ici.

Pour la suite, préserver les copies locales et les anciens patchs de l'autre espace, faire trancher la transition métier et convenir d'une politique de taille. Les tests synthétiques ultérieurs sont détaillés séparément ; tout nouvel essai doit rester isolé. Aucun récepteur durable, droit QR, worker, concurrence PostgreSQL ou flux E2E n'est validé par cette revue.
