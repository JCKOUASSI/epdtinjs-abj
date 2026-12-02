# Recette isolée SYGET (pile jetable)

Cible de recette **nommée**, distincte de toute pile de production : projet compose
`syget-recette`, base PostgreSQL en `tmpfs`, port publié uniquement sur `127.0.0.1`,
interopérabilité fermée.

## Ce que contient ce répertoire

| Fichier | Rôle |
|---|---|
| `docker-compose.recette.yml` | pile de recette : base volatile + application (migrations puis gunicorn) |
| `../../scripts/recette_docker.sh` | monte, vérifie, démonte ; code `2` si Docker est absent (jamais un faux succès) |
| `../../.github/workflows/recette-docker.yml` | exécute la même recette sur un runner disposant de Docker |

## Utilisation

```bash
bash scripts/recette_docker.sh --verifier            # monte, vérifie, démonte
bash scripts/recette_docker.sh --verifier --garder   # laisse la pile en service sur 127.0.0.1:18000
```

Contrôles effectués : état sain du service, `200` sur la page de connexion, `200` sur le
contrat OpenAPI, `401` sur les trois routes d'interopérabilité sans jeton, `showmigrations`
sans erreur.

## Ce que cette recette ne prouve pas

- **La production** : la pile est jetable, sans données réelles, sans volume, sans TLS, sans
  proxy inverse. Elle ne reproduit ni la charge, ni le réseau, ni les certificats réels.
- **Le rendu statique** : l'application est servie par gunicorn sans collecte de statiques ;
  les pages HTML répondent, mais un proxy de statiques n'est pas monté ici.
- **La réception Présences QR** : le récepteur n'existe pas ; l'interopérabilité reste donc
  fermée par défaut dans cette pile.

## Sécurité d'exploitation

- Aucun volume nommé : `docker compose down` suffit, `-v` est inutile et n'est jamais employé.
- Aucun secret réel : les valeurs par défaut sont explicitement non secrètes.
- Le nom de projet `syget-recette` rend impossible la confusion avec une pile de production.
