# Spécification proposée — reprise Outbox v1 (R-10)

> **Statut : B1 et B2 livrés, inertes et non activés.** Le modèle, la migration additive
> `injs_lmd.0010`, les services de reprise et les deux endpoints (`GET /api/interop/reprise/evenements/`,
> `POST /api/interop/reprise/evenements/<event_uid>/accuse/`) existent, couverts par 29 tests
> dédiés (SQLite, et PostgreSQL pour le socle). **Rien n'est servi** : le drapeau
> `INTEROP_REPRISE_OUTBOX_ACTIVE` est faux par défaut, la liste
> `INTEROP_REPRISE_CONSOMMATEURS` est vide, le pull existant conserve son curseur `apres`, et
> aucun consommateur n'est créé par une requête. **R-10 reste bloquant** : la reprise garantit la
> remise, pas l'application unique. La décision se prend avec la
> [note d'arbitrage](NOTE_ARBITRAGE_REPRISE_OUTBOX.md). Elle ne remplace pas
> [PROPOSITION_REPRISE_OUTBOX.md](PROPOSITION_REPRISE_OUTBOX.md) (constat et options) : elle
> en tire **une** cible technique chiffrable, pour que les responsables puissent l'accepter,
> la modifier ou la refuser en connaissance de cause.

## 1. Problème à résoudre

Un consommateur qui reprend après une coupure à partir d'un curseur `apres=<id>` peut manquer
un événement **commis tardivement** avec un petit identifiant : la transaction qui l'a produit
a pris son `id` avant une autre, mais a validé après. Le curseur avance alors au-delà de lui.
Le cas est reproduit sur PostgreSQL (voir `tests/injs_lmd/test_reprise_curseur_postgres.py`)
et n'est pas corrigé par un `MAX(id)`, un horodatage ni une fenêtre fixe.

La conséquence n'est pas une perte de données côté SYGET, mais un **effet manqué côté
Présences QR** : séance non publiée, modification non répercutée, clôture non visible.

## 2. Principe retenu

**On n'essaie pas d'ordonner les commits ; on cesse de s'appuyer sur l'ordre des identifiants
pour décider de ce qui reste à livrer.**

- **Journal par consommateur** : chaque événement est suivi, pour chaque consommateur logique,
  par une ligne d'état durable (à livrer / livré / appliqué / rejeté / en quarantaine).
- **Pull sans curseur d'identifiant** : le consommateur demande « ce qui n'est pas encore
  appliqué ou rejeté pour moi », dans une limite de page ; l'absence de curseur supprime le
  trou par ordre de commit.
- **Acquittement explicite après application durable** : le consommateur n'acquitte qu'une
  fois l'effet appliqué chez lui. Un acquittement perdu produit un rejeu, jamais un oubli.
- **Push séparé, même journal** : le mode push reste possible, mais il écrit dans le même
  journal et ne partage pas son état avec le pull.
- **Traces conservées** : aucun événement anormal n'est supprimé, réécrit ou acquitté
  silencieusement pour faire disparaître un conflit.

## 3. Modèle de données proposé (additif)

| Table | Rôle | Champs principaux |
|---|---|---|
| `injs_lmd.OutboxConsommateur` | Identité **authentifiée** d'un consommateur logique | `nom` (unique), `actif`, `cree_le`, `jeton_hash` |
| `injs_lmd.OutboxLivraison` | État durable par (événement, consommateur) | `evenement` (FK), `consommateur` (FK), `etat`, `tentatives`, `bail_jusqua`, `bail_generation`, `premiere_lecture_le`, `accuse_le`, `motif` |
| `injs_lmd.OutboxAnomalie` | Constat conservé (conflit, quarantaine, incohérence) | `evenement`, `consommateur`, `nature`, `empreinte`, `constate_le`, `resolu_le` (nullable) |

Contraintes : unicité `(evenement, consommateur)` ; index sur `(consommateur, etat)` ;
`UPDATE` conditionnel sur `bail_generation` pour les revendications (fencing) ; aucune
suppression en cascade depuis l'événement — la conservation prime.

**Ne pas réutiliser les tables du prototype** (`ConsommateurOutboxPrototype`,
`ReceptionOutboxPrototype`, `BailOutboxPrototype`, migrations `0006`–`0008`) : elles sont
réservées aux tests, sans identité ni livraison réelles, et leur retour arrière détruit baux
et réceptions. La cible est un schéma successeur, créé par une migration additive.

## 4. États et transitions

| État | Sens | Sortie autorisée |
|---|---|---|
| `A_LIVRER` | Connu, jamais remis | `LIVRE` (lecture) |
| `LIVRE` | Remis au moins une fois, non appliqué | `LIVRE` (rejeu après expiration de bail), `APPLIQUE`, `REJETE` |
| `APPLIQUE` | Effet appliqué chez le consommateur, durablement | terminal |
| `REJETE` | Refusé motivé (conflit, corps invalide), trace conservée | terminal sauf décision humaine |
| `QUARANTAINE` | Signaux contradictoires, effets suspendus | décision humaine uniquement |

Règles : un bail expiré autorise une nouvelle remise **avec une génération supérieure** ;
un acquittement d'une génération antérieure est refusé ; la quarantaine suspend la sélection
pour ce couple sans supprimer la ligne.

## 5. Contrat d'API proposé

```text
GET  /api/interop/evenements?consommateur=<nom>&limite=<n>
     -> 200 [ { event_uid, type, seance_uuid, version, payload, empreinte } ]
     -> 204 si rien à livrer (explicite, ne prouve pas une file vide côté producteur)

POST /api/interop/evenements/<event_uid>/accuse
     body : { consommateur, etat: "APPLIQUE"|"REJETE", generation, motif? }
     -> 200 acquitté / 409 génération périmée / 422 état incohérent
```

L'authentification reste le jeton de service actuel, **identifié par consommateur** (fin du
jeton global unique) ; le HMAC existant est conservé tel quel. Les payloads et l'enveloppe
`docs/openapi.yaml` ne changent pas dans un premier temps : seule la voie d'acquittement est
nouvelle, ce qui préserve la compatibilité du récepteur.

## 6. Invariants et garanties

**Garanti** : au moins une remise pour tout événement et tout consommateur actif ; pas de
trou dû à l'ordre des identifiants ; rejeu possible, doublon détectable par `event_uid` +
empreinte ; aucune perte de trace en cas de conflit ; acquittement d'une génération périmée
refusé.

**Non garanti** : ordre global ; unicité d'application (le récepteur doit être idempotent) ;
absence de doublons en cas de coupure entre application et acquittement ; résolution
automatique d'un conflit ; reprise auto après quarantaine.

## 7. Défaillances couvertes

| Situation | Comportement attendu |
|---|---|
| Coupure avant application | bail expire, nouvelle remise avec génération +1 |
| Coupure après application, avant acquittement | rejeu ; le récepteur déduplique par `event_uid` |
| Acquittement concurrent | un seul gagne, l'autre reçoit `409` |
| Page pleine | le consommateur rappelle ; aucune ligne n'est perdue |
| Quarantaine en vol | ligne en `QUARANTAINE`, sélection suspendue, traces intactes |
| Restauration de base | états restaurés tels quels ; les baux expirés redeviennent revendicables |
| Ancienne version du consommateur | acquittement refusé si génération incohérente |

## 8. Rétention et volumétrie

Purge **uniquement** des couples `APPLIQUE` dont l'événement dépasse une fenêtre convenue
(ex. 90 jours) et dont aucun `OutboxAnomalie` ouvert n'existe. Les états `A_LIVRER`, `LIVRE`,
`REJETE` et `QUARANTAINE` ne sont jamais purgés automatiquement. La fenêtre et la volumétrie
doivent être validées avec INJS avant écriture.

## 9. Migration et retour arrière

Migration **additive** (`injs_lmd.0010`) : trois tables, aucun changement de colonne existante,
aucune écriture rétroactive. Retour arrière = suppression des trois tables, sans effet sur les
événements, le registre de publication ni les données métier. Une fois le mode pull sans
curseur activé, revenir en arrière suppose d'accepter que le trou par ordre de commit
réapparaisse : c'est une décision d'exploitation, pas une simple migration.

## 10. Plan de tests proposé (PostgreSQL, données fictives)

1. Commit tardif : événement `id` faible validé après un `id` élevé → remis quand même.
2. Double remise sans acquittement → même `event_uid`, `tentatives = 2`.
3. Application puis acquittement → plus de remise ; `APPLIQUE` terminal.
4. Acquittement avec génération périmée → `409`, état inchangé.
5. Coupure simulée entre application et acquittement → rejeu, aucune perte.
6. Quarantaine placée pendant une remise → suspension, trace conservée.
7. Page pleine sur 500 événements → aucun trou, aucune duplication d'ordre.
8. Restauration d'une sauvegarde → baux expirés revendicables, `APPLIQUE` conservés.
9. Ancienne version de consommateur → refus d'acquittement explicite.
10. Purge : un `APPLIQUE` ancien part, un `QUARANTAINE` du même âge reste.

Ce plan complète les essais existants (curseur par ID, `SKIP LOCKED`, verrou global, séquence
`CACHE 3`) sans les réécrire.

## 11. Coût et séquence

| Étape | Contenu | Ordre de grandeur |
|---|---|---|
| 1 | Approbation de cette spécification (SYGET + INJS) | décision |
| 2 | Modèle + migration additive + services + tests 1–7 | 2 à 3 jours |
| 3 | Endpoint pull + acquittement + tests 8–10 + OpenAPI | 1 à 2 jours |
| 4 | Consommateur réel côté INJS (idempotence, déduplication) | dépend d'INJS |
| 5 | Essais croisés et E2E | après C3 et C6 |

## 11 bis. Ce qui a été livré en B2 (inerte, désactivé)

Les deux endpoints existent, sans effet tant que l'exploitation ne les ouvre pas :

| Élément | État livré | Effet par défaut |
|---|---|---|
| `GET /api/interop/reprise/evenements/?consommateur=&limite=` | Sélection **par état** du journal, bail générationné, `204` si rien, `409` si une anomalie non résolue suspend le consommateur, `503` si non activé, `403` si consommateur non autorisé/déclaré/inactif | Aucun appel ne sert d'événement **par cette voie** ; les voies historiques `/api/interop/evenements/` et `/api/interop/outbox/livrer/` restent servies et ne passent pas par ces trois verrous |
| `POST /api/interop/reprise/evenements/<event_uid>/accuse/` | `APPLIQUE` / `REJETE` avec génération ; `409` si périmée, `422` si incohérent | Aucun acquittement possible hors activation |
| Commande `manage.py reprise_outbox` | `--declarer`, `--etats`, `--purger`, `--simulation` | Déclaration manuelle uniquement |
| OpenAPI | Les deux chemins et deux schémas sont décrits, y compris les non-garanties | — |

**Les cinq questions du §12 ne sont pas tranchées par ce code** : elles deviennent des
**paramètres de configuration** dont les valeurs par défaut sont conservatrices, et qui restent à
valider avec INJS avant activation.

| Question | Paramètre / mécanisme | Valeur par défaut (à confirmer) |
|---|---|---|
| Identité du consommateur | `INTEROP_REPRISE_CONSOMMATEURS` (liste) + `OutboxConsommateur.actif` + `jeton_hash` déclaré par l'exploitation | liste **vide** : personne n'est servi |
| Idempotence distante | `event_uid` + `empreinte` (clé d'idempotence SYGET) exposés dans chaque remise | aucun rejeu déduit côté SYGET : c'est au récepteur de dédupliquer |
| Rétention / volumétrie | `INTEROP_REPRISE_RETENTION_JOURS` (purge bornée, jamais les états non terminaux) | **90 jours**, purge manuelle uniquement |
| Push | Inchangé, séparé du journal de reprise | push conservé tel quel |
| Quarantaine | Aucune levée automatique ; trace `OutboxAnomalie` conservée | décision humaine, non outillée au-delà de la commande |

Ces valeurs ne sont **pas** des règles INJS : ce sont des valeurs de départ, chacune modifiable
sans modification de code, et chacune à confirmer lors de l'accord de raccordement.

## 12. À trancher avec INJS avant d'écrire du code

1. **Identité** : un jeton par consommateur, ou jeton unique + `consommateur` déclaré et
   vérifié comment ?
2. **Idempotence distante** : sur `event_uid` seul, ou sur `event_uid` + empreinte d'octets ?
3. **Fenêtre de rétention** et volume attendu (événements/jour, taille moyenne).
4. **Push** : conservé, supprimé, ou réservé à un usage de secours ?
5. **Quarantaine** : qui décide de la levée, avec quelle trace ?

## 13. Ce que cette note ne fait pas

Elle n'active rien, ne modifie aucun contrat existant, ne convertit aucune donnée et ne lève
pas R-10. B2 est **livré mais fermé** : sans les variables d'environnement d'activation, les
deux endpoints répondent `503` et aucun événement n'est remis. La PR #2 reste en brouillon.
