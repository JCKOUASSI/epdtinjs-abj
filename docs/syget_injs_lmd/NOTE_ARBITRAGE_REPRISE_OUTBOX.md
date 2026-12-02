# Note d'arbitrage — reprise Outbox (R-10)

> **Objet : permettre une décision en une réunion.** Cette note ne code rien, ne migre rien
> et ne lève pas R-10. Elle met côte à côte les options, leur coût, ce qu'elles garantissent
> et ce qu'elles ne garantissent pas, puis formule une recommandation. La cible technique est
> déjà écrite : [spécification reprise Outbox v1](SPECIFICATION_REPRISE_OUTBOX_V1.md). Cette
> note en fait un **choix**.

## 1. La question posée, en une phrase

> Quand SYGET a produit un événement de séance, comment garantit-on qu'un consommateur qui
> reprend après une coupure **ne passe pas à côté** — sans ordonner les commits de la base ?

Tout le reste (nom des tables, forme des baux, fenêtre de rétention) est de la mécanique.

## 2. Le problème, et ce qu'il n'est pas

**Le problème.** Le pull actuel accepte `apres=<id>`. Un événement commis tardivement peut
porter un petit identifiant alors qu'un identifiant plus grand a déjà été livré : le curseur
avance au-delà de lui, et l'événement n'est **jamais** remis. Le cas est reproduit sur
PostgreSQL (`tests/injs_lmd/test_reprise_curseur_postgres.py`), y compris avec une séquence
configurée en `CACHE 3` (IDs commis 1, 4, puis 2).

**Ce n'est pas :**
- une perte de données côté SYGET — l'événement existe, avec sa trace ;
- une faille d'authentification ou de signature — le HMAC et le refus de redirection tiennent ;
- un problème d'ordre global à résoudre — l'ordre global n'est **pas** nécessaire, et le
  promettre serait mensonger.

**C'est** un effet manqué côté Présences QR : une séance publiée qui n'apparaît pas, une
modification non répercutée, une clôture invisible. Silencieux, et découvert en production.

## 3. Ce que l'on sait déjà (preuves locales existantes)

| Fait | Preuve |
|---|---|
| Le trou par ordre de commit est reproductible | `test_reprise_curseur_postgres.py` |
| `MAX(id)`, horodatage, fenêtre fixe ne le corrigent pas | même fichier, séquence en `CACHE 3` |
| `SKIP LOCKED` + dernier ID peut sauter une ligne commise | même fichier (requête hypothétique, non utilisée par l'API) |
| Un verrou global des producteurs ne suffit pas et crée des interblocages | essai par interception, reproduit |
| Priorité aux événements sans bail : débloque un cas, peut affamer les reprises | `EXPLORATION_ORDRE_OUTBOX.md` |
| Un prototype d'états et de baux existe, réservé aux tests | `PROTOTYPE_RECEPTIONS_OUTBOX.md` |
| La relance actuelle ignore `next_retry_at`, continue après échec, ne revendique pas | `ETAT_INTEROP_VERIFICATION.md` §5 |

Conclusion de ces essais : **aucune correction locale du curseur n'est un protocole.** Il faut
un état durable par événement et par consommateur.

## 4. Les options

### Option A — Statu quo

Relance actuelle, curseur `apres` conservé, aucun journal par consommateur.

- **Coût :** nul.
- **Garantit :** rien sur le trou ; les doublons restent possibles ; la quarantaine suspend
  localement tout le flux.
- **Réversible :** trivialement (rien à défaire).
- **Verdict :** indéfendable dès que C3 (récepteur réel) existera. Aujourd'hui, elle n'est
  tenable que parce que **rien n'est raccordé**.

### Option B — Spécification v1, telle quelle

Journal par consommateur (`OutboxLivraison`), identité authentifiée par consommateur, baux
avec génération (fencing), anomalies conservées, pull **sans curseur d'identifiant**,
acquittement explicite après application, rétention bornée aux `APPLIQUE` anciens.

- **Coût SYGET (ordre de grandeur, issu de la spécification) :** 2 à 3 jours pour le modèle,
  la migration additive et les tests 1–7 ; 1 à 2 jours pour l'endpoint pull, l'acquittement,
  les tests 8–10 et la mise à jour OpenAPI.
- **Coût INJS :** trois obligations non négociables — idempotence sur `event_uid` (avec ou
  sans empreinte), jeton **par consommateur**, décision de rétention et de volumétrie.
- **Garantit :** au moins une remise par événement et par consommateur actif ; pas de trou dû
  à l'ordre des identifiants ; rejeu possible ; doublon détectable ; aucune trace effacée ;
  acquittement d'une génération périmée refusé.
- **Ne garantit pas :** l'ordre global, l'unicité d'application (le récepteur doit être
  idempotent), l'absence de doublon en cas de coupure entre application et acquittement, la
  résolution automatique d'un conflit, la reprise automatique après quarantaine.
- **Réversibilité :** migration **additive** (`injs_lmd.0010`), trois tables, aucun changement
  de colonne ; retour arrière = suppression des tables. Mais quitter le pull sans curseur
  fait réapparaître le trou : c'est une décision d'exploitation, pas un `migrate` inverse.
- **Verdict :** c'est la seule option qui traite le problème nommé.

### Option C — v0.5 « un seul consommateur », transition assumée

Relire les non-acquittés **sans** `apres`, acquitter par `event_uid`, avec une inbox durable
côté INJS. Pas de table par consommateur, pas de baux.

- **Coût :** 1 à 1,5 jour côté SYGET.
- **Garantit :** le trou d'identifiant disparaît **si** les conditions sont tenues.
- **Conditions, toutes obligatoires :** un seul consommateur logique ; aucun push simultané
  non séparé ; inbox transactionnelle durable chez INJS ; pages bloquées traitées ; identité
  authentifiée de l'émetteur et du consommateur ; procédures d'incident écrites.
- **Verdict :** acceptable **uniquement** comme étape transitoire si INJS l'écrit et s'engage
  sur l'inbox. Sinon, c'est un faux-semblant : on remplace un trou silencieux par un rejeu
  massif non dédupliqué.

### Option D — File durable externe (Kafka, Redis Streams, RabbitMQ)

- **Coût :** infrastructure, supervision, sauvegarde, compétences, budget récurrent.
- **Verdict :** écartée pour un établissement de cette taille. Elle ne supprime d'ailleurs pas
  l'obligation d'idempotence côté consommateur.

## 5. Comparaison

| Critère | A — statu quo | B — v1 | C — v0.5 | D — file externe |
|---|---|---|---|---|
| Traite le trou par ordre de commit | Non | **Oui** | Oui, sous conditions | Oui |
| Doublons maîtrisés | Non | Rejeu borné, détectable | Rejeu, déduplication à charge d'INJS | Oui |
| Multi-consommateurs | Non | **Oui** | Non | Oui |
| Traçabilité des anomalies | Partielle | **Conservée** | Partielle | selon produit |
| Coût SYGET | 0 | 3 à 5 j | 1 à 1,5 j | élevé |
| Coût INJS | 0 (mais effet manqué) | idempotence + jeton + rétention | inbox durable + engagement écrit | infrastructure |
| Réversible | oui | oui (migration additive) | oui | difficile |

## 6. Recommandation

**Option B, livrée en deux temps et désactivée par défaut.**

1. **B1 — socle inerte (2 à 3 j).** Migration additive `injs_lmd.0010`, modèles
   `OutboxConsommateur` / `OutboxLivraison` / `OutboxAnomalie`, services de revendication et
   d'acquittement, tests PostgreSQL 1–7. **Aucune sélection ne change** : le comportement
   actuel reste identique, un interrupteur désactivé par défaut garde la main.
2. **B2 — activation du pull (1 à 2 j).** Endpoint `GET /api/interop/evenements?consommateur=…&limite=…`,
   `POST …/accuse`, tests 8–10, mise à jour OpenAPI. Activation **par consommateur**, pas
   globalement.

Pourquoi B et pas C : C déplace le problème vers INJS sans lui donner d'état durable, et
échoue dès qu'un second consommateur apparaît. Pourquoi pas tout de suite : B1 est inerte,
donc sans risque pour l'existant, et c'est précisément le genre de travail qui peut avancer
sans dépendre d'un accès INJS.

**État courant :** B1 et B2 sont livrés — trois tables (`OutboxConsommateur`,
`OutboxLivraison`, `OutboxAnomalie`), migration additive `injs_lmd.0010`, services de
déclaration, revendication, acquittement générationné, quarantaine, purge bornée, compteurs de
supervision, puis les deux endpoints de reprise (`GET /api/interop/reprise/evenements/`,
`POST …/<event_uid>/accuse/`), la commande d'exploitation `reprise_outbox` et leur description
OpenAPI, avec 29 tests dédiés. Le drapeau `INTEROP_REPRISE_OUTBOX_ACTIVE` est **faux par
défaut**, la liste `INTEROP_REPRISE_CONSOMMATEURS` est **vide** : les endpoints répondent `503`
et le pull existant est inchangé. Les cinq questions du §7 restent ouvertes : elles portent
désormais sur des **paramètres de configuration** à confirmer, plus sur l'écriture du code.

**Ce que je refuse d'annoncer :** que B rend la synchronisation « garantie ». Elle garantit
qu'un événement sera **remis** ; elle ne garantit pas qu'il sera **appliqué une seule fois**.
Cette garantie-là est côté consommateur, et doit être écrite dans le contrat.

## 7. Les cinq réponses à obtenir d'INJS (sans elles, la reprise ne s'active pas)

| # | Question | Impact si non tranchée |
|---|---|---|
| 1 | Idempotence sur `event_uid` seul, ou sur `event_uid` + empreinte d'octets ? | un rejeu peut appliquer deux fois |
| 2 | Jeton par consommateur, ou jeton unique + consommateur déclaré et vérifié comment ? | pas de journal fiable par consommateur |
| 3 | Fenêtre de rétention (ex. 90 j) et volumétrie (événements/jour, taille moyenne) | purge impossible ou base qui gonfle |
| 4 | Push conservé, supprimé, ou réservé au secours ? | deux états concurrents pour la même séance |
| 5 | Qui lève une quarantaine, avec quelle trace ? | blocage sans responsable |

## 8. Grille de décision (à remplir en réunion)

| Décision | Option retenue | Décideur | Date | Trace |
|---|---|---|---|---|
| Protocole cible | ☐ A ☐ B ☐ C ☐ D | architecture SYGET + INJS | | |
| B1 autorisé sans attendre INJS | ☐ oui ☐ non | responsable projet | | |
| Identité des consommateurs | ☐ jeton par consommateur ☐ autre : … | INJS | | |
| Idempotence | ☐ `event_uid` ☐ `event_uid` + empreinte | INJS | | |
| Rétention | …… jours | exploitation | | |
| Sort du push | ☐ conservé ☐ secours ☐ supprimé | architecture + INJS | | |

## 9. Définition de « terminé » pour ce chantier

- Les dix tests PostgreSQL de la spécification passent, dont le commit tardif et la page pleine.
- Un avis de relecture indépendante existe sur les ordres de verrous (aucun n'est revendiqué
  aujourd'hui).
- L'interrupteur est désactivé par défaut ; l'existant est inchangé quand il est éteint.
- La rétention est approuvée par écrit avant toute purge automatique.
- Aucun retour arrière ne réintroduit silencieusement le trou : la décision est explicite.

## 10. Risque de l'inaction, chiffré en conséquences

Tant que R-10 n'est pas traité, chaque publication peut produire un effet manqué chez le
récepteur — sans erreur visible, sans alerte, sans trace côté SYGET. Le jour où un écart
apparaîtra entre l'emploi du temps SYGET et Présences QR, personne ne pourra dire **quand**
ni **pour quelle séance**. Ce n'est pas un risque théorique : c'est exactement le scénario que
le test de commit tardif reproduit en une seconde.

Voir aussi : [PROPOSITION_REPRISE_OUTBOX.md](PROPOSITION_REPRISE_OUTBOX.md) (constat et pistes),
[SPECIFICATION_REPRISE_OUTBOX_V1.md](SPECIFICATION_REPRISE_OUTBOX_V1.md) (cible technique),
[Quand SYGET sera-t-il raccordé à INJS-LMD ?](PLAN_INTEGRATION_SYGET_INJS_LMD.md) (jalon J2),
[RISQUES.md](RISQUES.md) R-05 et R-10.
