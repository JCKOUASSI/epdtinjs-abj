# Vérifications locales SYGET : SQLite et PostgreSQL jetable

Ces résultats concernent **le code et les données fictives de cet espace**, pas l'instance INJS, Présences QR, les services déployés ni l'intégration de bout en bout. Les résultats ne valident pas le confinement du lanceur V2, qui reste bloqué en attente d'une revue indépendante.

## Résultats de la régression

Les deux suites complètes ci-dessous ont été exécutées sur le commit `30c1d02f61513704a0c5fc8b072b6f42d5c37f0e`, y compris les six tests du diagnostic d'installation CI.

- Suite SYGET complète sur SQLite : **692 réussis, 26 ignorés, 4 échecs attendus (`xfail`)**, deux avertissements Django `RemovedInDjango60Warning`, couverture **81,95 %** (seuil 50 %). Les 26 cas ignorés sont les cas de concurrence réservés à PostgreSQL.
- Suite SYGET complète sur un PostgreSQL **16.2 jetable** : **718 réussis, 4 échecs attendus (`xfail`)**, deux mêmes avertissements Django ; couverture non mesurée sur ce passage. Ces deux totaux décrivent des exécutions distinctes, à ne pas additionner.
- Les quatre `xfail` signalent des **blocages réels et non corrigés** : deux portent sur la [suppression d'un parent](../../tests/injs_lmd/test_suppression_parents_interop.py), deux sur [l'affectation RUP d'un enseignant](../../tests/formations/test_rup_interop_limites.py). Les essais sont stricts : une protection future qui réussit exigera de retirer le marqueur et de réexaminer la politique retenue. Une suite verte malgré ces échecs attendus ne valide pas l'activation interop.
- Passage précédent, avant les corrections PATCH / admin et ces tests : 661 réussis et 19 ignorés sur SQLite, 680 réussis sur PostgreSQL ; ne pas additionner ces passages.
- Ruff, Black (`--target-version py311` dans cet environnement Python 3.11) et `git diff --check` réussissent. `manage.py check` et `makemigrations --check --dry-run` ne signalent aucun problème ni changement de migration. `check --deploy` ne signale aucun problème avec une configuration et des secrets **fictifs** ; cela ne valide ni connexion ni déploiement réel. Un premier contrôle utilisant une clé fictive trop courte a correctement émis l'avertissement Django `security.W009` ; le contrôle final utilise une clé fictive plus longue. La commande usuelle `manage.py test` est refusée avec la configuration de production fictive ; ce contrôle ne détecte pas tous les lanceurs de tests programmatiques.
- L'empreinte SHA-256 de la base locale d'aperçu non versionnée `test.sqlite3`, précédemment relevée à `3a83ef28339fac175737e015bb41b2c3bb0a379915c0d46ed1dfc1c11fec6a99`, était `333dbe9af69b5eca1b82ea1dc112644c6071f863e986a7253d5537521040ac9b` lors d'un contrôle ultérieur. Les relevés disponibles n'établissent ni la cause de ce changement ni la préservation de cette base pendant les dernières suites ; le serveur d'aperçu qui l'utilise était aussi actif. Le fichier n'a pas été restauré. Les prochains tests doivent utiliser une base explicitement isolée et en vérifier le ciblage.

## Préparation de la CI GitHub

L'[exécution 46292939756](https://github.com/JCKOUASSI/epdtinjs-abj/actions/runs/46292939756) du commit `741d1445f26b7964ea62937aac755a163d685522` a échoué à l'installation des dépendances dans les trois jobs, avant Ruff, Black, pytest ou les contrôles Django. Les annotations ne précisent pas la cause et le téléchargement des journaux détaillés est inaccessible depuis cet environnement ; ne pas attribuer l'échec à une cause supposée. La relance demandée par API a reçu `403` : l'intégration courante ne dispose pas de `Actions: write`.

Une résolution **sans installation** avec pip local, contrainte à Python 3.12 et aux roues binaires, a abouti ; ce n'est pas une reproduction du runner ni une preuve que l'installation y réussira. Le [script d'installation CI](../../scripts/install_ci_dependencies.sh) conserve le code d'échec de pip et émet désormais, quand c'est possible, une catégorie prédéfinie dans une annotation GitHub, sans y recopier de lignes brutes. Ses six scénarios fictifs ont réussi localement ; ils ne testent ni PyPI ni l'exécution GitHub. L'[exécution suivante 46293311403](https://github.com/JCKOUASSI/epdtinjs-abj/actions/runs/46293311403), sur le commit `30c1d02f61513704a0c5fc8b072b6f42d5c37f0e`, a terminé ses trois jobs avec succès. La cause du précédent échec reste inconnue. Le statut du HEAD courant doit être lu dans les checks de la PR ; quatre tests restent explicitement `xfail`.

## Courses réellement exercées

Les [26 cas de concurrence](../../tests/injs_lmd/test_concurrence_interop_postgres.py) utilisent des connexions distinctes, l'isolation `READ COMMITTED`, des lignes fictives commises et un transport injecté. Les essais de verrouillage synchronisent les fils et observent effectivement le blocage avec `pg_blocking_pids()`. Ils couvrent :

1. Deux livreurs push, dans les deux ordres succès/échec et avec un compteur initial normal ou proche de saturation ; un acquittement pull pendant un push en échec. **Deux envois de la même clé restent possibles.**
2. Deux callbacks de clôture sur un registre ; une clôture obtenue avant dépublication, annulation, republication individuelle ou publication de groupe ; et la modification HTTP face à la clôture dans les deux ordres.
3. Les fonctions de préparation et de réconciliation de régénération regroupées dans une même transaction : clôture avant régénération, clôture après régénération, et modification avant régénération. Ces trois essais concurrents simulent la création de la nouvelle séance : ils ne lancent pas l'algorithme complet de planification en concurrence. Une régression non concurrente vérifie aussi le rollback du véritable `PlanningService` après réconciliation.
4. Une reprogrammation tentée après une clôture concurrente de sa cible ; deux premières publications de la même séance ; et deux publications de séances distinctes d'un même groupe lors de l'attribution de leurs clés.
5. Publication d'un groupe pendant la première publication individuelle d'une autre séance du même lot. Avant la correction, ce cas a reproduit un interblocage PostgreSQL entre le verrou de groupe et le verrou de séance ; après préverrouillage ordonné des séances sélectionnées, les deux opérations finissent et réutilisent le même événement de publication pour la séance commune.
6. PATCH de l'API historique face à la clôture et à la première publication, dans les deux ordres ; et première publication face à une modification ou une suppression admin de séance, individuelle ou en lot. Les opérations bloquées attendent effectivement le verrou et relisent le registre avant de décider.

Ces entrelacements précis ne démontrent pas la sérialisation générale des opérations, l'absence d'interblocage, les écritures ORM directes, la cohérence d'un changement concurrent d'appartenance lors de la photographie, ni la compatibilité avec un autre moteur ou une autre isolation. Les tests SQLite ne démontrent pas les verrous PostgreSQL. Les suppressions de groupes et formations et l'affectation RUP restent **bloquantes**, tout comme la politique d'écriture des registres et de l'Outbox ; le récepteur, les droits QR, la supervision et les reprises restent à valider séparément.

## Conditions et précautions du cluster

Le serveur utilisé était réservé aux tests : répertoire et socket privés sous `/tmp`, TCP désactivé, base système `postgres`, utilisateur `syget_test`, données exclusivement fictives. La base Django de test est créée puis supprimée par pytest sous un nom aléatoire. La collision de nom est très improbable, pas mathématiquement impossible : **ne jamais utiliser ces paramètres avec un cluster contenant des données à conserver**, même une base portant un nom différent. Les délais de verrou et de requête des paramètres de test ne sont pas ceux de la production.

Les paramètres [`tests/settings_postgres_jetable.py`](../../tests/settings_postgres_jetable.py) refusent notamment un hôte TCP, un chemin ou des permissions inattendus, un marqueur non concordant et un serveur dont le répertoire de données, le socket, le port ou `listen_addresses` ne correspondent pas. Ces contrôles limitent les erreurs de ciblage ; ils ne sont ni une authentification forte ni un confinement de code non fiable. Les [tests de configuration](../../tests/test_configuration_postgres_jetable.py) exercent les refus avec un serveur simulé.

Le [script de test](../../scripts/tests_postgres_jetable.sh) automatise la création d'un **nouveau cluster entièrement jetable** sous `/tmp`, avec socket privé et sans TCP ; il lance la suite avec un environnement nettoyé puis arrête le serveur et supprime son répertoire, ou conserve celui-ci si l'arrêt n'est pas confirmé. Il exige des binaires PostgreSQL locaux de confiance (`pg_config --bindir`, ou `SYGET_TEST_PG_BIN_DIR`) et refuse root. La CI utilise cette méthode sur un runner jetable ; elle ne se connecte pas à la production. Un arrêt forcé du job ou une panne de la machine peut interrompre le nettoyage : vérifier le résultat avant réutilisation de l'hôte.

Pour une préparation manuelle alternative, faire préparer par un opérateur un **nouveau cluster entièrement jetable**, avec les permissions, le marqueur, l'utilisateur, le port et le socket exigés par ce module, et des binaires PostgreSQL obtenus selon la procédure de confiance de l'organisation. Dans un environnement de test dépourvu de secrets, après avoir défini `BASE` comme chemin absolu de ce cluster préparé :

```sh
env -i PATH="$PATH" HOME="$HOME" LC_ALL=C.UTF-8 \
  PYTHONDONTWRITEBYTECODE=1 PYTHON_DOTENV_DISABLED=1 \
  DJANGO_SETTINGS_MODULE=tests.settings_postgres_jetable \
  DJANGO_PRODUCTION=0 DJANGO_USE_SQLITE=0 DJANGO_SECRET_KEY=cle-fictive \
  DEBUG=1 ALLOWED_HOSTS=localhost,testserver \
  INJS_LMD_BASE_URL='' INJS_LMD_API_TOKEN='' SYGET_INTEROP_API_TOKEN='' \
  PRESENCES_QR_WEBHOOK_URL='' PRESENCES_QR_WEBHOOK_SECRET='' \
  SYGET_TEST_PG_REPERTOIRE="$BASE" SYGET_TEST_PG_MARQUEUR="$(cat "$BASE/marqueur-test")" \
  python3 -m pytest -q -p no:cacheprovider --no-cov
```

Les binaires employés dans cet essai proviennent de la roue tierce `pgserver` 0.1.4 pour Linux x86_64 / Python 3.11. Sa somme SHA-256 vérifiée au téléchargement était `d595789b47624a3d963aa9aa6359da9be31beb7e61f1a45541953242068b8813` ; cette correspondance ne constitue pas une vérification indépendante de provenance. Les binaires, le cluster et les journaux sous `/tmp` ne font pas partie du dépôt et peuvent disparaître.
