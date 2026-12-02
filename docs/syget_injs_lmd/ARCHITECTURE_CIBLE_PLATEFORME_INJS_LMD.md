# Architecture cible — une plateforme INJS-LMD, deux modules

> **Statut.** Proposition d'architecture, datée du 25/11/2026, opposable techniquement mais
> **non ratifiée par l'INJS**. Les points marqués *(décision INJS)* ne sont pas tranchés ici :
> ils appartiennent au commanditaire. Tout le reste a été décidé et implémenté côté SYGET.

## 1. Principe directeur

Une seule plateforme, deux modules spécialisés, trois maîtrises de données :

| Donnée | Maître | Les autres |
|---|---|---|
| Référentiels institutionnels (formations, UE/ECUE, auditeurs, grades, vagues) | **INJS-LMD** | lecture, jamais réécriture |
| Planification (groupes, séances, formateurs, salles, exports) | **SYGET** | lecture via contrat |
| Pointages (présence effective, QR badges) | **Présences QR** | lecture via contrat |

Règle de sûreté : **un module ne réécrit jamais une donnée dont il n'est pas maître.** SYGET
produit des séances ; il ne décide pas d'une présence. Présences QR constate des présences ;
il ne décide pas d'un planning.

## 2. Découpage technique

```
Plateforme INJS-LMD (référentiels, authentification, tableau de bord)
├── module SYGET            : planification, exports, publication des séances
│     └── journal de synchronisation (outbox) → contrat HTTP
└── module Présences QR     : pointages, badges
      └── récepteur : consomme le journal de SYGET, acquitte, ou met en quarantaine
```

Le raccord entre modules est un **journal de synchronisation à acquittement explicite**, pas un
appel synchrone : une panne du récepteur n'empêche pas SYGET de fonctionner, et une séance
publiée reste publiable après reprise.

## 3. Contrat entre modules (état réel)

- Transport : HTTP, jeton dédié (`SYGET_INTEROP_API_TOKEN`), jamais de session utilisateur.
- Remise : `GET /api/interop/reprise/evenements/?consommateur=<nom>` — sans curseur ; `200`
  avec page, `204` rien à remettre, `409` quarantaine ouverte, `503` reprise non activée,
  `403` consommateur non autorisé.
- Acquittement : `POST /api/interop/reprise/evenements/<event_uid>/accuse/` avec
  `etat` (`APPLIQUE`/`REJETE`) et `generation` (bail) ; génération périmée ⇒ `409`.
- Suspension : quarantaine explicite, levée sur décision humaine tracée (motif + décideur).
- Publication : `POST /api/interop/seances/syget/<pk>/publier/` et
  `POST /api/interop/seances/<uuid>/depublier/`.
- Contrat descriptif : `docs/openapi.yaml`, servi derrière authentification.

**Ouvert (blocage réel)** : le récepteur Présences QR n'existe pas. Tant qu'il n'existe pas,
l'interopérabilité reste **fermée par défaut** (`INTEROP_REPRISE_OUTBOX_ACTIVE` faux, liste de
consommateurs vide) et aucun module ne peut être déclaré raccordé.

## 4. Environnements

| Environnement | Rôle | Où | Preuve |
|---|---|---|---|
| Développement | itération, SQLite ou PostgreSQL local | poste | suite de tests |
| Recette isolée SYGET | vérifier une version candidate sans données réelles | pile jetable `deploy/recette/` | workflow `Recette Docker` |
| Recette plateforme | vérifier l'assemblage INJS-LMD + modules | **à créer côté plateforme** *(décision INJS : hébergement et nom DNS)* | — |
| Production | service réel | hôte INJS existant, `https://injs.badge-qr-code.pro/` | hors périmètre de cette note |

Règles d'environnement :
1. Une pile de recette porte un nom de projet distinct (`syget-recette`) ; aucune commande de
   recette ne peut viser une pile de production par erreur.
2. Aucune donnée de production n'est copiée en recette sans anonymisation ; la recette SYGET
   n'utilise aucune donnée réelle.
3. La recette ne supprime jamais de volume : elle n'en crée pas (base `tmpfs`).

## 5. Images et versions

- Une image par module, étiquetée par le SHA Git complet : une version déployée est toujours
  traçable à un commit.
- Le déploiement est une étape distincte de la publication : publier une image n'est pas
  mettre en service.
- Retour arrière = redéploiement du SHA précédent ; il suppose une compatibilité de schéma
  vérifiée avant migration.

## 6. Ce que l'INJS doit fournir pour aller plus loin

1. Réponses aux cinq questions d'arbitrage déjà posées (chemin d'URL canonique, rétention,
   volumétrie attendue, activation des verrous, politique d'archivage).
2. Ouverture du service/dépôt du récepteur Présences QR et approbation du protocole.
3. Décision d'hébergement de la recette plateforme (hôte + nom), sans quoi la recette
   d'assemblage reste impossible.
4. Décision sur l'authentification unique : les trois applications ont aujourd'hui leurs
   propres comptes ; la plateforme devra dire quel annuaire fait foi.

## 7. Décisions techniques déjà prises (et pourquoi)

| Décision | Raison |
|---|---|
| Acquittement explicite plutôt qu'accusé de réception TCP | un `200` réseau ne prouve pas une application ; seul l'acquittement le fait |
| Sélection par état du journal, jamais par curseur d'identifiant | un curseur perd silencieusement des événements en cas de reprise |
| Bail avec génération, pas un simple verrou | un consommateur mort ne bloque pas la file indéfiniment |
| Quarantaine au lieu de rejeu infini | une anomalie contradictoire doit s'arrêter et être jugée par un humain |
| Interopérabilité fermée par défaut | ne pas exposer une interface dont l'autre extrémité n'existe pas |

## 8. Risques de l'architecture cible

1. **Référentiels divergents** : si SYGET conserve une copie locale des UE/ECUE, les deux
   copies divergeront. Mitigation : lecture seule côté SYGET, réconciliation par identifiant
   stable fourni par INJS.
2. **Récepteur non idempotent** (R-10) : SYGET ne peut pas garantir l'unicité d'application
   chez le consommateur ; la garantie doit être portée par le récepteur.
3. **Recette non représentative** : une recette sans données réelles ne prouve pas la
   volumétrie ; elle prouve la correction fonctionnelle.
4. **Trois authentifications** : sans annuaire unique, l'exploitation multiplie les comptes
   privilégiés.
