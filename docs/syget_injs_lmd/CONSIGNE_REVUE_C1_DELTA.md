# Consigne : re-soumission du delta de correction (suite de la revue C1)

## Objet

Vous avez rendu un avis défavorable le 25/11/2026 sur un lot de 110 fichiers. Chaque objection
recevable a produit une modification **et un test**. Ce paquet ne contient que le delta : vous
n'avez pas à relire le lot initial.

## Contenu du paquet

| Fichier | Rôle |
|---|---|
| `CONSIGNE_REVUE_C1_DELTA.md` | la présente consigne |
| `MANIFESTE.json` | tailles et empreintes |
| `AVIS_REVUE_C1_REPONSE.md` | réponse point par point : ce qui est confirmé, corrigé, ou contesté |
| `revue-c1-delta.patch` | delta appliqué **par-dessus** le patch initial déjà examiné |

## Empreintes

```text
revue-c1-delta.patch
  taille   25 769 octets
  lignes   540
  SHA-256  a37c6b668c2b863fb6c6bccdab32db348a5d4aa72132defd929cba585fe8ca8f
```

Base du delta : `b75e638` (état que vous avez examiné). Tête : `1ff4097`. Aucune autre
modification n'est intercalée.

## Ce qui a changé, objection par objection

| Votre objection | Ce qui a été fait | Test à lire |
|---|---|---|
| Revendication périmée réécrivant `APPLIQUE`/`QUARANTAINE` | l'écriture conditionnelle revalide la génération, l'état **et** l'échéance du bail | `test_une_revendication_perimee_ne_peut_pas_ecraser_un_acquittement`, `..._sortir_de_quarantaine` |
| Acquittement sans remise préalable | `accuser()` exige l'état `LIVRE` | `test_acquittement_sans_revendication_refuse` |
| Quarantaine ne bloquant que sa ligne | suspension de tout le consommateur, `409` côté API | `test_une_quarantaine_suspend_toute_la_file`, `test_l_api_repond_409_pendant_la_suspension` |
| Purge en `ProtectedError` | la purge épargne toute ligne porteuse d'anomalie | `test_purge_ne_leve_pas_protectederror_sur_une_anomalie_resolue` |
| Test de contrat partiel | gestionnaire réellement défini + un succès exigé par opération | `tests/injs_lmd/test_contrat_openapi.py` |
| Portée des verrous trop large | formulation rectifiée dans la spécification | `SPECIFICATION_REPRISE_OUTBOX_V1.md` |
| Coût non tranché | non disputé : reste une décision INJS | — |

## Ce qui est demandé

1. Vérifier que chaque correction traite bien le mécanisme que vous avez décrit, et pas un cas
   voisin.
2. Chercher la **régression** : la comparaison-échange étendue peut-elle bloquer une reprise
   légitime ? Un test le couvre (`test_le_bail_expire_reste_revendicable`) ; le contester si
   insuffisant.
3. Dire si le durcissement de la quarantaine (suspension totale, `409`) vous paraît correct, ou
   disproportionné.
4. Signaler toute objection de votre avis initial qui, selon vous, **n'est pas** traitée.

## Ce qui n'est pas demandé

- Relire les 110 fichiers initiaux.
- Se prononcer sur les arbitrages INJS (rétention, volumétrie, activation).
- Déclarer le lot activable : `R-10` reste bloquant, l'avis reste défavorable jusqu'à nouvel avis.

## Compte rendu attendu

Un avis court suffit : par objection, « traitée / partiellement / non traitée », avec la raison.
Mentionner explicitement ce qui n'a pas été vérifié.
