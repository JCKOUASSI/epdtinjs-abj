# Dossier pour une relecture indépendante : oracle et supervision

> **Pièces pour la revue :** les noms suivis de « dans le colis » désignent des fichiers du [colis de relecture historique](../../artifacts/interop_injs/dossier-relecture-independante.zip) (SHA-256 `5b39e50fc252b3ca53142287048a7511097997dd897c3fc0a5693ccc9b2a4c57`). Ce colis a été préparé avant la présente mise à jour de PR : ses documents et son « non publié » décrivent cet instant historique. Il contient des journaux et variantes fictives, y compris des PID historiques ; **ne pas exécuter automatiquement** et ne jamais réutiliser ces PID. La copie complète du répertoire de travail et les archives historiques plus volumineuses restent locales.

## Mandat et état

**Statut : en attente de relecteur indépendant et de décision ; aucune validation indépendante n'a encore été obtenue.** Ce dossier est préparé par l'auteur des prototypes et de leur revue locale. Il demande une analyse critique ; il ne constitue pas cet avis.

L'objectif est de décider si une conception future peut, sous des hypothèses précisément documentées :

1. distinguer des réponses observées de l'exécution de tests identifiés, sans accepter un bilan fabriqué par le code soumis ;
2. suivre et arrêter les processus d'une exécution, y compris après interruption, sans mettre en danger des processus extérieurs, et déclarer tout nettoyage incertain comme incident.

Le [candidat V2](complements/lanceur_confinement_synthetique_v2_a_revoir.py.txt) est inchangé, bloque son option de suite et conserve un [avis local défavorable](REVUE_SEPAREE_LANCEUR_CONFINEMENT_V2.md). La [poursuite fictive](NOTE_POURSUITE_LOCALE_ORACLE_SUPERVISION.md) n'a pas résolu ces deux points. Aucun code de projet ni test de projet n'est à lancer pour la préparation de cette revue ; une vérification dans INJS et une suite de projet restent des décisions distinctes. Le fait de remplir la [fiche d'avis](FICHE_AVIS_RELECTURE_INDEPENDANTE.md) n'autorise pas, à lui seul, à les exécuter.

**Action demandée au relecteur :** examiner les hypothèses, chercher des contre-exemples et remplir la fiche avec des constats sourcés. Un avis favorable à un protocole futur ne vaut pas validation d'une implémentation, d'un environnement, d'INJS ou de la production. Tout point non vérifié reste « inconnu ».

## Pièces de départ et portée des observations

| Pièce | Ce qu'elle montre | Ce qu'elle ne montre pas |
| --- | --- | --- |
| [Revue V2 et journal fictif `05`](REVUE_SEPAREE_LANCEUR_CONFINEMENT_V2.md) | 60 cas fictifs, dont un faux bilan accepté sur variante modifiée | Exécution authentique des vraies suites ou confinement complet |
| Oracle fictif, journal `09` (`09-oracle-fictif.json` dans le colis) | Le faux bilan global est refusé ; des réponses préenregistrées par cas sont acceptées | Que l'algorithme attendu ou une suite réelle a tourné |
| Descendant détaché, journal `02` (`02-groupe-detache-fictif.json` dans le colis) | Groupe initial absent alors qu'un enfant fictif existe encore, puis nettoyage ciblé rapporté | Une fuite de la V2 inchangée : le surveillant était modifié avant l'isolement |
| Modèle de supervision, journal `04` (`04-modele-supervision.json` dans le colis) | Refus et incidents dans 34 scénarios en mémoire | Une opération ou un nettoyage réel de cgroup |
| Pannes injectées de l'oracle `10` (`10-pannes-nettoyage-oracle-final.json` dans le colis) | 14 pannes et quatre contrôles entièrement simulés, dont deux erreurs de nettoyage cumulées | Le comportement réel du noyau lors de ces pannes |
| Capture des sources amont (`00-sources-amont.json` dans le colis) | Révisions Git, empreintes de sept fichiers et extraits | L'identité exacte du noyau ou des binaires locaux |

La revue V2 et les vérificateurs sont du même auteur. Les journaux sont des observations locales, parfois agrégées ou tronquées, et pas tous des traces brutes. La source fictive sauvegardée après le scénario `02` correspond aux constantes attendues, mais son association exacte à ce scénario n'est **pas prouvée**. Les variantes affaiblies et archives de sources sont des pièces de lecture : **ne pas les exécuter automatiquement**. Les empreintes constituent un contrôle de concordance des octets, non une preuve d'origine ou d'indépendance.

## Modèle de menace proposé — à critiquer, non validé

- **Code soumis et ses descendants : non fiables.** Ils peuvent produire des sorties arbitraires, quitter avant la fin, modifier leur état en mémoire, créer ou détacher des processus, fermer ou hériter des descripteurs accessibles, provoquer des délais et chercher à influencer les observations. Une suite et un module importé dans le même interpréteur peuvent partager cet état.
- **Testeur, contrôle de lancement, gardien extérieur et stockage des preuves : supposés fiables et séparés du code soumis.** Leur implémentation, leur isolation, leurs identités et la protection des canaux restent à concevoir et à vérifier. Un simple nom de processus, un fichier de rapport ou un nonce ne matérialise pas cette frontière.
- **Noyau et administrateur de l'environnement de test : supposés fiables.** Définir explicitement les privilèges, les utilisateurs, les espaces de noms, les montages, les limites de ressources, les accès aux cgroups et la possibilité d'un autre acteur du même UID. Si ces hypothèses ne sont pas tenables, réduire la prétention ou refuser l'essai ; ne pas les déduire d'un test unique.
- **Intégrité des entrées :** une mesure doit porter sur des octets et dépendances identifiés, conservés hors de portée de modification par le sujet pendant l'exécution. Un hash avant/après n'exclut pas, à lui seul, une modification transitoire ou une course de substitution.

### Trois niveaux d'affirmation à ne pas confondre

1. **Réponses observées :** pour des cas et un protocole identifiés, un contrôleur a reçu des valeurs conformes à ses attentes. C'est la seule conclusion positive illustrée par l'oracle fictif. Elle ne prouve ni le calcul interne, ni un comportement général.
2. **Tests identifiés exécutés :** une telle affirmation exigerait un plan et un exécuteur de confiance, une frontière empêchant le sujet de modifier leurs décisions et leurs preuves, ainsi qu'un compte rendu protégé des étapes effectivement observées. Si ces conditions ne sont pas établies, l'état est inconnu. Un `unittest` exposé au code non fiable dans le même interpréteur ne les satisfait pas par simple formatage du rapport.
3. **Propriétés générales / confinement :** des tests finis, une signature ou une trace ne prouvent pas l'absence de tout défaut. Une signature par une autorité extérieure peut protéger une affirmation qu'elle a réellement vérifiée ; elle ne transforme pas un bilan non fiable en preuve de sémantique.

Un nonce donné au sujet permet au mieux de corréler des échanges dans le protocole considéré ; le sujet peut le recopier. Des cas imprévisibles peuvent limiter certaines triches, sans démontrer à eux seuls le fonctionnement général ou l'exécution d'une suite arbitraire. Le plan de test doit dire exactement ce qu'un observateur peut constater et ce qu'il ne peut pas constater.

## Questions bloquantes à examiner

### A. Oracle, identité et preuve du résultat

- **A1 — Autorité du plan :** qui choisit et protège la liste exacte des cas, leurs assertions, leurs dépendances, l'environnement et leurs identités ? Comment exclure les substitutions entre mesure et usage ? Quel est le périmètre précis de confiance des tests eux-mêmes ?
- **A2 — Frontière d'exécution :** le sujet peut-il modifier le moteur d'assertion, intercepter l'import, manipuler l'état du contrôleur ou émettre lui-même un événement présenté comme venant du testeur ? Si oui, quelle affirmation plus faible reste légitime ?
- **A3 — Canaux :** comment l'observateur distingue-t-il la source des événements, les corrèle-t-il à une invocation, détecte-t-il duplication, omissions, ordre incorrect, interruption et perte de rapport ? Les secrets et clés éventuels restent-ils inaccessibles au sujet ?
- **A4 — Assertions de sortie :** un code zéro, un marqueur d'import, un résumé imprimé ou une réponse correcte connue ne doit pas être assimilé à une preuve d'exécution de tous les tests. Que devient le résultat quand la preuve est absente ou ambiguë ?
- **A5 — Limites :** définir les cas où seuls des résultats fonctionnels sont observables, notamment face à des réponses préenregistrées ; ne pas exiger d'un protocole fini la preuve d'un algorithme général.

### B. Création, suivi et nettoyage

- **B1 — Portée et identité :** comment l'autorité de nettoyage prouve-t-elle qu'elle vise exclusivement une sous-hiérarchie dédiée à un seul essai, et non un cgroup partagé ? Qui empêche sa substitution, sa suppression ou son peuplement par une autre autorité pendant l'essai ? Un chemin, un PID ou un numéro de groupe observé anciennement ne suffit pas.
- **B2 — Placement initial :** avant que le code non fiable puisse s'exécuter ou créer des descendants, comment le placer dans le périmètre cible, sans fenêtre hors périmètre ? En cas d'échec ou de création incertaine, comment empêcher toute conclusion favorable ?
- **B3 — Continuité :** comment empêcher les migrations hors périmètre et les arrivées extérieures pendant toute la durée pertinente ? Qui ferme les nouvelles créations avant de considérer une population nulle ? Comment le gardien reste-t-il extérieur à la cible et indépendant du parent susceptible de mourir ?
- **B4 — Pannes et récupération :** traiter explicitement erreur ou résultat partiel d'opération, cible devenue inconnue, délai, événements illisibles, absence de population nulle, repeuplement, échec de récolte, mort du parent ou du gardien et perte du rapport. Interdire le repli sur une cible plus large ou partagée ; conserver l'incident et empêcher la réutilisation tant que le périmètre n'est pas clarifié par l'autorité compétente.
- **B5 — Sémantique des observations :** `populated 0` porte sur les processus vivants dans la sous-hiérarchie à un instant, sous réserve de son identité ; il ne démontre pas la récolte de tous les zombies, l'absence de processus déjà sortis, ni la destruction d'un namespace. Préciser ce que chaque témoin prouve et qui récolte quels enfants.
- **B6 — Fin prématurée :** analyser séparément les fenêtres avant création, pendant la création sans handle exploitable, avant `exec`, pendant les transitions de credentials, à l'arrêt du parent, et après signal mais avant confirmation. Ni `PR_SET_PDEATHSIG`, ni la disparition d'un groupe de processus ne suffit seul à couvrir tous ces cas.

### C. Hypothèses système à investiguer

La source Linux amont [déclare `CLONE_INTO_CGROUP` et le descripteur de cgroup](https://github.com/gregkh/linux/blob/f6e38ae624cf7eb96fb444a8ca2d07caa8d9c8fe/include/uapi/linux/sched.h#L36-L38) ; son [traitement cgroup](https://github.com/gregkh/linux/blob/f6e38ae624cf7eb96fb444a8ca2d07caa8d9c8fe/kernel/cgroup/cgroup.c#L6464-L6492) décrit une création ciblée soumise aux permissions. C'est une **piste à examiner**, pas une implémentation dans ce dossier. Vérifier notamment noyau effectif, disponibilité réelle de l'appel, filtres, droits, type de cgroup, éventuelles courses et gestion d'erreur dans l'environnement choisi ; ne pas présumer que le flag ou un FD établit à lui seul l'ensemble des garanties.

La [documentation amont des cgroups](https://github.com/gregkh/linux/blob/f6e38ae624cf7eb96fb444a8ca2d07caa8d9c8fe/Documentation/admin-guide/cgroup-v2.rst#L964-L977) décrit la portée de `cgroup.kill` et la gestion de forks et migrations concurrents ; ses [règles de délégation](https://github.com/gregkh/linux/blob/f6e38ae624cf7eb96fb444a8ca2d07caa8d9c8fe/Documentation/admin-guide/cgroup-v2.rst#L511-L529) ont des conditions précises. Examiner également les [transitions de credentials](https://github.com/gregkh/linux/blob/f6e38ae624cf7eb96fb444a8ca2d07caa8d9c8fe/kernel/cred.c#L465-L475), la [fin du namespace PID](https://github.com/gregkh/linux/blob/f6e38ae624cf7eb96fb444a8ca2d07caa8d9c8fe/kernel/pid_namespace.c#L166-L175) et le comportement de [l'utilitaire `unshare` amont](https://github.com/util-linux/util-linux/blob/54a4d5c3ec33f2f743309ec883b9854818a25e31/sys-utils/unshare.c#L1005-L1011). Les versions amont et leurs extraits ne sont pas une preuve d'identité du runtime local.

## Matrice minimale de contre-exemples

Les résultats à droite sont des **exigences proposées**, pas des essais réalisés pendant la présente préparation.

| ID | Scénario à examiner ou à simuler | Conclusion attendue de la politique |
| --- | --- | --- |
| O-01 | Bilan global imprimé avant toute construction de suite | Pas d'attestation de suite sur ce bilan |
| O-02 | Réponses exactes préenregistrées par identifiant ou nonce recopié | Au plus conformité des réponses observées ; pas d'affirmation sur le calcul ni sur une suite |
| O-03 | Événement manquant, dupliqué, réordonné, canal interrompu ou code `0` sans preuve du plan | Résultat incomplet ou inconnu, jamais une réussite attestée |
| O-04 | Le sujet modifie l'exécuteur ou falsifie un événement supposé de confiance | Frontière insuffisante ; refuser l'attestation |
| S-01 | Aucune délégation sûre, cible partagée ou identité initiale douteuse | Refus avant lancement ; aucun signal sur une cible inconnue |
| S-02 | Enfant créé ou placement incertain avant obtention d'une identité exploitable | Nettoyage non confirmé ; incident et intervention extérieure |
| S-03 | `setsid`, double fork ou mort du parent, avec témoin extérieur | Ne pas conclure sur le seul groupe initial ; vérifier le périmètre et la récolte applicables |
| S-04 | Échec de signal, d'attente, de lecture ou de récolte ; plusieurs pannes simultanées | Conserver les pannes, refuser la réussite, ne pas réutiliser la ressource |
| S-05 | `populated 0` puis arrivée/migration ou identité modifiée | Observation contradictoire ou insuffisante ; incident |
| S-06 | Mort du gardien ou perte de communication après lancement | Résultat et nettoyage inconnus sauf preuve extérieure applicable ; pas de récupération supposée |
| S-07 | Cible de type threaded ou autre erreur de permission/opération | Refus ou incident selon la phase ; pas de signal élargi |
| S-08 | Population nulle mais zombies, namespace retenu ou processus hors périmètre | Ne pas assimiler population nulle à une destruction générale |

Le relecteur peut ajouter des attaques, évaluer si les attentes sont réalisables et distinguer test unitaire simulé, observation sur noyau et argument de conception. Les cas S-02 à S-08 ne doivent pas être exécutés sur un environnement partagé.

## Conditions avant tout essai réel de nettoyage

La lecture locale a confirmé que le cgroup actuel du processus de sonde est `/sys/fs/cgroup/user`, partagé et non accessible en écriture à son UID effectif ; aucune recherche exhaustive d'autres délégations n'a été faite. **Ne pas utiliser son `cgroup.kill`.** Aucun changement cgroup n'a été tenté pour ce dossier.

Avant d'envisager un essai réel, demander à une autorité compétente de fournir et identifier un environnement jetable dédié, son périmètre exact et un moyen externe de le mettre en quarantaine. Le plan à revoir doit au minimum prévoir :

1. une sous-hiérarchie cgroup v2 dédiée à l'essai, contrôlée par le gardien, de type et de droits compatibles ; une preuve de son identité et de l'absence d'autres charges avant l'essai ; le gardien et l'opérateur hors de cette cible ;
2. un placement initial sans exécution non fiable hors périmètre, la protection contre les migrations et les entrées extérieures, une limite des ressources et une fermeture des nouvelles créations ;
3. un observateur extérieur, des témoins de processus et des délais bornés, une procédure d'interruption et un traitement des échecs de nettoyage ; absence de repli sur une hiérarchie ou un groupe partagé ;
4. un plan de scénarios **fictifs**, revu préalablement, et une décision explicite sur l'environnement et la portée de l'essai. Si une condition manque ou devient inconnue, ne pas démarrer ou interrompre l'essai et le qualifier d'incident selon la phase.

Le modèle `04` n'effectue aucune de ces vérifications. Une éventuelle récupération par destruction d'une machine jetable doit elle-même être autorisée et ne démontre pas rétroactivement que le mécanisme cgroup a fonctionné. Aucun essai de projet n'est inclus dans ces conditions.

## Réponse attendue et passage de jalon

La [fiche d'avis](FICHE_AVIS_RELECTURE_INDEPENDANTE.md) prévoit : identité et indépendance du relecteur, périmètre et empreintes examinées, observations vérifiables, contre-exemples, risques résiduels et décision séparée pour le protocole, l'implémentation et l'environnement. Les cases sont laissées vides ; aucune approbation n'est préremplie.

**Jalon actuel : bloqué.** Les étapes ultérieures requièrent au minimum une relecture réellement indépendante, une réponse aux points bloquants et, si un essai réel de nettoyage est retenu, un environnement dédié et un plan adapté. Toute vérification dans INJS et toute exécution d'une suite de projet exigent chacune une décision explicite distincte ; ni ce dossier ni un avis favorable limité ne les déclenche.
