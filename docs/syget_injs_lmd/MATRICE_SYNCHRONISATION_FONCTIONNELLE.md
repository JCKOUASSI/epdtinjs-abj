# Matrice de synchronisation fonctionnelle SYGET ↔ INJS-LMD

> **Ce que « synchrone avec l'ensemble des fonctionnalités INJS-LMD » veut dire ici, et ce
> que ce document ne prétend pas.** Aucun échange n'a été observé avec un service INJS-LMD
> réel. Ce qui suit distingue, fonction par fonction, ce que SYGET **porte et expose
> aujourd'hui**, ce qu'il **ne porte pas**, et **qui doit trancher**. Les états sont ceux du
> code de cette branche, pas ceux des instances déployées.

## 1. Le contrat réellement exposé (état du code)

| Surface | Route | Sens | Nature |
|---|---|---|---|
| Résumé des référentiels | `/api/interop/referentiel-injs/` | SYGET → INJS | lecture (compteurs, codes) |
| Liste des séances | `/api/interop/seances/` | SYGET → INJS | lecture paginée (500 max par appel) |
| Détail d'une séance | `/api/interop/seances/<uuid>/` | SYGET → INJS | lecture par UUID stable |
| Étudiants attendus | `/api/interop/seances/<uuid>/etudiants-attendus/` | SYGET → INJS | lecture |
| Événements | `/api/interop/evenements/` | SYGET → INJS | lecture (pull) |
| Acquittement d'événement | `/api/interop/evenements/<id>/acquitter/` | SYGET → INJS | écriture |
| Notification de pointage | `/api/interop/seances/<uuid>/notifier-pointage/` | INJS → SYGET | écriture (callback) |
| Livraison Outbox | `/api/interop/outbox/livrer/` | SYGET → destination | écriture (push HMAC) |
| Publication / dépublication | `/api/interop/seances/...`, `/api/interop/groupes/<id>/publier/` | interne | écriture |

**Événements émis** : `SEANCE_PUBLIEE`, `SEANCE_MODIFIEE`, `SEANCE_DEPUBLIEE`, `SEANCE_ANNULEE`,
`SEANCE_REPROGRAMMEE`, `SEANCE_CLOTUREE` (+ `SNAPSHOT` en lecture). Clé d'idempotence :
`syget:{seance_uuid}:v{version}:{event_type}` — le type fait partie de la clé, donc deux types
pour le même UUID/version ne se recouvrent pas.

**Charge utile (champs réels, non exhaustifs)** : `seance_uuid`, `version`, `statut`,
`etat_pointage`, `contexte_academique` (année, filière, parcours, formation, niveau, semestre,
UE, ECUE, module), `programmation` (date, heures, durée, type), `enseignant` (id SYGET, badge,
id INJS, nom), `groupes[]` (id SYGET, id INJS, nom, type TD/TP, parent), `salle` (site,
bâtiment, nom, type de lieu, géolocalisation), `attendus` (effectif, endpoint, liste),
`annulation` (motif, UUID d'origine).

**Mesure de coût** (locale, SQLite, base neuve, `tests/seances/test_performance_planification.py`) :
prévisualisation 28 requêtes pour 4 semaines et 39 pour 12 ; génération 82 requêtes pour 2
séances et 197 pour 12 — soit un coût **linéaire par séance** (≈ 16 requêtes), sans explosion
par date. Aucune mesure de charge réelle n'existe : ni volumétrie INJS, ni concurrence.

## 2. Matrice fonctionnelle

| Fonction INJS-LMD | Ce que SYGET porte | Sens | État | Preuve locale | Ce qui manque | Décideur |
|---|---|---|---|---|---|---|
| Référentiels académiques (années, filières, parcours, niveaux, semestres, UE/ECUE, maquettes) | `apps.injs_lmd.models` + import officiel idempotent, `ExternalEntityMapping` | INJS → SYGET (par fichiers officiels) | **Import local, pas de flux réseau** | `tests/injs_lmd/test_compteurs_officiels*` | Collecte automatique, contrat de version de maquette | INJS |
| Formations, périodes, calendriers | `Formation`, `FormationPeriode`, rythme, jours actifs | interne | **Local, seul maître** (ADR-002) | suites `tests/formations`, `tests/seances` | — | — |
| Inscriptions / dossiers étudiants | `Auditeur`, `AuditeurProfilLMD`, `GroupeAuditeur` | INJS → SYGET (non tranché) | **Partiel** : pas de filtre d'inscription ni de date d'effet dans les attendus (R-04) | `test_vecteurs_contrat_synthetiques` (caractérise la limite) | Maître des données, règles d'effectivité, désinscription | INJS + métier |
| Groupes et sous-groupes TD/TP | `Groupe`, `GroupeProfilLMD` (TD/TP + parent), séances mutualisées | SYGET → INJS | **Exposé** (`groupes[]`, `est_mutualisee`) | `tests/seances/test_planning_*` | Règle de composition des sous-groupes | métier |
| Enseignants | `Formateur`, `FormateurProfilLMD`, indisponibilités, charge | SYGET → INJS (identité, badge) | **Exposé** ; indisponibilités appliquées au moteur et désormais testées | `tests/seances/test_scenarios_injs_lmd.py` | Identités > 30/64 caractères refusées sans arbitrage | INJS |
| Salles et lieux | `Salle`, `SalleProfilINJS` (type, géofence), rotation multi-salles | SYGET → INJS | **Exposé** | `tests/seances/test_planning_service.py` | Contrat distant des lieux | INJS |
| Emploi du temps (séances, horaires, salles, enseignants) | Orchestrateur, répartition C2, registre `seance_uuid` | SYGET → INJS | **Exposé, contrat non accepté** | 19 scénarios + vecteurs | Version de contrat acceptée par les deux parties | INJS + architecture |
| Publication / dépublication / annulation / reprogrammation | Machines d'état, Outbox, quarantaine | SYGET → INJS | **Local, récepteur absent** | `tests/injs_lmd/test_sync_presences_19_scenarios.py` | Récepteur réel (C3), reprise (C4) | INJS |
| Pointage QR (ouverture, pointage, clôture) | Callback `notifier-pointage`, états conservés, instantané des attendus | INJS → SYGET | **Local, gardes d'identités non attestées** | `test_callbacks_presences_fiables` | Attestation `Participant`, contrat de callback | INJS |
| **Absences et retards individuels** | rien | — | **Absent** | — | Modèle, sens du flux, règles de rattrapage | INJS + métier |
| **Notes et évaluations** | rien | — | **Hors périmètre SYGET** | — | Décision explicite de ne pas les porter | direction |
| Notifications aux étudiants | rien | — | **Absent** | — | Canal, contenu, responsabilité | INJS |
| Supervision, reprise après panne, rejeu | Outbox, relance, examen borné, quarantaine | interne | **Prototype, R-10 bloquant** | `PROPOSITION_REPRISE_OUTBOX.md`, `SPECIFICATION_REPRISE_OUTBOX_V1.md` | Protocole approuvé, worker planifié | architecture + exploitation |

## 3. Les cinq écarts qui empêchent la synchronisation complète

1. **Le contrat n'est pas accepté.** SYGET expose `etudiants_attendus` et un objet `enseignant` ;
   les API INJS inspectées parlent `etudiants` et, ailleurs, une chaîne `enseignant`. Rien ne
   prouve qu'il s'agit des deux extrémités d'un même échange.
2. **Le maître des données n'est pas tranché.** Qui décide d'une inscription, d'un changement de
   groupe, d'une désinscription en cours de semestre ? Tant que ce n'est pas écrit, SYGET résout
   les attendus depuis `GroupeAuditeur` sans filtre d'effectivité (R-04).
3. **Les identités ne sont pas attestées.** Le chemin QR inspecté exige une attestation des
   identités `Participant` : un effectif importé n'est pas une liste de personnes identifiées.
4. **Les absences ne remontent pas.** SYGET ne reçoit que des états de séance
   (`OUVERTE_EN_COURS`, `DEJA_POINTEE`, `CLOTUREE`), pas les absences par étudiant. Toute
   décision de sanction, de rattrapage ou de statistique d'assiduité reste hors SYGET.
5. **Le transport n'a pas de garantie de bout en bout.** Push HMAC, relance et quarantaine
   existent localement ; l'ordre, l'unicité et la reprise ne sont pas garantis chez le
   destinataire (R-05, R-10).

## 4. Ce qui est déjà vrai, et testé localement

- Un UUID de séance stable survit à une régénération, avec version et réconciliation non
  destructive ; les séances pointées ou clôturées sont sanctuarisées.
- Chaque transition produit un événement signé, avec clé d'idempotence qui inclut le type.
- Les attendus d'une séance clôturée sont figés sur l'événement de clôture.
- Les cas contradictoires produisent `409` et une quarantaine, sans écraser les traces.
- Un conflit de périmètre refuse la lecture entière plutôt que d'exposer une photo partielle.
- Ces garanties sont **locales** : elles décrivent SYGET, pas le comportement d'INJS-LMD.

## 5. Réponse à « synchrone avec l'ensemble des fonctionnalités »

Trois niveaux, à ne pas confondre :

| Niveau | Ce que cela suppose | Faisable sans INJS ? |
|---|---|---|
| **Synchronisé sur l'emploi du temps** | contrat accepté + récepteur + reprise = C3, C4 | Non |
| **Synchronisé sur la vie académique** (inscriptions, groupes, enseignants, salles) | maître des données tranché + collecte réelle | Partiellement (imports locaux) |
| **Synchronisé sur la pédagogie** (absences, notes, notifications) | décision de périmètre + nouveaux flux | Non, et hors périmètre actuel de SYGET |

Le niveau atteignable aujourd'hui est le premier **dans sa moitié SYGET** : SYGET sait produire,
versionner, signer et tracer ; il ne sait pas encore livrer à un récepteur qui n'existe pas.

## 6. Ce qu'il faut décider pour aller plus loin

1. Un contrat de séances versionné, accepté par écrit (noms de champs inclus).
2. Le maître des inscriptions et des groupes, avec les dates d'effectivité.
3. L'attestation des identités `Participant` côté INJS.
4. Le périmètre exact : absences (O/N), notes (O/N), notifications (O/N).
5. Le protocole de reprise Outbox approuvé (spécification v1 ou variante).
6. Une convention de fuseau unique (`Europe/Paris` vs `Africa/Abidjan`).
7. Une cible de test isolée et une volumétrie de référence pour mesurer la charge.

Voir aussi : [Quand SYGET sera-t-il raccordé à INJS-LMD ?](PLAN_INTEGRATION_SYGET_INJS_LMD.md),
[État de vérification de l'interopérabilité](ETAT_INTEROP_VERIFICATION.md),
[Contrat de raccordement des séances](CONTRAT_RACCORDEMENT_SEANCES_INJS.md).
