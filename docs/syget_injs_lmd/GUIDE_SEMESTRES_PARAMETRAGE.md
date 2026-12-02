# Semestres INJS associés aux modules

## Source et enregistrement

Le sélecteur **Semestres**, sous les niveaux académiques du formulaire de **Paramétrage → Modules**, lit les semestres actifs de `injs_lmd.SemestreRef` dont le niveau `NiveauRef` est actif. Codes, libellés et ordre proviennent du référentiel et ne sont pas figés dans l'interface. Le tableau de bord **Référentiels INJS-LMD → Semestres INJS** permet de consulter les semestres et, pour les utilisateurs autorisés, d'accéder à leur gestion administrative. Les ajouts ou modifications apparaissent après rechargement.

Pour un module et un type de formation, cochez des semestres compatibles avec les niveaux sélectionnés et indiquez le volume horaire. S'il y a plusieurs niveaux précis, chacun doit avoir au moins un semestre sélectionné. Aucun niveau précis, ou **Tous les niveaux**, laisse la sélection des semestres déterminer les niveaux. Sans sélection de semestre, ou avec **Tous les semestres**, la règle couvre tous les semestres des niveaux retenus, présents et futurs. Les choix « Tous » prennent le pas sur les cases précises transmises par un ancien formulaire ; l'interface JavaScript les rend exclusifs.

Chaque semestre choisi est enregistré une seule fois par module et type ; une nouvelle saisie de la même cible met à jour le volume. Le niveau associé reste celui du semestre dans le référentiel, sans copie pouvant devenir incohérente. Les valeurs falsifiées ou inactives et les combinaisons de niveaux et semestres incohérentes sont refusées. L'enregistrement multiple est atomique. Une désactivation ne supprime pas les règles existantes et celles-ci restent visibles et utilisables ; la suppression d'un semestre référencé est protégée.

## Priorités et compatibilité

- Une règle pour le semestre de la période prime sur une règle pour le niveau, puis sur la règle **Tous niveaux**.
- Les règles déjà présentes restent en place. Une ancienne règle par niveau concerne toujours **tous** les semestres de ce niveau : pour rendre un module exclusivement disponible à S1, retirez la règle générale ou de niveau qui l'autoriserait aussi ailleurs.
- Sans règle par semestre applicable, les règles par niveau conservent leur fonctionnement précédent. S'il n'existe pas de règle académique générale ou par niveau, les règles historiques de grade restent utilisables pour les autres semestres ou pour une période non qualifiée. Si la formation n'a ni niveau ni semestre, les règles de grade existantes conservent également leur priorité historique.
- Les niveaux administratifs ne sont jamais convertis en niveaux ou semestres INJS. Les règles d'inscription et de groupes restent inchangées.
- Un volume fixe déjà enregistré sur le `FormationModule` reste prioritaire après vérification de son éligibilité académique ; les nouveaux modules associés via les règles académiques laissent ce volume vide pour permettre une résolution par groupe et période.

## Périodes, planning et export

Dans le détail d'une formation, le champ facultatif **Semestre INJS** est disponible à la création et à la modification d'une période. Il doit correspondre au niveau académique renseigné sur la formation. Une ancienne soumission ne contenant pas ce champ conserve le semestre existant. Les périodes déjà enregistrées ne sont pas modifiées par la migration : aucune valeur n'est déduite automatiquement de leur nom ou de leurs dates.

Le catalogue des modules et son volume estimé changent selon la période choisie ; le serveur contrôle lui aussi l'éligibilité de chaque module avant l'ajout ou la modification. Si une règle ciblée a besoin d'un semestre et qu'aucune règle antérieure ne s'applique, une période sans semestre fait apparaître une indication et le module ne peut pas être ajouté. Si le module est déjà dans le programme, la génération et la prévisualisation du planning signalent explicitement le semestre manquant ; une erreur de génération ne détruit pas les séances existantes. Une incohérence entre le semestre et le niveau effectif d'un groupe est également signalée.

Le planning, la simulation et l'export Excel résolvent le semestre de la période du `FormationModule` concerné, même lorsque le même module revient dans plusieurs périodes. La simulation retourne un volume nul si aucune règle académique n'est applicable. Les séances historiques ne portent pas d'identifiant d'occurrence : pour l'export et la synchronisation Présences QR, une occurrence répétée n'est reconnue que si sa date permet de la déterminer sans ambiguïté ; sinon aucun semestre n'est inventé. Lors d'une régénération, une séance protégée dont l'occurrence est ambiguë bloque l'opération afin d'éviter d'imputer ses heures à une mauvaise période.

La migration `parametrage.0021` ajoute le lien protégé au semestre et conserve les règles par niveau et les règles historiques de grade. Exécuter `python manage.py migrate` avant d'utiliser la fonctionnalité sur un déploiement existant.
