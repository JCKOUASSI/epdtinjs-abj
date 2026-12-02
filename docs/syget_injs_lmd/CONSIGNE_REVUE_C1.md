# Consigne : revue indépendante C1 du lot reprise Outbox et du backlog A

## Objet et statut

Cette consigne accompagne un **paquet de revue hors ligne**, pas une autorisation de connexion ni
un accès à un quelconque environnement. Rien n'a été déployé, rien n'est fusionné : le travail
existe sur une branche et dans une pull request **en brouillon**.

La revue demandée porte sur du **code et des tests**, pas sur une exécution en production. Aucun
service ne doit être contacté, aucun serveur démarré.

## Contenu du paquet

Exactement quatre fichiers ordinaires :

| Fichier | Rôle |
|---|---|
| `CONSIGNE_REVUE_C1.md` | la présente consigne |
| `MANIFESTE.json` | noms, tailles et empreintes des fichiers du paquet |
| `REVUE_C1.md` | dossier de revue : commandes, résultats mesurés, points à challenger, ce qui n'est pas prouvé |
| `revue-c1-code.patch` | delta cumulatif du périmètre code, base `776d1516` |

Aucune base de données, aucun journal, aucun secret, aucune donnée personnelle. Les fixtures du
code sont fictives.

## Empreintes à vérifier avant lecture

Communiquées **séparément** de la pièce jointe, à comparer aux octets réellement reçus :

```text
revue-c1-code.patch
  taille   1 780 289 octets
  lignes   40 116
  SHA-256  1790b1ca8cf16e7b2d0fd69017517de5077ebf68611907f73fd5e480ef51b749
```

Une empreinte vérifie la concordance des octets, pas leur provenance. Vérifier aussi l'absence de
chemins absolus, de `..`, de liens symboliques et d'entrées chiffrées dans l'archive ; ne pas
utiliser d'extraction générale, lire les seuls fichiers attendus ; ne remplacer aucun fichier
existant ; en cas d'écart, s'arrêter et le rapporter.

## Périmètre exact du patch

Base `776d151693d6f49273dcd3c3681f5dff3801dd16`, tête `bd7b20bf43b13a37d56817957e53b9df927c8754`,
**110 fichiers** modifiés ou ajoutés, **39 291 insertions**, **18 suppressions**, limités à :

```text
apps/injs_lmd/            journal de reprise, API, commandes, services
tests/injs_lmd/           tests du lot, dont courses PostgreSQL
scripts/                  répétitions de restauration, suite PostgreSQL jetable
config/settings.py        réglages (fuseau, libellés d'export, chemin SQLite dédié)
docs/openapi.yaml         contrat publié
```

Hors périmètre, volontairement : les autres applications métier, les documents de décision, les
archives antérieures. Le patch ne s'applique ni par-dessus un autre patch ni dans un arbre de
travail existant : son éventuelle application de vérification se fait dans une copie synthétique
neuve, hors dépôt.

## Ce qui est demandé

1. **Contrôler le fencing.** `revendiquer()` incrémente une génération ; un acquittement d'une
   génération antérieure doit être refusé. Chercher tout chemin qui contournerait ce contrôle :
   écriture directe, purge, restauration, levée de quarantaine.
2. **Contrôler les trois verrous d'activation** : drapeau `INTEROP_REPRISE_OUTBOX_ACTIVE` faux par
   défaut, liste `INTEROP_REPRISE_CONSOMMATEURS` vide, déclaration explicite par commande.
   Existe-t-il un chemin qui sert un événement sans les trois ?
3. **Contrôler la quarantaine** : un état incohérent bloque-t-il la suite du consommateur, et la
   levée exige-t-elle bien motif **et** décideur ?
4. **Contrôler le contrat** : `tests/injs_lmd/test_contrat_openapi.py` compare le document au
   montage réel. Les écarts qu'il a révélés sont-ils correctement corrigés ?
5. **Contrôler le coût** : une sélection et une mise à jour conditionnelle par événement, mesurées
   à ~1,6 ms par événement sur la machine de développement. Est-ce acceptable pour la volumétrie
   annoncée par INJS ?
6. **Dire ce qui bloque** : parmi les points listés « non prouvés » dans `REVUE_C1.md` (R-10,
   volumétrie, couverture résiduelle, courses, restauration de production), lesquels sont
   rédhibitoires pour une mise en service ?

Les arbitrages institutionnels (rétention, volumétrie, validation du contrat, activation) ne sont
**pas** de votre ressort et ne doivent pas être tranchés à notre place.

## Ce qui ne doit pas être fait

- Aucune connexion à un service, aucune écriture en base, aucun déploiement.
- Ne pas lancer la suite complète : elle demande un environnement Python complet et environ
  onze minutes, et elle n'apporte rien à la revue statique.
- Ne pas modifier le code reçu pour « faire passer » un test : signaler, ne pas corriger.
- Ne pas considérer les rapports de tests fournis comme une preuve de bon fonctionnement en
  production.

## Compte rendu attendu

Pour chaque point : ce qui a été vérifié, ce qui n'a pas pu l'être, et le verdict
(conforme / à corriger / bloquant). Joindre les empreintes obtenues et signaler toute divergence
avec le manifeste. Une fiche de forme libre suffit ; l'essentiel est que le désaccord soit écrit.
