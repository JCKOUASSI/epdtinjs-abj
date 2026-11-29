# Audit du confinement des essais synthétiques

> **État postérieur :** un faux bilan et la limite d'un contrôle par groupe de processus ont été mis en évidence sur des variantes fictives de la V2. Les lanceurs historiques et la V2 ne sont pas validés pour des suites : ne pas les utiliser pour exécuter du code non fiable. Le nouvel [oracle externe de réponses](../../scripts/oracle_externe_contrat_syget.py) ne lance aucun sujet et ne prouve ni confinement ni nettoyage ; un environnement dédié et une revue indépendante restent nécessaires.

## Rectification importante

Les résultats locaux précédemment rapportés pour les suites pures restent les résultats observés dans leurs journaux, mais leur **confinement en écriture n'était pas entièrement démontré**. Les qualifier de « lecture seule » ou de confinement complet était trop affirmatif. Ils ne prouvent pas le respect de toutes les garanties demandées pour une exécution dans INJS ; aucun de ces résultats n'est une validation INJS ou E2E.

Les consignes historiques [contrat](CONSIGNE_CONTRAT_ESPACE_INJS.md), [cycle](CONSIGNE_CYCLE_ESPACE_INJS.md), [tests isolés](CONSIGNE_TESTS_ISOLES_ESPACE_INJS.md) et [transfert](CONSIGNE_TRANSFERT_HORS_LIGNE.md) contiennent aussi le terme trop large « copie synthétique confinée ». Elles sont préservées telles que transmises : la présente rectification prévaut sur cette qualification, et ces anciennes procédures ne sont pas à rejouer telles quelles. La consigne originale de revue, celle du complément, leurs fragments, les patchs et les archives restent également inchangés.

Le lanceur local historique `run_offline_unittest.py`, SHA-256 `3b39f8deec11cc934590ab67bbbd0457542b71ede32e8d19658fa1298e528fba`, combinait un namespace réseau, Landlock ABI 2, seccomp et une limite de taille de fichier. Landlock était configuré pour limiter les accès aux contenus ; le filtre refusait les appels listés de sockets, de sous-processus et de troncature. Ses contrôles portaient notamment sur une lecture, une création de fichier et une socket. **Mais le filtre ne refusait pas `chmod`**, que Landlock ABI 2 ne protège pas comme une écriture de contenu.

Une sonde ultérieure du même mécanisme a visé uniquement un **canari fictif créé dans un second répertoire temporaire**, distinct du backend synthétique autorisé. Malgré les protections déclarées actives, un `chmod` natif sur ce canari a modifié son mode de `0600` à `0400`. Aucun test du projet n'a été chargé pendant cette sonde ; son `chmod` ne visait que ce canari fictif. Cela démontre une limite de la preuve d'isolation des métadonnées, **pas qu'un test antérieur a effectué cette modification ailleurs**, ni qu'aucun autre effet n'a pu se produire.

Une recherche textuelle ciblée de `chmod`, `chown`, `utime`, `xattr`, `subprocess`, `os.system`, `os.fork`, `ctypes` et `socket` dans les sources des deux suites 29/39 et le parseur synthétique n'a rien trouvé. Cette recherche est limitée : elle ne prouve pas l'absence générale d'effets indirects. **Ne pas réutiliser le lanceur historique comme preuve de confinement complet.** Les journaux locaux de la sonde sont `23-sonde-metadonnees-confinement.json` et `24-sonde-perimetre-metadonnees.json`, conservés hors Git sous `artifacts/interop_injs/.travail-synthetique-injs-helper/suite-finale-2c7869/`.

## Sonde diagnostique distincte

Une [sonde autonome en texte](complements/sonde_confinement_locale.py.txt), à examiner avant toute utilisation, a été préparée. Elle ne lit ni n'importe de code applicatif ou de tests du projet, ne lance aucune suite et ne modifie pas les patchs, ZIP, consignes ou fragments précédents. Elle mesure **12 041 octets**, SHA-256 :

```text
736906281fdf2ba09c74788e1b155585b719956ae93751a781e4cf8b43d057ac
```

Lors de son essai initial dans l'espace SYGET seulement, cette sonde a pu créer des namespaces utilisateur, réseau, montage et PID temporaires ; aucune route IPv4 par défaut n'a été trouvée. La racine synthétique et les bibliothèques système montées étaient en lecture seule. Dans son propre processus, une liste fermée seccomp a refusé les appels natifs essayés, notamment socket, fork, clone, execve et chmod. Le canari extérieur est resté inchangé et la racine temporaire était vide après la sortie du namespace. Le processus de la sonde et sa commande englobante ont retourné `0` ; la sortie indiquait `tests_du_projet_executes: false` et `autorisation_tests_du_projet: false`.

**Dix-sept variantes modifiées ont été refusées** : absence d'isolement réseau, montage ou PID ; racine non remontée en lecture seule ou montage superposé ; socket, chmod ou execve autorisé ; échec simulé de `close_range` ou de seccomp ; route IPv4 par défaut, malformée ou indisponible ; table de montages indisponible ; sonde interne altérée ; exécution root simulée ou options Python requises absentes. Dans une copie instrumentée distincte, deux descripteurs fictifs hérités, dont le n° 80 au-dessus de la limite de 64, ont été constatés avant puis fermés après `close_range` ; le fichier fictif est resté inchangé. Cela vérifie ces contrôles dans les cas essayés, **pas toutes les attaques possibles**, la sécurité du noyau, ni un autre environnement. Les preuves locales sont `39-sonde-autonome-montages-uniques.json` et `41-sonde-autonome-verifiee-negatifs.json` dans le dossier hors Git ci-dessus.

La vérification de route porte sur IPv4, pas sur toutes les routes IPv6 ; le test de socket ne contacte aucun service. Les répertoires du runtime système sont montés entiers en lecture seule, non réduits à une liste de fichiers minimaux. La sonde suppose un noyau et des exécutables système fiables ainsi qu'un espace temporaire sans adversaire du même utilisateur. Elle ne démontre pas l'absence de toutes les lectures ou de tous les effets hors périmètre.

**Une sonde favorable ne constitue pas une autorisation d'exécuter les tests de projet.** Elle termine sans les charger. Un lanceur effectif devrait appliquer et vérifier les protections **dans le même processus avant tout import des tests**, vérifier les fichiers synthétiques et leurs empreintes, et être revu séparément. La sonde ne prouve pas que le code de tests a tourné sous ces protections, ni que toutes les garanties nécessaires à une suite sont établies dans l'espace INJS.

## Revue statique de la sonde rapportée depuis l'espace INJS

L'utilisateur rapporte une **revue statique sans exécution** de la sonde et sans test de projet. Le fichier reçu mesurerait **12 041 octets**, avec le SHA-256 `736906281fdf2ba09c74788e1b155585b719956ae93751a781e4cf8b43d057ac` ; l'empreinte de son code interne correspondrait également à celle inscrite dans le fichier. La copie SYGET a été vérifiée séparément : son code interne a le SHA-256 `8bc58be3f3625a6d68231a02e246e7beb72f791b37bacffe68710744383a86ea`. Ces concordances comparent les octets, sans établir une provenance indépendante.

La revue rapporte les limites IPv6, le runtime non minimal, la confiance requise dans le noyau et les exécutables système et les deux répertoires temporaires non supprimés automatiquement. Elle indique que l'arbre INJS, les patchs, la branche et le HEAD sont inchangés ; aucune nouvelle valeur du HEAD n'est fournie dans ce retour et ces déclarations ne sont pas directement vérifiées ici. **Lors de cette revue statique, la sonde n'avait pas été exécutée** : aucun résultat ni code d'exécution ne lui est attribué. L'exécution ultérieure est rapportée séparément ci-dessous.

## Exécution ultérieure de la sonde seule, rapportée depuis INJS

Après une demande explicite limitée à la sonde, l'utilisateur rapporte son exécution depuis une copie temporaire vérifiée : **processus de sonde `0`, commande englobante `0`**. Selon le retour, la sonde indique que le canari extérieur est inchangé et que la racine isolée est vide après la sortie du namespace ; **aucun test du projet n'a été exécuté**. Le retour signale qu'un chemin reçu comportait un formatage Markdown ; il indique que le fichier joint `sonde_confinement_locale.py.txt` a été utilisé avec la commande correcte.

Les deux répertoires de la sonde sont rapportés conservés : `/tmp/injs-sonde-isolation-5fe_0zmw` et `/tmp/injs-sonde-canari-dxbyqmzx`. L'arbre du dépôt est indiqué inchangé ; son état et ces répertoires de l'autre espace ne sont pas vérifiés directement ici. Ne pas les supprimer ni les réutiliser automatiquement.

Cette réussite concerne **les contrôles de cette sonde dans ce lancement**, tels que rapportés : la vérification des routes porte sur IPv4, pas IPv6. Elle ne valide ni un lanceur de tests ni un confinement complet pour les suites, et **n'autorise aucun test du projet**. Une future exécution éventuelle exige un lanceur conçu et revu séparément, appliquant et vérifiant les protections dans le même processus avant leurs imports, ainsi que les autres garanties de la consigne.

## Candidat de lanceur et contrôles locaux distincts

Après le feu vert limité à la préparation, un [candidat et son dossier de revue](REVUE_LANCEUR_CONFINEMENT_SYNTHETIQUE.md) ont été préparés. Les protections et les empreintes des onze fichiers sont vérifiées dans le processus isolé avant la branche d'import ; le candidat traite aussi les routes et adresses IPv6. **Le candidat n'a pas été revu indépendamment ni validé dans INJS et n'autorise pas les suites.**

Ici seulement, son mode sans import a contrôlé séparément les copies `recu` et `proposition` : commandes et processus isolés `0`, sources recontrôlées hors `atime`, canaris inchangés et racines vides. Aucune suite de projet n'a été importée ou exécutée pendant cette préparation. Un vérificateur séparé a exercé **50 cas avec des variantes du lanceur et des données entièrement fictives**, dont une suite fictive de trois tests ; il ne prouve pas le fonctionnement des suites 29/39. Les refus et limites, notamment l'absence de revue indépendante, sont détaillés dans le dossier. Le contrôle IPv6 observé ici ne modifie pas le fait que la sonde antérieure rapportée dans INJS ne vérifiait pas IPv6.

## Procédure historique de la sonde seule — ne pas relancer

La demande précédente était limitée à la sonde seule et son résultat est rapporté ci-dessus. La procédure ci-dessous est conservée pour mémoire : **ne pas la rejouer sans nouvelle demande explicite**. Elle ne lance ni n'autorise les suites de tests.

La sonde est limitée à Linux x86_64, Python système 3.11 et aux chemins de bibliothèques indiqués dans son code. Elle demande `unshare`, `mount`, `chroot`, les namespaces utilisateur/réseau/montage/PID, `close_range` et `libseccomp.so.2` déjà disponibles. Elle refuse explicitement l'exécution en root ; ne pas employer `sudo` ou installer de dépendance pour la faire passer. Elle crée ses propres répertoires `/tmp` et des montages dans un namespace privé éphémère, sans contacter de service ou de base ni écrire dans le dépôt. Les répertoires temporaires ne sont pas supprimés automatiquement. Le lancement ci-dessous désactive également le chargement automatique de `site` ; l'environnement et les exécutables système doivent rester de confiance.

La procédure transmise pour **la sonde seule**, dans l'espace de travail autorisé et hors production, prévoyait une copie placée sans écrasement dans un répertoire temporaire neuf hors dépôt, puis la vérification de l'absence de redirection par lien, de sa taille et de son SHA-256. La commande de référence était :

```text
/usr/bin/env -i PATH=/usr/bin:/bin LC_ALL=C /usr/bin/python3.11 -I -B -S sonde_confinement_locale.py.txt
```

La consigne prévoyait de s'arrêter en cas de prérequis absent, d'erreur, de délai dépassé ou de doute, et de rapporter seulement les garanties constatées, les codes et la préservation des fichiers, sans données personnelles, secret ou journal brut. Dans tous les cas, **ne pas lancer les suites 29/39 avec cette sonde** : elles nécessitent une préparation et une revue supplémentaires du lanceur effectif.

Pendant cet examen du confinement, aucune consultation ni modification de l'arbre INJS n'a été effectuée ici. Le SHA du ZIP externe reste non vérifié dans l'autre espace ; les règles métier, le plafond, les gardes QR et une éventuelle cible E2E restent inchangés ou à arbitrer.
