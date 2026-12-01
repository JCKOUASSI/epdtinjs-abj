# Dossier de revue indépendante (C1)

Objet : donner au relecteur de quoi vérifier, contester et reproduire — pas de le convaincre.
Chaque affirmation ci-dessous porte sa commande de reproduction. Ce qui n'est pas prouvé est
listé comme tel, dans une section séparée.

## 1. Périmètre soumis

Branche `arena/e42869d7-epdtinjs-abj`, PR #2 (**brouillon**), aucun déploiement, aucune fusion.

| Lot | Contenu | Où |
|---|---|---|
| Socle B1 | Journal de reprise par consommateur, baux générationnés, quarantaine, purge bornée, migration `injs_lmd.0010` | `apps/injs_lmd/` |
| API B2 | `GET /api/interop/reprise/evenements/`, `POST …/<event_uid>/accuse/`, commande `reprise_outbox` | `apps/injs_lmd/api_views.py`, `interop_urls.py` |
| Backlog A | A1 à A12 : vecteurs, restauration, charge, migrations, sondes, purge, homonymie, couverture, fuseaux, exports, courses | `docs/syget_injs_lmd/` |

## 2. Commandes de reproduction

```bash
# Suite complète SQLite (base fichier isolée, ~11 min)
bash /tmp/syget-tests-copie-isolee.sh sqlite

# PostgreSQL jetable sur un sous-ensemble
SYGET_TEST_PG_BIN_DIR=<bin> PATH=<bin>:$PATH bash scripts/tests_postgres_jetable.sh tests/injs_lmd

# Restauration PostgreSQL réellement vérifiée (cluster neuf, détruit ensuite)
SYGET_TEST_PG_BIN_DIR=<bin> PATH=<bin>:$PATH bash scripts/repeter_restauration_reprise_postgres.sh

# Restauration SQLite (copie de fichier)
bash scripts/repeter_restauration_reprise.sh

# Mesure de charge du pull
DJANGO_USE_SQLITE=1 DJANGO_SQLITE_PATH=/tmp/mesure.sqlite3 python manage.py mesurer_charge_outbox --json
```

## 3. Résultats vérifiés au 25/11/2026

| Vérification | Résultat mesuré |
|---|---|
| Suite SQLite | 2 283 réussis, 301 ignorés, couverture 89,1 % |
| PostgreSQL jetable | vert sur les fichiers ciblés, dont les courses |
| Restauration PostgreSQL | états restitués à l'identique, bail revendicable en génération 2, `APPLIQUE` exclu |
| Restauration SQLite | identique, sur copie de fichier |
| Charge du pull | 102 requêtes par page de 100 à 5 000 événements (contre 302 avant correction) |
| Contrat OpenAPI | 22 tests de cohérence routes/méthodes/paramètres/codes |
| Lint | `ruff` et `black` sans écart |

## 4. Ce que le relecteur doit challenger en priorité

1. **La sémantique du bail.** `revendiquer()` incrémente une génération ; un acquittement d'une
   génération antérieure doit être refusé. Vérifier qu'aucun chemin d'écriture ne contourne ce
   contrôle (écriture directe, restauration, purge).
2. **Les trois verrous d'activation.** Drapeau faux, liste de consommateurs vide, déclaration
   explicite. Ils couvrent la **voie de reprise** ; les voies historiques (`/api/interop/evenements/`,
   `/api/interop/outbox/livrer/`) restent servies sans eux, par choix assumé. Chercher s'il existe
   un chemin qui sert un événement *par la reprise* sans les trois.
3. **Le fencing réel.** Une reprise par état ne garantit **pas** l'application unique : la
   déduplication reste à la charge du récepteur. Tout le dossier repose sur ce point.
4. **La quarantaine.** Un état incohérent bloque-t-il la suite du consommateur, et la levée
   (`--lever`) exige-t-elle bien motif et décideur ?
5. **Le coût structurel.** 1 sélection + 1 mise à jour conditionnelle par événement. À 5 000
   événements la page coûte ~165 ms ; le relecteur doit dire si cela tient à la volumétrie réelle.

## 5. Ce qui n'est pas prouvé (à ne pas lire comme acquis)

| Sujet | État réel |
|---|---|
| R-10 (perte silencieuse derrière un curseur) | **non levé** ; la reprise garantit la remise, pas l'application unique |
| Volumétrie et rétention définitives | **non tranchées par INJS** |
| Couverture résiduelle (A9) | branches protégées testées ; résidu nommé, non fermé |
| Courses (A12) | matrice partielle : écritures directes hors protocole non sérialisées, deux instances non testées |
| Restauration en production | preuve technique seulement ; procédure d'exploitation à définir |
| Charge multi-utilisateurs | mesure séquentielle uniquement |
| Parcours E2E (C7) | impossible avant le récepteur INJS (C3) et l'environnement isolé (C6) |

## 6. Écarts trouvés puis corrigés pendant la préparation de cette revue

| Écart | Nature | Correction |
|---|---|---|
| Routes de reprise montées sous `injs-lmd/api/reprise/…` | **un client suivant la spécification recevait 404** | routes rétablies sous `/api/interop/reprise/…`, nommées `interop_reprise_*` |
| Paramètre de chemin `{event_uid}` documenté vs `event_uuid` monté | contrat incohérent avec lui-même | le montage adopte `event_uid`, comme le document et la charge utile |
| Paramètres `{id}` documentés vs `{pk}` montés (`formations`, `seances`) | dérive de contrat | document aligné sur le montage |
| Aucun test ne comparait le document au code | la dérive est restée invisible | `tests/injs_lmd/test_contrat_openapi.py` (22 tests, deux sens) |

## 7. Transmission

Le paquet de revue est prêt : `artifacts/revue-c1/transmission-revue-c1.zip`. Taille, empreinte,
mode d'emploi et message à envoyer sont dans [TRANSMISSION_REVUE_C1.md](TRANSMISSION_REVUE_C1.md) —
volontairement hors du paquet, pour que les empreintes soient transmises séparément.

## 8. Ce que je demande au relecteur

1. Contester la section 4 point par point, en priorité le fencing et les verrous.
2. Dire si la section 5 contient un risque qu'il juge bloquant pour une mise en service.
3. Se prononcer sur le périmètre : le journal de reprise est-il revu comme un composant critique,
   avec la même exigence qu'un composant de paiement ?
