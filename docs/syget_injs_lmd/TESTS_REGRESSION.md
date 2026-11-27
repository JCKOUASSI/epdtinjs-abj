# MATRICE DES TESTS DE RÉGRESSION SYGET (SECTION 26)

Suite complète exécutée : **410 tests passants (0 échec, couverture globale 80,16 %)** — incluant les tests historiques SYGET, les suites `tests/injs_lmd/`, 9 tests de sélection des modules, 8 tests de la carte des niveaux, 23 tests des associations de niveaux et 23 tests des associations de semestres INJS (référentiel dynamique, migration et conservation des données, permissions, périodes multiples, planning, export et synchronisation). Les parcours utilisateur sont décrits dans les guides [Modules Paramétrage](GUIDE_MODULES_PARAMETRAGE.md), [Niveaux Paramétrage](GUIDE_NIVEAUX_PARAMETRAGE.md) et [Semestres Paramétrage](GUIDE_SEMESTRES_PARAMETRAGE.md).

| Menu | Fonctionnalité | État Avant Transformation | État Après Transformation SYGET-INJS LMD | Résultat | Régression |
|---|---|---|---|---|---|
| **1. Accueil** | Connexion `/login/` & Tableau de bord `/accueil/` (KPI, formations récentes, 6 accès rapides, résumé paramètres & référentiels) | Opérationnel | Préservé à 100 % | **PASS** | **Aucune** |
| **2. Formations** | CRUD Formation, Périodes (`FormationPeriode`), Programme (`FormationModule`), Inscriptions, RUP, Groupes, Séances, Exports XLSX/PDF/DOCX/ZIP + **Qualification LMD & Assistant Maquette UE/ECUE** | Opérationnel | Enrichi LMD + calendriers SYGET 100 % préservés | **PASS** | **Aucune** |
| **3. Auditeurs** | CRUD Auditeurs, matricule unique, import Excel + **Dossier académique INJS-LMD (Année, Filière, Niveau, Statut, Sport)** | Opérationnel | Enrichi LMD sans rupture | **PASS** | **Aucune** |
| **4. Formateurs** | Référentiel global Formateurs, spécialités M2M, import Excel + **Indisponibilités Formateur prises en compte par le moteur EDT & suivi de charge** | Opérationnel | Enrichi LMD & EDT sans rupture | **PASS** | **Aucune** |
| **5. Paramétrage** | Paramètres généraux & par formation, poids scoring salles, Sites/Bâtiments/Salles, Grades, Vagues, Jours fériés, Types, Modules + **Tableau de bord Référentiels INJS-LMD & Géofencing GPS Salles** | Opérationnel | Enrichi LMD & Présences QR sans rupture | **PASS** | **Aucune** |
| **6. Simulation** | Calcul de faisabilité, pré-remplissage depuis formation (standard ou LMD), sauvegarde/suppression de scénarios **100 % isolés de Présences QR** | Opérationnel | Préservé & compatible LMD | **PASS** | **Aucune** |
