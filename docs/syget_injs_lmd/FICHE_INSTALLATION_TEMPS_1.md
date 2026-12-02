# Fiche d'installation « SYGET seul » (temps 1)

But : installer SYGET pour les emplois du temps **sans raccordement à INJS-LMD**, avec une preuve
vérifiable que rien ne peut être envoyé ni reçu. Ce n'est pas un contournement de la revue : c'est
la phase où INJS apprend l'outil et où les arbitrages se prennent avec des utilisateurs réels.

## Ce qui est installé

| Élément | Inclus | Exclu |
|---|---|---|
| Planification : formations, modules, groupes, séances, salles, formateurs | oui | — |
| Référentiels, paramétrage, vagues, calendrier | oui | — |
| Exports Excel, impression, simulation | oui | — |
| Publication de séances vers Présences QR | — | **exclu** |
| API de reprise, journal de livraison, quarantaine | présent mais **inerte** | non activé |
| Récepteur côté INJS | — | **inexistant** (condition C3 du dossier) |

## Ce qu'il ne faut surtout pas définir

Aucune de ces variables ne doit figurer dans l'environnement de l'installation :

```text
INTEROP_REPRISE_OUTBOX_ACTIVE     (doit rester absente ou fausse)
INTEROP_REPRISE_CONSOMMATEURS     (doit rester vide)
INJS_LMD_BASE_URL                 (aucun push sortant)
INJS_LMD_API_TOKEN
PRESENCES_QR_WEBHOOK_URL
PRESENCES_QR_WEBHOOK_SECRET
SYGET_INTEROP_API_TOKEN           (aucun appel entrant)
```

Et aucune commande `manage.py reprise_outbox --declarer` ne doit être exécutée.

## Procédure

Le détail pas à pas, commandes comprises, est dans le [runbook d'installation](RUNBOOK_INSTALLATION_TEMPS_1.md). Résumé :


1. **Base neuve**, migrations appliquées : `manage.py migrate --no-input`. Les migrations sont
   additives ; ne jamais démarrer l'application avant elles.
2. **Comptes et rôles** créés nominativement. Aucun compte partagé.
3. **Contrôle d'isolement** :

   ```bash
   manage.py verifier_isolement_interop
   ```

   Sortie attendue sur une installation neuve, **code de sortie 0** :

   ```text
   OK    INTEROP_REPRISE_OUTBOX_ACTIVE : faux
   OK    INTEROP_REPRISE_CONSOMMATEURS : vide
   OK    INJS_LMD_BASE_URL : non défini
   OK    INJS_LMD_API_TOKEN : non défini
   OK    PRESENCES_QR_WEBHOOK_URL : non défini
   OK    PRESENCES_QR_WEBHOOK_SECRET : non défini
   OK    SYGET_INTEROP_API_TOKEN : non défini
   OK    consommateurs_declares : aucun
   OK    evenements_en_attente : 0 événement(s) en attente de livraison (aucun envoi configuré)
   Interop fermée : aucun envoi, aucune réception.
   ```

   Si la commande sort en **code 1**, l'installation n'est pas isolée : la déclarer « temps 1 »
   serait faux. Ne pas la mettre en service avant d'avoir compris pourquoi.

4. **Sauvegarde** quotidienne de la base, **et une restauration essayée** dans la semaine qui suit.
   Une sauvegarde jamais restaurée n'est pas une sauvegarde.
5. **Sonde journalière** : `manage.py verifier_isolement_interop` en tâche planifiée. Une
   installation qui cesse d'être isolée doit se voir le lendemain, pas dans six mois.

## Ce que le contrôle ne garantit pas

- Il lit la **configuration**, pas le réseau : un pare-feu mal réglé ou un proxy sortant ne sont
  pas détectés. Il prouve qu'aucune voie n'est *configurée*, pas que le réseau est fermé.
- Il ne détecte pas un accès direct en base par un autre outil.
- Les événements en attente s'accumulent sans être lus : c'est normal et sans conséquence tant que
  rien ne consomme, mais le volume doit être regardé avant un futur raccordement.
- Il ne remplace pas la revue indépendante (J1) ni l'accord du destinataire (J2).

## Avant de passer au temps 2

| Condition | Où elle est suivie |
|---|---|
| Avis indépendant favorable sur le périmètre interop | `PLAN_INTEGRATION_SYGET_INJS_LMD.md`, jalon J1 |
| Cinq réponses écrites d'INJS | `NOTE_DECISION_MISE_EN_SERVICE.md`, décision 3 |
| Volumétrie et rétention tranchées | même note, décisions 1 et 2 |
| Récepteur Présences QR existant côté INJS | condition C3 |
| Environnement isolé et E2E | jalons J3 et J4 |

## Point de vigilance institutionnel

Installer SYGET seul, c'est déjà appliquer dans les faits le principe « SYGET est la référence des
emplois du temps, Présences QR reste dans INJS-LMD ». Si ce principe n'est pas acté formellement,
l'installation le devancera. Un désaccord découvert après la mise en service coûte plus cher que
la réunion qui l'aurait évité.
