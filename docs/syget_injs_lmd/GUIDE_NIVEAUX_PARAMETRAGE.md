# Niveaux académiques INJS dans le paramétrage

Dans **Paramétrage → Niveaux académiques INJS**, la carte remplace l'ancienne carte « Grades ». Elle affiche directement les objets `injs_lmd.NiveauRef` du référentiel, classés par ordre puis par code. Le compteur en haut de la page indique le nombre de niveaux actifs ; les niveaux inactifs restent visibles et signalés. Les données ne sont ni recopiées dans `parametrage.Grade`, ni modifiées à l'affichage.

Le lien **Voir le référentiel** ouvre la liste des niveaux dans **Référentiels INJS-LMD**. Les utilisateurs autorisés à accéder à l'administration peuvent y gérer ou ajouter un niveau dans **Référentiels INJS-LMD & Synchronisation Présences QR → Niveaux académiques INJS** ; après rechargement, le paramétrage affiche les modifications. Si la liste est vide, un administrateur peut lancer la synchronisation du référentiel officiel depuis son tableau de bord. Cette synchronisation met à jour et réactive les niveaux officiels L1–M2 : il faut en tenir compte avant de l'utiliser. Les niveaux supplémentaires, comme D1–D3, ne sont pas supprimés par cet import.

Les niveaux actifs sont proposés dans la **qualification académique d'une formation** et dans le **dossier académique d'un auditeur**. La conservation d'un niveau dans ces dossiers ne change pas le grade historique de l'auditeur.

## Distinction avec les grades historiques

Les niveaux académiques et les grades administratifs sont deux données différentes. Les anciens grades et leurs associations restent intacts ; leur gestion est accessible dans **Modules → Gérer les grades administratifs historiques**, pour les utilisateurs autorisés. Les règles existantes d'association de modules, de constitution des groupes et de planification continuent à utiliser les grades historiques : sélectionner un niveau LMD dans un dossier ne crée pas automatiquement une règle de volume ni une correspondance avec un grade. Ne pas saisir ou convertir automatiquement un niveau en grade administratif.
