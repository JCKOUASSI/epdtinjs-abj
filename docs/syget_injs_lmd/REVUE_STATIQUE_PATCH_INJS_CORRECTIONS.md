# Revue statique du patch INJS de corrections

> Cette revue historique porte sur la reconstitution `aa4b4376…`. Le patch ultérieur `2676e48f…` a été [revu statiquement](REVUE_STATIQUE_PATCH_INJS_HELPER.md), puis ses **25 tests purs extraits** ont réussi dans une copie synthétique distincte. Un [nouveau patch de simulation](SIMULATIONS_HORS_LIGNE_INJS.md) y réussit **38 tests purs**. Les constats ci-dessous décrivent uniquement l'ancien code et pas l'arbre INJS réel.

## Provenance et contrôles

L'utilisateur a transmis **dans la conversation** un diff présenté comme le contenu brut de `syget-offline-review-fixes.patch`, basé sur `93e439ecc1611bdd9a1351b992b5794ffc67bdd7`, avec un SHA-256 annoncé `aa4b4376ae9698aab9edfda7919679c823d9f44144806b0a6e4b4305bb92fecc`. Il n'y a pas de pièce jointe du fichier brut dans cet espace. Le collage comporte des divergences visibles : **ne pas le copier aveuglément comme patch exécutable**.

Une copie **reconstituée**, distincte des artefacts précédents, a été assemblée à partir du patch antérieur reconstitué au SHA `f42d2609…` et des nouveaux parseur et tests transcrits du message. Elle utilise le contexte Présences et les neuf fixtures de l'ancienne reconstitution ; les antislashs superflus devant les guillemets des nouveaux tests ont été retirés. Le fichier local non versionné `artifacts/interop_injs/syget-offline-review-fixes-reconstitue.patch` mesure **62 903 octets** et son SHA-256 est **exactement** `aa4b4376ae9698aab9edfda7919679c823d9f44144806b0a6e4b4305bb92fecc`.

Cela confirme que **cette reconstitution** correspond au digest communiqué, pas que le fichier original a été reçu, que l'empreinte a une provenance indépendante ou que l'arbre INJS effectivement testé est identique. Les deux anciens patchs sont rapportés inchangés ; les copies précédemment conservées ici n'ont pas été modifiées. Le patch `a8dc8622…` n'a toujours pas été reçu.

### Divergences visibles dans le collage

- Le contexte de `GeofenceSeanceEdtTests` y ferme la docstring ; dans la base INJS mise en cache et la reconstitution précédente, elle continue. L'utilisateur a précisé que cette classe est du contexte inchangé, et non une modification du patch.
- Huit antislashs devant des guillemets apparaissent dans les littéraux Python de quatre lignes de test. Leur retrait ne change pas les octets produits par ces littéraux Python, mais change le blob et le fichier de patch. La version sans ces antislashs correspond au préfixe de blob `28c5129` annoncé.
- Dans la ligne collée de `cloture.json`, `contexte_academique.module.syget_id` vaut la chaîne `"810001"`, alors que la fixture locale et la reconstitution concordante portent le nombre `900001`. Une variante locale ne changeant **que ce champ** produit le blob `9b06312…`, le SHA-256 `970ede69b44169d7a048a09feba8fc699d581020b05a6564adf0fbf75e2149ec` et le HMAC fictif `sha256=ee9b8005a2382d1aa527874b27c347da788f11f298ee80cdf493848416c0f880`. Ils ne correspondent ni au blob `05061a0` affiché ni au SHA `a7654eef…` et au HMAC `f152b6a5…` du manifeste. La reconstitution utilise la fixture précédente `900001`, dont blob, SHA et HMAC correspondent.

Ces points sont des différences de transcription observées, pas la preuve que les fichiers de l'autre espace ont été modifiés. L'utilisateur confirme depuis que le `810001` venait du collage : selon sa vérification des fichiers bruts, les trois anciens patchs contiennent `900001` et le SHA de `cloture.json` concorde avec le manifeste. Ici, seule la fixture reconstituée a été vérifiée directement. La reconstitution utilise l'ancien contenu validé, ce n'est pas une capture octet pour octet du message.

### Vérifications effectuées sans exécution INJS

- Les **12 sections** sont lisibles par `git apply --numstat`, ce qui ne constitue ni une application ni un `git apply --check --cached`. La section Présences est identique à celle de la reconstitution antérieure.
- Les **11 préfixes de blobs** des nouveaux fichiers concordent, dont `37d1672` pour le parseur et `28c5129` pour les tests. Les neuf fixtures reconstituées sont identiques aux copies SYGET ; les sept SHA-256 et HMAC fictifs des manifestes concordent.
- L'analyse syntaxique AST distingue **24 fonctions de test** dans le fichier reconstitué. Ce décompte ne démontre pas leur exécution ou leur réussite. Les 24 tests purs et le `git apply --check --cached` de cette version restent **rapportés depuis INJS**, pas reproduits ici. Lors de cette revue, aucun code ni test INJS n'avait été exécuté, aucun patch appliqué et aucun service ou QR réel contacté ; les essais ultérieurs concernent des copies synthétiques séparées.

## Corrections visibles dans le parseur et les simulations

Le parseur reconstitué vérifie toujours le HMAC sur les octets bruts. Il rejette les constantes non finies et utilise `parse_float` puis `math.isfinite` pour les flottants tels que `1e999` et `-1e999` ; il compare l'UUID directement à `str(UUID(...))`. Il limite les corps à **262 144 octets** et la profondeur JSON à **64 conteneurs**, racine comprise, et transforme les erreurs `ValueError`/`RecursionError` lors du décodage en refus maîtrisé. Les tests visibles utilisent notamment des signatures fictives pour les nombres non finis, les UUID non canoniques et les dépassements. Il s'agit d'une revue statique, pas de résultats de tests reproduits.

La simulation de boîte conserve la première v2 en attente, enregistre une deuxième v2 contradictoire et bloque le drainage automatique à l'arrivée de v1. La simulation d'origine ne résout plus une annulation v4 isolée ; elle attend le parcours fictif ordonné de v1 à v4. Ces améliorations ne constituent pas une inbox durable, transactionnelle ou concurrente.

## Points ouverts issus de cette revue

### 1. Un conflit en attente peut encore être contourné dans le helper de test

Dans `_BoiteMemoireDeTest.recevoir` (lignes 58–96 du fichier reconstitué), deux v2 contradictoires reçues avant v1 créent bien un conflit. Après l'arrivée de v1, la version courante vaut 1 et le drainage de la v2 en attente est bloqué. **Par lecture statique**, une troisième v2 valide avec une clé distincte, par exemple un type `SEANCE_CLOTUREE` correctement signé, n'entre plus dans le bloc `version > courante + 1` : elle est directement appliquée, sans consultation de `conflits_versions`, tandis que la première v2 reste en attente. Ce scénario n'a pas été exécuté ici.

De plus, la deuxième v2 est enregistrée dans `octets_par_cle` avant l'exception de conflit. Son rejeu identique rencontre d'abord cette table et retourne `REJEU_IDENTIQUE`, sans indiquer que la version est toujours en conflit. Ce retour de simulation ne doit pas être assimilé à un accusé d'application.

Ajouter dans l'autre espace des tests fictifs de rejeu du message contradictoire et de troisième v2 après v1 ; préserver le blocage et les preuves du conflit jusqu'à une résolution explicite. Ce constat concerne **uniquement le helper de test**, pas un récepteur de production établi.

### 2. Parcours d'origine figé sur un seul exemple

`_ReprogrammationOrigineMemoireDeTest` ne marque l'origine résolue que si l'historique est exactement publication → dépublication → republication → annulation. C'est suffisant pour illustrer le vecteur v1–v4, pas une règle générale de cycle. Le service SYGET peut notamment émettre une annulation v2 après publication v1, sous ses gardes métier ; ce helper ne résoudrait pas cette origine malgré un ordre contigu. Les rejeux, conflits, dépendances et règles de bootstrap d'une future inbox restent à concevoir séparément.

### 3. Bornes à convenir et à tester précisément

Les tests visibles exercent un dépassement de taille et un JSON avec **65 tableaux plus l'objet racine**, soit 66 niveaux selon le compteur du parseur. Ils ne vérifient pas les deux côtés exacts des limites. Une fois le contrat arrêté, ajouter des corps fictifs signés de tailles exactement `limite - 1`, `limite` et `limite + 1`, des profondeurs exactement 64 et 65 avec la racine comptée, ainsi que des crochets/guillemets échappés dans des chaînes et des entiers trop longs. Ne pas présenter ces tests proposés comme déjà exécutés.

Le test SYGET sur SQLite en mémoire produit une séance fictive à **900 attendus, 267 169 octets**, soit **5 025 octets au-dessus** du plafond actuellement codé. Le transport simulé retourne `202` sans contacter INJS ; ce nombre d'étudiants n'est pas un seuil universel. Il faut un plafond et une stratégie de traitement convenus entre les deux systèmes et l'infrastructure, sans supprimer aveuglément les protections. La fragmentation ou la pagination changerait le contrat et doit préserver instantané, intégrité et idempotence.

Si un futur destinataire refuse une charge trop grande, il faudra décider du statut, de la quarantaine, de la supervision et de la reprise sans accepter silencieusement une charge non traitée. L'Outbox SYGET actuelle classe toute réponse non `2xx` en échec, ignore `next_retry_at` lors de la sélection et poursuit les événements suivants ; une réponse HTTP réelle d'INJS n'a pas été testée.

## Suite

Conserver les copies séparées. Le patch ultérieur `syget-offline-review-helper.patch` a été décodé et sa [revue statique](REVUE_STATIQUE_PATCH_INJS_HELPER.md) précise les points corrigés à cette étape. Ses 25 tests extraits puis les 38 tests d'un [nouveau patch distinct](SIMULATIONS_HORS_LIGNE_INJS.md) ont depuis réussi sur [copies synthétiques aux protections incomplètes](AUDIT_CONFINEMENT_TESTS_SYNTHETIQUES.md) ; aucun arbre INJS n'a été modifié ici. Convenir des limites et garder tout essai sur données fictives dans un environnement isolé. Aucune connexion, suppression de garde QR, exécution en production ou validation E2E n'est autorisée ou démontrée par ces diffs.
