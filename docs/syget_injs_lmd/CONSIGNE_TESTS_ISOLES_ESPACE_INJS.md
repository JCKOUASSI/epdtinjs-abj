# Consigne historique pour les tests synthétiques dans l'espace INJS existant

> **Étape rapportée exécutée ; ne pas relancer cette procédure telle quelle.** Elle visait le commit initial et un dépôt suivi propre. Le travail INJS a depuis évolué ; le [rapport actualisé](RAPPORT_INJS_TESTS_LOCAUX.md) distingue 105 tests initiaux, puis 106 tests Django et les passages successifs jusqu'à 27 tests purs rapportés, ainsi que les limites de vérification. Le transfert et les tests de cycle sont eux aussi rapportés comme effectués ; la [revue statique](REVUE_STATIQUE_PATCH_INJS.md) porte sur l'ancien patch, reconstitué avec le SHA rapporté. La [reconstitution `aa4b…`](REVUE_STATIQUE_PATCH_INJS_CORRECTIONS.md) a aussi été revue statiquement ; le patch `2676e48…` a été [décodé et revu statiquement](REVUE_STATIQUE_PATCH_INJS_HELPER.md). Depuis, ses 25 tests extraits puis 38 tests d'une [simulation séparée](SIMULATIONS_HORS_LIGNE_INJS.md) ont réussi dans une copie synthétique confinée ; aucun Django INJS n'a été exécuté ici.

## Objectif et limites

Cette consigne réutilise **le code et l'interpréteur déjà présents** dans l'[espace INJS-LMD](https://arena.ai/agent/01a22098-11bb-7b3a-be7a-aa208b6a41c1). Elle ne démarre ni serveur ni conteneur et ne réutilise pas `backend/db.sqlite3`. Elle vise des **tests Django locaux**, pas un test E2E SYGET–Présences QR, pas le navigateur Vite ni l'application Flutter. Le rapport d'audit relayé situe le clone INJS au commit `93e439ecc1611bdd9a1351b992b5794ffc67bdd7` ; le vérifier à nouveau avant de tester, sans assimiler automatiquement ce commit au code chargé par les serveurs. Le bac à sable SYGET n'a pas accès directement à l'autre espace.

## Résultat relayé depuis l'espace INJS

L'utilisateur a rapporté l'exécution des quatre groupes au commit ci-dessus : **105 réussis, 0 échoué, 0 ignoré**, code de sortie 0. Le lanceur a été vérifié par empreinte ; la base était SQLite en mémoire, avec médias, journaux, cache et courriels isolés. Le rapport indique que la base d'aperçu n'a pas été utilisée et que le filtrage réseau de la sandbox exclut l'hôte de production, y compris pour le code natif. Aucun service de démonstration ni workflow n'a été sollicité. Ces affirmations sont **relayées**, non vérifiées directement dans l'espace SYGET.

**Dans ce premier passage de 105 tests**, le retard couvert était un statut `RETARD` saisi manuellement. Le rapport ultérieur indique désormais un test du calcul automatique au seuil via l'API locale et une clôture directement répétée, sans qu'ils aient été reproduits ici. L'absence est aussi couverte localement par saisie et état initial de l'API mobile ; ni le déclenchement par un worker planifié ni la propagation vers SYGET ne sont testés. Aucun navigateur Vite, client Flutter ni E2E entre applications n'a été exécuté.

Le lanceur [`scripts/tests_injs_isoles.py`](../../scripts/tests_injs_isoles.py) force SQLite en mémoire, refuse les autres bases déclarées et les ouvertures SQLite sur disque ainsi que `ATTACH`, neutralise `load_dotenv` et l'environnement hérité, utilise des médias temporaires et une boîte mail en mémoire, bloque les sockets et sous-processus Python ordinaires, puis exécute quatre groupes de tests INJS existants. Le `config.settings` INJS inspecté crée `backend/logs` à l'import et configure un fichier rotatif même en mode debug : le lanceur neutralise cette création et cette configuration, et dirige `LOGS_DIR` vers le dossier temporaire. Ses garde-fous ont été vérifiés ici sur un **faux backend** avec Django 5.2.19 et 5.1.4 ; son utilisation sur le vrai code INJS est celle rapportée ci-dessus. Ces garde-fous sont **internes au processus Python**, pas une isolation système : des extensions natives ou du code non revu peuvent les contourner ; des écritures directes hors médias ne sont pas toutes interceptées. Ne pas le relancer sans revérifier les contrôles ci-dessous.

## Message à copier dans l'espace INJS-LMD

```text
Nous avons reçu ton audit en lecture seule. Réutilise ce dépôt et son interpréteur existants pour préparer les tests synthétiques limités ci-dessous ; ne crée pas d'infrastructure supplémentaire et reste sur ta branche courante. SYGET est la référence cible des emplois du temps ; Présences QR reste dans INJS-LMD.

Règles impératives :
- Aucune requête, aucun test, aucune écriture ou migration en production ; ne contacte pas https://injs.badge-qr-code.pro/. Ne touche pas non plus au fichier backend/db.sqlite3 de démonstration ni aux fichiers de médias de l'aperçu. Ne lance, n'arrête ou ne redémarre aucun serveur, worker, conteneur ou workflow ; ne lance aucun script de seed, de déploiement ou de démarrage.
- Ne lis ni ne transmets de secret, fichier .env brut, QR, données personnelles, URL de connexion ou journal contenant ces valeurs. Ne réinitialise pas des modifications locales pour rendre le dépôt propre.
- Vérifie la branche, le commit effectif et l'état suivi du dépôt, sans changer de branche. Si le HEAD diffère de 93e439ecc1611bdd9a1351b992b5794ffc67bdd7 ou si des fichiers suivis sont modifiés, arrête et rapporte l'écart : la procédure et les tests ci-dessous ont été examinés pour ce commit.
- Avant exécution, relis le lanceur et les quatre fichiers de tests ciblés, les migrations et effets de bord des chemins qu'ils chargent : aucun fichier métier, média partagé, commande externe ou service réel ne doit être écrit. Vérifie que les protections système effectives empêchent toute sortie vers la production, y compris depuis du code natif ; le blocage des sockets Python dans le lanceur ne suffit pas à lui seul. Si une de ces garanties manque, ne lance rien et rapporte le blocage, sans la contourner.
- Ne modifie pas les garde-fous QR v2, ne force pas de statut publié, n'invente pas de Participant et n'essaie pas de connecter un webhook aux routes de lecture INJS. Les tests négatifs de refus v2 doivent rester des refus. Ne lance pas d'HTTP contre les serveurs de démonstration : les tests ciblés utilisent le client Django en processus.

Depuis la racine du dépôt INJS, si toutes les vérifications précédentes sont satisfaites et si gh est disponible, récupère le lanceur de la branche SYGET ouverte, vérifie son empreinte, puis utilise l'interpréteur Python déjà installé pour le backend :

  set -euo pipefail
  export GIT_OPTIONAL_LOCKS=0
  test "$(git rev-parse HEAD)" = "93e439ecc1611bdd9a1351b992b5794ffc67bdd7"
  test -z "$(git status --porcelain --untracked-files=no)"
  backend="$(git rev-parse --show-toplevel)/backend"
  python_injs="$backend/.venv/bin/python"
  test -x "$python_injs"  # sinon retrouver l'interpréteur existant ; ne rien installer
  lanceur="$(mktemp -t injs-tests-isoles.XXXXXXXX.py)"
  trap 'rm -f -- "$lanceur"' EXIT
  gh api 'repos/JCKOUASSI/epdtinjs-abj/contents/scripts/tests_injs_isoles.py?ref=arena%2Fe42869d7-epdtinjs-abj' --jq .content | base64 -d > "$lanceur"
  printf '%s  %s\n' '287e812b50d0c9285caae129d7da9b23a2d1024a0a9eeac96cda12d0740a9e0b' "$lanceur" | sha256sum -c -
  env -i PATH=/usr/bin:/bin "$python_injs" -B "$lanceur" --backend "$backend"

Une empreinte différente, un groupe manquant, une configuration de base inattendue, un effet de bord ou une tentative de réseau/sous-processus doit arrêter l'opération et être rapporté ; ne désactive pas les contrôles. Le lanceur utilise uniquement les quatre groupes suivants :
- presences.test_seances_edt : QR et scan locaux du chemin historique, contrôle de groupe, émargement et clôture ;
- presences.test_seances_edt_mobile : APIs de scan mobile simulées, notamment entrée/sortie, pas l'application Flutter ;
- edts.tests.test_interop_presences : registre et attendus INJS locaux, sans récepteur SYGET prouvé ;
- edts.tests.test_qr_v2_phase4 : scénarios fictifs v2, dont les refus d'identités non attestées.

Rapporte seulement : branche et commit, contrôles d'isolation réussis ou manquants, moteur et base de test effectivement utilisés (en mémoire ou non), code de sortie, nombre de tests réussis/échoués/ignorés et noms des scénarios en échec. Indique explicitement les cas de retard et d'absence effectivement couverts, et ceux non testés. Ne partage pas les journaux bruts, QR ou jetons. Dis « tests INJS locaux » et non « E2E intégré ». Ne modifie aucune donnée de l'aperçu.
```

## Après ces tests, avant un E2E réel

1. Identifier les endpoints et les deux processus réellement communicants, sans utiliser la production. Ni les URLs d'espace Arena, ni les deux serveurs sur leur port local ne prouvent cette communication. Rechercher une préproduction existante ou, si aucune n'existe, qualifier une configuration locale isolée et sa base de données de test avant toute écriture applicative.
2. Concevoir le récepteur INJS pour la **véritable sortie SYGET**, ou un consommateur pull après choix du contrat : clé d'idempotence signée, UUID et version de séance, authentification, accusé de réception et ordre/reprise. Une réponse `2xx` ne démontre pas une clôture métier. Les endpoints `edts/api_interop.py` inspectés gèrent leur propre registre INJS ; leur existence ne prouve pas un récepteur SYGET.
3. Établir un lien stable et sans collision entre l'UUID SYGET, le registre INJS et l'affectation QR numérique, les enseignants, salles et groupes. Résoudre les étudiants par identifiants stables avec une attestation `Participant` et des appartenances actives vérifiables ; refuser les ambiguïtés, les absents et les collisions sans créer de fausses identités. Le maître des inscriptions et des membres de groupe reste à confirmer.
4. Implémenter et tester une voie autorisée pour les occurrences datées **avec attestation vérifiable**, conservation des protections existantes et tests négatifs ; ne pas simplement retirer les refus v2. Couvrir groupes mutualisés, sous-groupes, dates d'effet, fuseaux Paris/Abidjan, reprogrammation et formations hors LMD.
5. En environnement réellement isolé, exercer ensuite la chaîne complète : planifier et publier depuis SYGET, vérifier livraison et attendus, générer le QR, badger entrée/sortie, retard et hors-groupe, constater l'absence à la clôture, renvoyer l'état vers SYGET ; répéter avec erreur d'authentification, rejeu et reprise. Tester séparément la concurrence sur PostgreSQL et les effets des workers et du stockage.

Tout résultat doit distinguer **tests locaux**, **récepteur connecté**, **traitement métier confirmé** et **E2E inter-systèmes**. Aucun de ces derniers niveaux n'est validé par le présent document.
