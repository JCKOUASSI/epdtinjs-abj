# Audit de l'application SYGET — constat et corrections (25/11/2026)

> **Périmètre** : application SYGET exécutée sur l'aperçu (`http://127.0.0.1:8000`, base SQLite
> jetable, code du commit `6e65087`), plus l'analyse statique du code et des dépendances.
> **Hors périmètre** : la production `https://injs.badge-qr-code.pro/` — aucune requête ne lui a
> été adressée.
>
> **Statuts** : CONFORME · PARTIEL · NON CONFORME · NON VÉRIFIABLE. Un point « non vérifiable »
> n'est pas compté comme conforme.

## 1. Méthode

| Contrôle | Outil | Ce qu'il mesure |
|---|---|---|
| Matrice d'accès | requêtes HTTP sans suivre les redirections | qui atteint quoi sans être connecté |
| Configuration de production | `manage.py check --deploy` (mode production, base factice) | réglages de sécurité réellement appliqués |
| Analyse statique | `bandit -ll` (sévérité moyenne et haute) | motifs dangereux dans le code |
| Dépendances | `pip-audit -r requirements.txt` | vulnérabilités connues des paquets |
| Contenu livré | décompression des archives servies par `/livrables/` | ce qui sort réellement de l'application |
| Latence | mesure de chaque requête | ordre de grandeur, sans charge |

## 2. Résultats mesurés

### 2.1 Matrice d'accès (premier saut, redirections non suivies)

| Route | Anonyme | Connecté | Lecture |
|---|---|---|---|
| `/` | 302 → `/login/` | 302 | conforme |
| `/accueil/` | 302 → `/login/?next=…` | 200 | conforme |
| `/parametrage/`, `/formations/`, `/auditeurs/`, `/simulation/` | 302 → login | 200 | conforme |
| `/admin/` | 302 → `/admin/login/` | 200 | conforme |
| `/api/formations/`, `/api/openapi.yaml` | 302 → login | 200 | conforme |
| `/api/interop/seances/`, `/api/interop/evenements/`, `/api/interop/reprise/evenements/` | **401** | 401 | conforme (jeton exigé) |
| **`/livrables/`** | **200** | 200 | **non conforme — corrigé** |
| **`/livrables/telecharger/<slug>/`** | **200 (fichier)** | 200 | **non conforme — corrigé** |
| `/referentiels/`, `/groupes/`, `/seances/`, `/injs-lmd/` | 404 | 404 | pas de page d'index (sous-routes uniquement) |

### 2.2 Ce que `/livrables/` laissait sortir sans authentification

| Archive | Taille servie | Contenu notable |
|---|---|---|
| `01_code_source_SYGET_INJS.zip` | 456 307 o | code source complet |
| `02_copie_complete_SYGET_INJS.zip` | 977 621 o | **`test.sqlite3` de 552 960 o** + fixtures + `.env` |
| `03_captures_ecran_modules_SYGET_INJS.zip` | 1 801 940 o | captures d'écran |

Inspection de la base contenue dans l'archive n° 2 :

- `auth_user` : 2 comptes, mots de passe **hachés** (`pbkdf2_sha256`), 1 superutilisateur ;
- `django_session` : 10 sessions ;
- `auditeurs_auditeur` : **40 enregistrements** avec colonnes à caractère personnel
  (`matricule`, `email`, `telephone_1`, `telephone_2`, `date_naissance`, `lieu_naissance`) ;
  les 40 lignes examinées portent des marqueurs de données **synthétiques** (`auditeur`, `exemple`),
  donc **aucune personne réelle identifiée** — le risque est réel dans le mécanisme, pas dans ces données ;
- `.env` embarqué : 2 clés seulement (`DJANGO_USE_SQLITE`, `ALLOWED_HOSTS`), **aucun secret**.

### 2.3 Analyse statique et dépendances

| Contrôle | Résultat |
|---|---|
| `bandit -ll` (sévérité ≥ moyenne) | **1 constat** : `B310 urlopen` dans `apps/injs_lmd/services/injs_connector.py:245` |
| `pip-audit` sur 34 paquets | **0 vulnérabilité connue** |
| `check --deploy` (production) | **0 avertissement propre** ; le seul avertissement observé (W009) provenait de la clé de test utilisée pour l'audit |
| `ruff` / `black` | propres |

Précision sur le constat bandit : la méthode concernée (`_default_fetch`) **n'est jamais appelée**
par le code de production (client de réconciliation qui travaille sur des enregistrements fournis).
Le risque était donc latent, pas actif.

### 2.4 Latence (aperçu local, base SQLite, sans charge)

Pages : 2 à 12 ms. Interop sans jeton : 2 ms. Ces valeurs ne préjugent **pas** du comportement
sous charge ni sous PostgreSQL : elles servent seulement à constater l'absence de blocage évident.

## 3. Constats et suites

| # | Constat | Gravité | Statut |
|---|---|---|---|
| F1 | Téléchargement anonyme des livrables, dont une copie de base pré-remplie | **élevée** | **corrigé** : `LoginRequiredMixin` sur l'index et le téléchargement ; vérifié en direct (302 anonyme, 200 connecté) ; 5 tests ajoutés |
| F2 | Le paquet de livraison embarque une base SQLite et 2 comptes | moyenne | **corrigé côté accès** ; risque résiduel si un jour le paquet est régénéré depuis une base réelle → règle inscrite ci-dessous |
| F3 | 17 Mo de binaires suivis dans un dépôt **public**, donc présents dans l'historique | moyenne | **partiellement corrigé** : fichiers retirés du suivi, `.gitignore` et `.dockerignore` complétés ; la purge de l'historique est **à décider** (voir §5) |
| F4 | `urlopen` sans liste blanche de schémas (code mort) | faible | **corrigé** : seuls `http`/`https` acceptés, 6 tests |
| F5 | `/livrables/` n'avait **aucun test** | faible | **corrigé** : 5 tests de contrôle d'accès |
| F6 | Pas de page d'index pour `/referentiels/`, `/groupes/`, `/seances/`, `/injs-lmd/` (404) | faible | **à confirmer** : les applications n'exposent que des sous-routes ; aucun lien mort constaté depuis la navigation |
| F7 | **Aucune limitation des tentatives de connexion** | moyenne | **non corrigé** : voir §4 |
| F8 | Analyses : `pip-audit` 0 vulnérabilité, `check --deploy` propre | — | conforme, à rejouer à chaque montée de version |
| F9 | Absence de test de charge, de test TLS réel et de test d'intrusion | — | **non vérifiable** dans cet environnement |

## 4. F7 — absence de limitation des tentatives de connexion

Constat mesuré : `/login/` accepte un nombre illimité de tentatives ; aucun paquet de limitation
(`django-axes`, `django-ratelimit`) n'est installé. Conséquence : une attaque par dictionnaire
contre un compte privilégié n'est freinée par rien d'autre que la robustesse du mot de passe.

Pourquoi ce n'est pas corrigé dans ce lot : la parade (verrouillage de compte ou temporisation par
adresse) change le comportement d'exploitation — nombre de tentatives, durée de blocage, procédure
de déblocage pour un utilisateur légitime. Ce sont des paramètres de service qui doivent être
choisis et annoncés, pas devinés. La correction est donc **prête à être implémentée** (middleware
à compteur en cache, seuils paramétrables, tests) dès que les seuils sont arrêtés.

## 5. Décisions qui appartiennent au commanditaire

1. **Purge de l'historique Git** : les archives livrées restent accessibles dans l'historique du
   dépôt public même après retrait du suivi. Leur suppression définitive exige une réécriture
   d'historique (`git filter-repo`) puis un `push --force`, donc une fenêtre d'indisponibilité et
   l'accord explicite du propriétaire du dépôt. Rien n'a été fait en ce sens.
2. **Politique d'accès aux livrables** : l'accès est désormais réservé aux comptes connectés.
   Si le besoin est un accès client sans compte, la bonne réponse est un lien signé à durée limitée,
   pas un retour à l'accès anonyme.
3. **Contenu des paquets livrés** : ne jamais régénérer l'archive « copie complète » depuis une base
   contenant des données réelles ; les fixtures synthétiques suffisent pour une démonstration.

## 6. Corrections apportées dans ce lot

| Fichier | Changement | Preuve |
|---|---|---|
| `config/livrables_views.py` | `LoginRequiredMixin` + `LIVRABLES_DIR` configurable | 5 tests, vérification HTTP en direct |
| `apps/injs_lmd/services/injs_connector.py` | liste blanche de schémas (`http`/`https`) | 6 tests |
| `tests/test_livrables_acces.py` | contrôle d'accès (anonyme/connecté/404) | vert |
| `tests/injs_lmd/test_connecteur_schema_url.py` | refus `file:`, `ftp:`, `data:`, chemin relatif | vert |
| `.gitignore`, `.dockerignore` | `livrables_syget/` exclu | — |

## 7. Reproduire cet audit

```bash
# matrice d'accès (aperçu local)
curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' http://127.0.0.1:8000/livrables/
curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' http://127.0.0.1:8000/accueil/

# configuration de production
DJANGO_USE_SQLITE=0 DJANGO_PRODUCTION=1 DJANGO_SECRET_KEY='…50 caractères…' \
ALLOWED_HOSTS=injs.example POSTGRES_DB=x POSTGRES_USER=x POSTGRES_PASSWORD=x \
POSTGRES_HOST=x POSTGRES_PORT=5432 python manage.py check --deploy

# code et dépendances
bandit -r apps config shared -x "*/migrations/*,*/tests/*" -ll
pip-audit -r requirements.txt
```

## 8. Limites

- Audit réalisé sur une base **SQLite** de démonstration : les comportements PostgreSQL ne sont
  couverts que par la CI jetable.
- Aucune mesure de charge, aucune vérification TLS réelle, aucune tentative d'intrusion active.
- L'analyse statique ne remplace pas une revue de code ligne à ligne ; elle ne prouve pas
  l'absence de vulnérabilité, elle constate l'absence de motifs connus.
- Les 40 enregistrements personnels examinés sont synthétiques : ce constat ne dit rien de la
  qualité des données réelles de l'INJS.
