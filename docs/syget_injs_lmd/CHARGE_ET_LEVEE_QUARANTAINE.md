# Charge de la reprise Outbox et levée de quarantaine

Compte rendu des points A3 et A7 du [backlog](BACKLOG_AVANT_IMPLANTATION.md), exécutés le
25/11/2026 sur base SQLite jetable, données fictives.

## 1. Mesure de charge du pull (A3)

Commande : `manage.py mesurer_charge_outbox --evenements 5000 --pulls 5`
(base jetable via `DJANGO_SQLITE_PATH`, machine de développement, SQLite).

| Étape | Durée | Requêtes | Éléments |
|---|---|---|---|
| Premier pull (création du journal) | 559 ms | 155 | 100 |
| Pull suivant (bail expiré) | 164 ms | 102 | 100 |
| Pull suivant | 200 ms | 102 | 100 |
| Pull suivant | 165 ms | 102 | 100 |
| Pull suivant | 164 ms | 102 | 100 |
| Acquittement | 2,6 ms | 4 | 1 |

**Coût structurel** : 1 requête de sélection + 1 mise à jour conditionnelle par événement servi
(le *fencing* par génération), soit ≈ 1,6 ms par événement sur cette machine.
**Premier pull** : +53 requêtes pour la création du journal (insertion en lot).

### Défaut trouvé et corrigé pendant la mesure

La première exécution donnait **302 requêtes par page** : après chaque mise à jour conditionnelle,
le service relisait la ligne (`refresh_from_db`). Les valeurs venant d'être écrites sont désormais
reportées en mémoire — **302 → 102 requêtes**, 250 ms → 165 ms. Aucun test de comportement n'a
changé : seules des requêtes de lecture redondantes ont disparu.

### Ce que cette mesure ne dit pas

- Elle ne dit rien de PostgreSQL en production, ni d'un disque lent, ni d'un réseau.
- Elle ne mesure pas la génération de planning : ce coût est déjà chiffré par
  `tests/seances/test_performance_planification.py` (28/39, 30/33, 82/197 requêtes, ≈ 16 par séance).
- Elle ne donne **aucune capacité garantie** : c'est un point de comparaison reproductible.

Un test (`tests/injs_lmd/test_charge_outbox.py`) verrouille l'ordre de grandeur : le coût par page
doit rester linéaire, et une régression de type N+1 échoue immédiatement.

## 2. Levée de quarantaine (A7)

Avant : la quarantaine était conservatoire, sans outil de levée — la « décision humaine » restait
une intention. Désormais :

```bash
python manage.py reprise_outbox \
  --lever <event_uid> --consommateur presences-qr \
  --motif "conflit arbitré" --decideur "responsable interop"
```

- **Motif et décideur obligatoires** : sans eux, la levée est refusée (aucune dérogation par défaut).
- Le couple repasse en `A_LIVRER`, le bail est libéré, le motif de levée est conservé dans la trace.
- Les anomalies ouvertes du couple sont **résolues** avec l'horodatage et le nom du décideur
  (nouveau champ `resolu_par`, migration additive `injs_lmd.0011`).
- Une levée sur un couple qui n'est pas en quarantaine est refusée (`QuarantaineNonLevable`) :
  on ne « lève » pas un état qui n'existe pas.

Reste explicitement hors périmètre : une interface web de levée, et une politique de double
validation. Si INJS l'exige, c'est un ajout, pas une correction.

## 3. Ordre des opérations (A4, R-13 / R-18)

Un test (`tests/injs_lmd/test_migrations_additives_reprise.py`) vérifie désormais, à chaque
exécution :

- aucune suppression de modèle ou de champ dans les migrations du lot (`0004` → `0011`) ;
- aucune opération destructive hors exceptions documentées (prototype de test en `0007`,
  élargissement de colonne en `0009`) ;
- toute migration de données possède un retour arrière déclaré ;
- les migrations `0010` et `0011` de la reprise sont **purement additives** ;
- un élargissement de colonne ne réduit jamais sa longueur ;
- le plan de migration est linéaire (aucune migration appliquée deux fois).

**Conséquence d'exploitation** : appliquer les migrations **avant** de démarrer la nouvelle
application. Revenir en arrière sur `0010`/`0011` ne détruit aucune donnée métier, mais supprime le
journal de reprise — donc l'état de livraison par consommateur : à ne faire qu'après avoir accepté
de repartir du pull historique, avec son trou d'ordre de commit.
