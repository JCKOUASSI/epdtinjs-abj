# Revue statique du diff INJS transmis par la conversation

> Cette revue concerne le patch antérieur reconstitué au SHA `f42d2609…`. Une [revue statique séparée](REVUE_STATIQUE_PATCH_INJS_CORRECTIONS.md) examine la reconstitution `aa4b4376…` ; les constats ci-dessous décrivent uniquement l'ancien code. Depuis, les tests purs d'un patch ultérieur et d'une [nouvelle simulation](SIMULATIONS_HORS_LIGNE_INJS.md) ont été exécutés dans une copie synthétique, distincte de l'arbre INJS rapporté.

## Périmètre et provenance

L'utilisateur a collé un diff puis joint `syget-offline-complet copie.patch.txt`, présenté comme le patch complet INJS depuis le HEAD rapporté `93e439ecc1611bdd9a1351b992b5794ffc67bdd7`. Il comprend 12 sections : le parseur pur, ses tests, le test Présences modifié et neuf fixtures fictives. La clé affichée dans les manifestes est une valeur publique de test, non un secret opérationnel ; `example.invalid` est également fictif.

La pièce jointe est une **transcription Markdown**, pas le fichier brut d'origine. Après extraction et correction ciblée de deux différences, une **reconstitution distincte** correspond au SHA-256 rapporté du patch complet, `f42d260906deba658ecdff253efcea347cab2abff1593f1a57a3cc02efa76dd7`. Cela vérifie la correspondance de cette reconstitution à l'empreinte communiquée, pas l'état réel de l'arbre INJS testé. Le patch antérieur `syget-offline-review.patch` n'a pas été fourni et son empreinte reste non vérifiée ici.

Cette revue porte sur l'ancien texte collé, non sur l'arbre effectivement testé dans l'autre espace. Lors de sa rédaction, aucun patch n'avait été appliqué au dépôt et aucun code ni test INJS du patch n'avait été exécuté ici. De petits contrôles indépendants de la bibliothèque standard Python ont confirmé le comportement de `json.loads` et de `UUID` mentionné ci-dessous. Les **106 tests Django** et les conditions des passages de l'autre espace restent rapportés ; depuis, les tests extraits d'un patch ultérieur et les [simulations séparées](SIMULATIONS_HORS_LIGNE_INJS.md) ont réussi sur [copies synthétiques aux protections incomplètes](AUDIT_CONFINEMENT_TESTS_SYNTHETIQUES.md). Pas de récepteur, d'activation QR ou d'E2E établi.

### Vérification de la pièce jointe et de la reconstitution

- La pièce jointe `.patch.txt` comprend des délimiteurs Markdown et une phrase explicative ; son SHA-256 est `6bad047900e9fde6b50419785a956a368dc70cdee160d0f3212bb6a951d46c32`. Le diff extrait tel quel a le SHA-256 `00c6d562b3a82883365607e567858b7a39bd4cfd9a8965c87e697a4faa8564de`. Aucun des deux n'est le SHA annoncé pour le patch brut.
- Deux différences précises ont été corrigées dans une **nouvelle copie**, sans modifier la pièce jointe : la docstring de contexte de `GeofenceSeanceEdtTests` avait été fermée dans la transcription alors qu'elle se poursuit dans la base ; la ligne du test `NaN` comportait deux antislashs devant les guillemets JSON, absents du blob de test annoncé. La reconstitution a alors le SHA-256 `f42d260906deba658ecdff253efcea347cab2abff1593f1a57a3cc02efa76dd7`, identique à l'empreinte rapportée.
- Les 12 chemins sont ceux attendus et les 11 blobs de nouveaux fichiers de la reconstitution concordent avec les préfixes Git annoncés. Les neuf fixtures sont **identiques octet pour octet** aux copies SYGET ; sur ces dernières, les sept empreintes de corps et leurs sept HMAC correspondent aux manifestes. Le parseur et les tests reconstitués sont identiques à ceux examinés dans la revue précédente.
- Le fichier Présences de base en cache a le blob `b29cfc5c6ed157804b6bef9dd179c7f1e98c12f0` annoncé par le diff. La comparaison des deux hunks à cette base, effectuée en mémoire après correction du contexte, donne le blob modifié annoncé `7266f6b`. Ce contrôle ne démontre pas le `git apply --check --cached` rapporté depuis INJS ni l'exécution des tests sur cet arbre.

Dans cet espace Arena, la pièce jointe reçue et la reconstitution sont conservées sous `artifacts/interop_injs/` comme copies **non versionnées**, sans application ni exécution ; elles ne sont pas incluses dans le dépôt Git publié. La concordance avec un SHA communiqué permet de comparer le contenu, mais ne prouve ni l'origine de l'empreinte ni l'état de l'environnement INJS.

## Constats historiques sur l'ancien patch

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

**Attention au seuil du nouveau parseur reconstitué :** il refuse les corps de plus de 256 Kio, selon sa [revue statique](REVUE_STATIQUE_PATCH_INJS_CORRECTIONS.md). Le test SYGET local `test_corps_outbox_900_attendus_depasse_limite_injs_rapportee` crée deux groupes et 900 étudiants fictifs dans la base de test ; la véritable Outbox produit **267 169 octets**, au-delà de **262 144 octets**. La réponse `202` est injectée par un faux transport, pas obtenue d'INJS. Ce scénario ne démontre pas les tailles réelles en exploitation ; il montre que ce seuil ne doit pas être considéré comme compatible sans accord et stratégie pour les charges légitimes plus grandes. Ne pas relever ou contourner aveuglément les garde-fous : convenir des limites et du protocole avant activation.

## Limites des tests visibles

- `_ReprogrammationOrigineMemoireDeTest` marque une origine résolue à la seule réception d'un événement de type `SEANCE_ANNULEE`. Le test envoie directement une annulation v4 sans démontrer l'application ordonnée de v1 à v3 ; il illustre une attente, pas la résolution métier ni une inbox durable. Pour une future intégration, valider le statut, la structure et l'UUID d'origine, et définir quand une annulation est effectivement appliquée, y compris les règles de bootstrap.
- `_vecteur_cycle` prend ses en-têtes dans le manifeste et le test les compare à cette même source : cette assertion est tautologique. La vérification du parseur examine néanmoins signature, type et clé. Les tests visibles ne comparent pas les octets aux champs `sha256` des manifestes. Les contrôles indépendants mentionnés plus haut portent seulement sur les copies SYGET.
- Le diff montre un test du retard à la borne et une clôture directement répétée. Il ne démontre ni l'exécution du worker planifié ni la propagation nominative des absences.

## Points positifs et suite

Le parseur visible vérifie le HMAC des octets bruts avec `hmac.compare_digest` avant de parser, rejette les clés JSON dupliquées et recoupe les en-têtes avec le corps signé. Il refuse les versions booléennes et ne fabrique pas de champs métier facultatifs. Cela ne prouve pas l'identité des participants, l'autorisation QR ou la sécurité d'un futur adaptateur HTTP, notamment pour les en-têtes dupliqués déjà fusionnés en amont.

Conserver les trois patchs antérieurs intacts. La [revue du diff `aa4b…` reconstitué](REVUE_STATIQUE_PATCH_INJS_CORRECTIONS.md) décrit les corrections visibles, les divergences du collage et les points alors ouverts dans les simulations ; la [revue du patch ultérieur](REVUE_STATIQUE_PATCH_INJS_HELPER.md) distingue le correctif du helper de boîte des limites restantes. Convenir des limites de taille avec les deux systèmes. Les essais complémentaires devront rester sur données fictives dans un environnement réellement isolé. Ne pas activer de récepteur ou de flux réel et ne pas contourner les gardes QR.
