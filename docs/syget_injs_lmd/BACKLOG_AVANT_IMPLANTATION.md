# Ce qu'il reste à corriger ou ajuster dans SYGET avant implantation

> Bilan au 25/11/2026, branche `arena/e42869d7-epdtinjs-abj`. Trois catégories seulement :
> ce qui dépend de SYGET, ce qui dépend d'une décision d'INJS, ce qui n'appartient à aucun code.
> Les efforts sont donnés en **jours-homme indicatifs**, jamais en dates.

## A. Corrections et ajustements SYGET — faisables sans attendre INJS

| # | Objet | Pourquoi maintenant (preuve) | Effort | État |
|---|---|---|---|---|
| A1 | **Vecteurs de test pour le récepteur** : jeu de charges utiles signées, cas de rejeu, d'acquittement périmé, de quarantaine | Le futur récepteur INJS n'aura rien à quoi s'accrocher : les tests existent, mais côté producteur. Des vecteurs figés transformeraient la revue de C3 en travail mécanique | 1 j | **livré aujourd'hui** ([vecteurs](VECTEURS_ET_RESTAURATION_REPRISE.md)) |
| A2 | **Répétition de restauration** sur base jetable (C5) : sauvegarde, restauration, vérification des états de reprise | C5 est « rédigée, non répétée ». Une restauration non essayée est une hypothèse : les baux expirés doivent redevenir revendicables et les `APPLIQUE` survivre | 0,5 j | **livré aujourd'hui** (répétition exécutée, [compte rendu](VECTEURS_ET_RESTAURATION_REPRISE.md)) |
| A3 | **Essai de charge** au volume annoncé (effectif réaliste, séances, événements) | Seule la consommation SQL a été comptée (≈ 16 requêtes/séance). Aucun profil de charge, aucune mesure de durée de génération à l'échelle INJS | 1 à 2 j | **livré aujourd'hui** ([mesure](CHARGE_ET_LEVEE_QUARANTAINE.md)) |
| A4 | **Déploiement mixte et ordre de migration** (R-13, R-18) : test « ancienne application + nouveau schéma » et runbook d'ordre des opérations | Reproduit sur bases de test, jamais formalisé en consigne d'exploitation ; le retour arrière après élargissement du snapshot est conditionnel | 1 j | **livré aujourd'hui** (garde-fous de migration, [§3](CHARGE_ET_LEVEE_QUARANTAINE.md)) |
| A5 | **Sondes de supervision** : alerte de quarantaine et inventaire des lacunes du référentiel | Une quarantaine ne se lève pas toute seule ; sans sonde, elle se découvre par un utilisateur mécontent | 0,5 j | **livré aujourd'hui** (`reprise_outbox --alerte`, `inventaire_referentiel_injs`) |
| A6 | **Purge planifiée** : tâche d'exploitation documentée et bornée, avec garde-fous | La purge existe mais n'est déclenchée par personne ; la fenêtre de rétention reste à confirmer | 0,5 j | **livré aujourd'hui** ([exploitation](EXPLOITATION_PURGE_REPRISE.md)) |
| A7 | **Levée de quarantaine tracée** : action outillée avec auteur, motif, horodatage | Aujourd'hui la quarantaine est conservatoire et sa levée est une décision humaine **sans outil** : la trace existe, pas le geste | 1 j | **livré aujourd'hui** (`--lever`, migration `0011`, [§2](CHARGE_ET_LEVEE_QUARANTAINE.md)) |
| A8 | **Réconciliation sans ambiguïté d'homonymie** (R-07) : vérifier qu'aucun chemin d'API ne s'appuie sur un nom | Le connecteur utilise encore des méthodes par nom pour la réconciliation ; des identifiants stables existent | 0,5 j | **livré aujourd'hui** (garde-fou statique + homonymes testés) |
| A9 | **Couverture résiduelle nommée** : `parametrage/views.py` 96 %, `injs_lmd/views.py` 98 %, `api_views.py` 93 % | Le résidu est connu (branches `PermissionDenied` protégées par un registre, course lecture/verrou, registre sans groupe). À forger explicitement ou à documenter comme non atteignable | 1 j | **traité partiellement** (branches protégées testées, résidu nommé) |
| A10 | **Fuseaux et changements d'heure** dans les séances et les périodes | Aucun test ne couvre un passage à l'heure d'été sur une période INJS ; l'erreur serait silencieuse et de 60 minutes | 0,5 j | **livré aujourd'hui** (fuseau explicite + heures murales) |
| A11 | **En-têtes d'export configurables** (C1) : libellé « Niveau » paramétrable | Si INJS demande un autre intitulé, cela ne doit pas être un changement de code | 0,5 j | **livré aujourd'hui** (`EXPORT_LIBELLE_NIVEAU`) |
| A12 | **Garde-fous de régénération** (R-01, R-14, R-16) : étendre les cas de concurrence PostgreSQL aux écritures directes hors protocole | Des interruptions et commits concurrents ont été reproduits puis corrigés, mais la matrice de courses reste partielle | 1 à 2 j | **traité partiellement** ([matrice des courses](COURSES_CONNUES_ET_COUVERTES.md)) |

**Total catégorie A : environ 9 à 12 jours-homme**, dont **8 livrés** (A1–A11) et **2 partiellement traités** (A9, A12).
Aucun de ces points ne change le contrat public : ce sont des preuves, des sondes et des garde-fous.

## B. Ce qui est conditionné à une décision d'INJS

| # | Objet | Ce qui débloque |
|---|---|---|
| B1 | Activation de la reprise Outbox (drapeau + liste de consommateurs) | Les cinq réponses écrites (idempotence, identité, rétention, push, quarantaine) |
| B2 | Figement du contrat d'API (champs, versions, codes d'erreur) | Revue conjointe du schéma `docs/openapi.yaml` — **confronté au code** : 23 tests de cohérence, 3 écarts réels trouvés et corrigés. **Reste la validation conjointe avec INJS** |
| B3 | Fenêtre de rétention et volumétrie définitives | Volumétrie réelle annoncée par INJS |

Le code, lui, est prêt : ces trois points sont des valeurs de configuration et une validation de
contrat, pas des développements.

## C. Ce qui n'est pas une correction SYGET

| # | Objet | Qui |
|---|---|---|
| C1 | Revue indépendante du code (condition C2 du dossier) | **2ᵉ avis (delta) : état non activable.** 4 points corrigés ou tranchés (barrière atomique, accusé tardif décidé, archivage des traces, erreur d'empaquetage reconnue), 3 restent ouverts (R-10, parité complète du contrat, volumétrie) — [réponse 2](AVIS_REVUE_C1_REPONSE_2.md) | **avis reçu le 25/11 : défavorable à l'activation.** 3 défauts confirmés (revendication périmée, acquittement sans remise, purge en échec), 1 comportement contesté corrigé (quarantaine suspendante), 2 formulations rectifiées — [réponse point par point](AVIS_REVUE_C1_REPONSE.md). **Re-soumission à faire** |
| C2 | Récepteur Présences QR et attestation `Participant` (C3) | INJS |
| C3 | Environnement isolé et identités de test (C6) | INJS |
| C4 | Parcours E2E (C7), qui succède nécessairement à C1–C3 | commun |

## Ordre que je recommande

1. **A1 (vecteurs de test)** : c'est ce qui accélère le plus le travail d'INJS et rend la revue de C3 mécanique.
2. **A2 (restauration)** : une procédure de retour arrière non répétée est un risque d'exploitation, pas un détail documentaire.
3. **A3 (charge)** : sans chiffre, aucune décision de dimensionnement n'est défendable.
4. **A7 (levée de quarantaine)** : sans outil, la « décision humaine » reste une intention.
5. Le reste en continu, sans ordre imposé.

## Ce que cette liste ne prétend pas

- Qu'elle rendra SYGET exempt de défauts : elle réduit des risques identifiés, elle n'en élimine pas l'inconnu.
- Qu'elle suffit à implanter : sans C1–C4 de la catégorie C, l'implantation resterait une démonstration.
- Qu'un calendrier en découle : la durée de A dépend de ressources, celle de B et C de tiers.
