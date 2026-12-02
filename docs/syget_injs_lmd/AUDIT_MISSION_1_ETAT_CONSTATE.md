# Audit vérifiable — MISSION 1 (état constaté au 25/11/2026)

> **Nature du document.** Audit de constat, pas de recommandation. Chaque affirmation est
> rattachée à une commande ou à un fichier cité. Quatre statuts sont utilisés :
> **CONFORME**, **PARTIEL**, **NON CONFORME**, **NON VÉRIFIABLE**. « NON VÉRIFIABLE » n'est
> jamais une façon polie de dire « CONFORME » : cela signifie que la preuve manque et que
> l'élément ne peut pas être compté comme acquis.
>
> **Périmètre mesuré.** Dépôt de travail `JCKOUASSI/epdtinjs-abj` (SYGET), branche
> `arena/e42869d7-epdtinjs-abj`, HEAD `ddc8291` ; dépôt cible `JCKOUASSI/backend-injs2026`
> (INJS-LMD), branche `main`, HEAD `93e439ec` au moment de l'audit.

---

## A. Objet

Établir, pour chacun des dix chantiers du cahier des charges, si l'élément existe, s'il est
accessible, et s'il a été **exécuté** — au sens de : une preuve reproductible existe.

## B. Ce qui a été réellement exécuté pendant cet audit

| Vérification | Commande | Résultat mesuré |
|---|---|---|
| Dépôt de travail identifiable | `git rev-parse --abbrev-ref HEAD`, `git remote -v` | `arena/e42869d7-epdtinjs-abj` → `JCKOUASSI/epdtinjs-abj` |
| Dépôt cible accessible | `gh api repos/JCKOUASSI/backend-injs2026` | dépôt public, `main`, poussé le 29/11/2026 |
| Branches du dépôt cible | `gh api .../branches` | 5 branches visibles, dont `arena/*` |
| Contenu du dépôt cible | `gh api .../contents/` | `backend/`, `frontend/`, `deploy/`, `SYGET-INJS/`, `Audit-SYGET/`, `livrables/`, `dossier_trvx/`, `.github/workflows/` |
| Cible de déploiement | `gh api .../contents/deploy` | **un seul répertoire : `production`** — aucune cible de recette |
| Publication d'images | lecture de `.github/workflows/publish-injs-lmd.yml` | publie `jckouassi/injs-be` et `injs-fe` sur Docker Hub (tags SHA), **ne déploie rien** ; le déploiement est décrit comme une étape serveur séparée |
| Correctif de sécurité « vues de livrables » | `gh api search/code` : `filename:test_livrable`, `filename:views.py livrable` | **0 résultat** ; aucun module `livrables` applicatif dans `backend/` |
| Générateur de mapping + « 4 tests » | `gh api search/code` : `filename:test_mapping`, `generateur mapping` | **0 test** ; 1 occurrence textuelle sans rapport (`backend/statistiques/views.py`) |
| « 20 tests » annoncés (16 sécurité + 4 générateur) | recoupement des deux lignes ci-dessus | **introuvables** dans les deux dépôts |
| Disponibilité de Docker | `docker version` | `docker: command not found` — Docker absent de l'environnement de travail |
| Chaîne de publication SYGET (dépôt de travail) | `.github/workflows/docker-main.yml`, `docker-channel1.yml` | publient des images sur poussée `main`/`channel1` ; **aucune cible de recette nommée** |
| Suite de tests SYGET | `pytest` (SQLite) + job PostgreSQL jetable en CI | verte, dernière exécution CI `46807232731` (3 jobs) |
| Parcours E2E inter-modules | `scripts/recette_e2e.sh` (nouveau, exécuté) | **10 étapes observées, 1/1 cas conforme**, rapport `docs/syget_injs_lmd/RECETTE_E2E_PREUVE.md` |

## C. Constats par chantier

### 1. Audit vérifiable — **PARTIEL**
L'audit existe (ce document) et s'appuie sur des commandes reproductibles. Il reste partiel
parce que trois éléments du cahier des charges n'ont pas pu être atteints : les 20 tests
annoncés, le correctif des vues de livrables, et le générateur de mapping.

### 2. Architecture cible — **PARTIEL**
La note `docs/syget_injs_lmd/PLAN_INTEGRATION_SYGET_INJS_LMD.md` décrit les rôles
(SYGET maître de la planification, Présences QR maître des pointages, INJS-LMD maître des
référentiels) et le contrat inter-modules. **Aucun schéma d'architecture cible unique**
(plateforme INJS-LMD + 2 modules) n'existe encore sous forme de livrable daté.

### 3. Corrections et sécurisation — **NON CONFORME**
- Les 20 tests annoncés (16 sécurité + 4 générateur) ne sont localisés dans aucun des deux dépôts.
  Ils ne peuvent donc pas être comptés comme livrés.
- Les points de revue C1 déjà traités dans SYGET (7/7, commits `1ff4097`, `2c4a3fc`) sont, eux,
  **couverts par des tests exécutés** : barrière atomique de reprise (3 tests dont un qui
  inspecte le SQL), `accuser()` exigeant `LIVRE`, acquittement tardif, archivage atomique,
  contrôle inverse du contrat OpenAPI.
- R-10 (idempotence du récepteur) reste **ouvert** : il dépend du récepteur Présences QR, hors
  du code SYGET.

### 4. Intégration SYGET — **NON CONFORME**
La documentation d'intégration existe (`PLAN_INTEGRATION_SYGET_INJS_LMD.md`,
`FICHE_INSTALLATION_TEMPS_1.md`, `RUNBOOK_INSTALLATION_TEMPS_1.md`), mais aucune preuve
d'installation réelle dans la plateforme INJS-LMD : pas de déploiement effectué, pas
d'environnement nommé côté INJS.

### 5. Synchronisation Présences QR — **NON VÉRIFIABLE** (côté réception)
Le producteur SYGET est prouvé (voir E2E ci-dessous). La réception n'est pas vérifiable : le
récepteur n'existe pas, le protocole n'est pas approuvé, et cinq réponses INJS manquent.

### 6. Recette isolée automatisée — **PARTIEL (SYGET : CONFORME, plateforme : NON CONFORME)**
- SYGET : suite complète verte sur SQLite ; job PostgreSQL jetable vert en CI ; **recette dédiée**
  `scripts/recette_e2e.sh` (base jetable, parcours joué, rapport produit) ; **cible de recette
  nommée** `deploy/recette/docker-compose.recette.yml` (projet `syget-recette`, base `tmpfs`,
  port `127.0.0.1` seulement, interopérabilité fermée) ; **exécution Docker réelle en CI**
  (workflow `Recette Docker`, exécution `46864196858` : montage, contrôles, démontage).
  Docker reste absent de l'environnement de travail ; la preuve vient du runner, pas d'une
  déclaration.
- **Manque** : une cible de recette côté plateforme INJS-LMD — `deploy/` du dépôt cible ne
  contient toujours que `production/`.

### 7. E2E avec preuves — **PARTIEL**
Preuve obtenue pour le tronçon SYGET → journal de reprise → consommateur déclaré :

| Étape | Observable |
|---|---|
| publication par l'API | séance → statut `PUBLIEE`, version 1 |
| refus sans jeton | `401` |
| remise nominale | `200`, champs contractuels présents |
| pas de double remise pendant le bail | `204` |
| acquittement | `200` (`APPLIQUE`) |
| file vidée après acquittement | `204` |
| acquittement rejoué | `200`, sans corruption |
| dépublication puis re-publication | version 3, nouvel `event_uid`, 2 événements remis |
| quarantaine | `409` `quarantaine_ouverte` |
| levée tracée | remise reprise |

Ce qui manque pour un E2E complet au sens du cahier des charges : **le récepteur Présences QR**.

### 8. Dossier de déploiement — **NON CONFORME**
`deploy/` ne contient que `production/`. Il n'existe **aucun dossier de recette** (compose,
variables, procédure d'installation et de retour arrière) et aucune cible nommée pour une
installation de recette.

### 9. Revue indépendante — **PARTIEL**
Une revue C1 a eu lieu et ses avis sont archivés sans reformulation (`AVIS_REVUE_C1.md`,
`AVIS_REVUE_C1_REPONSE.md`). La revue indépendante du **delta architectural** (plateforme
unique) n'a pas été demandée : le paquet de revue correspondant n'existe pas.

### 10. Mise en exploitation — **NON CONFORME (par construction)**
Aucune mise en exploitation n'a eu lieu ni ne doit avoir lieu sans autorisation explicite.
Aucune action n'a été tentée sur la production `https://injs.badge-qr-code.pro/`.

## D. Blocages et autorisations demandées (minimales)

| Blocage | Ce qu'il empêche | Demande précise |
|---|---|---|
| Docker absent de l'environnement de travail | Toute recette `docker compose` locale | **Contourné** : la recette s'exécute sur un runner GitHub disposant de Docker (workflow `Recette Docker`). Aucune demande d'accès ne reste nécessaire. |
| Aucune cible de recette dans `deploy/` | Recette isolée nommée, réversible | Décision d'hébergement de la recette (hôte + nom DNS) — relève de l'INJS, pas de l'implémentation |
| Récepteur Présences QR inexistant | E2E complet, protocole validé | Ouverture du dépôt/service récepteur et approbation du protocole |
| 20 tests annoncés introuvables | Comptage de la sécurisation livrée | Indiquer le dépôt/la branche qui les contient ; sans cela, ils ne peuvent pas être audités |

Aucune de ces demandes ne concerne un droit GitHub, un secret ou une dépense : elles portent
sur des éléments qui n'existent pas encore.

## E. Risques

1. **Risque de fausse conformité** : annoncer « sécurisé » à partir de 20 tests introuvables
   serait une déclaration non vérifiable. Ce document ne le fait pas.
2. **Risque de confusion de cible** : les workflows publient des images sans nommer
   d'environnement ; une image publiée n'est pas une mise en service.
3. **Risque de recette non représentative** : la recette est jouée sur SQLite ; PostgreSQL
   n'est couvert que par la CI jetable, Docker par rien.

## F. Ce qui est disponible aujourd'hui, sans attendre

- SYGET fonctionnel en temps 1 : planification, exports, interop **fermée** (verrou vérifié :
  9 contrôles OK, `401` sur les trois routes interop d'une base neuve).
- Producteur de synchronisation prouvé par un parcours E2E reproductible.
- Documentation d'installation et de retour arrière (fiche + runbook).
- Recette exécutable par un tiers en une commande : `bash scripts/recette_e2e.sh`.

## G. Limites de cet audit

- Il ne prouve rien sur la production : aucune commande n'a été exécutée contre
  `https://injs.badge-qr-code.pro/`.
- Il ne couvre pas la qualité du code INJS-LMD : le dépôt a été inspecté par son arborescence,
  pas audité fonctionnellement.
- Les mentions « public/privé » du dépôt cible viennent de l'API GitHub au moment de l'audit.

## H. Journal des preuves (reproductible)

```bash
git rev-parse --abbrev-ref HEAD && git log -1 --format=%H
gh api repos/JCKOUASSI/backend-injs2026 --jq '.default_branch, .pushed_at'
gh api repos/JCKOUASSI/backend-injs2026/contents/deploy --jq '.[].name'
gh api repos/JCKOUASSI/backend-injs2026/contents/.github/workflows --jq '.[].name'
gh api -X GET search/code -f q="repo:JCKOUASSI/backend-injs2026 filename:test_livrable" --jq .total_count
gh api -X GET search/code -f q="repo:JCKOUASSI/backend-injs2026 filename:test_mapping" --jq .total_count
docker version    # → command not found dans cet environnement
bash scripts/recette_e2e.sh
```
