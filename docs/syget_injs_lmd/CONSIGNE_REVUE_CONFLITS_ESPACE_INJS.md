# Consigne INJS : revue hors ligne des conflits d'origine

> **Note ajoutée après réception du retour :** une [revue statique des fichiers séparés](RETOUR_REVUE_INJS_CONFLITS_ORIGINE.md) est désormais rapportée ; aucun test n'y a été exécuté. L'exemplaire original présent dans l'archive est inchangé, SHA-256 `2579a766133743b46f27bd606e92755b054150c7d868a3dcbdd145ee7421e3f2` ; cette version annotée du document ne correspond donc plus à ce SHA.

## Objet et statut

Cette consigne accompagnait une **proposition expérimentale de tests**, pas une correction appliquée à INJS ni une autorisation de connexion. Au moment de sa préparation, l'envoi et la revue n'étaient pas encore constatés. Continuer sur la branche INJS courante, sans la changer et sans réinitialiser, écraser ou publier le travail existant.

Le paquet contient exactement trois fichiers ordinaires : `CONSIGNE_REVUE_CONFLITS_ESPACE_INJS.md`, `MANIFESTE.json` et `syget-offline-review-conflits-origine-v2.patch`. Il ne contient pas de journaux ni de base de données. Le patch comprend du **code Python de parseur et de test** ainsi que des fixtures fictives ; il ne doit pas être exécuté automatiquement. La clé HMAC des fixtures est publique, fictive et ne doit jamais être configurée dans un service.

L'empreinte et la taille du paquet sont communiquées **séparément** avec la pièce jointe. Avant d'ouvrir son contenu, les comparer aux octets reçus ; une empreinte vérifie la concordance des octets, pas à elle seule leur provenance. Vérifier les trois noms sans doublon, l'absence de chemins absolus, `..`, liens ou entrées chiffrées, ainsi que les tailles annoncées dans le manifeste. Plafonner indépendamment les lectures à **4 096 octets** pour le manifeste, **32 768 octets** pour la consigne et **94 834 octets** pour le patch ; refuser une donnée plus longue. Ne pas utiliser d'extraction générale d'archive : lire les seuls fichiers attendus et, si besoin, créer le patch en mode exclusif `xb` dans un nouveau répertoire temporaire hors dépôt. Ne remplacer aucun fichier existant ; en cas d'écart, s'arrêter et le rapporter.

Le patch doit mesurer **94 834 octets** et avoir le SHA-256 suivant, à comparer indépendamment du manifeste :

```text
46e528f5bb9784b7b13d694a151f24775c87ed4601a779ef036179f5a474ca68
```

Il est **cumulatif**, rapporté comme basé sur `93e439ecc1611bdd9a1351b992b5794ffc67bdd7`. Ne l'appliquer ni par-dessus un autre patch ni dans l'arbre INJS de travail. Son éventuelle application de vérification est limitée à une copie synthétique neuve, hors dépôt, comme décrit plus bas. Si l'arbre réel a déjà des fichiers ajoutés ou modifiés, cette situation doit être préservée et rapportée ; aucune applicabilité réelle n'est présumée.

## Revue demandée

1. Relever uniquement la branche, le HEAD, l'état Git suivi/non suivi et les empreintes utiles, sans publier de données sensibles. Préserver les patchs précédents et le travail existant. Ne réessayer ni téléchargement GitHub lié au `403` antérieur ni partage de jeton ; le paquet est transmissible hors ligne.
2. Vérifier statiquement les **12 chemins** et comparer avec le patch final reçu `syget-offline-review-final-simulations.patch` si sa copie locale est disponible et possède le SHA-256 `2c7869a85059c07f87af15275eca75fff8eb4d868660a44b815a54020e5e0cd7`. Les **11 sections identiques** devraient être le delta du test Présences, le parseur et les neuf fixtures/manifestes ; seule la section `backend/edts/tests/test_contrat_syget_pur.py` devrait différer. Ne présumer ni l'identité ni l'état de l'arbre INJS actuel. Si le patch de référence manque ou diffère, le signaler sans le remplacer.
3. Le fichier de tests proposé doit avoir le blob Git `d6abf129c6bd5c164a25326981cb969981e7f98b` et le SHA-256 `dc89c85e953c9490c0e66c5785037afff0407a6bccaacdbe9b36c4725b2857dd`. Les 27 méthodes initiales sont conservées à AST identique et 10 méthodes sont ajoutées ; des helpers différents peuvent néanmoins modifier leur comportement. Examiner les imports et effets de bord avant toute exécution. Ne modifier ni parseur, ni plafond, ni fixture, ni modèle, migration, endpoint, garde QR ou code métier dans cette revue.
4. Examiner séparément les scénarios d'une annulation v2 en conflit avant v1 et les rejeux/conflits d'une reprogrammation en attente. Vérifier les deux empreintes, le maintien du premier événement et le blocage dans la proposition, les deux hypothèses d'annulation directe et le parcours alternatif v1–v4. Les retours de helper ne sont pas des accusés HTTP. Ne pas choisir une politique métier en silence ; consigner toute divergence observée.

Dans la copie SYGET, le helper **reçu et inchangé** draine la première v2 conflictuelle après v1 et peut observer trois fois une reprogrammation, son rejeu et une variante signée. Les 27 tests extraits ont réussi. Avec les 10 tests ajoutés et ce helper inchangé : **37 tests, 11 échecs** comprenant plusieurs sous-cas, 0 erreur et 0 ignoré. Sur la proposition distincte : **37 réussis**, 0 échec, 0 erreur et 0 ignoré. Les deux passages sont distincts ; ne pas les additionner et ne pas attribuer leur résultat à l'arbre INJS ou à la production.

## Répétition facultative, uniquement si l'isolation est démontrée

Ne lancer que les tests Python purs après revue du code et vérification effective d'un confinement système : réseau sans sortie, refus des sockets et sous-processus au niveau système, accès en lecture limité aux fichiers synthétiques et aux bibliothèques nécessaires, écritures interdites en dehors du périmètre temporaire. Une interception Python seule ne protège pas contre le code natif. **Si ces garanties ne peuvent pas être établies, ne rien exécuter et rapporter le blocage.** Ne pas installer de dépendances ni lancer Django, une suite générale ou un service.

Pour une éventuelle vérification du patch, créer un répertoire temporaire neuf **hors de tout dépôt Git**. N'y placer que le fichier public de test Présences issu du commit de base, après vérification de son blob `b29cfc5c6ed157804b6bef9dd179c7f1e98c12f0` ; les autres chemins doivent être absents et aucun parent ne doit être un lien. Vérifier que le répertoire ne se trouve pas dans un dépôt, puis effectuer `git apply --check` et l'application **uniquement dans cette copie**. Contrôler les blobs, les neuf fixtures et les sept SHA/HMAC fictifs avant la suite pure. La copie des bases de données ou des fichiers de configuration n'est ni nécessaire ni autorisée. N'effacer aucun répertoire ou fichier existant en cas d'échec.

Ne contacter aucun service ni la production ; ne pas toucher à `backend/db.sqlite3`, aux médias ou aux données d'aperçu. Ne démarrer, arrêter ou redémarrer aucun serveur, worker, conteneur ou workflow. La reproduction synthétique ne démontre ni réception durable, ni concurrence, ni connexion E2E.

## Compte rendu attendu

Rapporter les empreintes effectivement obtenues, la branche et le HEAD, l'état initial préservé, les différences ou blocages, les garanties d'isolation vérifiées et, si des tests sont lancés, les nombres de réussites/échecs/erreurs/ignorés et les codes du processus **et** de la commande englobante. Indiquer explicitement ce qui n'a pas été exécuté. Ne joindre ni secret, données personnelles, base, QR réel ou journal brut.

Les arbitrages restent distincts : autorisation métier de l'annulation directe, traitement d'un conflit découvert après application et politique des grandes charges. Le parseur reste à **262 144 octets** et **64 niveaux JSON** ; un corps Outbox fictif de 900 attendus avait mesuré **267 169 octets** sans contacter INJS. Ne pas modifier le plafond pour faire passer ce cas et ne pas contourner les gardes QR.
