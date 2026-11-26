# AUDIT COMPLET DE SYGET (PHASE 0 & PHASE 1)

**Projet :** Adaptation SYGET → SYGET-INJS LMD  
**Dépôt de travail actif :** `JCKOUASSI/epdtinjs-abj` (`/home/user/epdtinjs-abj`, branche `arena/e42869d7-epdtinjs-abj`)  
**Dépôt écosystème de référence inspecté :** `JCKOUASSI/backend-injs2026` (`SYGET-INJS/`, `Audit-SYGET/`, `backend/`, `qr_badge_mobile/`)  
**Date d'audit :** 25 novembre 2026

---

## 0. PHASE 0 — Protection, Identification de l'environnement et Accessibilité des Sources

### 0.1 État de l'environnement et de Git
- **Racine du workspace actif :** `/home/user/epdtinjs-abj` (contient directement l'application autonome **SYGET-INJS**, identique à `JCKOUASSI/backend-injs2026/SYGET-INJS/` avec l'harmonisation terminologique *Auditeur(s)* / *Formateur(s)* et les 7 livrables validés dans `livrables_syget/`).
- **Branche Git active :** `arena/e42869d7-epdtinjs-abj` (propre, synchronisée avec `origin/arena/e42869d7-epdtinjs-abj`, dernier commit `b31d6bf`, zéro opération destructive effectuée).
- **Base opérationnelle locale :** `test.sqlite3` pré-initialisée et active sur le serveur de prévisualisation (`0.0.0.0:8000`).

### 0.2 Inventaire factuel des sources accessibles vs inaccessibles

| Source mentionnée au Prompt Maître | Emplacement local | Emplacement GitHub | Accessibilité réelle | Contenu vérifié |
|---|---|---|---|---|
| **Application SYGET** | `/home/user/epdtinjs-abj/` | `JCKOUASSI/epdtinjs-abj` & `JCKOUASSI/backend-injs2026/SYGET-INJS` | **100 % accessible** | Code source complet Django 5, 7 apps métier, templates, exports, 336 tests. |
| **SOURCE A — Audit-SYGET** | `/home/user/epdtinjs-abj/livrables_syget/` | `JCKOUASSI/backend-injs2026/Audit-SYGET` | **100 % accessible** | Code source, copie opérationnelle, 11 captures PNG + PDF, export menus (4 feuilles), export séances officiel, 20 exemples d'exports, manuel DOCX/PDF + specs. |
| **SOURCE B — DossierSystèmeLMDJOE** | Absent en local (`Users/jckouassi/...` = poste macOS externe) | `backend-injs2026/DossierSystèmeLMDJOE` → **HTTP 404** | **Répertoire nommé 404**, mais **contenu extrait présent** dans `backend-injs2026` | Le référentiel officiel extrait du classeur 19 feuilles `INJS D'ABIDJAN — RÉFÉRENTIEL EXHAUSTIF DE L'OFFRE DE FORMATION2.xlsx` est intégralement présent et audité via `backend/scolarite/data/referentiel_offre_formation.json`, `INVENTAIRE-REFERENTIELS-MISSION-40.md`, `RAPPORT-CONFIGURATION-REFERENTIEL-INJS.md`, `RAPPORT-MISSION-41-UE-ECUE.md`, `ANNEXE-MAQUETTES-INJS.md`. |
| **SOURCE C — dossier_trvx** | `/home/user/epdtinjs-abj/dossier_trvx/` | `JCKOUASSI/backend-injs2026/dossier_trvx` | **100 % accessible** | 38 documents de cadrage, maquettes, règles vagues, passerelle ECUE↔Modules, manuels et prototypes. |
| **Application métier INJS-LMD & Présences QR** | `demo/injs-lmd/` + prototypes `dossier_trvx/` | `JCKOUASSI/backend-injs2026/backend/` (`scolarite`, `formations`, `referentiels`, `edts`, `presences`) & `qr_badge_mobile/` | **100 % accessible via API GitHub** | Modèles Django complets inspectés ligne par ligne (`scolarite/models.py`, `formations/models.py`, `edts/models_interop.py`, `edts/api_interop.py`, `presences/models.py`, `presences/seances_edt_services.py`). |

---

## 1. Stack technique et Architecture logicielle de SYGET

### 1.1 Stack technique réelle (`requirements.txt`, `config/settings.py`)
- **Backend :** Python 3.11+, Django 5.2 (`Django>=4.2,<6.0`).
- **Back-office Admin :** `django-unfold>=0.40` (`/admin/`).
- **Base de données :** PostgreSQL (`psycopg2-binary>=2.9`) en production/Docker ; SQLite (`DJANGO_USE_SQLITE=1` ou sous `pytest`) en mode autonome/test.
- **Frontend UI :** Server-Side Rendering Django Templates + **Bootstrap 5.3.3**, **Bootstrap Icons 1.11.3**, **Flatpickr** (sélecteurs dates FR), **HTMX** (prévisualisation et édition dynamique de séances sans rechargement complet).
- **Moteurs documentaires :** `openpyxl` & `pandas` (imports/exports Excel), `reportlab` (emplois du temps PDF A4 Paysage), `python-docx` (synthèses Word par module/UP).
- **Qualité & Tests :** `pytest`, `pytest-django`, `pytest-cov` (couverture mesurée : **78,25 %**, seuil minimal 50 %), `factory-boy`, `ruff`, `black`.

### 1.2 Pattern architectural
SYGET applique une **architecture modulaire inspirée du Domain-Driven Design / Hexagonal léger** :
- `apps/<domaine>/models.py` : entités ORM et contraintes d'intégrité SQL (`UniqueConstraint`, `full_clean`).
- `apps/<domaine>/repositories.py` (héritant de `shared/repositories/base.py`) : accès aux données découplé.
- `apps/<domaine>/services.py` : logique métier pure et transactions atomiques.
- `apps/seances/planning/` : sous-package spécialisé du moteur de génération EDT (`orchestrator.py`, `room_allocator.py`, `trainer_allocator.py`, `occupations.py`, `constraints.py`, `locations.py`, `diagnostics.py`).
- `shared/formations_scope.py` & `shared/permissions.py` : cloisonnement RBAC transversal par rôle (`ADMIN_EDT`, `GESTIONNAIRE_EDT`, `DIRECTION_EDT`, `RUP_EDT`).
- `config/api_views.py` : API JSON légère sans dépendance DRF (`/api/formations/`, `/api/formations/<pk>/seances/`, `/api/seances/<pk>/`, `/api/openapi.yaml`).

---

## 2. Inventaire des Modules Django et Modèles de Données de SYGET

| App Django | Modèles ORM | Rôle métier exact dans SYGET |
|---|---|---|
| `apps.parametrage` | `Grade`, `Vague`, `Site`, `PeriodeDisponibiliteSite`, `Batiment`, `Salle`, `ParametreGeneral` (singleton `pk=1`), `ParametreFormation` (`OneToOne` vers `Formation`), `ModuleTypeFormation`, `JourFerie` | Référentiels configurables de lieux, grades, vagues, jours fériés, volumes par défaut (`Module × TypeFormation × grade_cible`) et tous les hyperparamètres du moteur de planification/scoring. |
| `apps.referentiels` | `Specialite`, `TypeFormation`, `Module` | Catalogue global des types de formation (`FAC`, `FAB`…), des spécialités d'enseignement et des modules (`titre`, `specialite`, matching formateurs). |
| `apps.formations` | `Formation`, `FormationPeriode`, `FormationModule`, `Formateur`, `AffectationFormateurGroupe`, `ResponsableUnitePedagogique`, `Inscription` | Cœur pédagogique : définition d'une formation, découpage en périodes (`FormationPeriode` avec `rythme_mensuel`), programme des modules (`FormationModule`), référentiel global des `Formateur`, affectation Unité Pédagogique `(Groupe, Module) → Formateur`, et inscriptions `(FormationModule, Auditeur)`. |
| `apps.auditeurs` | `Auditeur` | Répertoire des apprenants (`matricule` unique, identité, genre, naissance, téléphones, `type_concours`, `libelle_concours`, `categorie`, `grade`, `email`). |
| `apps.groupes` | `Groupe`, `GroupeAuditeur`, `ConfigGroupe`, `JourCours` | Cohortes de planification rattachées à une `Formation` (`nom`, `max_auditeurs`, `rythme_mensuel` optionnel), liste des membres (`GroupeAuditeur`), créneaux matin/après-midi (`ConfigGroupe`) et jours actifs `0=Lundi..6=Dimanche` (`JourCours`). |
| `apps.seances` | `Seance`, `PlanningAuditLog`, `PlanningRun` | Séances planifiées (`groupe`, `module`, `date`, `heure_debut`, `heure_fin`, `duree_minutes`, FK `salle` + snapshot texte `site_nom`/`batiment_nom`/`salle_nom`, FK `formateur_referentiel` + snapshot texte formateur), journal d'audit des actions et rapports d'exécution du générateur. |
| `apps.simulation` | `ScenarioSimulation` | Sauvegarde JSON des scénarios multi-formations de dimensionnement capacitaire (`payload`, `marge_pct`, `auteur`). |

---

## 3. Matrice Exhaustive des Menus et Fonctionnalités Existantes à Préserver (Section 7 du Prompt Maître)

> **Règle impérative :** Les **6 menus métier obligatoires** (`Accueil`, `Formations`, `Auditeurs`, `Formateurs`, `Paramétrage`, `Simulation`) + `Administration` sont intégralement conservés, sans aucune suppression ni dégradation.

| Menu | Fonctionnalité existante | Route / Vue SYGET | Description détaillée | État actuel | Adaptation INJS-LMD prévue | Tests associés |
|---|---|---|---|---|---|---|
| **1. Accueil** | Tableau de bord KPI | `GET /accueil/` (`HomeView`) | Affiche 4 compteurs filtrés par périmètre RBAC : Formations, Auditeurs, Groupes, Séances planifiées. | Opérationnel | Conserver les 4 KPI ; ajouter indicateur optionnel du filtre Année académique / Semestre actif et compteur séances publiées vers Présences QR. | `tests/test_login_dashboard.py` |
| **1. Accueil** | Formations récentes | `GET /accueil/` | Liste les 6 dernières formations avec Type, Vague, nb inscrits, nb groupes et accès direct. | Opérationnel | Afficher en complément (si renseignés) Filière/Parcours, Niveau LMD et Année académique. | `tests/test_login_dashboard.py` |
| **1. Accueil** | Accès rapides (6 tuiles) | `GET /accueil/` | Raccourcis vers Nouvelle formation, Importer auditeurs, Liste auditeurs, Importer formateurs, Paramétrage, Chevauchements salles. | Opérationnel | Préserver les 6 tuiles existantes intactes. | `tests/test_rbac_global.py` |
| **1. Accueil** | Résumé Paramètres & Référentiels | `GET /accueil/` | Rappelle `max_auditeurs_groupe_defaut`, horaires matin/après-midi, jours actifs, compteurs Types/Modules/Grades/Vagues. | Opérationnel | Préserver intégralement. | `tests/test_login_dashboard.py` |
| **2. Formations** | Liste, filtre & CRUD Formation | `/formations/`, `/create/`, `/<pk>/edit/`, `/<pk>/delete/` | Création/édition/suppression d'une formation (`type_formation`, `intitule`, `vague`, `date_debut`, `date_fin`, `rythme_mensuel`, `planning_union_sites_programme`, `responsable`). | Opérationnel | Enrichir de façon **optionnelle et rétrocompatible** (champs/mapping LMD : `annee_academique`, `filiere`/`parcours`, `niveau`, `maquette_source`) sans rendre obligatoires ces champs pour les formations hors-LMD. | `tests/formations/test_views.py` |
| **2. Formations** | Périodes pédagogiques | `/formations/<pk>/periodes/add\|edit\|delete/` | Découpage interne d'une formation en `FormationPeriode` ordonnées avec dates et `rythme_mensuel` propre. | Opérationnel | Utiliser `FormationPeriode` comme support naturel des **Semestres LMD** (`S1`..`S10`) tout en conservant le calendrier SYGET validé. | `tests/formations/` |
| **2. Formations** | Programme des modules | `/formations/<pk>/modules/add\|edit\|delete/` | Rattachement `FormationModule` : période, volume horaire, `grade_cible`, `creneau_mode` (`matin`/`soir`/`matin_et_soir`), sites/bâtiments/salles, formateur indicatif. | Opérationnel | Relier optionnellement un `FormationModule` / `Module` à `UE` et `ECUE` + `type_enseignement` (`CM`/`TD`/`TP`) sans casser le dispatch actuel. | `tests/formations/` |
| **2. Formations** | Inscriptions auditeurs | `/formations/<pk>/inscriptions/add\|copier\|delete/` | Inscription unitaire, copie d'inscriptions inter-modules, désinscription, export Excel des inscrits. | Opérationnel | Permettre l'alimentation depuis les inscriptions administratives/pédagogiques INJS-LMD via `INJSAdapter` tout en gardant l'ajout manuel/copie. | `tests/formations/` |
| **2. Formations** | Unité Pédagogique (UP / RUP) | `/formations/<pk>/up/` & affectation | Affectation `(Groupe, Module) → Formateur` filtrée par spécialité, cloisonnée pour le rôle `RUP_EDT`. | Opérationnel | Aligner avec `AffectationPedagogique` d'INJS-LMD tout en conservant l'écran UP complet. | `tests/formations/` |
| **2. Formations → Groupes** | Gestion des Groupes & Répartition auto | `/groupes/formation/<pk>/`, `auto/`, `normaliser-noms/`, `assurer-homologues/`, `reporter-depuis-source/` | Création manuelle, génération automatique par grade (`A3_GROUPE1`…), mixage optionnel des grades, report depuis formation source, configuration horaires/jours par groupe, gestion membres, export Excel auditeurs. | Opérationnel | Supporter la nomenclature LMD (`L1-EM-G1`, sous-groupes `TD`/`TP`, groupes mutualisés) en plus de la génération par grade existante. | `tests/groupes/` |
| **2. Formations → Séances** | Génération, Prévisualisation HTMX, Conflits, Audit & Exports | `/seances/groupe/<pk>/`, `preview-htmx/`, `chevauchements/`, `audit/`, exports XLSX/PDF/DOCX/ZIP + API `/api/...` | Orchestrateur de génération (`strict` / `best_effort`), édition HTMX séance par séance, détection collisions salles/formateurs, audit, exports multi-formats (`seances`, `cours`, `formateurs`, PDF paysage, synthèse DOCX). | Opérationnel | Ajouter cycle de publication (`BROUILLON` → `PUBLIEE` → `ANNULEE` / `CLOTUREE`), `uuid` stable par séance et synchronisation idempotente vers Présences QR. | `tests/seances/` |
| **3. Auditeurs** | Répertoire, CRUD & Import Excel avec rapport | `/auditeurs/`, `create/`, `import/`, `import/rapport/`, `<pk>/` | Fiche complète auditeur (`matricule`, état civil, téléphones, concours, catégorie, grade, email) et import Excel massif avec création automatique d'inscriptions et rapport d'anomalies. | Opérationnel | Supporter le mapping Étudiant INJS (`Participant` / `DossierEtudiant`, matricule `INJS-ANNEE-FILIERE-Nº`, niveau, cohorte, statut) sans retirer aucun champ existant (`grade`, `categorie`, `type_concours`). | `tests/auditeurs/` |
| **4. Formateurs** | Référentiel global & Import Excel Formateurs | `/formations/formateurs/`, `/formations/formateurs/import/` | Liste globale des `Formateur` (`numero` unique, nom, prénom, email, téléphone, organisation, `specialites` M2M) et import Excel dédié. | Opérationnel | Relier `Formateur.numero` à `formations.Formateur.numerobadge` / enseignant INJS-LMD + gérer les indisponibilités enseignants. | `tests/formations/` |
| **5. Paramétrage** | Paramètres globaux, par formation, Lieux, Calendrier & Associations | `/parametrage/` (tous sous-écrans CRUD) | Gestion complète de : `ParametreGeneral`, `ParametreFormation`, `Site`, `PeriodeDisponibiliteSite`, `Batiment`, `Salle` (toggle actif), `Grade`, `Vague`, `JourFerie`, `TypeFormation`, `Module`, `ModuleTypeFormation`. | Opérationnel | Conserver 100 % des réglages et poids de scoring ; ajouter la correspondance avec les référentiels académiques INJS (Années académiques, Filières F01–F08, Niveaux L1–M2, Semestres S1–S10, géolocalisation optionnelle des salles). | `tests/parametrage/`, `tests/referentiels/` |
| **6. Simulation** | Simulateur capacitaire & Scénarios | `/simulation/`, `chiffres/`, `scenarios/save/`, `scenarios/<pk>/delete/` | Calcul pur Python sans effet de bord sur les plannings publiés : faisabilité (`ok`/`warning`/`ko`), groupes requis, occupation salles, jours ouvrés min & recommandés (avec marge %), pré-remplissage depuis formations réelles et sauvegarde de scénarios. | Opérationnel | Permettre de simuler une cohorte/maquette INJS-LMD (UE/ECUE, volumes CM/TD/TP) en **isolant strictement** les simulations des séances publiées. | `tests/simulation/` |

---

## 4. Analyse approfondie des Calendriers Opérationnels SYGET (Section 8 — Règle Institutionnelle)

Conformément à la règle institutionnelle n° 8, les calendriers existants de SYGET ont été audités dans le code (`apps/formations/models.py`, `apps/formations/rythme.py`, `apps/groupes/models.py`, `apps/parametrage/models.py`, `apps/seances/planning/orchestrator.py`) :

1. **Fenêtre temporelle maîtresse (`Formation.date_debut` → `Formation.date_fin`)** : borne globale de planification d'une formation.
2. **Découpage en périodes pédagogiques (`FormationPeriode`)** : chaque formation possède 1 à $N$ périodes ordonnées (`libelle`, `date_debut`, `date_fin`, `rythme_mensuel`, `ordre`). Lorsqu'un `FormationModule` est rattaché à une `FormationPeriode`, ses dates d'enseignement s'alignent automatiquement sur la période.
3. **Cadence mensuelle (`RythmeMensuel` : `1`, `2`, `3` semaines/mois ou `4 = Tout le mois`)** : hiérarchie de résolution explicite dans `rythme_mensuel_effectif_pour_module` :
   $$\text{Override Groupe} \succ \text{Rythme Période} \succ \text{Rythme Formation}$$
4. **Jours ouvrés par groupe (`JourCours`)** : liste d'entiers `0` (Lundi) à `6` (Dimanche), initialisée depuis `ParametreGeneral.jours_defaut` (par défaut Lun–Ven `[0,1,2,3,4]`, extensible au Samedi `5`).
5. **Créneaux journaliers (`ConfigGroupe` & `ParametresPlanificationMixin`)** :
   - Session Matin (`matin_actif`, `matin_heure_debut` ex. `08:00`, `matin_heure_fin` ex. `12:00`) ;
   - Session Après-midi/Soir (`soir_actif`, `soir_heure_debut` ex. `13:00`, `soir_heure_fin` ex. `17:00`) ;
   - Contrainte par module `FormationModule.creneau_mode` (`matin`, `soir`, `matin_et_soir`) ;
   - Durée standard paramétrable (`duree_seance_defaut_minutes`, ex. `240` min ou `120` min pour créneaux LMD de 2h) et plafond journalier (`max_seances_par_jour_defaut`).
6. **Exceptions calendaires & disponibilités physiques** :
   - `JourFerie` (`date` unique, `actif=True`) : exclu automatiquement par l'orchestrateur ;
   - `PeriodeDisponibiliteSite` (`site`, `date_debut`, `date_fin`) : restreint les dates où un site physique peut accueillir des séances (rétrocompatible : toujours disponible si aucune période n'est déclarée).

**Conclusion calendrier :** Le moteur calendaire de SYGET est **déjà capable** de porter un semestre LMD (via `FormationPeriode`), des créneaux de 2h ou 4h (via `ParametreFormation` / `ConfigGroupe`) et les jours fériés ivoiriens sans aucune réécriture destructive.

---

## 5. Analyse du Générateur EDT, du Scoring Salles, des Exports et de l'API SYGET

### 5.1 Générateur et détection de conflits (`apps/seances/planning/`)
- **Deux modes d'exécution :** `strict` (échoue si tout le volume horaire ne peut pas être placé) et `best_effort` (place le maximum possible et consigne les reliquats dans `PlanningRun.synthese` / `echecs_modules`). Option `repartir_reliquat_sur_seances` (+30 min / +60 min max).
- **Non-collision garantie :** occupation indexée en mémoire et en base par `salle_id` (ou clé normalisée `salle_nom`), par `formateur_referentiel_id` (ou nom/numéro) et par `groupe_id` sur chaque intervalle `[heure_debut, heure_fin[`.
- **Scoring multi-critères des salles (`room_allocator.py`) :**
  - Veto capacité : exclut toute salle où `capacite_max < effectif_groupe - tolerance_capacite_salle` ;
  - Plafond `max_salles_simultanees_module` par jour ;
  - Verrouillage optionnel d'une salle dédiée par groupe (`verrouiller_salle_groupe_formation`) ;
  - Score pondéré : `poids_score_ecart_capacite` (défaut 10), `poids_score_rotation_module` (défaut 2), `poids_score_equilibrage_global` (défaut 1).
- **Contrôle a posteriori :** écran `/seances/chevauchements/` (`overlap.py`) et validation avant modification manuelle/API (`conflicts.py`, `api_validation.py`).

### 5.2 Imports, Exports et API existants
- **Imports Excel :** `Auditeur` (`/auditeurs/import/` avec rapport détaillé) et `Formateur` (`/formations/formateurs/import/`).
- **Exports existants :**
  - Excel `?format=seances` (8 colonnes : `Module (titre)`, `date_journee`, `N°`, `intitule`, `heure_debut`, `heure_fin`, `grade`, `groupe`) ;
  - Excel `?format=cours` (10 colonnes orientées LMD/cours : `code_cours`, `intitule`, `niveau`, `filiere`, `matiere`, `date`, `heure_debut`, `heure_fin`, `salle`, `formateur_matricule`) — **atout majeur déjà présent dans `apps/seances/excel_export.py` !** ;
  - Excel `?format=formateurs` (`matricule`, `nom`, `prenom`, `email`, `specialite`) ;
  - Excel Auditeurs par formation ou par groupe ;
  - PDF Emploi du temps A4 Paysage (par groupe, par formation ou archive ZIP) ;
  - DOCX Synthèse d'Unité Pédagogique par module ;
  - API REST JSON : `GET /api/formations/`, `GET /api/formations/<pk>/seances/`, `GET/PATCH /api/seances/<pk>/`, `GET /api/openapi.yaml`.

---

## 6. Points forts, Limites actuelles et Éléments à préserver / adapter / créer

### 6.1 Points forts constatés
1. Moteur de planification déterministe, paramétrable par formation (`ParametreFormation`), doté d'un diagnostic précis des causes d'échec et d'une suite de **336 tests automatisés** (couverture > 78 %).
2. Double référencement intelligent sur `Seance` : FK `salle` + snapshot texte (`site_nom`, `batiment_nom`, `salle_nom`) et FK `formateur_referentiel` + snapshot texte, préservant les exports historiques.
3. Cloisonnement RBAC propre (`ADMIN_EDT`, `GESTIONNAIRE_EDT`, `DIRECTION_EDT`, `RUP_EDT`) et journal `PlanningAuditLog` déjà en place.
4. Présence native d'un export `?format=cours` contenant déjà les colonnes `code_cours`, `niveau`, `filiere`, `matiere`, `formateur_matricule`.

### 6.2 Limites actuelles vis-à-vis d'INJS-LMD et de Présences QR
1. **Absence d'identifiant permanent `uuid` et de cycle de publication sur `Seance`** : or `GroupePlanningOrchestrator` exécute `supprimer_pour_groupe(groupe_id)` lors d'une régénération complète, ce qui détruit les `pk` auto-incrémentés des séances et casserait tout lien direct avec des pointages QR si un registre d'identité stable (`uuid` + statut `BROUILLON`/`PUBLIEE`/`ANNULEE`/`CLOTUREE` + protection des séances déjà pointées) n'est pas introduit.
2. **Concepts LMD non structurés nativement** : pas d'entités ou de mappings explicites pour `AnneeAcademique`, `Filiere` (`F01`–`F08`), `Niveau` (`L1`–`M2`), `Semestre` (`S1`–`S10`), `UE`, `ECUE`, ni `type_seance` (`CM`/`TD`/`TP`), ni sous-groupes (`TD`/`TP`) ou séances mutualisées multi-groupes.
3. **Absence de connecteur/outbox vers Présences QR** : aucune table de mapping d'identifiants externes (`SYGET ↔ INJS-LMD`), aucun événement de synchronisation (`SeanceSyncEvent` / webhook / API pull signée) ni endpoint exposant la liste exacte des auditeurs/étudiants attendus par `seance_uuid`.
4. **Indisponibilités individuelles des formateurs** : les sites ont `PeriodeDisponibiliteSite` et le calendrier a `JourFerie`, mais il manque les créneaux/périodes d'indisponibilité par `Formateur` (équivalent de `scolarite.IndisponibiliteEnseignant`).

### 6.3 Synthèse de décision (Préserver / Adapter / Créer)
- **À préserver intégralement :** les 6 menus + Admin, tous les modèles et écrans existants, les calendriers (`FormationPeriode`, `RythmeMensuel`, `ConfigGroupe`, `JourCours`, `JourFerie`, `PeriodeDisponibiliteSite`), l'orchestrateur et le scoring salles, le simulateur isolé, les imports/exports Excel/PDF/DOCX et les 336 tests existants.
- **À adapter par extension non destructive (champs optionnels / ponts) :** enrichissement optionnel de `Formation` (contexte académique LMD), `FormationPeriode` (lien Semestre), `Module`/`FormationModule` (lien UE/ECUE, crédits, nature CM/TD/TP), `Groupe` (groupe parent / sous-groupe TD-TP / niveau), `Seance` (`uuid` stable, `statut_publication`, `version`, `type_seance`, protection contre l'écrasement d'une séance pointée lors d'une régénération).
- **À créer proprement (nouvelle app modulaire découplée `apps.injs_lmd` ou adaptateur dédié) :** composant **`INJSAdapter`** (référentiels LMD locaux synchronisables + tables de mapping auditables `ExternalIdMapping`), registre de publication & journal de synchronisation idempotent (**Outbox / Sync API**) vers **Présences QR**, et gestion des indisponibilités formateurs.
