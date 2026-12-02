# Fiche d'avis indépendant — oracle et supervision

> **Modèle vierge : aucune revue indépendante n'est attestée par ce fichier.** À compléter par un relecteur distinct des auteurs des prototypes et vérificateurs, après avoir pris connaissance du [mandat](DOSSIER_RELECTURE_INDEPENDANTE_ORACLE_SUPERVISION.md). Les cases non renseignées restent inconnues. Ne pas remplir cette fiche au nom d'un tiers.

## 1. Identité et périmètre

- Relecteur et moyen de vérifier son identité : ______________________________
- Date et version du dossier reçu : ______________________________
- Déclaration d'indépendance, contributions antérieures et éventuels conflits : ______________________________
- Périmètre réellement examiné et limites assumées : ______________________________
- Environnement de lecture ou d'essai, et éventuelles autorisations distinctes : ______________________________

Empreintes à comparer aux octets effectivement reçus ; elles ne prouvent pas à elles seules la provenance :

| Pièce | SHA-256 attendu |
| --- | --- |
| [Candidat V2, texte](complements/lanceur_confinement_synthetique_v2_a_revoir.py.txt) | `4a0294e787c5d680c6182b367840a15e5aa48947051828fadb42a30cad7c6889` |
| [Vérificateur V2, texte](complements/verifier_lanceur_factice_v2_a_revoir.py.txt) | `78795bc426501d3e72acb03d4445a591d2cad9e00d7af2ae9e5319a1a7190b4e` |
| [Oracle fictif](complements/prototype_oracle_externe_entierement_fictif_a_revoir.py.txt) | `66709f4e0c5748ff422e0f6e93f045d9752623f22370b6301024dd2fd4360bec` |
| [Modèle de supervision fictif](complements/modele_supervision_entierement_fictif_a_revoir.py.txt) | `08dd6b61447f9de514363f3023052b55af48223c36ec0d802a365d8427be9324` |
| [Note des observations locales](NOTE_POURSUITE_LOCALE_ORACLE_SUPERVISION.md) | `c337f0925dcd2db1d02a78130d4fe5b8533b9e5913fcd724651211a62e5c5356` |

Manifeste ou archive effectivement examinés, empreintes, canal de transmission et origine vérifiée séparément : ______________________________

## 2. Méthode et constats

Pour chaque point, indiquer **établi / réfuté / non vérifié**, l'argument ou l'observation, sa portée, et la référence précise permettant de la retrouver. Un « établi » doit expliciter les hypothèses et ne pas dépasser ce que la preuve montre.

| Point du mandat | État | Preuve, contre-exemple ou limite |
| --- | --- | --- |
| A1–A2 : autorité des tests et frontière d'exécution | À renseigner | À renseigner |
| A3–A5 : canaux, attestation et limites d'observation | À renseigner | À renseigner |
| B1–B3 : cible dédiée, placement et continuité | À renseigner | À renseigner |
| B4–B6 : échecs, récolte et interruptions | À renseigner | À renseigner |
| C : hypothèses système et comparaison avec l'environnement réel | À renseigner | À renseigner |
| O-01 à O-04 : contre-exemples oracle | À renseigner | À renseigner |
| S-01 à S-08 : contre-exemples supervision | À renseigner | À renseigner |

Autres contre-exemples ou hypothèses non couvertes : ______________________________

Exécutions éventuellement réalisées, outils, données, environnement, résultats bruts et écarts par rapport aux journaux existants : ______________________________

Incidents ou résultats inconnus, y compris absence de rapport ou nettoyage non confirmé : ______________________________

## 3. Décisions séparées — aucune case précochée

- Protocole proposé : ☐ favorable sous conditions explicites ☐ défavorable ☐ non concluant
- Implémentation réellement examinée : ☐ favorable sous conditions explicites ☐ défavorable ☐ non concluant ☐ aucune implémentation examinée
- Environnement identifié pour un essai fictif ciblé : ☐ approprié sous conditions explicites ☐ inapproprié ☐ non évalué
- Risques résiduels et conditions bloquantes non levées : ______________________________
- Actions correctives, propriétaire et preuve attendue pour chaque action : ______________________________
- Modalité d'authentification ou de remise de l'avis, à convenir hors de cette fiche vierge : ______________________________

Un avis favorable au protocole ne débloque pas la V2 et n'autorise pas de test de projet ni de vérification dans INJS. Un résultat non renseigné ou non concluant ne vaut pas approbation.
