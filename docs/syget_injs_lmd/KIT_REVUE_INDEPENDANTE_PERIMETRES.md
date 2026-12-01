# Kit de revue indépendante — périmètres, CSRF, concurrence (C2 / R-17)

> **Objet.** Donner à un relecteur qui n'a pas écrit ce code tout ce qu'il faut pour rendre un
> **avis écrit** sur la condition **C2** du [dossier de mise en service](DOSSIER_MISE_EN_SERVICE.md) :
> les périmètres d'accès, le CSRF des sessions et la concurrence des écritures (risques
> **R-17** et **R-16**). Ce kit ne remplace ni la lecture du code ni un test entre systèmes.

## 1. Ce que la revue doit produire

Trois verdicts, un par famille, chacun dans l'une de ces catégories : **conforme** (propriété
tenue sur le périmètre examiné), **écart mineur** (défaut réel, sans impact critique connu),
**écart bloquant** (accès ou mutation hors périmètre possible), **non vérifiable** (preuve
insuffisante pour conclure). Un avis sans verdict explicite ne lève pas C2.

## 2. Périmètre à relire

| Fichier | Lignes | Pourquoi |
|---|---|---|
| `shared/formations_scope.py` | 265 | Source unique des règles de périmètre (formations, groupes, séances, modules RUP/UP) |
| `apps/injs_lmd/api_views.py` | 683 | Routes interop, CSRF des sessions, refus de mutation de formation entière |
| `apps/groupes/views.py` | 627 | Génération, reset, membres, régénération de planning |
| `apps/formations/views.py` | 1 006 | CRUD formations et programme, exports |
| `apps/seances/views.py` | 821 | Séances, publication, exports |
| `apps/parametrage/views.py` | 732 | Référentiels et paramètres par formation |
| `config/api_views.py` | 298 | API publiques (formations, séances) |

Soit environ **4 400 lignes** de vues et de règles, hors modèles, services et tests.
Un relecteur expérimenté peut en couvrir le cœur en **deux à trois journées** ; la lecture
des tests seuls ne suffit pas, ils ont été écrits par le même auteur que le code.

## 3. Propriétés à vérifier

Pour chacune : tentative de contre-exemple à construire, puis verdict.

| # | Propriété attendue | Où | Test existant | Contre-exemple à tenter |
|---|---|---|---|---|
| P1 | Un utilisateur limité à une formation ne voit ni ne modifie une autre formation | `formations_scope`, toutes les vues | `tests/injs_lmd/test_perimetre_sessions_interop.py` (27) | changer l'`id` dans l'URL, forcer le `POST` avec `formation=<autre>` |
| P2 | Une mutation sur plusieurs formations est refusée si une seule est hors périmètre | `apps/formations/views.py`, `groupes` | idem | lot mixte autorisé/interdit, vérifier l'absence d'effet partiel |
| P3 | Les séances et groupes exportés sont filtrés selon le périmètre | `apps/seances/views.py`, exports | idem + `tests/seances/` | export d'une formation interdite, export global |
| P4 | Une session humaine doit porter un jeton CSRF pour toute écriture | `apps/injs_lmd/api_views.py` (`_ControleCsrfInterop`) | `test_securite_entrees_api_interop.py` (16) | POST sans jeton, jeton d'une autre session, `Origin` absent |
| P5 | Le jeton de service ne remplace pas un droit utilisateur | `api_views` | idem | requête interop avec droits d'un gestionnaire restreint |
| P6 | L'Outbox globale n'est pas lisible par une session limitée | `api_views` | idem | `GET /api/interop/evenements/` avec compte RUP |
| P7 | Aucun corps JSON invalide, surdimensionné ou trop profonds n'est accepté | validation d'entrées | `tests/test_json_limites.py`, `test_securite_entrees_api_interop.py` | corps tronqué, imbrication profonde, `NaN`, clés dupliquées |
| P8 | Le reset de groupes refuse un état qu'il ne peut pas réaffecter | `apps/groupes/views.py` | `test_garde_reset_automatique.py` (17) | groupe vide, membres non réaffectables, profils LMD |
| P9 | Deux resets concurrents ne produisent pas d'état incohérent | PostgreSQL | `test_concurrence_reset_postgres.py` (7), `test_finalisation_reset_postgres.py` (10) | deux resets simultanés, commit tardif |
| P10 | Les transitions interop concurrentes restent cohérentes | PostgreSQL | `test_concurrence_interop_postgres.py` (64) | callback pendant publication, suppression pendant clôture |

## 4. Matrice de constats (à remplir par le relecteur)

| # | Verdict | Preuve (fichier:ligne, test) | Contre-exemple exécuté ? | Commentaire |
|---|---|---|---|---|
| P1 | | | | |
| P2 | | | | |
| P3 | | | | |
| P4 | | | | |
| P5 | | | | |
| P6 | | | | |
| P7 | | | | |
| P8 | | | | |
| P9 | | | | |
| P10 | | | | |

## 5. Comment exécuter les preuves soi-même

```bash
# Aucune base réelle : SQLite de test, créée par pytest
DJANGO_USE_SQLITE=1 DJANGO_PRODUCTION=0 DJANGO_SECRET_KEY=cle-fictive DEBUG=1 \
ALLOWED_HOSTS=localhost,testserver python -m pytest -q --no-cov \
  tests/injs_lmd/test_perimetre_sessions_interop.py \
  tests/injs_lmd/test_securite_entrees_api_interop.py \
  tests/groupes/test_generation_automatique_securite.py \
  tests/groupes/test_garde_reset_automatique.py --tb=short

# Concurrence : cluster PostgreSQL privé, socket Unix, aucune écoute TCP
bash scripts/tests_postgres_jetable.sh --no-cov \
  tests/groupes/test_concurrence_reset_postgres.py \
  tests/groupes/test_finalisation_reset_postgres.py \
  tests/injs_lmd/test_concurrence_interop_postgres.py -q
```

Les résultats obtenus par l'auteur (suites complètes, CI) sont consignés dans le
[dossier de mise en service](DOSSIER_MISE_EN_SERVICE.md) et la description de la PR ; ils ne
constituent pas une revue.

## 6. Écriture de l'avis

Modèle minimal, à joindre à la PR :

```text
Revue C2 — périmètres, CSRF, concurrence
Périmètre examiné : <fichiers>, <tests>
P1 conformité : <verdict> — <preuve>
…
P10 conformité : <verdict> — <preuve>
Écarts bloquants : <liste ou aucun>
Écarts mineurs : <liste ou aucun>
Non vérifiable : <liste ou aucun> (motif)
Conclusion : C2 levée / C2 non levée
```

## 7. Ce que cette revue ne couvre pas

- Le confinement des tests et l'oracle externe (voir
  [DOSSIER_RELECTURE_INDEPENDANTE_ORACLE_SUPERVISION.md](DOSSIER_RELECTURE_INDEPENDANTE_ORACLE_SUPERVISION.md)).
- La reprise Outbox (voir [SPECIFICATION_REPRISE_OUTBOX_V1.md](SPECIFICATION_REPRISE_OUTBOX_V1.md)).
- Le comportement d'INJS-LMD et l'E2E inter-systèmes.
- Les données réelles : aucun accès à une base de production n'est demandé ni autorisé.

## 8. Prérequis et durée

Accès en lecture au dépôt et à la PR #2 (brouillon, donc non fusionnable), Python 3.11, les
dépendances de `requirements.txt` et les scripts du dépôt (`scripts/tests_postgres_jetable.sh`),
aucune base réelle. Durée indicative :
**2 à 3 jours** pour P1–P8, **1 jour** de plus pour P9–P10 sur PostgreSQL.
