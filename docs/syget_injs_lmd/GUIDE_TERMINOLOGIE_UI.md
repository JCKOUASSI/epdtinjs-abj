# Terminologie de l'interface SYGET-INJS

## Choix d'affichage

L'interface emploie **Étudiants** et **Enseignants**, y compris dans les listes, la navigation, les formulaires, l'administration et les principaux messages. Ces intitulés désignent respectivement les personnes et intervenants déjà enregistrés dans SYGET ; ils n'impliquent pas l'existence d'un profil LMD ni d'un compte INJS. Les participants et intervenants des formations hors LMD restent visibles et utilisables.

| Interface | Modèles et identifiants conservés | Correspondance INJS à confirmer |
|---|---|---|
| Étudiant / participant | `auditeurs.Auditeur`, matricule, `Inscription`, `GroupeAuditeur` | `Participant`, éventuellement `DossierEtudiant` et leurs identifiants |
| Enseignant / intervenant | `formations.Formateur`, `numero`, `AffectationFormateurGroupe` | `Formateur`, notamment `numerobadge` et l'identifiant externe |

Les profils `AuditeurProfilLMD`, `FormateurProfilLMD` et les correspondances `ExternalEntityMapping` ne sont ni créés ni modifiés par le changement d'intitulé. Une correspondance éventuelle doit utiliser des identifiants stables et être vérifiée : **un nom et un prénom ne suffisent pas**. Les limites de longueur des identifiants diffèrent entre les systèmes examinés ; aucune conversion ou troncature automatique n'est effectuée ici.

## Compatibilité à préserver

- Les URLs et namespaces historiques restent valides, par exemple `/auditeurs/`, `/formations/formateurs/` et les routes nommées `auditeurs:list`, `formations:formateurs_list`.
- Les noms de champs et paramètres restent inchangés, notamment `auditeur_ids`, `formateur_id`, `max_auditeurs` et `?format=formateurs`. Les permissions techniques conservent leurs codenames, tels que `auditeurs.view_auditeur` et `formations.view_formateur`.
- Les imports et leurs en-têtes existants restent inchangés ; par exemple `numero`, `nom`, `prenom` pour les enseignants. L'équivalence entre `numero` et `numerobadge` dans un futur échange ne signifie pas que l'import Excel actuel accepte automatiquement la colonne `numerobadge`.
- Les classeurs et contrats d'export ne sont pas renommés : les feuilles historiques restent **`Auditeurs`** et **`Formateurs`**, et l'export d'étudiants porte toujours son titre et ses colonnes historiques. Les noms de fichiers et les formats PDF/DOCX existants sont conservés. Les menus d'export signalent les anciens noms de feuilles.
- Les clés des API, des données et des diagnostics sont conservées ; par exemple `syget_auditeur_id`, `syget_formateur_id` et `pas_formateur_matin`. Les libellés et messages destinés aux utilisateurs peuvent, eux, évoluer. Les anciens livrables et captures restent historiques.

Les migrations associées ne changent que les métadonnées de présentation des modèles et des champs ; le contrôle SQL réalisé sous SQLite ne produit aucune modification de schéma. En déploiement, appliquer les migrations normalement avec `python manage.py migrate` selon la procédure habituelle, après sauvegarde.

## Limites de ce lot

Le changement de vocabulaire n'est **pas** une synchronisation ni une validation de bout en bout avec INJS-LMD ou Présences QR. L'identité, les inscriptions et la composition effective des groupes doivent encore être rapprochées entre les systèmes. Les contrats d'échange, la configuration des secrets, les signatures, les fuseaux horaires, la sécurité et les accusés de réception doivent être vérifiés sur les services réellement déployés. Voir [État de vérification de l'interopérabilité](ETAT_INTEROP_VERIFICATION.md) et [Stratégie de source de vérité](STRATEGIE_SOURCE_VERITE.md) ; les documents de conception peuvent décrire un objectif plutôt qu'un raccordement opérationnel prouvé.
