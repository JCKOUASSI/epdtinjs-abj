# Revue statique du patch INJS du helper

## Réception et niveau de preuve

L'utilisateur a transmis dans la conversation sept blocs Base64 du patch compressé en gzip. Les six premiers comportent chacun 2 400 caractères. Après concaténation dans l'ordre, décodage Base64 strict et décompression, la copie locale non versionnée `artifacts/interop_injs/syget-offline-review-helper.patch` mesure **66 242 octets** ; son SHA-256 calculé ici est exactement **`2676e48ffba50501e2424928094bbf3924169cbe42bd4ab01441f63221f5c051`**, égal à l'empreinte annoncée. La correspondance assure l'intégrité par rapport à l'empreinte communiquée, pas l'identité de l'arbre effectivement testé ni une provenance indépendante. Les anciennes copies locales n'ont pas été modifiées.

Le patch contient bien les **12 chemins** annoncés : une modification de `backend/presences/test_seances_edt.py`, le **nouveau fichier** `backend/edts/moteur/contrat_syget_pur.py`, le nouveau `backend/edts/tests/test_contrat_syget_pur.py` et les neuf fixtures et manifestes sous `backend/edts/tests/fixtures/syget/`. Le parseur est donc inclus et n'a pas à préexister à la base. Il est situé hors du répertoire de tests ; aucune modification de modèle, migration, endpoint ou garde QR ne figure dans ces sections.

Les 11 préfixes de blobs des nouveaux fichiers concordent avec leur contenu. Les neuf fixtures et manifestes sont identiques octet pour octet aux copies synthétiques SYGET ; les SHA-256 et HMAC fictifs des sept corps concordent avec les manifestes. Dans ce patch décodé, `cloture.json` porte bien l'entier `module.syget_id` **`900001`**. L'utilisateur indique que les fichiers bruts des trois patchs antérieurs portent aussi cette valeur ; ces originaux n'ont pas été hachés ici.

Le seul fichier source différent de la reconstitution précédente `aa4b4376…` est `backend/edts/tests/test_contrat_syget_pur.py` : les 11 autres sections de diff, y compris le parseur, le test Présences et les neuf fixtures, sont identiques. L'AST du nouveau fichier présente **25 méthodes `test_`**, au lieu de 24 dans la reconstitution précédente ; ce décompte ne prouve pas leur réussite. Les **25 tests purs réussis, 0 échec, 0 ignoré**, avec processus et commande englobante à `0`, restent le résultat **rapporté par l'utilisateur**, non exécuté ici. Le premier essai ayant révélé le contournement reste documenté dans le [rapport](RAPPORT_INJS_TESTS_LOCAUX.md).

## Contrôle d'applicabilité limité, sans application

L'arbre public complet du commit INJS `93e439ecc1611bdd9a1351b992b5794ffc67bdd7` a été consulté en lecture seule : le blob de `backend/presences/test_seances_edt.py` est `b29cfc5c6ed157804b6bef9dd179c7f1e98c12f0`, identique à la copie locale en cache, et les 11 chemins ajoutés sont absents de cet arbre. Leurs parents existants sont des répertoires Git. Sur une copie temporaire ne contenant que ce fichier de base, `git apply --check` a accepté les 12 sections ; le fichier de contexte et l'unique fichier du répertoire sont restés inchangés. Ce contrôle n'est **pas** un `--check --cached` sur l'index INJS réel et ne garantit pas la compatibilité avec un arbre de travail modifié. Le patch n'a été appliqué nulle part, et aucun code ni test INJS n'a été exécuté ici.

## Correction visible : troisième v2 dans la boîte de test

Dans `_BoiteMemoireDeTest.recevoir` (lignes 58–101 du fichier de tests inclus), une version déjà présente dans `conflits_versions` est désormais vérifiée avant le chemin d'application directe : une troisième v2 de clé distincte est ajoutée aux preuves du conflit, son empreinte est conservée et une exception est levée sans remplacer l'événement en attente ni produire d'effet. Le test aux lignes 426–498 décrit la séquence modification v2 → dépublication v2 contradictoire → publication v1 → troisième v2 et vérifie le maintien du blocage. Cette conclusion résulte d'une **lecture statique**.

Le rejeu exact de la dépublication contradictoire renvoie toujours `REJEU_IDENTIQUE`, et le test vérifie qu'il ne débloque pas le conflit. Ce libellé ne distingue pas, à lui seul, une réception appliquée d'une réception en attente ou conflictuelle ; il ne doit pas être transposé en accusé `2xx` d'application ou d'acceptation d'une future inbox.

## Deux points distincts à clarifier

### L'annulation v2 n'exerce pas le helper d'origine

Le nouveau test aux lignes 500–531 construit une publication v1 puis une annulation synthétique v2 et les remet à **`_BoiteMemoireDeTest`**. Il vérifie les effets et la version dans cette boîte, mais n'exerce **pas** `_ReprogrammationOrigineMemoireDeTest` ni le déblocage d'une reprogrammation en attente.

Ce second helper, lignes 109–170, est inchangé depuis `aa4b…` : il ne place une origine dans `annulees_resolues` que si l'historique est exactement publication → dépublication → republication → annulation. Par lecture statique, une publication v1 suivie d'une annulation v2 peut être observée dans ce helper sans satisfaire cette condition ; une reprogrammation liée à cette origine resterait en attente. Il s'agit d'une limite de **simulation**, non d'un défaut démontré d'un récepteur de production. La politique de résolution, les règles de bootstrap et les autres historiques légitimes restent à convenir avant de généraliser ce test.

### Même clé, octets différents pendant une attente

Le test existant aux lignes 402–413 vérifie le rejet d'octets différents pour une même clé **après** application de la publication. Il ne couvre pas ce cas lorsque la première version est en attente. Par lecture statique, si une modification v2 est en attente puis qu'un second corps v2 correctement signé a la même clé mais des octets différents, `recevoir` lève bien une exception, mais ne renseigne pas `conflits_versions` pour cette contradiction. Sans autre conflit, l'arrivée ultérieure de v1 draine et applique la première v2. Par exemple, un espace JSON final et une signature fictive recalculée suffisent à produire des octets différents tout en conservant la même enveloppe. Ce scénario n'a pas été exécuté ici.

Il faut décider explicitement si la politique souhaitée rejette/quarantaine uniquement le second corps ou bloque aussi la version en attente jusqu'à résolution, puis tester cette décision avec des données fictives. Dans tous les cas, cette classe est une simulation éphémère : elle ne démontre ni traçabilité durable des contradictions, ni transaction, ni comportement d'un endpoint.

## Limites de taille et suite

Le parseur, identique à celui de `aa4b…`, conserve le plafond **262 144 octets** et la profondeur maximale de **64 conteneurs**. Le test SYGET déjà exécuté dans une base SQLite de test en mémoire a produit un corps fictif Outbox de **267 169 octets pour 900 attendus**, soit **5 025 octets** de plus ; son transport simulait `202` et aucun parseur INJS ni réseau n'était impliqué. Ce n'est pas un seuil universel d'effectif. Ne pas changer le plafond avant accord entre les parties sur la taille et le traitement des charges légitimes plus grandes. Les bornes exactes proposées dans la [revue précédente](REVUE_STATIQUE_PATCH_INJS_CORRECTIONS.md#3-bornes-à-convenir-et-à-tester-précisément) ne sont pas reproduites ici.

Pour la suite, clarifier les deux points de simulation ci-dessus, préserver les quatre copies locales et les anciens patchs de l'autre espace, puis convenir d'une politique de taille. Tout essai éventuel doit rester isolé et synthétique. Aucun récepteur durable, droit QR, worker, concurrence PostgreSQL ou flux E2E n'est validé par cette revue.
