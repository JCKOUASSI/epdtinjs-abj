# Rapport de recette E2E SYGET — parcours de publication inter-modules

- Exécution : 2026-12-02 10:22:11Z
- Code de sortie pytest : 0
- Cas de recette : 1/1 conformes

## Étapes observées (trace produite par le test)

| # | Étape | Statut | Détail observé |
|---|-------|--------|----------------|
| 1 | `publication_api` | OK | séance 1 → version 1, statut PUBLIEE |
| 2 | `reprise_sans_jeton` | OK | 401 attendu et obtenu |
| 3 | `remise_nominale` | OK | event 7343fd1f version 1, génération 1 |
| 4 | `pas_de_double_remise` | OK | 204 pendant le bail |
| 5 | `acquittement` | OK | APPLIQUE accepté |
| 6 | `file_videe` | OK | 204 après acquittement |
| 7 | `acquittement_rejoue` | OK | code 200 (rejeu toléré, pas de corruption) |
| 8 | `republication` | OK | version 3, event 2de36f10, 2 événement(s) remis |
| 9 | `quarantaine` | OK | 409 quarantaine_ouverte |
| 10 | `levee_quarantaine` | OK | remise reprise après décision tracée |

## Cas exécutés

| Cas | Statut | Durée (s) |
|-----|--------|-----------|
| `test_parcours_complet_publication_remise_quarantaine` | OK | 4.737 |

## Ce que cette recette prouve

Publication par l'API, refus sans jeton, remise sans curseur, absence de double remise pendant le bail, acquittement et rejeu, dépublication/re-publication avec incrément de version, suspension par quarantaine (409) et reprise après levée tracée.

## Ce que cette recette ne prouve pas

- La réception réelle par Présences QR : le récepteur n'existe pas et le protocole n'est pas approuvé.
- Le comportement sous PostgreSQL en recette isolée : seule la CI `postgres` couvre ce point.
- Le comportement sous Docker : Docker est indisponible dans l'environnement d'exécution.
