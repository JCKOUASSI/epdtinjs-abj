# Transmettre le dossier de revue C1 : mode d'emploi

Objet : rendre la revue indépendante possible **sans donner d'accès** au dépôt, sans déployer, sans
rien activer. Le paquet est autonome et vérifiable.

## Le paquet

| Élément | Valeur |
|---|---|
| Archive | `artifacts/revue-c1/transmission-revue-c1.zip` |
| Taille | **332773 octets** |
| SHA-256 | **`2d4102c74c3a08e96b14750e6199a77bf70b333e5a0c4e141ffe991f669fe65e`** |
| Contenu | `CONSIGNE_REVUE_C1.md` (4910 o), `REVUE_C1.md` (5497 o), `revue-c1-code.patch` (1780289 o), `MANIFESTE.json` (885 o) |
| Patch | base `776d1516`, tête `bd7b20b`, 110 fichiers, 39 291 insertions, 18 suppressions |

Le patch couvre le périmètre code seul : `apps/injs_lmd`, `tests/injs_lmd`, `scripts`,
`config/settings.py`, `docs/openapi.yaml`. Les documents de décision et le reste des applications
métier en sont exclus, pour que la revue reste faisable.

## Les quatre étapes

1. **Télécharger** `artifacts/revue-c1/transmission-revue-c1.zip` depuis l'espace de travail.
2. **Envoyer le message ci-dessous** au relecteur. Envoyer **l'empreinte dans un second message**
   (courriel séparé ou SMS) : c'est ce qui rend la vérification utile.
3. **Le relecteur ouvre** le paquet, compare la taille et le SHA-256, lit `CONSIGNE_REVUE_C1.md`
   puis `REVUE_C1.md`, et rend un avis écrit point par point.
4. **Ranger l'avis** dans `docs/syget_injs_lmd/` (nouveau fichier `AVIS_REVUE_C1.md`) sans le
   modifier. Un avis défavorable est un résultat, pas un incident.

## Message à envoyer (texte prêt à copier)

> Bonjour,
>
> Vous trouverez ci-joint un paquet de revue indépendante du lot « reprise Outbox » de SYGET
> (journal de reprise par consommateur, API de pull/acquittement, quarantaine, restauration).
> Rien n'est déployé ni fusionné : il s'agit de code, de tests et de mesures.
>
> Le paquet contient quatre fichiers : une consigne de revue, un dossier de revue (commandes de
> reproduction, résultats mesurés, points à challenger, et une section explicite sur ce qui n'est
> **pas** prouvé), un correctif cumulatif de 110 fichiers et un manifeste d'empreintes.
>
> Trois points méritent votre attention en priorité :
> 1. la garantie qu'un même événement ne peut pas être appliqué deux fois (générations de bail) ;
> 2. les trois verrous qui empêchent l'API de servir quoi que ce soit sans activation explicite ;
> 3. notre propre liste de limites : nous ne prétendons pas que le risque de perte silencieuse
>    soit levé, et nous ne prétendons pas que la volumétrie soit dimensionnée.
>
> Nous ne vous demandons pas de trancher les arbitrages institutionnels (rétention, volumétrie,
> activation) : ils relèvent d'INJS. Nous vous demandons de nous dire ce qui est faux, fragile ou
> insuffisamment prouvé, et ce qui serait bloquant pour une mise en service.
>
> L'empreinte SHA-256 de l'archive vous est transmise séparément.
>
> Cordialement,

## Variante : revue en ligne

Si le relecteur préfère GitHub, deux options, dans cet ordre :

1. **Accès en lecture au dépôt privé** et lecture de la pull request #2 — elle reste **en
   brouillon**, ce qui n'empêche pas la lecture par un collaborateur invité.
2. **Passage en « prête pour revue »** : à ne faire que si vous décidez d'ouvrir formellement la
   revue. Le passage en brouillon n'est pas un détail de forme : il signifie « rien n'est
   proposé à la fusion ».

Dans les deux cas, joindre la même consigne : sans elle, le relecteur ne sait pas ce qu'on attend
de lui ni ce qu'il ne doit pas faire.

## Ce qui ne doit pas être envoyé

- Aucun fichier `.env`, aucune base `.sqlite3`, aucun journal.
- Aucune capture contenant des données personnelles d'étudiants.
- Aucun jeton, même de test : les fixtures sont fictives, l'API est inerte.

## Après l'avis

| Verdict | Suite |
|---|---|
| Conforme ou réserves mineures | consigner dans `RISQUES.md`, préparer la décision d'activation avec INJS |
| Réserves sérieuses | corriger, refaire tourner la suite, redemander un avis **sur le delta uniquement** |
| Bloquant | ne pas activer ; documenter le blocage et le point de reprise |

Un point important : **ne pas répondre aux objections par des arguments, mais par des tests ou par
la reconnaissance de la limite**. Le dossier est écrit pour cela.

## Re-soumission après avis (25/11/2026)

L'avis est arrivé : **défavorable à l'activation**, conservé tel quel dans
[AVIS_REVUE_C1.md](AVIS_REVUE_C1.md) et traité dans
[AVIS_REVUE_C1_REPONSE.md](AVIS_REVUE_C1_REPONSE.md). Le second paquet ne contient que le delta.

| Élément | Valeur |
|---|---|
| Archive | `artifacts/revue-c1/transmission-revue-c1-delta.zip` |
| Taille | **13 091 octets** |
| SHA-256 | **`5b08af673c165117f11d355fe1b596475d1b0443a3c9496ec4fb4f14354527eb`** |
| Contenu | `CONSIGNE_REVUE_C1_DELTA.md` (3 105 o), `AVIS_REVUE_C1_REPONSE.md` (7 261 o), `revue-c1-delta.patch` (25 769 o), `MANIFESTE.json` |
| Delta | base `b75e638`, tête `1ff4097`, 6 fichiers de code, 378 insertions, 29 suppressions |

Le message d'accompagnement est le même, avec deux phrases à ajouter : « vous n'avez pas à
relire le lot initial » et « dites-nous surtout ce qui, de votre avis, n'est **pas** traité ».

Après ce second avis : si les objections sont levées, consigner l'avis dans `RISQUES.md` et
préparer la décision d'activation avec INJS. **R-10 reste bloquant dans tous les cas** : aucun
avis de revue ne remplace l'accord du destinataire sur le protocole.

## Troisième passage (delta 2, 25/11/2026)

Second avis : **état non activable**. Réponse : [AVIS_REVUE_C1_REPONSE_2.md](AVIS_REVUE_C1_REPONSE_2.md).
Ce paquet **inclut les documents** (manque relevé à juste titre lors du passage précédent).

| Élément | Valeur |
|---|---|
| Archive | `artifacts/revue-c1/transmission-revue-c1-delta2.zip` |
| Taille | **19984 octets** |
| SHA-256 | **`f5d7affec5ece1da7be0e6a8d14f6696d9cd2632a6b8c1b710072d6c8691630c`** |
| Delta | base `1ff4097`, tête `2c4a3fc`, 12 fichiers, 576 insertions, 20 suppressions |
