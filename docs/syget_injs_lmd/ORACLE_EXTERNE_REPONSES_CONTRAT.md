# Oracle extérieur de réponses pour le contrat SYGET

## Ce qui est corrigé — et ce qui reste bloqué

Le [nouvel oracle](../../scripts/oracle_externe_contrat_syget.py) garde les attentes et les décisions dans le processus du contrôleur, sans importer le sujet et sans lui demander un bilan de tests. Pour chaque cas, le contrôleur compare une réponse individuelle à son attente ; un simple `BILAN_SUITE` et un code `0` ne suffisent pas. Il refuse notamment absence de réponse, identifiant incorrect, doublons JSON, trames multiples, valeurs de types différents, erreur standard et code de processus non nul ou inconnu. Un rapport ne peut être favorable qu'après tous les cas prévus.

**Ce composant n'est pas un lanceur ni un bac à sable.** Il ne crée aucun processus, ne prend aucun chemin INJS et ne communique avec aucun service. Il ne peut vérifier que les observations transmises par son appelant sont authentiques, ni borner lui-même le temps ou les octets *avant leur collecte*, ni arrêter des descendants. Il n'est pas relié aux lanceurs historiques ou à la V2, dont l'exécution de suite reste bloquée.

Un résultat `observations_conformes` signifie uniquement que les 30 réponses fournies au contrôleur correspondent aux attentes de ces cas. Il ne prouve pas qu'un module, un algorithme ou des tests `unittest` identifiés ont tourné. Un sujet peut imiter les réponses : les identifiants et la clé fictive lui sont communiqués et ne l'authentifient pas. Les données variables rendent une simple table de réponses fixes moins pertinente, sans prévenir toutes les imitations. Aucune revue indépendante n'a été obtenue.

## Plan observé

Le plan comporte **30 cas synthétiques** : sept acceptations attendues (les six types d'événement et des en-têtes en minuscules) et 23 refus ciblés, notamment signature absente ou erronée, octets modifiés, en-têtes contradictoires, UUID non canonique, version booléenne ou nulle, type ou clé incohérents, doublons JSON, nombres non finis, UTF-8 invalide, profondeur et taille excessives. L'UUID, la version, une donnée fictive, la clé HMAC de test et les identifiants de requête sont renouvelés à chaque plan. La limite de 256 Kio caractérise le parseur examiné, **pas un accord sur les charges de production**. Ce plan teste une partie de son enveloppe minimale ; il ne remplace ni les vecteurs réels de l'Outbox, ni les scénarios de cycle, ni les suites de 29/39 tests.

Les [tests locaux](../../tests/injs_lmd/test_oracle_externe_contrat_syget.py) exercent notamment un sujet **entièrement fictif et fixe**, lancé dans un autre processus, puis le faux bilan et les réponses incorrectes. Cette doublure est du même auteur, sans confinement de sécurité : ce n'est pas le code INJS. Les tests vérifient aussi que l'oracle lui-même ne démarre ni processus ni réseau. Aucune suite INJS n'est exécutée par ce composant.

## Interface entre contrôleur et sujet

`OracleContrat.prochaine_requete()` renvoie une ligne JSON UTF-8 avec exactement `version`, `id`, `corps_base64`, `entetes` et `secret_fictif`. Le corps décodé et les en-têtes constituent l'entrée du parseur ; le secret est généré pour le test et ne doit jamais être un secret de production. Les noms des cas et attentes ne figurent pas dans la requête.

Le sujet répond par une unique ligne JSON UTF-8 :

- entrée acceptée : `{"version":1,"id":"…","issue":"accepte","valeur":{…}}`, où `valeur` est l'objet intégral retourné ;
- entrée refusée : `{"version":1,"id":"…","issue":"rejete"}`.

Après avoir observé la fin de l'invocation et la fermeture de ses flux, le contrôleur appelle `enregistrer(stdout=..., stderr=..., code=...)`, avec des octets et un code entier. Tout défaut arrête le plan. `rapport()` indique `incomplet`, `non_conforme` ou `observations_conformes`, avec trois indicateurs explicitement faux pour l'exécution de suite, l'authentification du sujet et le confinement/nettoyage. Une réponse supplémentaire sans requête invalide le résultat.

L'API suppose une invocation par cas et une collecte complète des flux. Un transport futur doit notamment empêcher le code soumis d'accéder à la mémoire, aux attentes et aux fichiers du contrôleur, borner les lectures **pendant** la collecte et le temps global, distinguer interruption et code `0`, et attester séparément le nettoyage. Le retour d'un `bytes` fabriqué par l'appelant ne devient pas une observation authentique grâce à l'oracle.

## Prochaine étape sûre

Fournir un environnement jetable effectivement dédié et une supervision extérieure dont la création, la mort du parent et le nettoyage des descendants sont vérifiés ; la faire examiner indépendamment avant de brancher un adaptateur de sujet. Le cgroup local `/sys/fs/cgroup/user` est partagé et n'est **pas** une cible d'essai : ne pas utiliser son `cgroup.kill`. En cas de doute sur l'identité de la cible ou sur le nettoyage, ne pas conclure à la réussite ni élargir le signal. Les anciens artefacts restent conservés comme preuves historiques ; ne pas les exécuter automatiquement.

Même un futur passage de ces 30 observations ne validera ni réception durable, concurrence PostgreSQL, identités QR, raccordement E2E, worker ou production. Ces éléments demandent leurs propres contrats, environnements et tests.
