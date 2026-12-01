# Sommes-nous prêts à implanter SYGET chez INJS-LMD ? — état au 25/11/2026

> **Réponse courte.** SYGET est **prêt pour une revue indépendante et pour un pilote encadré sur
> données fictives**. Il **n'est pas prêt pour une mise en service réelle chez INJS-LMD**, et
> aucun calendrier ne peut être engagé. La différence n'est pas une nuance de politesse : les
> sept conditions C1–C7 du [dossier de mise en service](DOSSIER_MISE_EN_SERVICE.md) ne sont pas
> levées, et quatre d'entre elles dépendent d'INJS, pas de SYGET.

## 1. Ce qui est effectivement prêt (et vérifiable)

| Domaine | État | Preuve locale |
|---|---|---|
| Référentiel académique | 8 filières, 5 niveaux, 10 semestres, 20 maquettes, 323 UE, 397 ECUE, 1 170 ECTS, 34 offres hors-LMD importés de façon **idempotente** | compteurs officiels vérifiés par test, import rejouable |
| Qualification LMD des formations | Profils non destructifs (Formation, Auditeur, Formateur), sous-groupes TD/TP, calendriers SYGET préservés | suites `tests/injs_lmd` + écrans couverts |
| Planification | Répartition temporelle paramétrable (décision C2), indisponibilités, jours fériés, plafonds, traçabilité par groupe | 16 tests dédiés + scénarios croisés |
| Registre et API interop | `SeancePublicationRegistry`, attendus figés, conflits `409`, publication/dépublication/notification, OpenAPI 16 chemins | tests de contrat locaux |
| Outbox | Événements signés HMAC, relance, barrière de quarantaine, callbacks idempotents | tests + caractérisation des limites |
| Reprise Outbox v1 | Journal par consommateur, pull **sans curseur**, acquittement générationné, quarantaine, purge bornée, **livrés fermés** (drapeau faux, liste de consommateurs vide) | 29 tests dédiés SQLite + PostgreSQL |
| Sécurité des périmètres | Sessions limitées : `403` sur les opérations globales, `404` sur les lectures étrangères, refus des mutations de formation entière | tests dédiés |
| Migrations | `injs_lmd.0001` → `0010`, toutes additives ; retour arrière répété sur base jetable | répétition PostgreSQL 16 |
| Qualité mesurée | **2 210 tests réussis, 301 ignorés, couverture 89,64 %** (SQLite, données fictives) ; PostgreSQL jetable vert | `VERIFICATIONS_LOCALES_POSTGRESQL.md` |

## 2. Ce qui n'est pas prêt — les verrous réels

| # | Condition | État | Ce qui manque | Qui décide |
|---|---|---|---|---|
| C1 | Libellés et terminologie validés par INJS | En attente | Confirmation écrite des en-têtes d'export (`Niveau`) | INJS |
| C2 | Revue indépendante du code | Non faite | Un relecteur extérieur ; PR #2 toujours en brouillon | responsable projet |
| C3 | Récepteur réel : Présences QR + attestation `Participant` | **Inexistant** | Service récepteur, idempotence, attestation | INJS |
| C4 | Protocole de reprise Outbox | Spécification + B1 + B2 livrés, **non activés** | Cinq réponses (§4) puis activation par consommateur | INJS + SYGET |
| C5 | Procédure d'exploitation | Rédigée, non répétée en conditions réelles | Fenêtre, sauvegarde, inventaire sur une base non jetable | SYGET + exploitation |
| C6 | Environnement isolé | Inconnu | Instances accessibles, réseaux, comptes | INJS |
| C7 | Parcours E2E | Jamais exécuté | Succède nécessairement à C2–C6 | commun |

Trois précisions qui comptent plus que la liste :

1. **Aucun test de bout en bout avec INJS n'a été exécuté.** Tout ce qui est « vert » l'est sur
   des données fictives, dans cet espace.
2. **La reprise Outbox ne lève pas R-10.** Elle garantit la **remise** d'un événement, pas son
   **application unique** : la déduplication reste à la charge du récepteur. L'activer ne
   supprime pas ce risque, elle le déplace vers un endroit où il est au moins visible.
3. **Le mode d'emploi de la fermeture existe aussi.** Désactiver la reprise ramène au pull
   historique, avec son trou d'ordre de commit : c'est un choix à assumer, pas un retour à un
   état sûr.

## 3. Ce que les 48 heures ont produit — et ce qu'elles ne peuvent pas produire

Produit : le socle fonctionnel complet côté SYGET (référentiels, planification, registre, API,
Outbox, reprise v1), les corrections de sécurité des périmètres, la documentation d'arbitrage, la
couverture de tests des modules sensibles (`parametrage/views.py` 96 %, `injs_lmd/views.py` 98 %,
`api_views.py` 93 %, suite complète 89,64 %), et l'API de reprise prête mais fermée.

Non produit, et non productible ici : la revue indépendante, le récepteur INJS, l'attestation
`Participant`, l'environnement isolé et le parcours E2E. Ces cinq éléments ne sont pas des
tâches de développement SYGET : ce sont des décisions, des accès et un service tiers.

## 4. Les cinq réponses qui débloquent l'activation

| # | Question | Devenir dans le code |
|---|---|---|
| 1 | Idempotence sur `event_uid` seul ou `event_uid` + empreinte ? | exposé dans chaque remise ; la déduplication reste distante |
| 2 | Jeton par consommateur ou jeton unique ? | `INTEROP_REPRISE_CONSOMMATEURS` + `jeton_hash` par consommateur |
| 3 | Rétention et volumétrie ? | `INTEROP_REPRISE_RETENTION_JOURS` (défaut 90, purge manuelle) |
| 4 | Push conservé, supprimé, secours ? | push inchangé, séparé du journal de reprise |
| 5 | Qui lève une quarantaine, avec quelle trace ? | aucune levée automatique ; anomalies conservées |

Ces cinq réponses sont désormais des **paramètres**, plus des blocages d'écriture : c'est le
déblocage concret de ce lot.

## 5. Chemin minimal vers un « go »

| Jalon | Contenu | Peut démarrer sans INJS ? |
|---|---|---|
| J1 | Revue indépendante (C2) sur la PR #2 | **oui** |
| J2 | Réponses écrites aux cinq questions + accord de protocole | non |
| J3 | Récepteur QR et attestation `Participant` (C3) | non |
| J4 | Répétition technique sur environnement isolé (C6, C7) | non |
| J5 | Bascule, avec plan de retour arrière signé | non |

Aucune date n'est proposée : elle dépendrait de J2 et J3, c'est-à-dire de tiers.

## 6. Ce que ce bilan refuse d'affirmer

- Que SYGET est « intégré » à INJS-LMD : rien n'est raccordé à un service réel.
- Qu'il est « sécurisé » au sens d'une qualification : les périmètres sont testés localement,
  pas audités.
- Que la reprise Outbox « garantit la synchronisation » : elle garantit la remise, au plus.
- Qu'un délai de mise en service est connu : les conditions C1, C3 et C6 sont hors de portée de
  ce dépôt.
