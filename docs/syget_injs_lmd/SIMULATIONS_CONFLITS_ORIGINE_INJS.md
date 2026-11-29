# Simulations hors ligne : conflits et origine d'une reprogrammation

## Périmètre

Après le feu vert pour la suite, les scénarios proposés dans la [revue du patch INJS `2c7869…`](REVUE_STATIQUE_PATCH_INJS_FINAL_SIMULATIONS.md) ont été exécutés **dans des copies synthétiques distinctes**, sans accéder à l'arbre INJS de l'autre espace. Les seuls changements expérimentaux portent sur deux helpers et leurs tests en mémoire ; aucun parseur, modèle, endpoint, garde QR ou code métier n'a été modifié.

Le patch final reçu `syget-offline-review-final-simulations.patch`, SHA-256 `2c7869a85059c07f87af15275eca75fff8eb4d868660a44b815a54020e5e0cd7`, et les copies précédentes sont préservés. La proposition expérimentale cumulative, **hors Git**, est `artifacts/interop_injs/syget-offline-review-conflits-origine-v2.patch` : **94 834 octets**, SHA-256 **`46e528f5bb9784b7b13d694a151f24775c87ed4601a779ef036179f5a474ca68`**. Elle est construite depuis les 12 sections du patch reçu, lui-même rapporté comme basé sur `93e439ecc1611bdd9a1351b992b5794ffc67bdd7` ; elle **n'est pas un delta** à appliquer par-dessus ce patch ou sur un arbre INJS modifié. Une première version locale `ca88cf…` est également conservée ; la version v2 ajuste le second horaire de la variante de reprogrammation afin d'en conserver la durée fictive.

Sur ces 12 sections, **11 sont identiques octet pour octet** au patch `2c7869…` : le delta Présences, le parseur et les neuf fixtures/manifestes. Seul `backend/edts/tests/test_contrat_syget_pur.py` change ; son blob Git est **`d6abf129c6bd5c164a25326981cb969981e7f98b`** et son SHA-256 **`dc89c85e953c9490c0e66c5785037afff0407a6bccaacdbe9b36c4725b2857dd`**. Il conserve les **27 méthodes initiales avec le même AST** et ajoute **10 méthodes de test** ; les helpers ayant changé, un test initial inchangé n'a pas nécessairement le même comportement d'exécution.

## Résultats observés ici

| Passage distinct | Résultat | Ce que cela établit |
| --- | --- | --- |
| Patch `2c7869…` extrait, sans modification | **27 réussis**, 0 échec, 0 erreur, 0 ignoré ; processus et commande `0`. | Ces mêmes méthodes ont été exécutées ici sur une copie synthétique, indépendamment des **27 réussites rapportées** depuis l'espace INJS ; l'arbre et les conditions de ce dernier ne sont pas vérifiés. |
| Caractérisation du helper reçu | **29 réussis**, dont deux tests décrivant délibérément les comportements indésirables ci-dessous. | Un résultat vert caractérise ici l'ancien comportement ; il ne l'approuve pas. |
| Baseline avec les 10 nouveaux tests, avant correction | **37 tests, 11 échecs, 0 erreur, 0 ignoré**, code `1`. | Les 11 échecs comprennent quatre sous-cas d'un même test et deux sous-cas d'un autre ; ils ne représentent pas 11 défauts indépendants. Ils révèlent le drainage d'une v2 en conflit, l'absence de déduplication et le non-blocage de reprogrammations contradictoires. |
| Proposition expérimentale de helpers | **37 réussis**, 0 échec, 0 erreur, 0 ignoré ; processus et commande `0`. | Copie synthétique confinée ; les 27 méthodes initiales et les 10 nouvelles sont exercées. |
| Patch expérimental `46e528…` appliqué à une nouvelle copie synthétique **hors dépôt** | **37 réussis**, 0 échec, 0 erreur, 0 ignoré ; processus et commande `0`. | Le fichier issu de ce patch est identique à celui testé ci-dessus ; cela ne vérifie pas l'arbre INJS réel. |

Les tests en échec s'arrêtent à leur première assertion : certains contrôles ultérieurs d'empreintes ou de rejeux ne sont donc pas atteints sur la baseline. Ces passages ne s'additionnent pas entre eux, ni aux **38 tests** du [patch local distinct `8c3ac6a8…`](SIMULATIONS_HORS_LIGNE_INJS.md), ni aux rapports de l'autre espace.

Les journaux, sources et lanceurs de ces essais sont conservés localement, **hors Git**, dans `artifacts/interop_injs/.travail-synthetique-injs-helper/suite-finale-2c7869/` : `02-baseline-27.log`, `03-caracterisation-29.log`, `10-baseline-coherente-37.log`, `11-proposition-coherente-37.log`, `12-verification-patch-v2.log` et `13-patch-v2-37.log`. Les deux derniers donnent la preuve de l'application synthétique et de la suite du patch v2 ; ils ne sont pas des résultats de CI.

Les tests purs ont été lancés en Python isolé (`-I -B`, environnement minimal), dans un namespace utilisateur et un namespace réseau sans route par défaut. Landlock ABI 2 restreignait les lectures au backend synthétique et aux bibliothèques nécessaires et interdisait les écritures ; seccomp refusait les sockets, sous-processus et troncatures, avec une limite système de taille de fichier à zéro. Le lanceur vérifiait ces protections avant chaque suite. Aucun Django, SQLite, service, QR réel ou E2E inter-systèmes n'a été utilisé. Ces garanties décrivent **ces exécutions seulement**.

## Comportements constatés avant correction

Dans le helper du patch reçu et avec l'hypothèse de test autorisant l'annulation directe :

1. Une reprogrammation attend son origine. L'annulation v2 A arrive avant v1 ; une v2 B de même clé et d'octets différents, correctement signée, est rejetée. À l'arrivée de v1, le helper d'origine draine néanmoins A, résout l'origine et observe la reprogrammation. C'est la conséquence annoncée par la revue statique, désormais **reproduite dans cette copie de test**, pas dans une inbox de production.
2. Une reprogrammation en attente, son rejeu exact et une variante correctement signée de mêmes clé et contenu JSON mais d'octets différents sont tous mis en liste. Après résolution de l'origine, les trois sont observés. Cette caractérisation ne démontre aucun comportement d'un récepteur réel.

## Effet de la correction expérimentale

La simulation d'origine réutilise désormais la boîte de test pour l'ordre, les empreintes et les conflits ; une condition locale retient les reprogrammations jusqu'à résolution de leur origine. La même clé avec des octets différents conserve les deux empreintes, maintient le premier événement en attente et bloque le drainage, y compris après réception de v1. Les tests exercent un espace final et une différence de contenu, dans les deux ordres, ainsi qu'une v3 bloquée derrière la v2. Le blocage est également vérifié lorsque l'hypothèse d'annulation directe vaut `False`.

Une reprogrammation identique répétée en attente n'est plus dupliquée dans cette simulation ; deux corps contradictoires de même clé restent bloqués même après résolution de l'origine. Les tests couvrent aussi deux clés différentes pour une même version, et vérifient qu'une signature invalide ne crée pas de conflit. Les rejeux d'un conflit de **même clé** renvoient `REJEU_CONFLIT_IDENTIQUE` ; pour un conflit de version à clés distinctes, le helper conserve `REJEU_IDENTIQUE`. Aucun de ces libellés n'est un accusé HTTP ni une preuve d'application. L'index des reprogrammations en attente peut contenir une origine déjà résolue lorsque la reprogrammation reste bloquée par son propre conflit.

La correction conserve les hypothèses du patch reçu : avec `autoriser_annulation_directe=False`, une annulation v2 **sans conflit** est observée et la version avance à 2, mais l'origine n'est pas résolue ; avec `True`, le parcours fictif direct peut la résoudre. Le test d'annulation v2 avant v1 couvre les deux branches, et le test existant conserve la v4 isolée puis le parcours v1–v4. Un parcours contigu différent reste non résolu par ce booléen limité. Ce sont des **comportements de simulation**, pas le choix de traiter ainsi une annulation refusée en production. Le patch local `8c3ac6a8…`, lui, injectait une autre politique et laissait l'annulation refusée en attente ; les deux approches ne sont pas assimilables.

## Applicabilité et points ouverts

Un `git apply --check`, puis l'application du **nouveau** patch seulement, ont été effectués dans un répertoire temporaire sans dépôt Git, contenant au départ uniquement le fichier Présences de base au blob `b29cfc5c6ed157804b6bef9dd179c7f1e98c12f0`. Les 12 fichiers résultants et leurs préfixes de blobs concordent ; le parseur et les neuf fixtures sont identiques aux copies de référence. Les sept SHA-256, HMAC fictifs et en-têtes correspondent aux manifestes et `cloture.json` conserve `module.syget_id = 900001`. Ceci ne vérifie ni l'index ni l'arbre de travail INJS réel, où les fichiers peuvent déjà exister ou avoir été modifiés. Préserver les artefacts et comparer avant tout transfert ou application future ; ne pas écraser de travail existant.

Le parseur inchangé maintient **262 144 octets** et une profondeur JSON de **64 niveaux de conteneurs imbriqués**. Le corps Outbox fictif précédemment mesuré à **267 169 octets pour 900 attendus** dépasse ce plafond de 5 025 octets ; son transport était simulé et aucun INJS n'a été contacté. L'autorisation métier de v1→v2, le traitement d'un conflit découvert **après application** et la politique des grandes charges restent à arbitrer. La simulation ne révoque pas les effets antérieurs et ne fournit pas de résolution de conflit ; elle ne démontre ni persistance, ni transaction, ni concurrence, ni raccordement E2E.

## Transmission préparée, non effectuée

Une [consigne de revue pour l'espace INJS](CONSIGNE_REVUE_CONFLITS_ESPACE_INJS.md) et une archive locale **hors Git** sont prêtes à être transmises par l'utilisateur : `artifacts/interop_injs/transmission-revue-conflits-injs-46e528-v2.zip`, **18 745 octets**, SHA-256 **`a43097b88de84742437e01d2ee8cce8d80c0f9e55f964cc871d59cf5a3cca947`**. Aucun envoi à l'autre espace n'a été constaté. L'archive contient uniquement la consigne, un manifeste et le patch expérimental `46e528…` ; le patch comprend du code Python et des fixtures fictives, pas des journaux ou une base de données.

Les noms, tailles, modes, CRC, empreintes et octets de ces trois entrées ont été vérifiés. Des archives factices avec mauvais SHA, nom parasite, doublon, taille excessive ou lien ont été refusées en mémoire ; une copie du seul patch dans un répertoire temporaire neuf a refusé une deuxième création sans écrasement. Ces contrôles valident le paquet et cette simulation de réception, pas son origine indépendante ni les conditions de l'autre espace. Aucune application de patch, suite INJS ou requête à un service n'a été effectuée pendant la préparation de ce transfert.
