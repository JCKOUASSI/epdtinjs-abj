# Stratégie cible de source de vérité (SYGET-INJS LMD)

> **Décision communiquée :** SYGET remplace GET INJS APP comme référence des emplois du temps, tandis que Présences QR conserve la gestion des présences dans INJS-LMD. Les autres lignes ci-dessous, notamment les maîtres des identités, inscriptions et membres de groupes, restent des propositions à valider. Ce tableau ne prouve pas qu'une synchronisation automatique ou une source de vérité opérationnelle est déjà établie : contrats, droits, données réelles et services déployés doivent être vérifiés. Voir [ADR-005](DECISIONS_ARCHITECTURALES.md#adr-005--syget-maître-des-emplois-du-temps-présences-qr-conservé-dans-injs-lmd).

## Règles de gouvernance proposées pour les données inter-systèmes

| Entité / Donnée | Système Maître (Source de vérité) | Système(s) Consommateur(s) | Mode de mise à jour autorisé |
|---|---|---|---|
| **Année académique, Écoles, Mentions, Filières (`F01`–`F08`), Parcours** | `INJS-LMD` (ou classeur officiel INJS en mode autonome) | `SYGET-INJS`, `Présences QR` | Import contrôlé / Sync entrante idempotente via `INJSAdapter` |
| **Niveaux (`L1`–`M2`) & Semestres (`S1`–`S10`)** | `INJS-LMD` | `SYGET-INJS`, `Présences QR` | Mapping stable sur `Formation` et `FormationPeriode` |
| **Maquettes, Familles de modules (12), UE (323), ECUE (397)** | `INJS-LMD` | `SYGET-INJS` | Import versionné en lecture vers le catalogue `Module` / `FormationModule` |
| **Dossiers Étudiants (`Auditeurs`) & Inscriptions** | `INJS-LMD` (`Participant` / `DossierEtudiant`) | `SYGET-INJS`, `Présences QR` | Sync API ou Import Excel SYGET avec mapping `matricule` + `external_id` |
| **Enseignants (`Formateurs`) & Grades enseignants** | `INJS-LMD` (`formations.Formateur`) | `SYGET-INJS`, `Présences QR` | Sync API ou Import Excel SYGET avec mapping `numero` ↔ `numerobadge` |
| **Calendriers opérationnels, Périodes, Rythmes mensuels, Jours ouvrés, Jours fériés, Horaires** | **`SYGET-INJS`** | `INJS-LMD`, `Présences QR` | Édition exclusivement dans `SYGET-INJS` (Règle institutionnelle §8) |
| **Paramètres de planification & Poids de scoring salles** | **`SYGET-INJS`** | Interne `SYGET-INJS` | Écrans `Paramétrage` global et par formation |
| **Scénarios de Simulation capacitaire** | **`SYGET-INJS`** | Interne `SYGET-INJS` | Isolés en base SYGET — jamais publiés vers l'extérieur |
| **Emplois du temps, Affectation salles/créneaux, Séances publiées/modifiées/annulées** | **`SYGET-INJS`** | `Présences QR`, `INJS-LMD` | Génération/édition dans SYGET + Publication tracée par `seance_uuid` |
| **Pointages QR, Géolocalisation, Heartbeats, Émargements manuels, Retards, Absences, Clôtures** | **`Présences QR`** | `INJS-LMD` (Notes/Jurys/Finance), `SYGET-INJS` (Verrouillage séance) | Notification d'état vers SYGET pour interdire toute altération post-pointage |
