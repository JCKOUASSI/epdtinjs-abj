# AUDIT DES RÉFÉRENTIELS ACADÉMIQUES INJS (PHASE 2)

**Projet :** SYGET-INJS LMD  
**Sources auditées (selon l'ordre de priorité institutionnel Section 5) :**
- **Niveau 2 (Référentiels académiques INJS) :** Classeur officiel `INJS D'ABIDJAN — RÉFÉRENTIEL EXHAUSTIF DE L'OFFRE DE FORMATION2.xlsx` (19 feuilles dont 1 masquée `Listes`), extrait et vérifié dans `backend/scolarite/data/referentiel_offre_formation.json` + `RÉFÉRENTIEL EXHAUSTIF DE L'OFFRE DE FORMATION.docx` + `Dossier_documentaire_officiel_INJS_Cote_d_Ivoire_2026.pdf`.
- **Niveau 3 (Application métier INJS-LMD) :** `JCKOUASSI/backend-injs2026/backend/` (`scolarite/models.py`, `formations/models.py`, `referentiels/models.py`, `ressources_humaines/models.py`, `patrimoine/models.py`) + rapports d'audit `INVENTAIRE-REFERENTIELS-MISSION-40.md`, `RAPPORT-CONFIGURATION-REFERENTIEL-INJS.md`, `RAPPORT-MISSION-41-UE-ECUE.md`.
- **Niveau 5 (Documents de travail `dossier_trvx/`) :** `Formations et Modules INJS.txt`, `Vagues INJS 2026.txt`, `Analyser la synchronisation entre les ECUE LMD et les Modules opérationnels.txt`, `GRADES ET STATUTS DES ENSEIGNANTS-INJS.pdf`.
- **Note de traçabilité :** Le dossier distant nommé `DossierSystèmeLMDJOE` renvoie HTTP 404 sur GitHub ; aucune supposition n'a été faite sur son nom, mais l'intégralité des données structurées de l'offre LMD INJS est présente et auditée dans `referentiel_offre_formation.json` et `dossier_trvx/`.

---

## 1. Architecture Institutionnelle et Académique de l'INJS (Marcory, Abidjan)

### 1.1 Écoles, Mentions et les 8 Filières Universitaires LMD (`F01` à `F08`)
L'offre universitaire LMD de l'INJS s'organise autour de **2 Écoles** et **2 Mentions** regroupant **8 Filières officielles** :

| Code Filière | Sigle | Intitulé officiel de la Filière | École | Mention | Diplômes préparés | État des maquettes dans la source officielle |
|---|---|---|---|---|---|---|
| **F01** | `EM` | Éducation et Motricité | ENSEPS | STAPS | Licence pro + Master pro STAPS | **Complète** (L1→M2, S1→S10) |
| **F02** | `APA` (`APAS`) | Activités Physiques Adaptées | ENSEPS | STAPS | Licence pro + Master pro STAPS | **Complète** (L1→M2, S1→S10) |
| **F03** | `ES` | Entraînement Sportif | ENSEPS | STAPS | Licence pro + Master pro STAPS | **Complète** (L1→M2, S1→S10) |
| **F04** | `MS` | Management du Sport | ENSEPS | STAPS | Licence pro + Master pro STAPS | **Partielle : S8 (M1) absent de la source officielle** (S1→S7 et S9→S10 présents) |
| **F05** | *(tech: `AND`)* | Andragogie | ENSEP | STASE | Licence pro + Master pro STASE | Filière qualifiée, **aucune maquette UE/ECUE publiée** dans la source |
| **F06** | *(tech: `LOI`)* | Loisir | ENSEP | STASE | Licence pro + Master pro STASE | Filière qualifiée, **aucune maquette UE/ECUE publiée** dans la source |
| **F07** | `ECJP` | Entrepreneuriat Jeunesse et Conduite de Projets | ENSEP | STASE | Licence pro + Master pro STASE | Filière qualifiée, **aucune maquette UE/ECUE publiée** dans la source |
| **F08** | *(tech: `GER`)* | Gérontologie | ENSEP | STASE | Licence pro + Master pro STASE | Filière qualifiée, **aucune maquette UE/ECUE publiée** dans la source |

### 1.2 Offre Hors-LMD attestée à l'INJS (34 éléments dans le classeur source)
L'INJS gère également des cursus non-LMD (feuilles 1, 2 et 3 du classeur officiel) que SYGET sait déjà nativement planifier :
- **4 Concours d'entrée / professorat collège** (ex. `PC-EPS` — 3 ans, grade Licence) ;
- **13 Cycles professionnels** de 2 ans (Maîtrise d'EPS, DECEPS, CAPEPS, CAMEPS, Inspectorat, Agrégation, voie EP…) ;
- **17 Formations à la carte / continues** réparties en 9 catégories (ex. Moniteur Sportif, BNS…).
> **Impact architectural majeur :** SYGET-INJS LMD doit **impérativement conserver sa capacité native à gérer à la fois les formations LMD (avec Niveau/Semestre/UE/ECUE) et les formations continues / cycles professionnels / concours (par Type, Vague et Niveau administratif)**.

---

## 2. Structure Détaillée des Référentiels LMD dans `INJS-LMD` (`backend-injs2026`)

| Concept académique | Modèle dans `backend-injs2026` | Identifiants & Champs clés | Volumétrie / Règles vérifiées |
|---|---|---|---|
| **Année académique** | `scolarite.AnneeAcademique` | `id`, `libelle` unique (`^\d{4}-\d{4}$`, ex. `2026-2027`), `date_debut`, `date_fin`, `courante` (unique True), `cloturee`, `fiabilite` | Cadre annuel (généralement 1er oct. → 31 juil.), mais SYGET conserve ses propres dates opérationnelles par formation/période. |
| **Cycle / Formation de réf.** | `formations.RefFormation` + `formations.Formation` | `id`, `intitule` unique, `type_diplome` (`LICENCE`, `MASTER`, `DOCTORAT`…), `perimetre` (`INJS`/`LEGACY`), `filiere_code` (`F01`..`F08`) | **12 cycles INJS qualifiés**. `formations.Formation` (session ouverte) pointe vers `RefFormation` via `ref_formation_id`. |
| **Parcours** | `scolarite.Parcours` | `id`, `ref_formation_id`, `type_formation_id`, `code` (unique par formation, insensible à la casse), `intitule` | Précise l'option/spécialité au sein d'un cycle. |
| **Niveau LMD** | `scolarite.Niveau` | `id`, `code` unique (`L1`, `L2`, `L3`, `M1`, `M2`), `cycle` (`LICENCE`/`MASTER`/`DOCTORAT`), `ordre` (1..5), `credits_requis` (60) | **5 niveaux actifs** (`L1` à `M2`) ; Doctorat `D1-D3` documenté dans les paliers. |
| **Semestre LMD** | `scolarite.Semestre` | `id`, `niveau_id`, `numero` (`1` à `10`), `libelle` (`Semestre 1` .. `Semestre 4 (M2/S10)`), `unique_together(niveau, numero)` | **10 semestres** : `L1`=(S1,S2), `L2`=(S3,S4), `L3`=(S5,S6), `M1`=(S7,S8), `M2`=(S9,S10). Cible : 30 ECTS / semestre. |
| **Maquette pédagogique** | `scolarite.Maquette` | `id`, `(annee_academique, ref_formation, parcours, niveau, version)`, `statut` (`BROUILLON`, `VALIDEE`, `ACTIVE`, `ARCHIVEE`) | **20 maquettes** importées. Règle R4 : immuable dès `VALIDEE` (modification par clonage de version). |
| **Famille de modules** | `scolarite.FamilleModule` | `id`, `code` (slug technique), `libelle` officiel unique | **12 familles officielles** (`SCIENCES-BIOMEDICALES`, `PRATIQUES-SPORTIVES-APS`, `EPS-DIDACTIQUE-PEDAGOGIE`, etc.). |
| **Unité d'Enseignement (UE)** | `scolarite.UE` | `id`, `maquette_id`, `semestre_id`, `code`, `intitule`, `credits` (ECTS), `caractere`, `statut` (`BROUILLON`/`ACTIVE`/`DESACTIVEE`), `famille_id` | **323 UE officielles** (1 170 crédits ECTS). Clé source déterministe : `Filière|Semestre|UE`. |
| **Élément Constitutif (ECUE)** | `scolarite.ECUE` | `id`, `ue_id`, `code`, `intitule`, `credits`, `coefficient`, `volume_cm`, `volume_td`, `volume_tp`, `ref_module_id` (FK vers `RefModule`), `statut`, `archive` | **397 ECUE officielles**. Passerelle vers l'opérationnel via `ref_module` (`formations.RefModule`). |
| **Module de référence & opérationnel** | `formations.RefModule` & `formations.Module` | `RefModule.intitule` (normalisé majuscules unique), `RefModuleVolumeHoraire` (`formation × categorie`), `Module.ref_module_id` | Pont entre l'ECUE académique LMD et le module planifié/pointé. |
| **Étudiant / Auditeur** | `formations.Participant` ↔ `scolarite.DossierEtudiant` | `Participant.matricule` unique (format LMD attesté : `INJS-ANNEE-FILIERE-Nº`), `DossierEtudiant.uuid`, `InscriptionAdministrative`, `InscriptionPedagogique`, `StatutEtudiant` (9 statuts) | `DossierEtudiant` est `OneToOne` sur `Participant` (pas de duplication d'identité). |
| **Enseignant / Formateur** | `formations.Formateur` + `scolarite.AffectationPedagogique` + `IndisponibiliteEnseignant` | `Formateur.numerobadge` unique, `nom`, `prenom`, `email`, `specialite`, `grade_ref` (`RefGradeEnseignant`) | `AffectationPedagogique` porte `(annee, ref_formation, niveau, semestre, ue, ecue, groupe, enseignant, type_enseignement CM/TD/TP/STAGE, volume_horaire)`. |
| **Groupes & Vagues** | `scolarite.Groupe` + `AffectationGroupe` + `formations.RefVague` | `Groupe`: `(annee_academique, ref_formation, niveau, nom)` ex. `L1-G1`, `G1`..`G6`, `capacite_max`, `vague_id`, `site_id` | Distinction nette entre `Formation`, `Catégorie`, `Grade` et `Vague` (`VAG-2026-01`). |
| **Patrimoine / Salles & Géofence** | `formations.RefSite`, `RefBatiment`, `RefSalle` + `edts.SalleGeolocalisation` | `RefSite` (`geofence_latitude`, `geofence_longitude`, `geofence_rayon_m`), `RefSalle` (`code`, `nom`, `type_lieu`, `capacite`, `type_espace`), `SalleGeolocalisation` | Types de lieux distinguant `AMPHI`, `COURS`, `TD`, `TP`, `INFORMATIQUE`, `LABORATOIRE`, `GYMNASE`, `SPORT`. |
| **Plages horaires & Types de séance** | Feuille 13 & Liste masquée | 4 plages modèles (`07:30-09:30`, `09:45-11:45`, `13:30-15:30`, `15:45-17:45`) ; 7 types (`CM`, `TD`, `TP / Pratique APS`, `Stage`, `Évaluation`, `Séminaire de recherche`, `Autre`) | À traiter comme **données de paramétrage disponibles**, sans écraser les calendriers validés de SYGET (Règle Section 8). |

---

## 3. Informations manquantes ou partielles officiellement constatées dans les sources INJS

Conformément aux règles de priorité (Section 5 — ne jamais inventer une donnée absente de la source officielle) :
1. **Semestre S8 de la filière F04 (`MS` — Management du Sport, Master 1) :** absent du classeur officiel (0 UE). Ne jamais fabriquer d'UE fictives.
2. **Maquettes UE/ECUE des filières ENSEP `F05` (Andragogie), `F06` (Loisir), `F07` (ECJP) et `F08` (Gérontologie) :** absentes du classeur officiel.
3. **Codes officiels d'UE/ECUE et répartition horaire CM / TD / TP :** la feuille 8 du classeur publie les intitulés et crédits ECTS par UE ainsi que le nombre d'ECUE, mais **ne publie ni codes officiels d'UE/ECUE ni volumes horaires officiels CM/TD/TP** (`volume_cm`, `volume_td`, `volume_tp` sont à `0` par défaut à l'import initial et renseignés par l'administration pédagogique ou via le paramétrage des volumes SYGET).
4. **Sigles officiels de F05, F06 et F08 :** non arrêtés dans le classeur (« — ») ; les codes `F05`, `F06`, `F08` sont les identifiants stables à utiliser.
5. **Géolocalisation GPS précise de chaque salle individuelle :** souvent `NON_CONFIGUREE` en base tant que le relevé terrain n'est pas saisi (repli sur le géofencing du `RefSite`).
