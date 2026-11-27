# Modules du référentiel dans le paramétrage

La zone **Paramétrage → Modules → Ajouter un module** propose les modules actifs de **Référentiels → Modules**. Elle utilise les mêmes enregistrements que les formations : aucune copie n'est créée. Les modules importés depuis les ECUE INJS et les modules créés dans le référentiel apparaissent après rechargement ; les modules inactifs ne sont pas sélectionnables. Tous les modules actifs du référentiel partagé sont proposés : il n'existe pas de filtre d'origine INJS sur `referentiels.Module`.

## Associer un module aux niveaux INJS

1. Recherchez et choisissez un module du référentiel ; sans JavaScript, la liste complète reste utilisable.
2. Choisissez le type de formation, puis les **Niveaux académiques INJS concernés** et un volume horaire positif. Les cases sont alimentées par les niveaux actifs de `NiveauRef`, dans l'ordre du référentiel ; une modification du référentiel est visible après rechargement.
3. Un ou plusieurs niveaux sélectionnés créent une règle par niveau. Si aucune case n'est cochée, ou si **Tous les niveaux** est coché, une règle générale sans restriction de niveau est enregistrée, y compris pour les niveaux qui seront créés ultérieurement. En l'absence de niveau actif, seule cette règle générale est proposée.
4. Répéter l'opération pour le même module, type et niveau met à jour son volume. Les règles précises et la règle générale peuvent coexister : la règle précise prime pour le niveau concerné. Retirez une règle devenue inutile avec la croix du tableau des modules.
5. Dans **Formations**, renseignez le niveau dans la **Qualification académique INJS-LMD**, puis ajoutez le module au **Programme pédagogique**, avec sa période et son site. Les grades proposés dans ce programme restent des critères administratifs distincts des niveaux.

Pour une formation ayant un niveau, les nouvelles règles INJS prévalent sur les anciennes règles de grade du même module et type ; un module limité à L1 n'est donc pas proposé à une formation L2. Pour une formation sans niveau, les règles historiques de grade existantes continuent à s'appliquer ; si aucune n'existe, une règle « Tous les niveaux » est utilisable sans qualification, mais une règle réservée à certains niveaux nécessite de qualifier la formation. Le serveur vérifie également ces restrictions lors de l'ajout ou de la modification d'un module.

Le volume d'une nouvelle association INJS est résolu au planning selon le niveau du groupe s'il est renseigné, sinon celui de la formation. Il est également utilisé pour l'estimation et l'export Excel ; une règle précise prime sur la règle générale. Lorsqu'un volume fixe a été explicitement saisi auparavant sur un module de formation, il reste prioritaire une fois le niveau vérifié. Désactiver un niveau le retire des nouveaux choix sans effacer les associations existantes ; la suppression d'un niveau utilisé est protégée.

Les anciens grades et associations ne sont ni convertis, ni supprimés. Leur gestion reste disponible dans **Modules → Gérer les grades administratifs historiques**, y compris l'ajout d'une association historique par grade. Les règles d'inscription et de constitution des groupes ne sont pas converties en règles de niveau individuel : elles conservent leur fonctionnement historique par grade. La qualification académique d'un auditeur reste une donnée séparée.

L'association exige la permission d'écriture du paramétrage. Pour créer un module, ouvrez **Référentiels → Modules** ; pour alimenter les niveaux officiels, utilisez la synchronisation du tableau de bord INJS-LMD. Au déploiement, appliquer les migrations Django avant d'ouvrir cette page (`python manage.py migrate`).
