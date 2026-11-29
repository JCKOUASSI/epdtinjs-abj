# Revue statique du patch INJS « final simulations »

> **Revue historique du patch `2c7869…`.** Après cette revue, ses 27 tests extraits ont réussi sur une copie synthétique distincte ; les scénarios combinés ont confirmé les comportements décrits, puis une correction expérimentale a réussi 37 tests purs. Voir les [simulations ultérieures et leurs limites](SIMULATIONS_CONFLITS_ORIGINE_INJS.md). Le patch reçu est inchangé ; aucun résultat ne vérifie l'arbre réel de l'autre espace.

## Réception et périmètre

La pièce jointe brute `syget-offline-review-final-simulations.patch.txt` mesure **73 118 octets**. Son SHA-256 calculé ici est **`2c7869a85059c07f87af15275eca75fff8eb4d868660a44b815a54020e5e0cd7`**, conforme à l'empreinte annoncée. Une copie distincte a été créée sans écrasement sous `artifacts/interop_injs/syget-offline-review-final-simulations.patch`, **hors Git**. Cela prouve la concordance avec le SHA communiqué, pas une provenance indépendante ni l'identité de l'arbre INJS effectivement testé. Les copies locales précédentes ont conservé leurs empreintes.

Le patch présente les **12 mêmes chemins** que le patch reçu `2676e48…` et que le patch synthétique local `8c3ac6a8…`. **Onze sections sont identiques octet pour octet aux deux** : le delta de 67 lignes de `backend/presences/test_seances_edt.py`, le parseur et les neuf fixtures/manifestes. Seul `backend/edts/tests/test_contrat_syget_pur.py` diffère : 833 lignes, blob Git `27950a053a2011539677650fa26dc216ff0c3197`. Les 11 préfixes de blobs des fichiers ajoutés concordent. Les neuf fixtures sont identiques aux copies SYGET ; les sept SHA-256, HMAC et en-têtes concordent avec les manifestes, et `cloture.json` porte l'entier `contexte_academique.module.syget_id = 900001`.

`git apply --check` a réussi sur une copie synthétique contenant uniquement le fichier Présences de base, au blob `b29cfc5c6ed157804b6bef9dd179c7f1e98c12f0`, les autres chemins étant absents de cette copie. Le patch **n'a pas été appliqué ici** ; ce contrôle ne vérifie ni l'index ni l'arbre de travail INJS réel. L'utilisateur rapporte une application et une comparaison réussies des 12 chemins dans sa propre copie synthétique ; elles n'ont pas été reproduites ici.

L'AST du fichier de tests montre **27 méthodes**, soit les 25 méthodes du patch `2676e48…` inchangées dans leur AST et deux nouvelles méthodes. Les helpers ayant changé, un corps de test inchangé ne prouve pas un comportement inchangé. Le décompte confirme leur présence, pas leur réussite. Les **27 tests purs réussis, 0 échec, 0 ignoré**, avec processus et commande englobante à `0`, sont **rapportés par l'utilisateur** depuis l'espace INJS. Aucun test n'a été relancé pendant cette revue de réception ; après le feu vert ultérieur, les 27 méthodes extraites ont réussi sur une copie synthétique différente, sans Django, service, QR réel ou E2E. Les 38 tests précédemment exécutés ici concernent le **patch distinct** `8c3ac6a8…` et ne s'additionnent pas aux 27.

## Comparaison des simulations

| Point | Ancien patch `2676e48…` | Patch INJS reçu `2c7869…` | Patch local `8c3ac6a8…` |
| --- | --- | --- | --- |
| Méthodes de test | 25 ; extraites et exécutées ici auparavant. | 27 ; les 25 anciennes ont le même AST et deux sont nouvelles. Réussite rapportée dans l'autre espace ; les méthodes extraites ont depuis réussi ici sur copie distincte. | 38 ; exécutées ici auparavant. Parmi les 25 noms communs avec le patch INJS final, 24 corps ont le même AST et le test v4 a été adapté ; les helpers diffèrent. |
| Conflit de même clé pendant une attente | La boîte rejette le deuxième corps mais ne marque pas ce conflit comme bloquant : la première v2 peut être drainée après v1. | La **boîte générique** conserve les deux empreintes et bloque la v2 ; ses deux rejeux renvoient `REJEU_CONFLIT_IDENTIQUE`. | La boîte conserve les empreintes et bloque la version ; ses rejeux renvoient `REJEU_IDENTIQUE`, sans supprimer le conflit. Les tests couvrent notamment v3, deux contenus différents dans les deux ordres et une signature invalide. |
| Annulation et origine | Helper distinct limité au parcours v1–v4 ; le test de v2 directe exerce seulement la boîte. | Helper distinct avec booléen local, `False` par défaut : exactement les parcours v1–v4 et v1→v2 si autorisé. Si ce dernier est refusé, l'annulation est observée et la version passe à 2, sans résolution d'origine. | Le helper d'origine réutilise la boîte et exige une politique de test appelable ; si la politique refuse la v2, elle reste en attente et la version reste à 1. Un autre historique contigu est aussi exercé via une politique fictive. |
| Conflit impliquant l'origine | Protection de la boîte non partagée avec le helper d'origine. | Protection toujours non partagée ; le scénario combiné ci-dessous ne figure pas parmi les tests. | Les tests exercés auparavant couvrent le conflit sur l'annulation v2 en attente, puis séparément celui d'une reprogrammation en attente même après résolution de l'origine. |

Les libellés de rejeu et d'attente sont propres à chaque simulation : aucune équivalence de protocole ni décision métier ne découle de leur comparaison. Le patch local ne fournit pas de résolution de conflit et, par lecture de son helper, ne révoque pas les effets déjà produits lorsqu'une contradiction est découverte après application.

## Ce que les tests visibles couvrent

Les numéros ci-dessous visent le fichier `backend/edts/tests/test_contrat_syget_pur.py` tel qu'ajouté par ce patch.

- Dans `_BoiteMemoireDeTest` (lignes 47–121), la nouvelle méthode de test aux lignes 441–486 crée deux corps v2 de même clé et signatures fictives valides : le second ajoute un espace final, donc ses octets diffèrent sans changer l'objet JSON. Elle vérifie les deux empreintes, le maintien du premier événement en attente, le blocage après v1 et le rejeu de chacun. Pour ces deux rejeux, le helper renvoie **`REJEU_CONFLIT_IDENTIQUE`** ; ce libellé n'est pas un accusé HTTP ou une preuve de réception durable.
- Ce libellé ne distingue **pas tous** les conflits de version : le test préexistant aux lignes 498–577 rejoue une v2 contradictoire à clé distincte et attend toujours `REJEU_IDENTIQUE`, tout en vérifiant que le conflit reste bloqué. Aucun de ces retours ne signifie que l'événement a été appliqué.
- Le test v2 avant v1 aux lignes 488–497 concerne une **modification v2 dans `_BoiteMemoireDeTest`**, pas une annulation v2 dans le helper d'origine. Le test préexistant aux lignes 784–829 conserve l'annulation v4 isolée puis le parcours fictif v1–v4.
- Le test d'origine aux lignes 606–671 exerce la publication v1 puis l'annulation v2 pour les deux valeurs du paramètre `autoriser_annulation_directe`. Avec `True`, l'origine est résolue et la reprogrammation observée. Avec `False`, l'origine n'est pas résolue et la reprogrammation reste en attente, mais l'annulation est **observée** et la version de l'origine vaut déjà 2. Ces résultats sont des attentes de test, pas une décision métier.

Le helper d'origine utilise un booléen local `autoriser_annulation_directe=False` et reconnaît exactement les deux parcours publication → annulation et publication → dépublication → republication → annulation (lignes 127–141 et 187–196). Il n'injecte pas une politique générale pour d'autres historiques contigus. La signification d'un refus, l'éventuelle reprise et les parcours métier admissibles restent à décider séparément.

## Point de vigilance : les deux helpers ne partagent pas les conflits

La protection de même clé ajoutée dans `_BoiteMemoireDeTest` n'est pas utilisée par `_ReprogrammationOrigineMemoireDeTest`. **Par lecture statique**, pour une annulation directe hypothétiquement autorisée :

1. Une reprogrammation attend son origine ; une annulation v2 A authentifiée arrive avant v1 et entre dans `en_attente_par_version`.
2. Une annulation v2 B authentifiée, de même clé mais d'octets différents, provoque l'exception « conflit de version en attente » (lignes 159–169). Le helper d'origine ne conserve pas les deux empreintes et ne marque pas cette version comme bloquée.
3. Lorsque la publication v1 arrive, `_appliquer_ordre_contigu` dépile alors v1 puis la première v2 sans consulter de registre de conflits (lignes 178–196). Avec `autoriser_annulation_directe=True`, il peut résoudre l'origine et observer la reprogrammation malgré la contradiction antérieure.

Ce scénario n'avait **pas été exécuté pendant cette revue** : il découlait de la lecture du helper de test. Il a ensuite été [reproduit sur une copie synthétique](SIMULATIONS_CONFLITS_ORIGINE_INJS.md), sans démontrer un comportement d'inbox de production. Il combine les deux hypothèses que les tests séparés du patch reçu ne croisent pas ; les rejeux de A et B dans ce helper ne sont pas couverts par le nouveau test de conflit de la boîte.

De même, les reprogrammations en attente sont ajoutées à une liste sans déduplication ni comparaison de corps (lignes 149–157), puis toutes ajoutées aux événements observés à la résolution de l'origine (lignes 193–196). Le rejeu et le conflit de reprogrammation ne bénéficient donc pas du blocage de la boîte. Non exécuté au moment de cette revue, ce comportement a depuis été [caractérisé en copie synthétique](SIMULATIONS_CONFLITS_ORIGINE_INJS.md).

## Scénarios proposés puis examinés, sans décision métier

Les scénarios suivants, proposés lors de la revue, ont depuis été exécutés dans un environnement synthétique et isolé ; voir le [rapport des résultats et du correctif distinct](SIMULATIONS_CONFLITS_ORIGINE_INJS.md) :

1. Recevoir reprogrammation → annulation v2 A → annulation v2 B de même clé et d'octets différents, toutes deux correctement signées → publication v1. Vérifier qu'aucune v2 n'est choisie, que les deux empreintes et le premier événement restent en attente, que l'origine et la reprogrammation restent bloquées, et que le rejeu exact de chacun ne résout rien.
2. Rejouer une reprogrammation en attente, puis essayer deux corps de même clé et d'octets différents ; vérifier l'absence de doublon et le maintien du conflit même après résolution de l'origine.
3. Exercer dans le **helper d'origine** l'annulation v2 avant v1 dans les deux branches d'autorisation ; conserver le test v4 isolée et le parcours alternatif v1–v4. Définir séparément si une annulation non autorisée est observée, refusée ou maintenue en attente : aucun de ces statuts de simulation n'est un contrat HTTP.

Les anciens patchs et le nouveau sont conservés séparément ; aucun de leurs codes n'a été modifié et aucun de ces scénarios n'a été exécuté pendant cette revue. Le parseur reste limité à **262 144 octets** et à une profondeur JSON de **64 niveaux de conteneurs imbriqués**. Le corps Outbox fictif de **267 169 octets pour 900 attendus** dépassait ce plafond de 5 025 octets sans contacter INJS. Ne pas changer la limite avant accord sur le plafond et le traitement des charges légitimes plus grandes. L'autorisation métier de v1 → v2 et le traitement d'un conflit découvert après application restent également ouverts. Aucun de ces helpers en mémoire ne prouve une persistance, une concurrence maîtrisée ou un E2E.
