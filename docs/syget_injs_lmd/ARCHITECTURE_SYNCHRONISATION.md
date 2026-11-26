# ARCHITECTURE DE SYNCHRONISATION SYGET ↔ PRÉSENCES QR & INJS-LMD

Ce document détaille les protocoles, machines à états, règles d'idempotence et de protection des pointages définis dans `ARCHITECTURE_SYGET_INJS.md` (§4).

## 1. Machine à États d'une Séance dans SYGET-INJS LMD

```text
   [Création / Génération auto]
                │
                ▼
          ┌───────────┐
          │ BROUILLON │ ◄── (Dépublication autorisée UNIQUEMENT si 0 pointage)
          └─────┬─────┘
                │ Action explicite « Publier le planning » (ADMIN_EDT / DIRECTION_EDT)
                ▼
          ┌───────────┐  ──► Émet événement Outbox : SEANCE_PUBLIEE (v1)
          │  PUBLIEE  │
          └──┬──┬──┬──┘
             │  │  │
   Modif.    │  │  │ Annulation avec motif (si non pointée)
  (horaire,  │  │  └──────────────────────────► ┌──────────┐
   salle,    │  │                               │ ANNULEE  │ ──► SEANCE_ANNULEE (v+1)
   formateur,│  │                               └────┬─────┘
   groupe)   │  │                                    │ Reprogrammation optionnelle
             ▼  │                                    ▼
       ┌────────┴─┐                             ┌──────────┐
       │ MODIFIEE │ ──► SEANCE_MODIFIEE (v+1)   │ Nouvelle │ (liée par seance_origine_uuid)
       └─────┬────┘                             │  Séance  │ ──► SEANCE_REPROGRAMMEE
             │                                  └──────────┘
             │ Retour Présences QR (1er scan / émargement / fin de séance)
             ▼
    ┌─────────────────┐
    │ DEJA_POINTEE /  │  🔒 VERROUILLÉE DANS SYGET :
    │    CLOTUREE     │  Aucune suppression, aucun écrasement lors d'une régénération,
    └─────────────────┘  aucune modification d'horaire/groupe destructive.
```

## 2. Règles strictes de résolution des Étudiants / Auditeurs attendus

Pour toute séance `S` :
1. Si `S` cible un **sous-groupe** (`TD` ou `TP`, ex. `L1-EM-G1-TD1`) → seuls les auditeurs membres de `GroupeAuditeur(groupe=S.groupe)` sont retournés.
2. Si `S` cible plusieurs **groupes mutualisés** (ex. Cours Magistral commun `L1-EM-G1` + `L1-EM-G2`) → union dédoublonnée par `auditeur_id` / `matricule` des membres de chaque groupe associé.
3. Un auditeur retiré d'un groupe ou désinscrit de la formation/module n'apparaît plus dans les séances futures non clôturées, tandis que `SeanceInstantaneAttendus` fige la photographie historique à l'ouverture/clôture de la séance pointée.

## 3. Idempotence, Pannes et Reprise

- Chaque événement `SyncOutboxEvent` porte :
  - `event_uuid` (clé d'idempotence unique) ;
  - `seance_uuid` (identité stable de la séance) ;
  - `seance_version` (numéro de version monotone : le récepteur ignore toute version `<=` à la dernière version déjà appliquée) ;
  - `statut_envoi` : `PENDING`, `DELIVERED`, `FAILED`, `SKIPPED_SUPERSEDED` ;
  - `attempts`, `last_error`, `next_retry_at`, `delivered_at`.
- En cas d'indisponibilité réseau de Présences QR, aucune action métier dans SYGET ne plante : l'événement reste `FAILED` / `PENDING` dans l'Outbox et la commande/tâche de reprise rejoue dans l'ordre exact des `id` dès le retour du service.
