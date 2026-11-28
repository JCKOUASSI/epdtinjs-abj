# Audit du module Présences QR et interopérabilité EDT (phase 4)

> **Prudence :** ce document décrit du code et des objectifs de conception, pas un test de bout en bout sur les instances déployées. Les affirmations de compatibilité ci-dessous doivent être confrontées aux points ouverts recensés dans [État de vérification de l'interopérabilité](ETAT_INTEROP_VERIFICATION.md).

**Projet :** SYGET-INJS LMD  
**Sources auditées dans `JCKOUASSI/backend-injs2026` :**
- `backend/presences/models.py` (`Pointage`, `EncadrantSeance`, `AuditLog`, `DeviceBinding`, `Rattrapage`, `NotificationAbsence`)
- `backend/presences/seances_edt_services.py` & `backend/presences/seances_edt_api.py`
- `backend/presences/participant_scope.py` & `backend/presences/urls.py`
- `backend/formations/models.py` (`QRToken`, `Participant`, `Formateur`, `SessionModule`)
- `backend/edts/models_interop.py` (`SeanceRegistre`, `SeanceHistorique`, `SeanceEvenement`, `SalleGeolocalisation`, `SeanceInstantaneAttendus`)
- `backend/edts/api_interop.py` (contrat d'API REST d'interopérabilité EDT → Présences)
- `qr_badge_mobile/` (client mobile Flutter de badgeage sécurisé avec GPS + Heartbeat)

---

## 1. Fonctionnement réel du Module Présences QR dans l'Écosystème INJS-LMD

### 1.1 Modèles de données de Présences QR (`backend/presences/models.py`)
1. **`Pointage`** (table centrale de badgeage et d'assiduité) :
   - **Acteur badgé (1 parmi 3)** : `participant` (`formations.Participant`), `formateur` (`formations.Formateur`), ou `encadrant` (`AUTH_USER_MODEL` avec `role='ENCADRANT'`).
   - **Rattachement à la séance (2 canaux coexistants)** :
     - `session` (`formations.SessionModule`, legacy hors-LMD) ;
     - `seance_edt` (`edts.AffectationCreneau`, canal LMD EDT).
   - **Horodatages & Géolocalisation anti-fraude** : `date_journee`, `timestamp_entree`, `timestamp_sortie`, `duree_presence_minutes`, `device_id` (`DeviceBinding` anti-prêt de téléphone), `last_heartbeat_at`, `last_latitude`, `last_longitude`, `last_accuracy_m`, `outside_geofence_count`.
   - **Statut de processus (`Pointage.Statut`)** :
     - `EN_COURS` (en salle), `TERMINE` (sortie validée), `FORCE_DFRC` (émargement forcé), `ABSENT_NON_BADGE`, `HORS_LIGNE_SUSPECT`, `SORTIE_AUTO` (clôture automatique fin de séance ou anti-fraude).
   - **Mode de badgeage (`Pointage.Mode`)** : `QR_AUTOMATIQUE` ou `MANUEL` (avec `motif_manuel` normalisé : `QR_NON_LISIBLE`, `GPS_INDISPONIBLE`, `PANNE_RESEAU`, `PROBLEME_TECHNIQUE`, `PARTICIPANT_PRESENT_SANS_BADGE`, `AUTRE` + `commentaire_manuel`).
   - **Type de sortie (`Pointage.TypeSortie`)** : `SORTIE_QR` (volontaire) ou `SORTIE_AUTOMATIQUE_FIN_SEANCE`.
   - **Statut d'assiduité pédagogique (`Pointage.StatutAssiduite`)** : `PRESENT`, `ABSENT`, `RETARD`, `ABSENCE_JUSTIFIEE`, `EXCUSE`, `NON_RENSEIGNE`.
   - **Contexte LMD stocké sur le pointage** : `annee_academique` (`scolarite.AnneeAcademique`), `groupe_lmd` (`scolarite.Groupe`), `ecue_lmd` (`scolarite.ECUE`).
2. **`QRToken` (`formations/models.py`)** : jeton `UUID` dynamique à durée de vie courte (`expire_at`, `actif`), lié soit à `session` (`SessionModule`), soit à `seance_edt` (`AffectationCreneau`), révocable lorsqu'un nouveau QR est affiché par l'enseignant.
3. **`EncadrantSeance`** : habilitation d'encadrants sur une séance.
4. **`Rattrapage`** : autorise exceptionnellement un étudiant à badger dans la séance d'une autre cohorte (`seance_rattrapage`, statut `PLANIFIE`).
5. **`AuditLog` & `JournalScolarite`** : journalisent toute action sensible, notamment toute modification d'un `Pointage` après clôture de la séance.

### 1.2 Règles temporelles et de contrôle lors du scan (`seances_edt_services.py`)
- **Ouverture anticipée :** `presences.edt.ouverture_anticipee_minutes` = **10 min** avant `heure_debut`.
- **Tolérance de retard :** `presences.edt.tolerance_retard_minutes` = **10 min** après `heure_debut` (au-delà → `RETARD`).
- **Tolérance de clôture :** `presences.edt.tolerance_cloture_minutes` = **15 min** après `heure_fin` (puis clôture automatique `/autoclore/`).
- **Anti-double-tap :** **4 secondes** entre deux scans (évite qu'un double scan d'entrée ne déclenche immédiatement une sortie).
- **Contrôle de périmètre :** lorsque le groupe de l'affectation est renseigné, le chemin inspecté vérifie notamment l'appartenance ou un `Rattrapage` planifié et peut refuser `ETUDIANT_HORS_GROUPE` (`NOT_IN_GROUP` / `NOT_IN_LIST`). Si le groupe est nul, `autorisation_badgeage` ne filtre pas le participant par appartenance, même si d'autres contrôles demeurent : ne pas utiliser ce cas comme repli d'intégration. Des contrôles d'affectation existent aussi pour l'enseignant ; ils ne remplacent pas la vérification de son compte et de ses droits.

### 1.3 Contrat d'Interopérabilité existant côté `edts` (`models_interop.py` & `api_interop.py`)
Le code `backend-injs2026/backend/edts/` définit des objets et API pour son propre registre EDT. Leur existence **ne démontre pas** un récepteur des événements SYGET ni un accord de contrat entre applications :
- **`SeanceRegistre`** :
  - `uuid` (`UUIDField` permanent et immuable même en cas de déplacement d'horaire, changement de salle ou changement d'enseignant) ;
  - `statut` : `BROUILLON`, `SIMULATION`, `EN_ATTENTE_VALIDATION`, `VALIDEE`, `PUBLIEE`, `MODIFIEE`, `ANNULEE`, `TERMINEE` ;
  - `version` (entier incrémenté à chaque modification) ;
  - `seance_origine` (chaînage lorsqu'une séance annulée fait l'objet d'une reprogrammation).
- **`SeanceEvenement` (Outbox append-only)** :
  - Types exacts : `SEANCE_PUBLIEE`, `SEANCE_MODIFIEE`, `SEANCE_ANNULEE`, `SEANCE_REPROGRAMMEE`, `SEANCE_CLOTUREE` ;
  - Flux paginé incrémental : `GET .../evenements/?apres=<last_id>&non_consommes=1`.
- **Endpoints contractuels exposés** :
  - Liste/détail des séances publiées par `uuid` avec contexte complet (année, formation, filière, niveau, semestre, UE, ECUE, module, date, début, fin, salle + géolocalisation, enseignant, groupe) ;
  - Liste résolue des étudiants attendus (`GET .../seances/<uuid>/etudiants-attendus/`) et prise d'instantané (`SeanceInstantaneAttendus`).

---

## 2. Incompatibilités actuelles identifiées entre SYGET et Présences QR (Écarts à combler)

| # | Écart / Incompatibilité constatée | Impact concret sur Présences QR si non traité | Solution d'adaptation dans SYGET-INJS LMD |
|---|---|---|---|
| **I-1** | **Destruction des lignes `Seance` à la régénération dans SYGET** (`self._service._repo.supprimer_pour_groupe(groupe_id)` dans `orchestrator.py`) | Perte des identifiants de séances déjà communiquées à Présences QR ; orphelinage ou écrasement de séances déjà pointées ! | Introduire un **`uuid` permanent** + **`statut` de cycle de vie** (`BROUILLON`, `PUBLIEE`, `MODIFIEE`, `ANNULEE`, `TERMINEE`) + drapeau **`verrouillee_pointage`** sur SYGET : une régénération ne touche jamais aux séances `TERMINEE` ou ayant reçu un pointage, et réconcilie les séances non pointées en préservant leur `uuid`. |
| **I-2** | **Aucune distinction entre séance de travail (brouillon) et séance publiée dans SYGET** | Présences QR verrait des emplois du temps encore en cours d'ajustement ou de simulation. | Seules les séances explicitement passées à **`PUBLIEE`** (ou **`MODIFIEE`** après publication) sont émises vers Présences QR ; les scénarios de `Simulation` et les séances `BROUILLON` restent 100 % invisibles pour Présences QR. |
| **I-3** | **Modèle temporel différent** : `edts.AffectationCreneau` utilise `(jour_semaine, semaine_debut..semaine_fin)` alors que SYGET génère directement des **occurrences datées exactes** (`Seance.date`, `heure_debut`, `heure_fin`) | Dans le code public inspecté, `est_seance_du_jour` refuse les affectations avec `date_seance` ou `cle_occurrence_v2` ; une attestation `Participant` reste à établir. | La charge SYGET fournit date, UUID, version et attendus, mais **aucune consommation QR n'est démontrée**. Concevoir une voie datée attestée, avec convention de fuseau et protections existantes, sans déguiser une occurrence en legacy ni retirer les gardes. |
| **I-4** | **Suppression physique dans SYGET (`SeanceDeleteView`) au lieu d'annulation logique pour une séance publiée** | Si un gestionnaire supprime dans SYGET une séance déjà publiée, Présences QR continuerait d'accepter les scans QR de cette séance ! | Si `statut == BROUILLON` et jamais publiée → suppression autorisée. Si déjà `PUBLIEE` → conversion en **annulation logique tracée (`ANNULEE` + motif)** avec émission de `SEANCE_ANNULEE` (et refus absolu si séance déjà pointée/clôturée, sauf procédure administrative dédiée). |
| **I-5** | **Identification Formateur / Auditeur par snapshots texte sur `Seance`** | Risque d'échec de matching dans Présences QR si seul `formateur_nom` est renseigné. | Rapprocher les identifiants stables des enseignants et étudiants, sans matching sur le nom seul. SYGET transmet les lignes `GroupeAuditeur` des groupes ciblés, sans filtre actif/date ; valider les appartenances et l'attestation `Participant` dans le système maître convenu avant badgeage. |
| **I-6** | **Absence des coordonnées de géofencing dans `parametrage.Site` / `Salle` de SYGET** | Le contrôle GPS mobile (`OUT_OF_GEOFENCE`) a besoin du centre GPS et du rayon autorisé. | Ajouter de façon optionnelle et non bloquante les métadonnées géographiques (`latitude`, `longitude`, `rayon_tolerance_m`, `type_lieu`) sur `Site`/`Salle` (ou via le mapping vers `RefSite`/`RefSalle`). |
