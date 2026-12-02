# Poursuite locale : oracle et supervision, données fictives

> **Pièces pour la revue :** les noms suivis de « dans le colis » désignent des fichiers du [colis de relecture historique](../../artifacts/interop_injs/dossier-relecture-independante.zip) (SHA-256 `5b39e50fc252b3ca53142287048a7511097997dd897c3fc0a5693ccc9b2a4c57`). Ce colis a été préparé avant la présente mise à jour de PR : ses documents et son « non publié » décrivent cet instant historique. Il contient des journaux et variantes fictives, y compris des PID historiques ; **ne pas exécuter automatiquement** et ne jamais réutiliser ces PID. La copie complète du répertoire de travail et les archives historiques plus volumineuses restent locales.

## Décision et périmètre

**L'avis défavorable à l'exécution d'une suite de projet est maintenu.** Le [candidat V2](complements/lanceur_confinement_synthetique_v2_a_revoir.py.txt) et sa [revue séparée](REVUE_SEPAREE_LANCEUR_CONFINEMENT_V2.md) n'ont pas été modifiés ; l'option de suite du candidat inchangé reste bloquée. Les nouveaux prototypes ne sont pas reliés au lanceur V2 et ne sont pas des dispositifs de sécurité.

Cette reprise a utilisé des sujets, des sources et des événements fictifs. Elle n'a exécuté aucune suite de projet et n'a effectué aucune vérification dans INJS. Le scénario de descendants a exécuté **une variante locale du lanceur** en mode vérification sans import, avec une source entièrement fictive ; il ne s'agit pas de code métier INJS. La sonde cgroup a seulement lu des informations système. Les pièces et vérifications ci-dessous sont du même auteur : **la revue n'est pas indépendante**.

À la fin de cette reprise historique, les fichiers V2 et les nouveaux fichiers de travail étaient locaux et non suivis : aucun commit ni push n'avait alors été fait. La PR #2 pointait sur `5c6ec93b055f2e9d60f423486178daa1d445a81f` et ne montrait aucun check publié. Les documents et le colis de relecture sont depuis inclus dans la mise à jour de PR. Les empreintes vérifient la concordance d'octets, pas une provenance indépendante.

## 1. Un oracle extérieur observe des réponses, pas l'exécution d'une suite

Le [prototype d'oracle](complements/prototype_oracle_externe_entierement_fictif_a_revoir.py.txt) lance seulement un sujet fictif fixé dans son propre texte : il n'accepte ni module, ni fichier, ni commande de projet. Le parent envoie trois cas prédéfinis séparément et compare chaque réponse, avec vérification du format, de l'identifiant, du jeton et du type exact de la valeur. Les flux et certaines attentes sont limités ; **il n'y a pas de confinement de sécurité ni de délai global garanti**, notamment autour de `Popen`, de l'écriture ou de la mort du parent. Le sujet fixé ne crée pas de descendant.

Le [vérificateur de l'oracle](complements/verifier_oracle_externe_entierement_fictif_a_revoir.py.txt) a terminé avec code `0` pour 15 modes fictifs et trois métacontrôles (`09-oracle-fictif.json` dans le colis). Le prototype lui-même a rendu deux codes `0` et treize codes `1` :

- Le sujet normal répond correctement aux trois cas. Le mode `faux_bilan`, qui imprime seulement un bilan global de réussite, est refusé comme JSON invalide. Cela ne prouve pas que toute falsification possible sera refusée.
- Le mode `triche_par_cas` **ignore les données d'entrée** et renvoie les trois valeurs attendues connues par identifiant. Ses trois réponses sont néanmoins acceptées. Cette conformité signifie seulement que les réponses observées correspondent aux trois attentes ; aucune suite n'est construite ni attestée.
- Les autres refus ciblent notamment nonce ou identifiant incorrect, valeur ou type incorrect, clé JSON dupliquée, champ supplémentaire, trames multiples ou incomplètes, code non nul, erreur standard non vide, expiration et sortie excessive. Les trois métacontrôles rejettent des rapports fictifs altérés ; ils ne sont pas une revue indépendante.

Le nonce est communiqué au sujet : il sert à **corréler** la réponse à une requête, pas à authentifier le sujet ni à prouver un calcul. Une signature ou un bilan émis par le même code non fiable n'établirait pas davantage que des tests arbitraires ont réellement tourné. Le journal agrège les issues ; il ne conserve pas les requêtes et sorties brutes complètes de chaque sous-processus.

### Pannes de nettoyage du prototype

Une première version `01` émettait un code de processus `0` même pour des réponses refusées. Les injections fictives `06` (`06-pannes-nettoyage-oracle-fictif.json` dans le colis) ont aussi montré que l'échec du signal était masqué si l'attente échouait ensuite : seule l'attente non confirmée était rapportée. Ces observations sont conservées, sans les requalifier.

La version finale retourne `1` si les observations fictives ne sont pas conformes et accumule, dans l'issue, les pannes de signal, d'attente et de fermeture rencontrées ; une exception de création sans identité exploitable est qualifiée d'inconnue. Dans les 14 scénarios injectés `10` et quatre contrôles de l'interpréteur (`10-pannes-nettoyage-oracle-final.json` dans le colis), la double panne donne par exemple `expiration+signal_non_confirme+arret_non_confirme`, même avec un faux code enfant égal à zéro dans les contrôles de l'interpréteur. `Popen`, le sélecteur, les signaux et les descripteurs y sont remplacés en mémoire : **aucun échec réel de nettoyage n'est ainsi démontré**. Une interruption fatale, une perte de rapport ou un blocage hors des attentes simulées reste non concluante.

La version `07` avait déjà cette correction ; `09` précise en plus que les délais ne couvrent pas toute l'invocation. Les résultats `01`, `06`, `07`, `08`, `09` et `10` et leurs sources respectives restent distincts. Un code `0` de la version finale ne qualifie que les observations fictives ; le cas de triche montre pourquoi il ne valide pas une suite.

## 2. Un groupe vide ne démontre pas que tous les descendants ont disparu

Le scénario `02` (`02-groupe-detache-fictif.json` dans le colis) modifie volontairement **le surveillant de confiance** d'une copie du candidat : il crée un enfant artificiel avant `unshare`, lui fait créer une session et un groupe distincts et lui demande de fermer ses descripteurs, sans vérifier tous les résultats de fermeture. Le candidat modifié utilise un manifeste pour 11 fichiers fictifs et le mode `--verifier-sans-import`.

Dans cette unique observation, le rapport de la variante (`02-rapport-candidat-fictif.json` dans le colis) et une vérification externe constatent le groupe initial absent, tandis que l'enfant fictif détaché est encore vivant, dans sa propre session, et adopté par le vérificateur sous-reaper. Celui-ci l'a ensuite arrêté via son `pidfd` et récolté ; le journal indique ce nettoyage ciblé comme confirmé. Les PID conservés sont historiques : ils ne doivent pas être réutilisés pour signaler un processus ultérieur.

**Portée limitée :** le code de surveillance a été intentionnellement altéré et l'enfant a été créé avant l'isolement. Ce n'est ni une fuite observée du candidat inchangé ni une preuve que ce scénario est accessible à une suite réelle. Il illustre seulement qu'un groupe vide et un canari inchangé ne suffisent pas, à eux seuls, pour conclure à l'absence de tout descendant. La variante affaiblie (`02-variante-surveillant-detache.py.txt` dans le colis) et le témoin sont conservés à des fins de revue, **sans exécution automatique**.

La sonde `02` n'a pas enregistré le chemin de sa source fictive. Un répertoire candidat a été retrouvé a posteriori par proximité temporelle ; ses 11 fichiers correspondent aux constantes fictives épinglées du vérificateur V2, et ils ont été sauvegardés sans import ni exécution. L'inventaire `11` (`11-inventaire-source-fictive.json` dans le colis) précise que son association exacte avec `02` **n'est pas prouvée**. Les originaux sont conservés et leur état hors `atime` était inchangé pendant la sauvegarde.

## 3. Politique de nettoyage : modèle en mémoire, pas superviseur réel

Le [modèle de supervision](complements/modele_supervision_entierement_fictif_a_revoir.py.txt) est une machine à états pure : ses préconditions, actions et événements sont des valeurs en mémoire. Il ne lance aucun enfant et ne lit ni n'écrit de cgroup. Le [vérificateur associé](complements/verifier_modele_supervision_entierement_fictif_a_revoir.py.txt) rapporte 34 scénarios, quatre entrées invalides et quatre faux rapports rejetés (`04-modele-supervision.json` dans le colis), avec code `0` :

- Huit scénarios refusent le démarrage fictif parce qu'une ou plusieurs préconditions manquent ; aucune action fictive de signal ne suit ce refus.
- Vingt-deux scénarios concluent à un nettoyage **non confirmé** et demandent une intervention extérieure fictive : placement incertain, gardien perdu, nouvelles créations non fermées, identité changée ou inconnue, signal refusé ou incertain, événement invalide ou absence de population nulle, repeuplement observé, ou récolte inconnue ou échouée. Les erreurs simultanées restent distinctes.
- Une identité incertaine avant le signal interdit le signal simulé ; il n'y a pas de repli sur un groupe ou un cgroup partagé. Un échec de signal reste non confirmé même si un échantillon fictif ultérieur indique `populated 0`. Un résultat fictif conforme ne prévaut jamais sur un nettoyage non confirmé.
- Les quatre autres cas représentent respectivement une réponse fictive conforme, une réponse rejetée, une expiration et la mort du parent avec gardien supposé vivant. Même lorsque le modèle indique une population nulle et la récolte des enfants connus, il n'atteste ni nettoyage réel ni suite de projet. Après expiration ou mort du parent, le résultat reste inconnu.

Le premier modèle `03` utilisait un nom d'action ambigu pouvant laisser croire que le placement était établi alors qu'il pouvait être incertain. `04` le décrit comme une **tentative** ; les deux journaux restent conservés. Dans tous les cas, les préconditions du modèle sont **supposées, non vérifiées** : cgroup dédié et identité protégée, gardien extérieur vivant et capable de récolter les enfants connus, placement avant toute exécution ou création non fiable, impossibilité de migration hors périmètre et d'arrivée extérieure, puis fermeture des nouvelles créations. Leur mise en œuvre réelle, leur continuité et leurs courses ne sont pas démontrées.

La [documentation Linux amont 6.1.158](https://github.com/gregkh/linux/blob/v6.1.158/Documentation/admin-guide/cgroup-v2.rst#L894-L904) décrit `cgroup.events` : `populated 0` indique l'absence de processus **vivants** dans la sous-hiérarchie au moment considéré. Elle décrit aussi [`cgroup.kill`](https://github.com/gregkh/linux/blob/v6.1.158/Documentation/admin-guide/cgroup-v2.rst#L964-L977), qui vise l'arbre concerné, prend en compte des forks et migrations concurrents, et peut notamment être refusé pour un cgroup de type threaded. Ces propriétés ne prouvent pas qu'un processus n'est jamais sorti du périmètre avant l'opération, que l'identité de la cible est correcte, que des zombies ont tous été récoltés, ni qu'un namespace est détruit. La source amont ne démontre pas l'identité exacte du noyau local.

## 4. Cgroup observé localement et conduite en cas d'échec

La photographie en lecture seule `05` (`05-etat-cgroup-lecture-seule.json` dans le colis) a observé, pour son propre processus UID effectif `1001`, le cgroup `/user` monté sous `/sys/fs/cgroup/user`. À cet instant, six processus directs y figuraient, dont la sonde ; `populated` valait `1`. Le répertoire et son `cgroup.kill` appartenaient à root et `os.access` ne signalait pas d'accès en écriture pour l'identité effective de la sonde. Ces constats sont ponctuels et ne recherchent pas toutes les délégations possibles ailleurs.

**Aucune écriture cgroup, aucun changement de permissions ni aucune migration n'ont été tentés. Ne jamais utiliser le `cgroup.kill` de ce cgroup partagé pour une expérience.** Le modèle n'autorise pas davantage à en créer un ou à tuer des processus sur la machine réelle.

Pour une future conception réelle, les échecs ou absences de preuve doivent rester des incidents : ne pas qualifier le nettoyage de réussi ni réutiliser la ressource sur la seule foi du bilan ; conserver les éléments disponibles et faire intervenir une autorité extérieure compétente sur une cible dont l'identité et la portée sont établies. Si le gardien ou l'identité est perdu, le modèle ne prétend pas qu'une récupération automatique est possible. Cela reste une exigence de conception, pas une procédure opérationnelle validée ici.

## Traçabilité et reproduction limitée

| Pièce locale | SHA-256 |
| --- | --- |
| [Prototype d'oracle final](complements/prototype_oracle_externe_entierement_fictif_a_revoir.py.txt) | `66709f4e0c5748ff422e0f6e93f045d9752623f22370b6301024dd2fd4360bec` |
| [Vérificateur d'oracle final](complements/verifier_oracle_externe_entierement_fictif_a_revoir.py.txt) | `7fded8bb3fd2ca77153f0d47de0abf18a68ffc515da9b113ca8a4ef3266aa869` |
| [Modèle de supervision](complements/modele_supervision_entierement_fictif_a_revoir.py.txt) | `08dd6b61447f9de514363f3023052b55af48223c36ec0d802a365d8427be9324` |
| [Vérificateur du modèle](complements/verifier_modele_supervision_entierement_fictif_a_revoir.py.txt) | `3218485a8d260bc9e393967dde6402b3ffcf1c8dcddc004fa6cd0442a5f90d76` |
| Journal oracle `09` (`09-oracle-fictif.json` dans le colis) | `6d7c7eab96517884bd53d1da28796150b5d91e77ac3f0633116552accff09d02` |
| Journal descendants `02` (`02-groupe-detache-fictif.json` dans le colis) | `8dc35483d5f4e8ff0eba00e290721584133c8ab81c433d3de7c810292ef419a9` |
| Journal modèle `04` (`04-modele-supervision.json` dans le colis) | `e67f6d446f87531a42d7ebf26d99cf2859bbe4704974ccdbf55c82f532f4228f` |
| Photographie cgroup `05` (`05-etat-cgroup-lecture-seule.json` dans le colis) | `9072d97a2baa5315809bca7459ae08e11dadbda8f1b02973104e76c3daccda79` |
| Pannes initiales `06` (`06-pannes-nettoyage-oracle-fictif.json` dans le colis) | `50433fcbb617d32fe205ebb25f0aac630d517a1cec66715903b9d50d1c9c47b5` |
| Pannes version finale `10` (`10-pannes-nettoyage-oracle-final.json` dans le colis) | `6b5462866c6510abe6caa2bcecf6f6c2a5906e3e4284a8820e214ce556b5e84e` |
| Archive de la source fictive candidate `11` (`11-source-fictive-candidate.tar.gz` dans le colis) | `b1f184f97cd632b6d3c57be644ce5f139290d683c8a73a0035639336f9f2bcb4` |

Les scripts, instantanés, flux d'erreur `stderr` vides et journaux de chaque étape sont conservés dans le répertoire local `artifacts/interop_injs/.travail-synthetique-injs-helper/poursuite-locale-oracle-descendants/`. Les vérificateurs sont épinglés à leurs prototypes respectifs. Pour reproduire seulement les vérifications fictives `09` et `04`, sous le même Python système, sans root et depuis la racine du dépôt :

```sh
/usr/bin/env -i PATH=/usr/bin:/bin LC_ALL=C /usr/bin/python3.11 -I -B -S docs/syget_injs_lmd/complements/verifier_oracle_externe_entierement_fictif_a_revoir.py.txt
/usr/bin/env -i PATH=/usr/bin:/bin LC_ALL=C /usr/bin/python3.11 -I -B -S docs/syget_injs_lmd/complements/verifier_modele_supervision_entierement_fictif_a_revoir.py.txt
```

La première commande lance de nouveaux sujets **fictifs non confinés** et la seconde ne fait que des simulations en mémoire. Ne pas substituer du code de projet ou du code non fiable aux sujets ; ne pas exécuter automatiquement la variante affaiblie ni les sources fictives archivées.

## Suite recommandée

Avant tout déblocage, définir avec un relecteur indépendant les affirmations réellement recherchées et leur frontière de confiance : distinguer la conformité de réponses observées de l'attestation d'exécution de tests identifiés, protéger le contrôleur et ses observations du code soumis, puis examiner explicitement les hypothèses et échecs de création, d'isolement, de communication, de mort du parent et de nettoyage. Un éventuel essai de nettoyage réel nécessiterait un environnement dédié approprié ; rien dans cette note ne démontre qu'il existe ici. Une vérification sans import dans INJS et toute exécution de suite de projet restent des décisions distinctes nécessitant chacune une demande explicite.
