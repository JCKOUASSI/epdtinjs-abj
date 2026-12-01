# Fiche de vérification — libellés « Niveau »

Cette fiche permet à un relecteur de constater lui-même, sur une base **jetable et
fictive**, que le vocabulaire « Grade » a bien été remplacé par « Niveau » dans
l'interface, et que seuls les identifiants techniques conservent `grade`.

## 1. Ce qu'il faut voir à l'écran

| Écran | URL | Libellé attendu | Ancien libellé |
|---|---|---|---|
| Liste des étudiants | `/auditeurs/` | colonne **Niveau** | Grade |
| Fiche étudiant | `/auditeurs/<pk>/` | bloc **NIVEAU-GROUPE**, valeur `A3-Groupe 1 A3` | GRADE-GROUPE |
| Formulaire étudiant | `/auditeurs/ajouter/` | champ **Niveau** | Grade |
| Import étudiants | `/auditeurs/import/` | « niveau (colonne `grade` ou `niveau`) » | « grade » seulement |
| Groupes d'une formation | `/groupes/formation/<pk>/` | colonne **Niveau**, options **Mixage des niveaux**, **Régénérer auto (par niveau ou avec mixage)** | grades |
| Membres d'un groupe | `/groupes/<pk>/membres/` | colonne **Niveau** | Grade |
| Fiche formation | `/formations/<pk>/` | colonne **Niveau**, champ **Niveaux administratifs** | Grades administratifs |
| Paramétrage | `/parametrage/` | `Niveau administratif A3 (historique) : 16h`, `Niveau administratif — tous (historique) : 20h`, `FAC / Niveau administratif — tous (historique)`, carte **Gérer les niveaux administratifs historiques**, et pour le référentiel INJS `Niveau — tous`, `FAC / Niveau — tous` | `Grade …` |
| Export planning (feuille `Formateurs`) | `/seances/formation/<pk>/export/?format=formateurs` | en-tête **Niveau** | Grade |
| Export étudiants (feuille `Auditeurs`) | `/formations/<pk>/export/auditeurs/` | en-têtes **Niveau**, **Niveau-Groupe** | Grade, Grade-Groupe |

La coexistence `Niveau administratif … (historique)` / `Niveau …` est volontaire : elle
empêche de confondre l'ancienne règle administrative avec la règle académique INJS-LMD
(voir **R-15** et [GUIDE_TERMINOLOGIE_UI.md](GUIDE_TERMINOLOGIE_UI.md)).

## 2. Reproduction locale (copie jetable, données fictives)

```bash
# 1. Copie hors du dépôt de travail, pour ne rien laisser dans l'arbre Git.
mkdir -p /tmp/syget-demo && tar --exclude='./.git' --exclude='./.tmp' \
  --exclude='__pycache__' --exclude='./test.sqlite3' -cf - . | tar -xf - -C /tmp/syget-demo

# 2. Environnement local SQLite (aucune base réelle, aucun accès réseau).
cd /tmp/syget-demo
export DJANGO_USE_SQLITE=1 DJANGO_SECRET_KEY=demo-locale DEBUG=1 ALLOWED_HOSTS='*'
export DJANGO_ALLOW_IFRAME=1 DJANGO_IFRAME_COOKIES=1 DJANGO_TRUST_PROXY_SSL=1
export CSRF_TRUSTED_ORIGINS='https://*.e2b.app'

python manage.py migrate --noinput
python manage.py shell -c "exec(open('seed_niveau_demo.py').read())"
DJANGO_SUPERUSER_USERNAME=demo DJANGO_SUPERUSER_EMAIL=demo@exemple.injs \
  DJANGO_SUPERUSER_PASSWORD='Demo-Niveau-2026' python manage.py createsuperuser --noinput
python manage.py runserver 0.0.0.0:8010
```

> **Ne pas servir la démonstration depuis l'arbre de travail.** Les réglages SQLite
> désignent `test.sqlite3` à la racine du dépôt, fichier que `pytest` recrée puis supprime
> à chaque exécution. Un serveur laissé actif sur cette base répond alors
> `OperationalError: no such table: auth_user` à la connexion, alors que le code est sain.
> Constaté le 2026-12-01 sur l'aperçu du port 8000, qui tournait depuis le dépôt ; la
> démonstration a été relancée depuis une copie privée
> (`git archive HEAD | tar -x -C /tmp/syget-demo-src`) disposant de sa propre base.

Le script `seed_niveau_demo.py` tient en quelques dizaines de lignes : il crée un type de
formation `FAC`, un module, une période, un groupe « Groupe 1 A3 », trois niveaux
administratifs (`A3`, `A4`, `B3`), les règles historiques `A3`/`tous`, un niveau académique
`L1`, puis quatre étudiants fictifs (`DEMO-0001` à `DEMO-0004`) inscrits et rattachés au
groupe. Il est fourni ci-dessous pour que la vérification reste reproductible sans dépôt
externe.

```python
from datetime import date

from apps.auditeurs.models import Auditeur
from apps.formations.models import Formation, FormationModule, FormationPeriode, Formateur, Inscription
from apps.groupes.models import Groupe, GroupeAuditeur
from apps.injs_lmd.models import NiveauRef
from apps.parametrage.models import Grade, ModuleTypeFormation, ModuleTypeFormationNiveau
from apps.referentiels.models import Module, Specialite, TypeFormation

specialite, _ = Specialite.objects.get_or_create(code="CG", defaults={"libelle": "Culture générale"})
type_formation, _ = TypeFormation.objects.get_or_create(
    code="FAC", defaults={"libelle": "Formation des agents de catégorie"}
)
formateur, _ = Formateur.objects.get_or_create(
    numero="F-0001", defaults={"nom": "Koffi", "prenom": "Adjoua", "organisation": "CPFAE"}
)
formateur.specialites.add(specialite)
module, _ = Module.objects.get_or_create(
    titre="Culture Civique", defaults={"specialite": specialite, "actif": True}
)

formation, _ = Formation.objects.get_or_create(
    intitule="Vague FAC 2026",
    defaults={
        "type_formation": type_formation,
        "vague": "2026",
        "date_debut": date(2026, 1, 12),
        "date_fin": date(2026, 3, 27),
    },
)
periode, _ = FormationPeriode.objects.get_or_create(
    formation=formation,
    libelle="Période 1",
    defaults={"date_debut": date(2026, 1, 12), "date_fin": date(2026, 2, 20), "ordre": 1},
)
formation_module, _ = FormationModule.objects.get_or_create(
    formation=formation, periode=periode, module=module,
    defaults={"volume_horaire": 16, "grade_cible": "A3"},
)

for libelle, ordre in (("A3", 1), ("A4", 2), ("B3", 3)):
    Grade.objects.get_or_create(libelle=libelle, defaults={"ordre": ordre, "actif": True})
ModuleTypeFormation.objects.get_or_create(
    module=module, type_formation=type_formation, grade_cible="A3",
    defaults={"volume_horaire_defaut": 16},
)
ModuleTypeFormation.objects.get_or_create(
    module=module, type_formation=type_formation, grade_cible="",
    defaults={"volume_horaire_defaut": 20},
)
niveau_l1, _ = NiveauRef.objects.get_or_create(
    code="L1", defaults={"libelle": "Licence 1", "ordre": 1, "actif": True}
)
ModuleTypeFormationNiveau.objects.get_or_create(
    module=module, type_formation=type_formation, niveau=niveau_l1, semestre=None,
    defaults={"volume_horaire_defaut": 20},
)

groupe, _ = Groupe.objects.get_or_create(
    formation=formation, nom="Groupe 1 A3", defaults={"max_auditeurs": 25}
)
for matricule, nom, prenom, genre, categorie, niveau in [
    ("DEMO-0001", "Kouassi", "Aya", "F", "A", "A3"),
    ("DEMO-0002", "Traoré", "Bakary", "M", "A", "A3"),
    ("DEMO-0003", "N'Guessan", "Chantal", "F", "B", "A4"),
    ("DEMO-0004", "Diomandé", "Serge", "M", "B", "B3"),
]:
    auditeur, _ = Auditeur.objects.get_or_create(
        matricule=matricule,
        defaults={
            "nom": nom, "prenom": prenom, "genre": genre,
            "categorie": categorie, "grade": niveau,
        },
    )
    Inscription.objects.get_or_create(
        formation=formation, formation_module=formation_module, auditeur=auditeur,
        defaults={"date_inscription": date(2026, 1, 5)},
    )
    GroupeAuditeur.objects.get_or_create(groupe=groupe, auditeur=auditeur)
```

## 3. Résultat observé (25 novembre 2026)

Vérification faite sur une copie jetable, base SQLite créée pour l'occasion, session
authentifiée avec un compte fictif superutilisateur :

| Contrôle | Résultat |
|---|---|
| `/auditeurs/` | `200`, colonne `Niveau`, en-têtes `N° Inscription / Nom / Prénom(s) / Genre / Catégorie / Niveau / Concours`, aucune occurrence du mot « Grade » |
| `/auditeurs/1/` | `200`, bloc `NIVEAU-GROUPE`, valeur `A3-Groupe 1 A3` |
| `/groupes/formation/1/` | `200`, `Niveau`, `Mixage des niveaux`, `par niveau`, `Régénérer auto` |
| `/formations/1/` | `200`, trois occurrences de `Niveau`, aucune de « Grade » |
| `/parametrage/` | `200`, `Niveau administratif — tous (historique) : 20h`, `Niveau administratif A3 (historique) : 16h`, `Niveau — tous`, `FAC / Niveau administratif…`, `Gérer les niveaux administratifs historiques` |

Ces constats complètent les tests automatisés (`tests/test_terminologie_ui.py`), qui
vérifient les mêmes chaînes sans navigateur.

## 4. Ce qui reste volontairement en `grade`

Champs et colonnes (`Auditeur.grade`, `FormationModule.grade_cible`, propriété
`grade_groupe`), modèle `parametrage.Grade`, permissions `*.grade`, URLs
`/parametrage/grades/…`, clés d'API, en-tête d'import `grade` (avec alias `niveau`),
docstrings et journaux internes. Aucun de ces éléments n'est affiché à l'utilisateur.
