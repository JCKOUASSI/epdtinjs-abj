# Consigne : troisième passage (delta 2)

## Objet

Second avis reçu : **état non activable**, avec sept points restants. Ce paquet contient la
réponse et le delta correspondant. Vous n'avez pas à relire le lot initial ni le delta 1.

## Contenu

| Fichier | Rôle |
|---|---|
| `CONSIGNE_REVUE_C1_DELTA2.md` | la présente consigne |
| `MANIFESTE.json` | tailles et empreintes |
| `AVIS_REVUE_C1_REPONSE_2.md` | réponse aux sept points |
| `revue-c1-delta2.patch` | delta depuis `1ff4097`, **documents inclus** |

## Empreintes

```text
revue-c1-delta2.patch
  taille   48 363 octets
  lignes   797
  SHA-256  4fea940f2cf9c6eba20755b89491ff5d7366cb21aa8ed628949c7264be5c642c
```

Base `1ff4097`, tête `2c4a3fc`, 12 fichiers dont les documents — l'absence des documents dans le
delta précédent était une erreur d'empaquetage, reconnue et corrigée ici.

## Réponse aux sept points, en une ligne chacun

| Votre point | Réponse |
|---|---|
| 1. R-10 bloquant | accepté, non contesté, rien ne prétend le contraire |
| 2. Barrière non atomique | corrigée : `NOT EXISTS` dans le même `UPDATE` ; ma première tentative était faussement atomique, son test l'a montré |
| 3. Accusé après expiration | décision : accepté tant que la génération est courante, refusé ensuite ; deux tests |
| 4. Documents absents du paquet | erreur d'empaquetage reconnue ; ce delta inclut les documents |
| 5. Contrat encore partiel | ajout du contrôle inverse (codes produits par la vue) ; schémas complets toujours non comparés, écrit comme limite |
| 6. Rétention des traces | archivage JSON avant purge ; stockage et durée restent à décider par l'exploitant |
| 7. Volumétrie | accepté, décision INJS |

## Ce qui est demandé

1. Vérifier que la barrière est bien dans l'écriture, et pas seulement dans la lecture.
2. Dire si l'arbitrage sur l'accusé tardif vous paraît acceptable, ou s'il faut la lecture
   inverse — et dans ce cas, assumer les rejeux qu'elle provoque.
3. Dire si l'archivage avant purge suffit à régler votre point 6, ou s'il manque une pièce
   (chiffrement, dépôt hors site, durée).
4. Confirmer que les documents annoncés sont bien désormais dans le paquet.

## Ce qui n'est pas demandé

- Relire le lot initial.
- Trancher la volumétrie ou la rétention institutionnelle.
- Déclarer le lot activable : `R-10` reste bloquant.

## Compte rendu attendu

Un avis court, point par point : « traité / partiellement / non traité », avec la raison. Indiquer
ce qui n'a pas été vérifié.
