# Terminologie de l'interface SYGET-INJS

## Choix d'affichage

L'interface emploie **Étudiants** et **Enseignants**, y compris dans les listes, la navigation, les formulaires, l'administration et les principaux messages. Ces intitulés désignent respectivement les personnes et intervenants déjà enregistrés dans SYGET ; ils n'impliquent pas l'existence d'un profil LMD ni d'un compte INJS. Les participants et intervenants des formations hors LMD restent visibles et utilisables.

| Interface | Modèles et identifiants conservés | Correspondance INJS à confirmer |
|---|---|---|
| Étudiant / participant | `auditeurs.Auditeur`, matricule, `Inscription`, `GroupeAuditeur` | `Participant`, éventuellement `DossierEtudiant` et leurs identifiants |
| Enseignant / intervenant | `formations.Formateur`, `numero`, `AffectationFormateurGroupe` | `Formateur`, notamment `numerobadge` et l'identifiant externe |

Les profils `AuditeurProfilLMD`, `FormateurProfilLMD` et les correspondances `ExternalEntityMapping` ne sont ni créés ni modifiés par le changement d'intitulé. Une correspondance éventuelle doit utiliser des identifiants stables et être vérifiée : **un nom et un prénom ne suffisent pas**. Les limites de longueur des identifiants diffèrent entre les systèmes examinés ; aucune conversion ou troncature automatique n'est effectuée ici.

## Niveau / Niveaux

Le vocabulaire affiché « Grade » / « Grades » est remplacé par **Niveau** / **Niveaux** dans les
listes, les formulaires, les tableaux de bord, les messages, les en-têtes d'export Excel, PDF et
DOCX, ainsi que dans l'administration et les guides d'interface.

| Interface | Identifiants conservés |
|---|---|
| Niveau (étudiant, colonne d'export, filtre de groupe, `Niveau-Groupe`) | `Auditeur.grade`, propriété `grade_groupe`, colonne `grade` |
| Niveau administratif (règles historiques du paramétrage) | modèle `parametrage.Grade`, champ `grade_cible`, permissions `*.grade`, URLs `/parametrage/grades/…` |
| Niveau académique INJS | `injs_lmd.NiveauRef`, `ModuleTypeFormationNiveau`, `FormationProfilLMD.niveau` |

Trois points de compatibilité sont volontairement préservés :

- **Distinction historique / académique.** Là où les deux notions coexistent (paramétrage),
  la règle ancienne s'affiche `Niveau administratif … (historique)` et la règle académique
  `Niveau …`. Cette formulation remplace `Grade … (historique)` sans rendre les deux règles
  indiscernables : voir le risque **R-15**.
- **Import Excel des étudiants.** La colonne de données reste `grade` mais une colonne
  `niveau` (ou `niveaux`) est désormais acceptée comme alias ; les fichiers anciens restent
  valides et aucun en-tête n'est renommé dans les modèles fournis.
- **Exports.** Les feuilles historiques (`Auditeurs`, `Formateurs`) et les noms de fichiers ne
  changent pas, mais les en-têtes de colonnes affichent désormais `Niveau`, `Niveau-Groupe` et
  `NIVEAU` (PDF/DOCX). Un consommateur qui lit ces fichiers **par libellé d'en-tête** doit être
  prévenu ; un consommateur qui lit par position n'est pas affecté.

Les migrations `auditeurs.0005`, `formations.0039`, `parametrage.0023` et `parametrage.0024` ne modifient que des
métadonnées de présentation (`verbose_name`, `help_text`) : aucun schéma, aucune donnée ni aucune
valeur `grade_cible` n'est réécrit. Les identifiants, URLs, permissions, clés d'API et valeurs
stockées (`A3`, `A4`, …) restent inchangés.

## Compatibilité à préserver

- Les URLs et namespaces historiques restent valides, par exemple `/auditeurs/`, `/formations/formateurs/` et les routes nommées `auditeurs:list`, `formations:formateurs_list`.
- Les noms de champs et paramètres restent inchangés, notamment `auditeur_ids`, `formateur_id`, `max_auditeurs` et `?format=formateurs`. Les permissions techniques conservent leurs codenames, tels que `auditeurs.view_auditeur` et `formations.view_formateur`.
- Les imports et leurs en-têtes existants restent inchangés ; par exemple `numero`, `nom`, `prenom` pour les enseignants. L'équivalence entre `numero` et `numerobadge` dans un futur échange ne signifie pas que l'import Excel actuel accepte automatiquement la colonne `numerobadge`.
- Les classeurs et contrats d'export ne sont pas renommés : les feuilles historiques restent **`Auditeurs`** et **`Formateurs`**, et l'export d'étudiants porte toujours son titre et ses colonnes historiques. Les noms de fichiers et les formats PDF/DOCX existants sont conservés. Les menus d'export signalent les anciens noms de feuilles.
- Les clés des API, des données et des diagnostics sont conservées ; par exemple `syget_auditeur_id`, `syget_formateur_id` et `pas_formateur_matin`. Les libellés et messages destinés aux utilisateurs peuvent, eux, évoluer. Les anciens livrables et captures restent historiques.

Les migrations associées ne changent que les métadonnées de présentation des modèles et des champs ; le contrôle SQL réalisé sous SQLite ne produit aucune modification de schéma. En déploiement, appliquer les migrations normalement avec `python manage.py migrate` selon la procédure habituelle, après sauvegarde.

## Limites de ce lot

Le changement de vocabulaire n'est **pas** une synchronisation ni une validation de bout en bout avec INJS-LMD ou Présences QR. L'identité, les inscriptions et la composition effective des groupes doivent encore être rapprochées entre les systèmes. Les contrats d'échange, la configuration des secrets, les signatures, les fuseaux horaires, la sécurité et les accusés de réception doivent être vérifiés sur les services réellement déployés. Voir [État de vérification de l'interopérabilité](ETAT_INTEROP_VERIFICATION.md) et [Stratégie de source de vérité](STRATEGIE_SOURCE_VERITE.md) ; les documents de conception peuvent décrire un objectif plutôt qu'un raccordement opérationnel prouvé.
