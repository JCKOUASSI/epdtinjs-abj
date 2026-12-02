# Note de décision : ce qui reste à trancher avant toute activation

État au 25/11/2026. Le travail technique est arrêté à un point stable : trois avis indépendants,
tous défavorables à l'activation, chacun suivi de corrections vérifiées. **Ce qui bloque désormais
n'est plus du code.** Cette note ne propose pas de trancher à la place d'INJS : elle met les trois
décisions en forme pour qu'elles puissent l'être.

## Décision 1 — Volume d'événements à traiter

**Pourquoi elle est nécessaire.** Toutes les mesures sont locales et séquentielles. Sans volume
cible, personne ne peut dire si le dimensionnement est suffisant, y compris le relecteur qui l'a
explicitement refusé deux fois.

**Ce qui est mesuré aujourd'hui, sur une machine de développement :**

| Mesure | Valeur |
|---|---|
| Page de 100 événements, 5 000 au total | **102 requêtes SQL**, 164–200 ms |
| Coût par événement | ≈ 1,6 ms |
| Plafond de page configurable | 300 (`INTEROP_REPRISE_LIMITE_MAX`) |

**Ce qu'INJS doit fournir :** le nombre de séances publiées par jour en pointe, le nombre
d'étudiants attendus par séance, et la taille moyenne d'un événement. Ces trois chiffres donnent
le volume quotidien et la taille de page utile.

**Conséquence si la décision est reportée :** l'activation reste impossible ; les mesures
existantes ne sont pas transposables.

## Décision 2 — Fenêtre de rétention du journal

**Pourquoi elle est nécessaire.** La rétention détermine pendant combien de temps un consommateur
peut reprendre après une panne, et à partir de quand une trace est archivée.

**État du code :** défaut **90 jours**, plancher de sécurité **7 jours** (une valeur inférieure est
ramenée à 7), purge jamais déclenchée sans commande explicite, archiving préalable des anomalies
résolues.

**Ce qu'INJS doit trancher :**

| Question | Options | Conséquence |
|---|---|---|
| Durée de reprise acceptable après panne | 7 / 30 / 90 jours | en deçà, une panne longue devient une perte de reprise |
| Conservation des traces de quarantaine levée | 1 an / 5 ans / indéfinie | au-delà de la fenêtre, elles quittent la base pour un fichier JSON |
| Lieu et protection de l'archive | serveur applicatif / stockage dédié / hors site | l'archive n'est ni chiffrée ni transférée automatiquement |

**Point d'attention :** l'archive des anomalies contient des identifiants de séance et de
consommateur, pas de données personnelles d'étudiants. Sa durée de conservation reste une décision
d'établissement.

## Décision 3 — Conditions d'activation

**Pourquoi elle est nécessaire.** Trois verrous protègent la voie de reprise : drapeau faux, liste
de consommateurs vide, déclaration explicite. Les ouvrir est un geste d'exploitation, pas un
déploiement.

**Ce qu'INJS doit écrire noir sur blanc** — les cinq réponses déjà demandées, toujours absentes :

1. l'idempotence attendue côté récepteur (que se passe-t-il si le même événement arrive deux fois) ;
2. l'identité utilisée pour appeler l'API et sa rotation ;
3. la rétention retenue (décision 2) ;
4. le comportement attendu du push existant pendant la transition ;
5. qui décide d'une levée de quarantaine, et avec quelle trace.

**Sans ces cinq réponses, l'activation serait une décision technique prise à la place d'un
responsable métier.** C'est précisément ce que ce dossier refuse de faire.

## Mise en service partielle, possible sans ces décisions

SYGET peut être installé **pour lui-même** (planification, séances, exports) avec l'interop fermée :
c'est l'objet de la [fiche d'installation « temps 1 »](FICHE_INSTALLATION_TEMPS_1.md), qui s'appuie
sur un contrôle vérifiable (`manage.py verifier_isolement_interop`, code de sortie 0 = isolé). Cela
n'engage ni le protocole de reprise ni le raccordement.

## Ce qui n'attend aucune décision

| Élément | État |
|---|---|
| Code, tests, migrations | livrés, 2 302 tests SQLite, 1 695 PostgreSQL, CI verte |
| Trois avis indépendants | reçus, archivés tels quels, défavorables |
| Corrections issues des avis | livrées avec un test par objection |
| Restauration vérifiée | SQLite et PostgreSQL, sur clusters/base jetables |
| Contrat d'API | confronté au code, dérive corrigée |
| PR #2 | **brouillon**, non fusionnée, non déployée |

## Ce que je recommande, dans l'ordre

1. **Réunion courte sur les décisions 1 et 2** — deux chiffres et une durée. Sans elles, aucun
   relecteur ne pourra conclure, et un quatrième avis coûterait du temps pour rien.
2. **Transmettre le troisième paquet de revue** en parallèle, avec la question posée sur l'accusé
   tardif : c'est la seule objection qui appelle un arbitrage, pas un correctif.
3. **Ne rien activer** avant les deux premières étapes. Le coût de l'attente est un retard ; le
   coût d'une activation prématurée est une double application d'événements chez le destinataire.

## Ce que cette note ne prétend pas

- Elle ne remplace ni un E2E, ni l'accord du destinataire sur le protocole.
- Elle ne lève pas R-10 : la reprise garantit la remise, jamais l'application unique.
- Elle ne fixe aucune des trois valeurs : elle expose ce qu'elles changent.
