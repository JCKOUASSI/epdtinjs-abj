# Runbook : installer SYGET seul, de bout en bout

Compagnon opérationnel de la [fiche d'installation](FICHE_INSTALLATION_TEMPS_1.md). Chaque étape
dit **ce qu'on fait**, **comment on vérifie** et **ce qui doit échouer** si l'isolement est rompu.

Hypothèses : une VM Linux (Debian/Ubuntu), Docker, un nom de domaine, PostgreSQL. Une variante sans
Docker est donnée en fin de document. Adapter les chemins et le domaine ; **rien d'autre ne doit
être adapté** sans le noter.

## 0. Décision préalable (à ne pas sauter)

Faire acter par écrit que **SYGET est la référence des emplois du temps** et que Présences QR reste
dans INJS-LMD. L'installation appliquera ce principe de fait ; s'il n'est pas acté, le désaccord
apparaîtra après la mise en service.

## 1. Préparation de la machine

```bash
sudo apt update && sudo apt install -y docker.io docker-compose-plugin git
sudo adduser --system --group syget
sudo mkdir -p /opt/syget && sudo chown syget:syget /opt/syget
sudo -u syget git clone <dépôt> /opt/syget/app
cd /opt/syget/app
sudo -u syget cp .env.temps1.exemple .env
sudo -u syget chmod 600 .env
```

Renseigner les **quatre** valeurs marquées « À REMPLIR » : `DJANGO_SECRET_KEY`, `ALLOWED_HOSTS`,
`CSRF_TRUSTED_ORIGINS`, `POSTGRES_PASSWORD`.

**Vérification** : `grep -c '^DJANGO_SECRET_KEY=.\+' .env` doit renvoyer `1`.

## 2. Démarrage de la base et des migrations

```bash
cd /opt/syget/app
sudo -u syget docker compose up -d db
sudo -u syget docker compose run --rm app python manage.py migrate --no-input
```

**Ordre non négociable** : migrations **avant** démarrage de l'application. Les migrations sont
additives ; les rejouer ne détruit rien.

**Vérification** : `sudo -u syget docker compose run --rm app python manage.py migrate --check`
doit sortir en code **0** et n'annoncer aucune migration en attente.

## 3. Comptes

```bash
sudo -u syget docker compose run --rm app python manage.py createsuperuser
```

Puis créer les comptes **nominatifs** depuis l'interface, avec le rôle minimal nécessaire. Aucun
compte partagé, aucun mot de passe communiqué par messagerie.

## 4. Contrôle d'isolement — la preuve

```bash
sudo -u syget docker compose run --rm app python manage.py verifier_isolement_interop
```

**Attendu : neuf lignes `OK` et le code de sortie 0.** Si le code est **1**, l'installation n'est
pas isolée : ne pas continuer, chercher quelle variable a été ajoutée.

## 5. Contrôle vu de l'extérieur

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://syget.exemple.org/api/interop/reprise/evenements/
curl -s -o /dev/null -w '%{http_code}\n' https://syget.exemple.org/api/interop/seances/
```

**Attendu : `401`** dans les deux cas (`Authentification requise`), puisque aucun jeton n'est
configuré. Un `200` signifierait qu'une voie d'accès existe : arrêter et comprendre.

## 6. Sauvegarde — et une restauration essayée

```bash
# Sauvegarde quotidienne (à placer en cron sur l'hôte)
sudo -u syget docker compose exec -T db \
  pg_dump -U syget emploi_du_temps | gzip > /var/sauvegardes/syget-$(date +%F).sql.gz
```

**Dans la semaine qui suit l'installation**, restaurer cette sauvegarde dans une base jetable et
vérifier que l'application démarre dessus. Une sauvegarde jamais restaurée n'est pas une sauvegarde.

## 7. Sonde journalière d'isolement

```cron
15 6 * * * cd /opt/syget/app && docker compose run --rm app python manage.py verifier_isolement_interop --json >> /var/log/syget/isolement.log 2>&1 || echo "ISOLATION ROMPUE" | mail -s alerte admin@exemple.org
```

Une installation qui cesse d'être isolée doit se voir le lendemain, pas dans six mois.

## 8. Recette utilisateur (30 minutes, avec un utilisateur réel)

| # | Action | Résultat attendu |
|---|---|---|
| 1 | Créer l'année académique et les référentiels | listes disponibles dans les formulaires |
| 2 | Créer un site, un bâtiment, une salle | sélectionnables dans le paramétrage de séance |
| 3 | Créer une formation, un module, un groupe | groupe affectable à une séance |
| 4 | Générer un planning sur une semaine | séances créées sans conflit de salle |
| 5 | Exporter le planning en Excel | fichier ouvert, en-têtes conformes |

Consigner les durées réelles : ce sont les premiers chiffres de volumétrie dont le dossier a besoin.

## 9. Ce qui doit rester vrai après l'installation

| Contrôle | Commande | Attendu |
|---|---|---|
| Interop fermée | `manage.py verifier_isolement_interop` | code 0, neuf `OK` |
| API non servie | `curl … /api/interop/reprise/evenements/` | `401` |
| Aucun consommateur déclaré | `manage.py reprise_outbox --etats presences-qr` | « Consommateur inconnu » |
| Migrations à jour | `manage.py migrate --check` | code 0 |

## 10. Variante sans Docker (VM + systemd)

```ini
[Unit]
Description=SYGET
After=network.target postgresql.service

[Service]
User=syget
WorkingDirectory=/opt/syget/app
EnvironmentFile=/opt/syget/app/.env
ExecStart=/opt/syget/.venv/bin/gunicorn config.wsgi:application \
  --bind 127.0.0.1:8000 --workers 3 --timeout 600
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

Servir le port 8000 derrière Nginx, en HTTPS écouté par le proxy. `collectstatic` une fois après
chaque mise à jour. Les contrôles des étapes 4 à 9 restent identiques.

## 11. Arrêt propre

```bash
sudo -u syget docker compose down          # arrêt sans perte de données
sudo -u syget docker compose down -v       # ATTENTION : supprime aussi le volume PostgreSQL
```

La seconde commande détruit la base. Elle ne doit figurer dans aucune procédure de routine.

## Ce que ce runbook ne couvre pas

- La haute disponibilité, la supervision applicative, la rotation des secrets.
- La restauration à un instant précis (PITR) : la sauvegarde décrite est un `pg_dump` logique.
- Le raccordement à Présences QR : il relève des jalons J1 à J5 et **n'est pas** au programme du
  temps 1.
