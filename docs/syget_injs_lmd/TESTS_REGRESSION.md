# MATRICE DES TESTS DE RÉGRESSION SYGET (SECTION 26)

Suite complète exécutée : **356 tests passants (0 échec, couverture globale 78,94 %)** — incluant les tests historiques SYGET, les suites `tests/injs_lmd/` et 9 tests de sélection des modules du référentiel (`tests/parametrage/test_modules_referentiel_injs.py`). Le parcours utilisateur est décrit dans [Guide Modules Paramétrage](GUIDE_MODULES_PARAMETRAGE.md).

| Menu | Fonctionnalité | État Avant Transformation | État Après Transformation SYGET-INJS LMD | Résultat | Régression |
|---|---|---|---|---|---|
| **1. Accueil** | Connexion `/login/` & Tableau de bord `/accueil/` (KPI, formations récentes, 6 accès rapides, résumé paramètres & référentiels) | Opérationnel | Préservé à 100 % | **PASS** | **Aucune** |
| **2. Formations** | CRUD Formation, Périodes (`FormationPeriode`), Programme (`FormationModule`), Inscriptions, RUP, Groupes, Séances, Exports XLSX/PDF/DOCX/ZIP + **Qualification LMD & Assistant Maquette UE/ECUE** | Opérationnel | Enrichi LMD + calendriers SYGET 100 % préservés | **PASS** | **Aucune** |
| **3. Auditeurs** | CRUD Auditeurs, matricule unique, import Excel + **Dossier académique INJS-LMD (Année, Filière, Niveau, Statut, Sport)** | Opérationnel | Enrichi LMD sans rupture | **PASS** | **Aucune** |
| **4. Formateurs** | Référentiel global Formateurs, spécialités M2M, import Excel + **Indisponibilités Formateur prises en compte par le moteur EDT & suivi de charge** | Opérationnel | Enrichi LMD & EDT sans rupture | **PASS** | **Aucune** |
| **5. Paramétrage** | Paramètres généraux & par formation, poids scoring salles, Sites/Bâtiments/Salles, Grades, Vagues, Jours fériés, Types, Modules + **Tableau de bord Référentiels INJS-LMD & Géofencing GPS Salles** | Opérationnel | Enrichi LMD & Présences QR sans rupture | **PASS** | **Aucune** |
| **6. Simulation** | Calcul de faisabilité, pré-remplissage depuis formation (standard ou LMD), sauvegarde/suppression de scénarios **100 % isolés de Présences QR** | Opérationnel | Préservé & compatible LMD | **PASS** | **Aucune** |
