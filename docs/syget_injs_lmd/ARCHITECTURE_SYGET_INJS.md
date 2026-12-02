# ARCHITECTURE CIBLE — SYGET-INJS LMD, ADAPTATEUR INJS & SYNCHRONISATION PRÉSENCES QR (PHASE 5)

**Projet :** SYGET-INJS LMD  
**Principe fondamental :** ne pas fusionner prématurément les bases, préserver SYGET et ajouter un adaptateur modulaire. SYGET est la référence cible des emplois du temps et Présences QR reste dans INJS-LMD. Le schéma ci-dessous décrit une **architecture cible**, pas une liaison opérationnelle : aucun récepteur SYGET ni E2E QR n'est établi. Les maîtres des identités, inscriptions et appartenances restent à convenir. Voir l'[état vérifié](ETAT_INTEROP_VERIFICATION.md), le [contrat observé](CONTRAT_RACCORDEMENT_SEANCES_INJS.md) et l'[architecture de synchronisation](ARCHITECTURE_SYNCHRONISATION.md).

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
│  │  • `SyncOutboxEvent` (événements et état local de livraison)      │  │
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

## 2. Gouvernance proposée des sources de vérité

Hormis la décision communiquée sur la planification SYGET et la conservation de Présences QR, les sources et les échanges ci-dessous restent **à valider** ; ils ne prouvent pas que des synchronisations existent.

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
| **Pointages QR, Heartbeats, Retards, Absences, Émargements manuels & Clôtures** | **Présences QR** | Callback SYGET local prévu avec `etat_pointage` et `nb_pointages` ; émetteur INJS non établi | Le verrou local dépend d'un retour effectivement reçu ; concurrence et corrections restent à tester. |

---

## 3. Spécification du Modèle de Mapping et d'Identifiants Stables (Sections 10 & 16)

Plutôt que de disperser 10 tables disparates ou d'alourdir les modèles historiques de SYGET, l'architecture combine :
1. **Une table centrale générique auditée `ExternalEntityMapping`** :
   - `entity_type` : `ANNEE_ACADEMIQUE`, `FILIERE`, `PARCOURS`, `FORMATION`, `NIVEAU`, `SEMESTRE`, `UE`, `ECUE`, `MODULE`, `GROUPE`, `AUDITEUR`, `FORMATEUR`, `SITE`, `SALLE`, `VAGUE` ;
   - `syget_id` (entier indexé) ;
   - `external_id` (chaîne), `external_uuid` (UUID éventuel) et `code_metier` ;
   - `source_system` (`INJS_LMD`, `REFERENTIEL_OFFICIEL_INJS`, `PRESENCES_QR`) ;
   - `synced_at` et `metadata` (JSON) ;
   - Contraintes d'unicité : `(entity_type, source_system, syget_id)` et `(entity_type, source_system, external_id)`.
2. **Des extensions métier typées légères dans `apps.injs_lmd`** reliées en `OneToOne` / `ForeignKey` optionnelles (`null=True, blank=True`) vers `Formation`, `FormationPeriode`, `FormationModule`, `Groupe`, `Auditeur`, `Formateur` et `Seance`, garantissant **zéro rupture** sur les 336 tests existants de SYGET.

---

## 4. Spécification Technique de la Synchronisation SYGET ↔ Présences QR (Section 12)

### 4.1 Identité et cycle de vie locaux (`SeancePublicationRegistry` SYGET)
Le registre SYGET et `edts.SeanceRegistre` INJS sont distincts ; leur correspondance et leur contrat restent à établir.
- `seance_uuid` : UUID du registre SYGET, stable pendant son cycle de vie local.
- `cle_logique` : clé construite à partir de `(formation_id, groupe_id, module_id, rang_occurrence)` pour réconcilier des séances lors d'une régénération ; ce n'est pas l'identité numérique de l'affectation INJS.
- `statut` : `BROUILLON` → `PUBLIEE` → (`MODIFIEE` | `ANNULEE` | `CLOTUREE`), plus `DEPUBLIEE` (retrait avant tout pointage).
- `version` : entier monotone (`1, 2, 3…`), incrémenté à chaque changement significatif sur une séance publiée.
- `etat_pointage` : `AUCUN` | `OUVERTE_EN_COURS` | `DEJA_POINTEE` | `CLOTUREE`.

### 4.2 Règles de protection des séances pointées / proches / en cours / clôturées
- **État `CLOTUREE` ou `DEJA_POINTEE` reçu :** les services locaux refusent les modifications destructives et la suppression. Le service de reprogrammation chaînée existant exige une origine annulée ; un éventuel rattrapage après clôture demande un parcours métier distinct à définir.
- **État externe `OUVERTE_EN_COURS` reçu :** blocage des modifications. Pour une séance publiée, le service local bloque aussi pendant son créneau et demande une confirmation dans les 10 minutes précédant son début ; il ne faut pas en déduire une fenêtre automatique jusqu'à `fin + 15 min`.
- **Séance déjà `PUBLIEE` mais non pointée (`AUCUN`) :**
  - Modification d'horaire, de salle, d'enseignant ou de groupe → incrémente `version`, passe à `MODIFIEE`, émet `SEANCE_MODIFIEE`.
  - Suppression demandée dans l'UI → convertie en `ANNULEE` (avec motif obligatoire), émet `SEANCE_ANNULEE` (jamais de suppression silencieuse laissant un QR actif).

### 4.3 Payload réellement produit

Les [vecteurs JSON synthétiques exacts](vecteurs_synthetiques/) et leurs signatures sont comparés aux octets émis par SYGET. Leurs champs, leurs limites et les vérifications proposées sont décrits dans le [contrat de raccordement](CONTRAT_RACCORDEMENT_SEANCES_INJS.md). Un exemple ancien de conception ne doit pas être traité comme le schéma réellement reçu par INJS.

### 4.4 Pull et push : capacités locales, sans garantie de bout en bout

- SYGET expose les routes `/api/interop/evenements/`, `/api/interop/evenements/<id>/acquitter/`, `/api/interop/seances/`, `/api/interop/seances/<uuid>/`, `/api/interop/seances/<uuid>/etudiants-attendus/` et le callback `notifier-pointage/`, sous authentification interop. Leur présence ne démontre pas qu'INJS les consomme. Les attendus viennent des lignes de groupe SYGET ; il n'y a pas de filtre d'inscription active ou de date d'effet.
- Le service `livrer_evenements_outbox_vers_presences_qr` pousse les événements `PENDING` / `FAILED` vers l'URL configurée, signe les octets du corps et renseigne les champs de livraison de `SyncOutboxEvent`. Il n'existe pas ici de modèle `SyncDeliveryLog` ni de planificateur de relance dédié. Sélection par ID ne signifie pas ordre effectif, et `2xx` ne signifie pas traitement métier.
- L'acquittement pull et le push partagent le statut `DELIVERED`, avec un seul drapeau global de consommation pull. Les limites de concurrence et de reprise sont détaillées dans [Architecture de synchronisation](ARCHITECTURE_SYNCHRONISATION.md). Ne pas activer simultanément plusieurs consommateurs sans politique convenue.
