# ARCHITECTURE CIBLE — SYGET-INJS LMD, ADAPTATEUR INJS & SYNCHRONISATION PRÉSENCES QR (PHASE 5)

**Projet :** SYGET-INJS LMD  
**Principe fondamental :** **Ne pas fusionner prématurément les bases de données**, **ne pas réécrire SYGET**, et **préserver l'autonomie totale de SYGET** tout en lui adjoignant un composant modulaire propre (`apps.injs_lmd` — *INJS Adapter & Sync Outbox*) assurant le mapping académique INJS-LMD et l'interopérabilité temps réel / idempotente avec **Présences QR**.

---

## 1. Vue d'ensemble de l'Architecture Cible

```text
┌─────────────────────────────────────────────────────────────────────────┐
│                       INJS-LMD (Application Métier)                     │
│  Référentiels officiels : Années, Écoles/Mentions, Filières (F01..F08), │
│  Parcours, Niveaux (L1..M2), Semestres (S1..S10), Maquettes, UE, ECUE,  │
│  Étudiants (Participant/DossierEtudiant), Enseignants, Salles & GPS     │
└────────────────────────────────────┬────────────────────────────────────┘
                                     │ Import JSON officiel / Sync API REST
                                     ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                         SYGET-INJS LMD (Autonome)                       │
│                                                                         │
│  ┌───────────────────────────────────────────────────────────────────┐  │
│  │ 1. COMPOSANT NOUVEAU : `apps.injs_lmd` (INJS DATA ADAPTER & SYNC) │  │
│  │  • Référentiels LMD locaux (AnneeAcademique, Filiere, Niveau,     │  │
│  │    Semestre, UE, ECUE) alimentables hors-ligne ou par API         │  │
│  │  • Table générique `ExternalEntityMapping` (SYGET ↔ INJS ↔ QR)    │  │
│  │  • `SeancePublicationRegistry` (UUID permanent, statut, version,  │  │
│  │    verrouillage si séance déjà pointée/en cours/clôturée)         │  │
│  │  • `SyncOutboxEvent` & `SyncDeliveryLog` (idempotence, retries)   │  │
│  └───────────────────────────────┬───────────────────────────────────┘  │
│                                  │ Ponts non-intrusifs (OneToOne / FK)  │
│  ┌───────────────────────────────▼───────────────────────────────────┐  │
│  │ 2. CŒUR OPÉRATIONNEL SYGET PRÉSERVÉ À 100 %                       │  │
│  │  • Menus : Accueil | Formations | Auditeurs | Formateurs |        │  │
│  │            Paramétrage | Simulation | Administration              │  │
│  │  • Calendriers SYGET maîtres : FormationPeriode, RythmeMensuel,   │  │
│  │    ConfigGroupe, JourCours, JourFerie, PeriodeDisponibiliteSite   │  │
│  │  • Orchestrateur EDT, Scoring Salles, Détection Conflits, Exports │  │
│  └───────────────────────────────────────────────────────────────────┘  │
└────────────────────────────────────┬────────────────────────────────────┘
                                     │ API REST / Outbox Events / Webhooks
                                     │ (Séances PUBLIEES / MODIFIEES / ANNULEES)
                                     ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                     MODULE PRÉSENCES QR & GÉOLOCALISATION               │
│  Réception idempotente par `seance_uuid` • Résolution exacte du groupe  │
│  ou sous-groupe attendu • Scan QR dynamique • Heartbeat GPS •           │
│  Badgeage manuel à motif • Clôture auto • Retour d'état « déjà pointée »│
└─────────────────────────────────────────────────────────────────────────┘
```

---

## 2. Gouvernance de la Source de Vérité (Section 11.3 — Matrice Validée)

| Domaine de données | Source de vérité en mode connecté | Fonctionnement en mode autonome SYGET | Règle de protection |
|---|---|---|---|
| **Année académique, Filières (`F01`–`F08`), Parcours, Niveaux (`L1`–`M2`), Semestres (`S1`–`S10`)** | **INJS-LMD** | Chargé depuis le référentiel officiel INJS (`referentiel_offre_formation.json`) ou saisi dans SYGET | Mapping par code stable + `injs_id`, jamais d'écrasement silencieux. |
| **Maquettes, UE (323), ECUE (397)** | **INJS-LMD** | Importable dans SYGET via `INJSAdapter` ; sélectionnable lors de la composition d'une Formation | Respect strict des absences officielles (MS S8, F05–F08) : aucune UE inventée. |
| **Étudiants (`Auditeurs`) & Inscriptions** | **INJS-LMD** | Import Excel SYGET existant **conservé** + synchronisation API INJS-LMD | Liaison par `matricule` normalisé + `injs_participant_id` + `dossier_uuid`. |
| **Enseignants (`Formateurs`)** | **INJS-LMD** | Import Excel SYGET existant **conservé** + synchronisation API INJS-LMD | Liaison par `Formateur.numero` ↔ `numerobadge` + `injs_formateur_id`. |
| **Sites, Bâtiments, Salles & Tolérances GPS** | **Partagé** (Patrimoine INJS-LMD ↔ Paramétrage SYGET) | Géré dans `Paramétrage` SYGET avec coordonnées GPS optionnelles | Veto capacité et scoring salles pilotés exclusivement par SYGET. |
| **Calendriers opérationnels, Périodes, Rythmes mensuels, Horaires & Jours ouvrés** | **SYGET-INJS (Maître exclusif)** | Natif SYGET (`FormationPeriode`, `ConfigGroupe`, `JourCours`, `JourFerie`) | **Règle Section 8 :** jamais écrasé par un calendrier théorique externe. |
| **Simulations capacitaires** | **SYGET-INJS (Maître exclusif)** | Natif SYGET (`ScenarioSimulation`, calcul pur isolé) | **Isolation stricte :** aucune simulation n'est jamais transmise à Présences QR. |
| **Planification EDT, Arbitrage des conflits & Publication des séances** | **SYGET-INJS (Maître exclusif)** | Natif SYGET + workflow de publication `SeancePublicationRegistry` | Présences QR ne crée ni ne modifie jamais l'horaire d'une séance de son propre chef. |
| **Pointages QR, Heartbeats, Retards, Absences, Émargements manuels & Clôtures** | **Présences QR (Maître exclusif)** | Notifié à SYGET via flag d'état (`has_attendance` / `locked_by_attendance`) | **Protection absolue :** SYGET s'interdit de supprimer ou d'écraser une séance déjà pointée, en cours ou clôturée. |

---

## 3. Spécification du Modèle de Mapping et d'Identifiants Stables (Sections 10 & 16)

Plutôt que de disperser 10 tables disparates ou d'alourdir les modèles historiques de SYGET, l'architecture combine :
1. **Une table centrale générique auditée `ExternalEntityMapping`** :
   - `entity_type` : `ANNEE_ACADEMIQUE`, `FILIERE`, `PARCOURS`, `FORMATION`, `NIVEAU`, `SEMESTRE`, `UE`, `ECUE`, `MODULE`, `GROUPE`, `AUDITEUR`, `FORMATEUR`, `SITE`, `SALLE`, `VAGUE` ;
   - `syget_id` (entier indexé) ;
   - `injs_id` (identifiant entier/chaîne dans `INJS-LMD`) ;
   - `external_uuid` (UUID éventuel, ex. `DossierEtudiant.uuid`) ;
   - `code_metier` (ex. `F01`, `EM|Semestre 1|Sciences de la vie et de la santé`, `INJS-2026-EM-001`) ;
   - `source_system` (`INJS_LMD`, `OFFICIAL_XLSX`, `SYGET_LOCAL`, `PRESENCES_QR`) ;
   - `synced_at`, `metadata` (JSON), `checksum` ;
   - Contraintes d'unicité : `UniqueConstraint(entity_type, syget_id, source_system)` et `UniqueConstraint(entity_type, source_system, injs_id)`.
2. **Des extensions métier typées légères dans `apps.injs_lmd`** reliées en `OneToOne` / `ForeignKey` optionnelles (`null=True, blank=True`) vers `Formation`, `FormationPeriode`, `FormationModule`, `Groupe`, `Auditeur`, `Formateur` et `Seance`, garantissant **zéro rupture** sur les 336 tests existants de SYGET.

---

## 4. Spécification Technique de la Synchronisation SYGET ↔ Présences QR (Section 12)

### 4.1 Identité permanente et Cycle de vie d'une Séance (`SeanceRegistre` SYGET)
Aligné à 100 % sur le contrat `edts/models_interop.py` de `backend-injs2026` :
- `seance_uuid` : `UUIDv4` immuable généré dès la création.
- `cle_logique` : empreinte déterministe `(formation_id, groupe_id, module_id, type_seance, rang_occurrence)` permettant, lors d'une régénération d'un emploi du temps `BROUILLON` ou `PUBLIEE` non pointé, de **réattacher le même `seance_uuid`** à la séance régénérée au lieu d'en créer un nouveau !
- `statut` : `BROUILLON` → `PUBLIEE` → (`MODIFIEE` | `ANNULEE` | `CLOTUREE`), plus `DEPUBLIEE` (retrait avant tout pointage).
- `version` : entier monotone (`1, 2, 3…`), incrémenté à chaque changement significatif sur une séance publiée.
- `etat_pointage_externe` : `AUCUN` | `OUVERTE_EN_COURS` | `DEJA_POINTEE` | `CLOTUREE`.

### 4.2 Règles de protection des séances pointées / proches / en cours / clôturées
- **Séance `CLOTUREE` ou `DEJA_POINTEE` :** verrouillage strict dans SYGET (interdiction de supprimer, de changer la date/heure ou de retirer le groupe ; seule une reprogrammation liée par `seance_origine_uuid` est possible si un rattrapage est requis).
- **Séance `OUVERTE_EN_COURS` (fenêtre `[debut - 10 min, fin + 15 min]`) :** blocage de toute modification destructive ; alerte explicite à l'opérateur.
- **Séance déjà `PUBLIEE` mais non pointée (`AUCUN`) :**
  - Modification d'horaire, de salle, d'enseignant ou de groupe → incrémente `version`, passe à `MODIFIEE`, émet `SEANCE_MODIFIEE`.
  - Suppression demandée dans l'UI → convertie en `ANNULEE` (avec motif obligatoire), émet `SEANCE_ANNULEE` (jamais de suppression silencieuse laissant un QR actif).

### 4.3 Payload contractuel JSON d'une séance synchronisée
```json
{
  "idempotency_key": "syget-seance-9f1c2e4a-...-v3",
  "event_type": "SEANCE_PUBLIEE",
  "source": "SYGET-INJS",
  "seance_uuid": "9f1c2e4a-7b21-4d8a-9e12-44a81f0012ab",
  "seance_syget_id": 104,
  "version": 3,
  "statut": "PUBLIEE",
  "contexte_academique": {
    "annee_academique": {"syget_id": 1, "injs_id": 2, "libelle": "2026-2027"},
    "filiere": {"code": "F01", "sigle": "EM", "libelle": "Éducation et Motricité"},
    "parcours": {"injs_id": 1, "code": "EM-L", "intitule": "Licence STAPS EM"},
    "formation": {"syget_id": 1, "injs_ref_formation_id": 1, "intitule": "Licence 1 EM — 2026-2027", "vague": "VAG-2026-01"},
    "niveau": {"code": "L1", "injs_id": 1},
    "semestre": {"numero": 1, "libelle": "Semestre 1", "injs_id": 1, "periode_syget_id": 1},
    "ue": {"injs_id": 12, "code": "UE-EM-S1-01", "intitule": "Sciences de la vie et de la santé", "credits": 6},
    "ecue": {"injs_id": 25, "code": "ECUE-EM-S1-01A", "intitule": "Anatomie fonctionnelle du corps humain"},
    "module": {"syget_id": 4, "injs_ref_module_id": 18, "titre": "Anatomie fonctionnelle du corps humain"}
  },
  "programmation": {
    "date": "2026-11-26",
    "heure_debut": "08:00",
    "heure_fin": "12:00",
    "duree_minutes": 240,
    "type_seance": "CM"
  },
  "enseignant": {
    "syget_formateur_id": 2,
    "numero_badge": "FORM-INJS-002",
    "injs_formateur_id": 14,
    "nom": "KOUASSI",
    "prenom": "Jean-Claude",
    "email": "jc.kouassi@injs.ci"
  },
  "groupes": [
    {
      "syget_groupe_id": 1,
      "injs_groupe_id": 7,
      "nom": "L1-EM-G1",
      "type_groupe": "TD",
      "groupe_parent_id": null
    }
  ],
  "salle": {
    "syget_salle_id": 3,
    "injs_salle_id": 11,
    "site_nom": "Campus INJS Marcory",
    "batiment_nom": "Bâtiment A",
    "salle_nom": "SALLE B201",
    "type_lieu": "COURS",
    "geolocalisation": {"latitude": 5.30214, "longitude": -3.98241, "rayon_tolerance_m": 150}
  },
  "attendus_summary": {
    "effectif_attendu": 25,
    "attendus_endpoint": "/api/interop/seances/9f1c2e4a-7b21-4d8a-9e12-44a81f0012ab/etudiants-attendus/"
  },
  "annulation": {"annulee": false, "motif": "", "seance_origine_uuid": null}
}
```

### 4.4 Mécanisme de transport double (Pull Outbox + Push Webhook idempotent)
1. **Mode Pull (zéro couplage réseau obligatoire — identique à `edts/api_interop.py`) :**
   - `GET /api/interop/evenements/?apres=<last_event_id>&non_consommes=1`
   - `POST /api/interop/evenements/<id>/acquitter/`
   - `GET /api/interop/seances/` & `GET /api/interop/seances/<uuid>/`
   - `GET /api/interop/seances/<uuid>/etudiants-attendus/` (résout strictement les membres actifs du/des groupes ou sous-groupes de la séance, jamais toute la formation si un seul sous-groupe est concerné !)
   - `POST /api/interop/seances/<uuid>/notifier-pointage/` (callback permettant à Présences QR de signaler à SYGET qu'une séance est `OUVERTE_EN_COURS`, `DEJA_POINTEE` ou `CLOTUREE`).
2. **Mode Push (Webhook HTTP signé HMAC avec Outbox & Retries) :**
   - Commande / service `synchroniser_vers_presences_qr` qui pousse les événements `EN_ATTENTE` ou `EN_ECHEC` vers l'URL configurée (`PRESENCES_QR_WEBHOOK_URL`), avec clé d'idempotence `X-Idempotency-Key`, journalisation dans `SyncDeliveryLog` (statut, code HTTP, erreur, compteur de tentatives, prochaine relance) et reprise automatique après panne.
