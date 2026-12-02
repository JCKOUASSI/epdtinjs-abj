# Retour de revue INJS et précision sur le parcours v1–v4

## Ce qui est rapporté depuis l'autre espace

L'utilisateur a relayé une revue hors ligne menée sur la branche INJS `arena/8b6a41c1-backend-injs2026`, au HEAD **`730c7988818263354e7761e82918ff1cceb0943c`**. Ce HEAD est **rapporté pour la revue**, pas présenté comme un commit sur lequel des tests auraient été exécutés. L'état suivi de l'arbre aurait été préservé ainsi que les anciens patchs non suivis ; cet état n'est pas directement vérifié depuis SYGET.

Selon le retour, les **trois fichiers séparés** ont été reçus, pas l'archive ZIP : les tailles et empreintes de la consigne et du manifeste concordent ; le patch reçu avec un suffixe supplémentaire `.patch.txt` mesure **94 834 octets** et son SHA-256 correspond à `46e528f5bb9784b7b13d694a151f24775c87ed4601a779ef036179f5a474ca68`. Ce suffixe ne modifie pas les octets hachés. Le SHA-256 de l'archive **`a43097b8…` n'a pas pu être vérifié dans l'autre espace** ; le retour ne doit pas être présenté comme une réception du ZIP lui-même. La [consigne originale](CONSIGNE_REVUE_CONFLITS_ESPACE_INJS.md) est conservée à l'identique dans le dépôt et l'archive, avec le SHA-256 `2579a766133743b46f27bd606e92755b054150c7d868a3dcbdd145ee7421e3f2` ; son indication « envoi et revue non encore constatés » correspond à sa date de préparation. Le présent document en actualise le statut sans modifier ses octets.

La revue indique que la référence `2c7869…` est présente avec l'empreinte attendue, que **11 des 12 sections** sont identiques, que seuls les tests purs changent et que les empreintes du fichier de tests, les **27 méthodes conservées à AST identique**, les **10 méthodes ajoutées** et les sept SHA des fixtures inscrits aux manifestes concordent. Elle rapporte aussi le blocage des conflits et la conservation des empreintes et du premier événement dans la proposition, ainsi que les deux hypothèses d'annulation directe sans décision métier. `git apply --check`, puis l'application, auraient réussi uniquement dans une copie synthétique neuve **hors dépôt**, après vérification du blob de base ; aucun patch n'aurait été appliqué à l'arbre INJS.

**Aucun test n'a été exécuté dans cet espace pendant cette revue**, faute de preuve suffisante d'isolation système contre le réseau et les sous-processus natifs. Aucun nombre de tests exécutés ou code de sortie ne lui est attribué. C'est un arrêt conforme à la consigne, pas un échec de test ni une preuve de confinement. Aucun service, base de données ou flux INJS n'aurait été sollicité.

## Précision sur le test v1–v4 déjà présent

Le retour signale ne pas avoir trouvé de test de la séquence d'état complète. Après relecture du fichier du patch `46e528…`, la méthode **`test_annulation_v4_seule_ne_resout_pas_l_origine_metier`**, aux lignes **812–857** du fichier de tests proposé, couvre déjà un cas particulier :

1. Une reprogrammation attend son origine ; l'annulation **v4 arrive avant v1** et reste en attente.
2. La publication v1, la dépublication v2 et la republication v3 arrivent ensuite. La réception de v3 permet au helper de drainer la v4 en attente.
3. Le test vérifie l'ordre observé **publication → dépublication → republication → annulation → reprogrammation**, la résolution de l'origine et le vidage des attentes.

Cela couvre donc une **séquence d'état simulée** v1–v4 après réception désordonnée, et pas seulement les fixtures. Le nom du test met surtout l'accent sur la v4 isolée, ce qui peut masquer sa seconde partie. En revanche, ce test ne reçoit **pas** les quatre événements dans l'ordre v1, v2, v3, v4, ni ne constitue un E2E applicatif. Sa réussite figurait déjà dans le passage local de **37 tests** de la proposition, pas dans la revue statique de l'autre espace.

## Complément exécuté ici, sans changer le patch transmis

Lors des premiers essais ici, deux méthodes supplémentaires ont été ajoutées **uniquement à deux copies synthétiques SYGET** : une pour la réception v1→v2→v3→v4, l'autre pour la v4 reçue avant v1. Pour chacune, les deux valeurs du booléen de simulation d'annulation directe sont exercées. Les assertions vérifient les UUID, versions et types observés, l'attente de la reprogrammation, l'absence de résolution avant v4 et la résolution après v4.

| Copie locale distincte | Résultat | Portée |
| --- | --- | --- |
| Helper du patch reçu `2c7869…` + 2 méthodes | **29 réussis**, 0 échec, 0 erreur, 0 ignoré ; processus et commande `0`. | Les 27 méthodes d'origine restent identiques en AST. Ce passage est distinct des 29 tests de caractérisation antérieurs. |
| Proposition `46e528…` + les mêmes 2 méthodes | **39 réussis**, 0 échec, 0 erreur, 0 ignoré ; processus et commande `0`. | Les 37 méthodes de la proposition restent identiques en AST ; ces deux tests ne figurent **pas** dans le patch transmis. |

Les tests purs ont été exécutés ici dans des copies temporaires distinctes, avec namespace réseau, Landlock ABI 2 et seccomp ; aucun Django, SQLite ou service n'a été utilisé. **Leur confinement complet n'était cependant pas démontré** : une sonde ultérieure a pu changer avec `chmod` le mode d'un canari fictif hors périmètre. Elle ne montre pas qu'un test antérieur a modifié des métadonnées. Voir l'[audit du lanceur et la sonde distincte](AUDIT_CONFINEMENT_TESTS_SYNTHETIQUES.md). Les fichiers de tests complets et journaux locaux restent **hors Git** sous `artifacts/interop_injs/.travail-synthetique-injs-helper/suite-finale-2c7869/` : `15-parcours-recu-29.log` et `16-parcours-proposition-39.log`. Les passages **29, 37 et 39** ne s'additionnent pas et ne vérifient pas l'arbre INJS réel. Le patch `46e528…` et l'archive `a43097b8…` n'ont pas été modifiés.

Après le feu vert, un [complément transmissible avec le fragment exact et une consigne de revue](CONSIGNE_COMPLEMENT_PARCOURS_V1_V4_INJS.md) a été préparé ; sa réception et sa revue statique dans l'espace INJS sont désormais rapportées ci-dessous. Le fragment compte **3 736 octets**, SHA-256 `373a1c40077a442e7e3bf786c26c1376a8a4d1bd9956603c41ef41fa62985c50`. À partir des deux patchs vérifiés dans deux nouvelles copies hors dépôt, l'assemblage du fragment a reconstitué à l'identique les fichiers de tests précédents ; les AST initiaux sont inchangés hors deux tests et une méthode auxiliaire. Dans deux nouvelles [copies d'exécution aux protections incomplètes](AUDIT_CONFINEMENT_TESTS_SYNTHETIQUES.md) ici, les suites ont de nouveau donné **29 réussis** et **39 réussis**, sans échec, erreur ou test ignoré, processus et commande à `0`. Ces répétitions ne s'ajoutent pas aux passages précédents et ne sont pas une exécution INJS. Les éléments de preuve locaux du fragment final sont `20-preparation-complement-final.json`, `21-complement-final-recu-29.log` et `22-complement-final-proposition-39.log` dans le même dossier hors Git.

## Retour INJS rapporté sur le complément

L'utilisateur rapporte que le complément a été reçu et **examiné statiquement**, toujours au HEAD INJS `730c798…`. Le fragment reçu mesure **3 736 octets** et son SHA-256 concorde avec `373a1c40077a442e7e3bf786c26c1376a8a4d1bd9956603c41ef41fa62985c50`. Les deux références cumulatives ont été vérifiées dans des copies synthétiques temporaires distinctes, avec le blob de base attendu et un `git apply --check` réussi ; aucune application n'est rapportée dans l'arbre INJS.

L'assemblage temporaire exclusif du fragment a donné les identités annoncées : **42 414 octets**, SHA-256 `c2947764…1085b7c1` et **29 méthodes de test** avec `2c7869…` ; **63 767 octets**, SHA-256 `d5f64e1d…7dff738` et **39 méthodes de test** avec `46e528…`. Les méthodes préexistantes sont rapportées identiques à l'AST. À la lecture, les deux méthodes ajoutées couvrent la réception ordonnée v1→v4 et v4 en avance drainée après v3, sous les deux valeurs du booléen ; elles comblent la lacune de couverture relevée **pour ces simulations**, sans trancher la règle métier.

**Aucun test n'a été lancé pendant cette revue du complément**, faute de confinement système démontré. Les nombres 29 et 39 ci-dessus sont des **méthodes identifiées statiquement**, pas des réussites INJS ; les réussites mentionnées dans la consigne sont celles des copies SYGET décrites plus haut. La branche, le HEAD, l'état suivi et les anciens fichiers seraient inchangés ; les copies temporaires auraient été supprimées. Ces faits sont rapportés par l'autre espace, non vérifiés directement ici. Le ZIP externe annoncé à **18 745 octets** n'était toujours pas disponible et son SHA n'a pas été vérifié dans cet espace.

La consigne du complément et le fragment sont conservés tels que transmis. La phrase de la consigne indiquant que la réception n'était pas encore confirmée reflète sa **préparation** ; ce retour en actualise le statut sans en changer les octets.

Ces cas ne tranchent ni l'autorisation métier de l'annulation directe, ni le sort des conflits découverts après application, ni la politique des charges supérieures au plafond. Aucun résultat ne prouve une inbox durable, une concurrence maîtrisée, un droit QR ou un E2E SYGET–INJS.
