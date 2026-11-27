# Modules du référentiel dans le paramétrage

La zone **Paramétrage → Modules → Ajouter un module** propose directement les modules **actifs** de **Référentiels → Modules**. Elle utilise le même enregistrement que les formations, et non l'historique du navigateur. Les modules importés depuis les ECUE INJS et les modules créés dans le référentiel apparaissent automatiquement ; les modules inactifs restent visibles dans le tableau mais ne sont pas sélectionnables. La liste comprend tous les modules actifs du référentiel partagé : il n'existe pas de filtre d'origine INJS sur `referentiels.Module`.

## Utilisation

1. Dans **Ajouter un module**, recherchez le titre (la recherche ignore les accents et la casse), puis choisissez-le dans la liste. Sans JavaScript, la liste complète reste utilisable.
2. Choisissez un **type de formation**, les **grades** concernés et un **volume horaire positif**, puis cliquez sur **Ajouter et associer**. Sans grade coché, l'association vaut pour tous les grades.
3. L'association est commune aux formations de ce type. Si une association existe déjà pour le même module, type et grade, son volume est mis à jour ; aucun nouveau module n'est créé.
4. Dans **Formations → Programme pédagogique**, choisissez les grades et ajoutez le module au programme de la formation, avec sa période et son site, avant de générer l'emploi du temps.

L'association exige la permission de modifier le paramétrage. Pour créer un module, ouvrez le lien **Référentiels → Modules** et indiquez son titre et sa spécialité. Pour alimenter le référentiel officiel, un administrateur peut utiliser **Référentiels INJS-LMD → Synchroniser le référentiel officiel INJS** ; l'import est idempotent. Les modifications du référentiel apparaissent après rechargement de la page de paramétrage.
