# Fiche de relecture — remplacement de « Grade » par « Niveau »

Destinée au relecteur métier et technique (INJS / CPFAE). Elle résume ce qui change,
ce qui ne change pas, les décisions à prendre et la façon de revenir en arrière.
Documents liés : [GUIDE_TERMINOLOGIE_UI.md](GUIDE_TERMINOLOGIE_UI.md) (règle complète),
[FICHE_VERIFICATION_TERMINOLOGIE.md](FICHE_VERIFICATION_TERMINOLOGIE.md) (constats à
l'écran), [REVUE_MODIFICATIONS_LOCALES_PR2.md](REVUE_MODIFICATIONS_LOCALES_PR2.md)
(registre des lots).

## 1. Demande et portée

Demande reçue : « remplacer dans toute l'application “Grade” par “Niveau” et “Grades”
par “Niveaux” ». La mise en œuvre retenue est **terminologique et non structurelle** :
elle change le vocabulaire affiché, pas le modèle de données ni les contrats techniques.
Ce choix évite de casser les migrations, les permissions, les intégrations et les
fichiers déjà échangés avec l'INJS.

Quatre commits, sur la branche de la PR #2 :

| Commit | Contenu |
|---|---|
| `ecc2fa1` | Libellés d'interface, messages, aide, administration, en-têtes d'export, alias d'import, tests dédiés |
| `0e522c8` | Derniers messages et aides (« mixage des niveaux », « pour le niveau … »), migration `parametrage.0024` |
| `b4bb76c` | Vocabulaire des documents métier (`specification_metier.md`, guides, risques) |
| `9327273` | Fiche de vérification visuelle |

## 2. Ce qui change pour l'utilisateur

- Listes, fiches et formulaires : « Niveau », « Niveaux », « Niveau-Groupe ».
- Groupes : « Mixage des niveaux », « Régénérer auto (par niveau ou avec mixage) ».
- Formations : champ « Niveaux administratifs », colonne « Niveau ».
- Paramétrage : les anciennes règles s'affichent **« Niveau administratif … (historique) »**,
  les règles académiques **« Niveau … »** ; carte « Gérer les niveaux administratifs historiques ».
- Messages d'erreur et d'aide, y compris ceux de l'import Excel.
- Exports : en-têtes `Niveau`, `Niveau-Groupe` (Excel) et `NIVEAU` (PDF/DOCX).

## 3. Ce qui ne change pas

| Élément | État |
|---|---|
| Champs et colonnes | `Auditeur.grade`, `FormationModule.grade_cible`, propriété `grade_groupe` |
| Modèles et classes | `parametrage.Grade`, `GradeAdmin` |
| URLs et noms de vues | `/parametrage/grades/…`, `grade_create`, `grade_delete`, `nb_grades` |
| Permissions | `parametrage.*grade*` (aucune migration de droits) |
| Clés d'API et schéma OpenAPI | inchangés (`docs/openapi.yaml` non modifié) |
| Valeurs stockées | `A3`, `A4`, `B3`… ; aucune donnée réécrite |
| Fichiers et feuilles d'export | mêmes noms de fichiers, mêmes feuilles (`Auditeurs`, `Formateurs`) |
| Import Excel | en-tête `grade` toujours accepté ; `niveau`/`niveaux` désormais acceptés aussi |
| Migrations | `auditeurs.0005`, `formations.0039`, `parametrage.0023`, `parametrage.0024` : métadonnées (`verbose_name`, `help_text`) uniquement, aucun schéma |

## 4. Décisions attendues du relecteur

Les trois arbitrages ci-dessous sont **recommandés et déjà consignés** dans
[DECISIONS_ARCHITECTURALES.md](DECISIONS_ARCHITECTURALES.md) (ADR-006). Le relecteur peut
les confirmer, ou demander la variante indiquée.

1. **En-têtes d'export** — accepter `Niveau` / `Niveau-Groupe` / `NIVEAU`, ou demander le
   maintien temporaire de `Grade` pour les destinataires qui lisent les fichiers par
   libellé de colonne. Un consommateur qui lit par position n'est pas affecté.
2. **Formulation des règles historiques** — valider « Niveau administratif … (historique) »,
   qui évite la confusion avec « Niveau L1/S1 » et « Niveau — tous » du référentiel INJS-LMD
   (risque **R-15**).
3. **Alias d'import** — confirmer que les fichiers peuvent désormais porter une colonne
   `niveau` (ou `niveaux`) sans changement des procédures de saisie.

Ces trois points sont les seuls arbitrages métier ; tout le reste est interne. Confirmer
l'ADR-006 suffit à considérer le lot terminologique comme accepté.

## 5. Vérifications disponibles

- `tests/test_terminologie_ui.py` : libellés des listes, fiches, formulaires, groupes,
  formations, paramétrage (historique vs académique), en-têtes d'export et alias d'import.
- Suites complètes : SQLite **1 883 réussis, 301 ignorés, 86,59 %** ; PostgreSQL 16.2 jetable
  sans échec. `ruff`, `black --check`, `git diff --check`, `makemigrations --check` propres.
- CI GitHub verte au HEAD de la branche (trois jobs : lint + SQLite, PostgreSQL, `check --deploy`).
- Fiche de vérification visuelle : captures de chaînes réellement servies sur une base fictive.

## 6. Retour arrière

Le lot est isolé dans quatre commits sans dépendance fonctionnelle :

```bash
git revert --no-edit 9327273 b4bb76c 0e522c8 ecc2fa1
```

Les migrations `0005`/`0039`/`0023`/`0024` ne modifient que des métadonnées ; les laisser
appliquées après un retour arrière est sans effet sur les données (seuls les libellés de
l'administration Django et les aides changeraient). Aucune table, colonne ni valeur n'a été
touchée : il n'y a pas de procédure de restauration de données à prévoir.

## 7. Questions probables

- **« Faut-il renommer les modèles et les URL ? »** Non : cela imposerait une migration de
  schéma, des redirections et la reprise des permissions, sans bénéfice pour l'utilisateur.
- **« Les niveaux administratifs sont-ils les niveaux LMD ? »** Non. Les niveaux
  administratifs (A3, A4, B3…) restent des critères historiques ; les niveaux académiques
  INJS (L1–M2) sont gérés dans `apps.injs_lmd` et ne sont jamais déduits les uns des autres.
- **« Les exports changent-ils de contenu ? »** Non, uniquement les en-têtes de colonnes.
- **« Y a-t-il un impact sur l'interopérabilité ? »** Aucun : le contrat `docs/openapi.yaml`,
  les jetons et les payloads restent identiques.

## 8. Hors périmètre

Aucune conversion d'associations historiques vers les niveaux académiques (voir
[CONVERSION_ASSOCIATIONS_TOUS_NIVEAUX.md](CONVERSION_ASSOCIATIONS_TOUS_NIVEAUX.md)),
aucune modification de l'Outbox, aucun raccordement INJS. La PR reste en brouillon.
