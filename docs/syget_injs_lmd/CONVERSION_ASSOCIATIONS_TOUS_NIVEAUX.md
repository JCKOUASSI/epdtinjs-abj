# Proposition de conversion des associations « tous niveaux administratifs » (historiquement « tous grades »)

## Statut et périmètre

Cette procédure est **préparée, non autorisée pour une base réelle ni une base d'aperçu**. Les seules conversions et restaurations effectuées lors du développement l'ont été sur des données fictives dans des copies isolées. La PR reste en brouillon : le déploiement, la migration `injs_lmd.0005`, l'activation et le raccordement INJS restent bloqués en attente de stratégie et de revue indépendantes. Une CI verte ne valide pas cette procédure d'exploitation.

La règle historique « niveau administratif vide » et la règle académique « tous niveaux et semestres » sont deux mécanismes différents. La conversion préserve le module, le type et les heures, mais **peut changer l'éligibilité et le volume retenu par le planning**. Par exemple, avec un groupe de grade connu et un volume de module de formation variable, le repli historique sur « tous les niveaux administratifs » peut être refusé, alors que la règle académique générale peut s'appliquer. Aucune correspondance automatique n'est faite pour un niveau administratif précis. Les niveaux et semestres futurs sont compris dans la règle générale.

Le tableau distingue les deux catégories : `Niveau administratif — tous (historique) : 20h` et `TST / Niveau administratif — tous (historique)` pour l'ancienne règle ; `Niveau — tous : 20h` et `TST / Niveau — tous` pour une véritable règle générale académique. Le second libellé n'apparaît pour une ligne historique qu'après conversion effective. Si plusieurs règles coexistent, elles restent toutes visibles. Aucune règle n'est convertie par le simple affichage de la page ou par une migration Django.

## Outil local et garde-fous

La commande `convertir_tous_grades_niveaux` est en **lecture seule par défaut** et exige un alias de base explicitement choisi. L'inventaire liste uniquement les associations dont `grade_cible` est exactement vide ; une valeur contenant des espaces n'est pas traitée comme vide. L'analyse d'un ID particulier peut aussi signaler qu'il ne s'agit pas d'une règle générique. Un seul ID peut être converti à la fois et uniquement avec une empreinte du plan, une confirmation explicite et une nouvelle archive.

Une conversion est refusée si le volume n'est pas positif, si d'autres règles de niveau administratif existent pour le même module/type, si une règle de niveau **ou** de semestre existe déjà, ou si ce couple est déjà utilisé par un module de formation, une séance ou un registre interop identifiable. Aucun de ces blocages ne peut être contourné par la commande. Ces cas nécessitent un arbitrage et, si nécessaire, une autre procédure revue : ils ne sont pas convertis silencieusement. Aucun type de formation n'est supposé « INJS » ou « hors INJS » par son code ; le périmètre doit être validé pour chaque couple.

Les contrôles sont volontairement incomplets. En particulier, ils ne prouvent pas l'absence d'utilisation hors de l'application, dans des exports, traitements ou bases externes, ni l'identité d'un registre dont le module est nul. Ils n'évaluent pas tous les effets futurs sur les catalogues, profils, groupes, semestres et planifications. L'empreinte couvre la configuration non secrète, la source et les compteurs du plan, pas l'intégralité de la base ; elle n'authentifie pas le serveur. Les lectures de l'inventaire ne constituent pas un instantané global.

Avant toute utilisation ultérieure :

1. Obtenir l'accord métier sur **chaque** module/type et ses usages, y compris les formations historiques et hors LMD. Ne pas déduire que deux règles sont équivalentes parce que leurs heures sont identiques.
2. Faire revoir le code et la procédure indépendamment ; disposer d'une **sauvegarde complète testée**, d'un plan de retour et des autorisations d'exploitation. L'archive unitaire ne remplace pas cette sauvegarde.
3. Vérifier explicitement la cible configurée, suspendre toutes les écritures applicatives et administratives pour la durée de l'opération et vérifier que le schéma est à jour. Les verrous de la commande ne suffisent pas à imposer cette maintenance aux autres processus ; SQLite ne fournit pas les mêmes verrous de lignes que PostgreSQL.
4. Refaire l'analyse après la suspension, valider les blocages et l'impact, puis seulement envisager l'opération unitaire. Conserver les résultats et l'archive dans un emplacement sécurisé, hors du dépôt.

## Exemple à répéter uniquement sur une copie autorisée

Les valeurs ci-dessous sont des exemples à adapter après validation ; `default` n'identifie pas à lui seul un environnement sûr. Sans `--appliquer`, la commande ne convertit ni ne supprime de ligne :

```bash
python manage.py convertir_tous_grades_niveaux --database default --max-affiches 20
python manage.py convertir_tous_grades_niveaux --database default --apres-id 20 --max-affiches 20
python manage.py convertir_tous_grades_niveaux --database default --association 123
```

L'inventaire indique le nombre restant, si les détails sont tronqués et le dernier ID affiché pour la page suivante. Pour un ID, `applicable: false` et les codes de `blocages` interdisent l'application. `applicable: true` signifie seulement que les contrôles limités de la commande passent, **pas** que l'impact est nul ou que l'opération est autorisée. Le JSON comprend une `empreinte_plan` pour la source et les compteurs analysés.

Après revue et suspension des écritures, la forme de conversion unitaire est :

```bash
python manage.py convertir_tous_grades_niveaux --database default \
  --association 123 --appliquer --empreinte EMPREINTE_DU_PLAN_VALIDE \
  --archive /chemin/securise/archive-nouvelle.json --confirmer-impact
```

La commande refuse une archive déjà existante, crée la règle de niveau avec le même volume, enregistre une archive privée et retire la règle historique dans une transaction. L'archive est écrite **avant le commit** : elle peut subsister même si la transaction est annulée ou si la connexion échoue. Son existence ne prouve donc pas le succès ; contrôler aussi l'état de la base et le résultat. L'empreinte de l'archive est renvoyée après le commit. Une panne du stockage de l'archive, du serveur ou une écriture hors protocole n'est pas couverte exhaustivement ; conserver aussi la sauvegarde complète.

## Retour arrière contrôlé

Sur une copie autorisée et toujours en maintenance, la commande peut restaurer l'ID et la règle d'origine si la destination correspond encore à l'archive, si l'ancien ID est libre, si aucune autre règle du couple n'est apparue et si aucun module de formation, séance ou registre interop identifiable n'utilise désormais ce couple :

```bash
python manage.py convertir_tous_grades_niveaux --database default \
  --restaurer /chemin/securise/archive-nouvelle.json \
  --empreinte EMPREINTE_DE_L_ARCHIVE --confirmer-impact
```

La restauration refuse les cas modifiés au lieu d'écraser des données. L'archive et son empreinte doivent être conservées et protégées séparément : un SHA-256 détecte une modification par rapport à la valeur conservée, mais ne constitue pas une signature d'authenticité. Une archive créée avant une transaction finalement annulée ne sera pas automatiquement interprétée comme un succès. Si les conditions ne sont plus remplies, suspendre l'opération et faire examiner la sauvegarde complète ; la restauration automatique ne prétend pas couvrir tous les scénarios.

## Vérifications effectuées

Les suites complètes sur des données fictives dans deux copies privées ont donné **1 431 réussites et 149 ignorés sur SQLite**, avec **83,42 %** de couverture, et **1 580 réussites sur PostgreSQL jetable**, sans mesure de couverture (deux avertissements Django connus par passage). Les tests ciblés de conversion et d'associations ont donné séparément **71 réussites et 1 ignoré sur SQLite**, et **72 réussites sur PostgreSQL** ; ces passages ne s'additionnent pas. Ils couvrent l'affichage, la lecture seule, les refus, l'archive exclusive, une conversion et une restauration, le changement de résultat du dispatch, le rollback simulé et des modifications après conversion. Sur PostgreSQL, un essai a observé deux conversions concurrentes du même couple se sérialiser, puis la seconde refuser la source disparue. Il ne démontre pas la sécurité face à d'autres écritures ni supprime la nécessité de la maintenance. Ces tests ne prouvent ni l'équivalence métier ni la sécurité d'une base réelle. La commande n'a pas été exécutée sur une base d'aperçu ou d'exploitation. L'empreinte du fichier d'aperçu a toutefois varié pendant qu'un serveur d'aperçu était actif ; la cause n'a pas été établie et le fichier n'a pas été restauré.
