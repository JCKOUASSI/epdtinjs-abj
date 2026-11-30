# Prototype local — déclarations Outbox par consommateur

> **Expérience réservée aux tests, pas une interface de livraison.** Aucun raccordement INJS, nouvelle API ou reprise de production n'est fourni. Le protocole versionné [proposé](FICHE_PROTOCOL_LIVRAISON.md) n'est pas implémenté ni approuvé ; **R-10 reste bloquant**. Ne pas activer, déployer ou fusionner en l'état.

## Ce qui a été construit

Le modèle expérimental ajoute une identité fictive et une déclaration unique en base par couple consommateur / UUID d'événement. La déclaration est distincte des champs historiques `consomme_par_pull` et `statut_livraison`. Le service interne ne renvoie qu'une liste bornée d'ID et d'UUID : il ne livre ni contenu, ni enveloppe, ni signature. Il relit les lignes visibles depuis le début, en excluant celles que ce consommateur a déclarées ; aucune réservation ni progression n'est enregistrée lors de la lecture. Il ne modifie pas le pull, le push, leur acquittement ou la barrière existants.

Les fonctions du prototype refusent par défaut leur exécution. Elles exigent l'activation explicite du paramètre de test, le module de paramètres PostgreSQL jetable, une base de test au nom attendu, l'autocommit et `READ COMMITTED`. Ces vérifications réduisent une activation accidentelle : **elles ne sont pas une frontière de sécurité** contre du code Python ou des paramètres falsifiés, et les modèles restent directement accessibles. Aucun endpoint ni service de production n'appelle ce prototype.

## Observations sur données fictives

Les [essais](../../tests/injs_lmd/test_prototype_receptions_outbox.py) vérifient, dans leurs conditions :

- deux consommateurs gardent des déclarations distinctes, sans modification des champs historiques ; un rejeu et deux déclarations concurrentes du même couple ne créent qu'une ligne ;
- sur PostgreSQL, un petit ID commis après la lecture et la déclaration d'un grand ID réapparaît à la recherche suivante, **si la ligne demeure présente**. Ce scénario ne prouve ni l'équité, ni l'ordre des effets, ni la livraison de tous les historiques ;
- une page pleine est répétée tant que ses lignes ne sont pas déclarées : elle peut empêcher durablement la découverte des suivantes ;
- une déclaration est acceptée sans lecture préalable et **ne prouve aucune réception**. Le prototype ne vérifie pas la quarantaine : un test montre qu'il peut retourner un événement d'un registre en quarantaine. Ce comportement est un blocage, pas une règle à exposer ;
- l'UUID de la déclaration n'est pas une clé étrangère vers l'Outbox. Une suppression peut laisser une déclaration orpheline ; un test réutilisant artificiellement cet UUID montre qu'elle peut masquer le nouvel événement pour ce consommateur.

Les suites complètes locales ont réussi : **1 573 tests, 196 ignorés sur SQLite** ; **1 768 tests, 1 ignoré sur PostgreSQL 16.2 jetable**. Un ciblage distinct incluant des tests de quarantaine et de migration existants donne respectivement **230 réussis, 8 ignorés** et **243 réussis, 1 ignoré**. Les tests de concurrence du prototype ne sont exécutés que sur PostgreSQL ; SQLite couvre notamment le refus hors contexte et la migration. Aucun test n'appelle INJS. Ces passages ne sont pas une revue indépendante ; voir les [conditions et détails](VERIFICATIONS_LOCALES_POSTGRESQL.md).

## Migration et travail restant

La migration additive `injs_lmd.0006_outbox_consommateurs_prototype` **créerait deux tables même si le service est désactivé**, ainsi que les permissions Django associées. Elle n'a été appliquée qu'aux bases de test jetables, pas à une base réelle ou d'aperçu. Le test de migration vérifie la conservation d'un événement historique fictif ; revenir à `0005` supprime les tables expérimentales et leurs déclarations, et une remontée ne les reconstitue pas. Ce n'est pas une stratégie de déploiement ou de rollback validée ; compatibilité, sauvegarde et impact des migrations restent à revoir.

Avant de concevoir une livraison utilisable, il reste notamment à définir avec INJS : identité authentifiée et droits, enveloppe et octets figés, réception durable distante, baux et génération, acquittements périmés, gestion des pages bloquées et équité, conservation et protection contre les suppressions, bootstrap cohérent, quarantaine et échanges en vol, versions mixtes et arrêt coordonné du flux historique. Il faut ensuite une revue indépendante et des essais concurrents ainsi qu'un E2E entre environnements isolés. Ne pas interpréter les modèles expérimentaux comme une migration définitive ni les utiliser avec des données réelles.
