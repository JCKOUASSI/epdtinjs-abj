# Fiche courte — livraison SYGET → INJS, projet versionné

> **Préparation autorisée, pas de contrat inter-systèmes approuvé.** Cette fiche propose une direction minimale ; le protocole complet n'est ni implémenté ni validé par INJS. Un [prototype local limité aux tests](PROTOTYPE_RECEPTIONS_OUTBOX.md) explore l'état par consommateur, des baux fictifs et une sélection sans curseur définitif, sans API de livraison. La sélection peut affamer ou bloquer des événements, et un interblocage a été reproduit avec une écriture directe hors protocole. Un [ordre alternatif essayé seulement en test](EXPLORATION_ORDRE_OUTBOX.md) peut à son tour affamer les reprises ou différer une anomalie ; il n'est pas adopté. L'horloge du prototype, sa rétention, les versions mixtes et la reprise après restauration ne sont pas qualifiées. Le protocole existant reste inchangé et la PR reste en brouillon. **Ne pas activer, déployer ou fusionner avant les prérequis et essais ci-dessous.** Le numéro de version de livraison envisagé est distinct du « QR v2 » INJS.

## Décision de conception proposée

Commencer par **un consommateur logique INJS identifié**, en **pull versionné uniquement**, avec un état de livraison propre à ce consommateur et une inbox durable côté INJS. Le modèle doit permettre d'autres consommateurs séparés, mais leur enregistrement et leur bootstrap doivent être conçus avant de les ajouter. Coordonner l'arrêt des livraisons historiques push et pull pour ce même flux et les versions mixtes de producteurs : les anciens processus peuvent contourner le nouveau suivi. Ce choix est une proposition de travail ; il ne représente pas l'accord d'INJS et ne répare pas les données déjà échangées.

### Émetteur SYGET — à construire

1. Ajouter une interface versionnée distincte de l'API actuelle et une identité authentifiée par consommateur, liée à un environnement et à des droits limités. Ne pas considérer un `consumer_id` fourni dans la requête comme une authentification ; le jeton actuel donne aussi des droits d'écriture. Prévoir rotation et révocation des accès.
2. Conserver un état durable unique par couple **événement / consommateur**, distinct de `consomme_par_pull` et du statut push historiques. États à préciser : à livrer, revendiqué avec bail, réception déclarée, bloqué. L'acquittement d'un consommateur ne doit jamais masquer l'événement pour un autre. Une réception déclarée signifie que le consommateur affirme avoir enregistré l'événement ; elle ne prouve pas l'application métier.
3. Lors de chaque recherche, réexaminer les événements éligibles visibles **sans avancer de curseur définitif par ID** : un événement commis plus tard doit rester découvrable s'il est conservé et si les recherches sont équitables. Revendiquer atomiquement, utiliser un bail expirant et un jeton de génération ; une réponse ou un acquittement perdu doit permettre la redélivrance. Un acquittement en retard ne doit pas valider un nouveau bail. Un acquittement déjà enregistré doit pouvoir être rejoué par le même consommateur sans changer l'effet. `SKIP LOCKED` ne peut pas servir de frontière : une ligne sautée doit rester éligible plus tard. Les détails SQL, l'équité, les index et le coût restent à démontrer.
4. Définir une enveloppe versionnée portant au minimum l'identité authentifiée de l'émetteur, `event_uuid`, l'UUID de séance, la version de séance, le type, la clé d'idempotence et l'empreinte d'un contenu aux **octets figés**. Authentifier le contenu et ces métadonnées ; une empreinte seule n'authentifie pas la source. La représentation des octets et la signature restent à convenir. Le push actuel ne porte pas `event_uuid` dans son corps et ne garantit pas l'archivage des octets historiquement envoyés : ne pas prétendre que cette enveloppe existe déjà.
5. Retenir les événements jusqu'à réception par les consommateurs concernés **et** expiration de la politique de conservation convenue ; empêcher les suppressions et cascades qui contourneraient cette règle. Prévoir une surveillance, une limite de stockage, une politique pour les lignes bloquées et des reprises sans acquittement forcé. Les mécanismes et migrations nécessaires ne sont pas implémentés.

### Récepteur INJS — à construire séparément

1. Authentifier l'émetteur et l'environnement, vérifier le schéma, la taille et l'intégrité, puis conserver l'événement et son empreinte dans une **inbox transactionnelle durable**. L'acquittement n'est envoyé qu'après commit de cette réception, y compris si l'application métier reste en attente.
2. Dédupliquer par identité d'émetteur authentifiée et `event_uuid` ; même identité avec contenu différent : conserver le constat, bloquer et alerter, sans écraser. Détecter séparément deux événements contradictoires pour la même séance et version : la clé actuelle inclut le type et ne suffit pas à détecter ce conflit.
3. Appliquer sous contrôle concurrentiel par séance. Une version antérieure manquante ou une origine de reprogrammation non résolue reste en attente et déclenche une réconciliation ; ne pas inventer d'historique. Distinguer réception, attente, refus et application. Tout effet externe doit lui-même être idempotent ou repris par un mécanisme durable ; l'inbox seule ne garantit pas un effet unique dans un autre système.
4. Conserver les contrôles QR, d'identité et d'appartenance. Une réception ou un acquittement ne constitue pas une autorisation de badgeage ; aucun groupe nul, participant inventé ou statut forcé ne doit contourner les gardes existantes.

## Bootstrap, quarantaine et reprise — blocages à traiter

- Le consommateur initial doit disposer d'une frontière de départ **cohérente et vérifiable** couvrant les écritures et transactions déjà en cours. Ni `MAX(id)`, ni une date, ni la dernière page ne fournissent cette frontière. Concevoir et tester une maintenance coordonnée avec rapprochement, ou une capture des commits et un snapshot cohérent ; aucune de ces approches n'est prête ici. Les anciens événements, accusés et preuves distantes ne doivent pas être réécrits silencieusement.
- La quarantaine locale et les échanges déjà en vol exigent une coordination distincte : définir l'arrêt des nouvelles admissions, le traitement des réponses déjà remises et la reprise. Aucune barrière actuelle ne révoque une réception ou un effet distant. Les événements rejetés ou bloqués doivent rester visibles et traçables ; éviter qu'une page pleine empêche indéfiniment les autres traitements autorisés.
- S'accorder sur le contenu exact, les octets et la taille maximale avant implémentation. Un corps SYGET **fictif** mesuré à 267 169 octets dépasse la limite de 256 Kio observée dans le parseur INJS reconstitué. Ne pas relever ou contourner cette limite sans une stratégie convenue et testée.

## Critères minimaux avant raccordement

Sur deux environnements de test identifiés et isolés, avec bases PostgreSQL jetables et données fictives :

- petit ID commis après un grand ID, sans perte ; deux consommateurs et acquittements indépendants ; page pleine et ligne bloquée ;
- deux livreurs, expiration et remplacement de bail, acquittement périmé, réponse perdue et redémarrage avant/après commit de l'inbox, sans double effet ;
- même événement avec contenu différent, deux types pour une version, version manquante et reprogrammation avant son origine : traces conservées et application bloquée ;
- écritures concurrentes au bootstrap : refus pendant une maintenance exclusive, ou preuve de leur prise en compte avec la capture des commits ; quarantaine et échanges en vol, restauration, rétention et reprise supervisée ;
- charge supérieure à 256 Kio, identité et appartenance, fuseau, droits et gardes QR, puis publication → réception → QR → pointage → clôture → callback **sans boucle**.

Ces scénarios doivent être revus indépendamment et exécutés contre les deux implémentations ; aucun résultat E2E ou accord de production n'est revendiqué ici.

## Message court à transmettre à INJS

> Nous proposons un pull SYGET versionné avec une livraison suivie par consommateur et une inbox INJS durable, sans curseur définitif par ID. Merci de confirmer un responsable et un environnement de test isolé, les modalités d'authentification et d'acquittement après réception durable, la limite de taille et la stratégie de bootstrap/reprise. Les gardes QR restent en place. Pouvez-vous revoir la fiche et convenir d'un test conjoint avant toute activation ?

Références : [contrat observé et vecteurs](CONTRAT_RACCORDEMENT_SEANCES_INJS.md), [risque de curseur et options](PROPOSITION_REPRISE_OUTBOX.md), [état et blocages](ETAT_INTEROP_VERIFICATION.md).
