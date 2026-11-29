# Revue statique du diff INJS transmis par la conversation

## Périmètre et provenance

L'utilisateur a collé un diff présenté comme le patch complet INJS, depuis le HEAD rapporté `93e439ecc1611bdd9a1351b992b5794ffc67bdd7`. Il comprend 12 sections : le parseur pur, ses tests, le test Présences modifié et neuf fixtures fictives. La clé affichée dans les manifestes est une valeur publique de test, non un secret opérationnel ; `example.invalid` est également fictif. Le fichier `syget-offline-complet.patch` lui-même n'est pas joint ; son SHA-256 **rapporté**, non vérifié sur le fichier original ici, est `f42d260906deba658ecdff253efcea347cab2abff1593f1a57a3cc02efa76dd7`. Le patch antérieur `syget-offline-review.patch` et son empreinte rapportée restent également non vérifiés dans cet espace.

Cette revue porte sur le texte collé, non sur l'arbre effectivement testé dans l'autre espace. Aucun patch n'a été appliqué au dépôt et aucun code ni test INJS du patch n'a été exécuté ici. De petits contrôles indépendants de la bibliothèque standard Python ont confirmé le comportement de `json.loads` et de `UUID` mentionné ci-dessous. Les **21 tests purs et 106 tests Django** restent des résultats rapportés, pas des résultats reproduits. Pas de récepteur, d'activation QR ou d'E2E établi.

### Contrôles de cohérence limités

- Après transcription, les blobs Git reconstruits du parseur et du test pur ont respectivement les préfixes `d7f5cd8` et `8407aef` indiqués dans le diff. Les neuf préfixes Git indiqués pour les fixtures correspondent aux neuf fixtures locales SYGET. Sur ces copies **SYGET**, les empreintes des sept corps et leurs sept HMAC correspondent à leurs manifestes. Cela ne vérifie pas les octets des fichiers originaux INJS.
- Une reconstruction locale à partir des extraits et des fixtures SYGET ne reproduit pas le SHA-256 annoncé pour le fichier complet. Ce n'est **pas une preuve que l'original est altéré** : la transcription et la reconstruction ne garantissent pas un transfert octet pour octet. Les fichiers originaux sont nécessaires pour vérifier leur empreinte.
- Un contexte du diff collé ne correspond pas au fichier de base INJS mis en cache au commit indiqué. L'en-tête du diff annonce le blob de base `b29cfc5`, qui correspond à cette copie (`b29cfc5c6ed157804b6bef9dd179c7f1e98c12f0`). La ligne de docstring de `GeofenceSeanceEdtTests` est fermée par `"""` dans le texte collé, alors que la docstring se poursuit dans la base. En remplaçant **uniquement en mémoire** ce contexte par celui de la base, les deux hunks concordent avec celle-ci et le contenu modifié reconstruit a le préfixe Git annoncé `7266f6b`. Ce constat concerne la copie collée, pas le fichier original : il ne contredit pas à lui seul le `git apply --check --cached` rapporté depuis INJS.

## Points à corriger avant d'envisager un branchement

### 1. JSON : un exposant extrême devient une valeur non finie

Dans `backend/edts/moteur/contrat_syget_pur.py`, lignes 84–92 du code transcrit, `parse_constant` rejette `NaN` et `Infinity`, mais `json.loads` convertit par défaut `1e999` et `-1e999` en `inf` et `-inf` sans appeler ce crochet. Dans un corps muni d'un **HMAC valide**, une telle valeur dans un champ additionnel peut donc franchir cette validation. Le test associé, lignes 236–241 de `test_contrat_syget_pur.py`, ne couvre que `NaN`.

Définir une politique numérique explicite et rejeter les flottants non finis, y compris après conversion ; ajouter des tests signés pour `1e999`, `-1e999`, `NaN` et les deux infinis, y compris dans un objet imbriqué. Si des bornes ou une précision décimale sont nécessaires, les convenir séparément avec l'émetteur. Ceci n'est pas une vulnérabilité d'un endpoint existant : aucun endpoint utilisant ce parseur n'est établi.

### 2. Conflit de version en attente écrasé dans la simulation

Dans `_BoiteMemoireDeTest.recevoir`, lignes 65–73 du test transcrit, la détection de conflit compare la version à la dernière **appliquée**, puis une version en avance est stockée par `en_attente[uuid][version]`. Scénario statiquement déduit : recevoir `SEANCE_MODIFIEE` v2 puis `SEANCE_DEPUBLIEE` v2 avant v1 crée deux clés d'idempotence différentes ; la deuxième valeur écrase silencieusement la première en attente. Après réception de v1, seule la seconde est appliquée, tandis qu'un rejeu de la première peut être qualifié de rejeu identique.

Le test de conflit actuel, lignes 390–419, ne couvre que l'arrivée d'un événement contradictoire **après** application de la même version. Cette observation vise un **helper de test en mémoire**, pas une inbox de production. Ajouter le cas « deux v2 contradictoires avant v1 » et conserver/détecter le conflit sans écrasement ; distinguer dans les résultats un rejeu encore en attente d'un événement appliqué. Une future inbox doit traiter cette règle transactionnellement par émetteur authentifié, UUID et version, y compris dans ses files d'attente.

### 3. Canonicalisation de l'UUID insuffisante

Lignes 99–107 du parseur transcrit, `str(UUID(identifiant)) != identifiant.lower()` accepte une représentation majuscule de l'UUID. La clé d'idempotence et le dictionnaire de simulation utilisent ensuite la chaîne originale : un même UUID logique en majuscules et minuscules peut donc avoir deux clés distinctes si les corps et en-têtes sont correctement signés. L'émetteur SYGET inspecté émet la forme `str(uuid)` minuscule.

Soit exiger la forme canonique minuscule exacte, compatible avec les vecteurs actuels, soit définir explicitement une normalisation et une unicité sur l'UUID normalisé. Dans les deux cas, vérifier le HMAC sur les octets reçus avant toute normalisation et tester les variantes après re-signature avec la clé fictive.

### 4. Erreurs JSON et limites de ressources

Le bloc de décodage ne traduit que `UnicodeDecodeError` et `json.JSONDecodeError`. Selon le Python utilisé, un entier JSON trop long peut lever `ValueError` et une structure trop imbriquée `RecursionError` ; ces erreurs ne deviennent pas automatiquement `ContratSygetInvalide`. La vérification HMAC précède le décodage, mais un futur endpoint aurait aussi à limiter la taille du corps avant de le charger et de le hacher.

Fixer des limites de taille et de complexité adaptées au contrat et s'assurer que les erreurs de décodage prévues deviennent un refus maîtrisé au bon niveau. Tester ces limites avec des données et signatures fictives. Ne pas interpréter les champs facultatifs comme des autorisations.

## Limites des tests visibles

- `_ReprogrammationOrigineMemoireDeTest` marque une origine résolue à la seule réception d'un événement de type `SEANCE_ANNULEE`. Le test envoie directement une annulation v4 sans démontrer l'application ordonnée de v1 à v3 ; il illustre une attente, pas la résolution métier ni une inbox durable. Pour une future intégration, valider le statut, la structure et l'UUID d'origine, et définir quand une annulation est effectivement appliquée, y compris les règles de bootstrap.
- `_vecteur_cycle` prend ses en-têtes dans le manifeste et le test les compare à cette même source : cette assertion est tautologique. La vérification du parseur examine néanmoins signature, type et clé. Les tests visibles ne comparent pas les octets aux champs `sha256` des manifestes. Les contrôles indépendants mentionnés plus haut portent seulement sur les copies SYGET.
- Le diff montre un test du retard à la borne et une clôture directement répétée. Il ne démontre ni l'exécution du worker planifié ni la propagation nominative des absences.

## Points positifs et suite

Le parseur visible vérifie le HMAC des octets bruts avec `hmac.compare_digest` avant de parser, rejette les clés JSON dupliquées et recoupe les en-têtes avec le corps signé. Il refuse les versions booléennes et ne fabrique pas de champs métier facultatifs. Cela ne prouve pas l'identité des participants, l'autorisation QR ou la sécurité d'un futur adaptateur HTTP, notamment pour les en-têtes dupliqués déjà fusionnés en amont.

Conserver les deux patchs existants intacts, obtenir les fichiers originaux si leur provenance octet pour octet doit être vérifiée, puis faire corriger et tester séparément les points ci-dessus sur données fictives dans un environnement réellement isolé. Fournir un **nouvel artefact distinct**, sans secret ni donnée personnelle. Ne pas activer de récepteur ou de flux réel et ne pas contourner les gardes QR.
