# Consigne à transmettre dans l'espace Arena INJS-LMD

Le bac à sable SYGET ne peut pas lire le système de fichiers ni les processus de l'autre espace Arena et ne dispose pas d'un accès SSH vérifié au VPS. Pour poursuivre **sans créer une deuxième infrastructure**, ouvrir l'[espace INJS-LMD](https://arena.ai/agent/01a22098-11bb-7b3a-be7a-aa208b6a41c1) et y envoyer le texte ci-dessous. Une personne habilitée peut ensuite rapporter ici uniquement le compte rendu expurgé.

---

## Message à copier

```text
Effectue un audit ciblé EN LECTURE SEULE de cet espace INJS-LMD et, uniquement si un accès existant, autorisé et sécurisé le permet, du VPS. Je veux savoir si une installation INJS-LMD déjà existante peut accueillir des tests E2E avec SYGET et Présences QR.

Contexte fonctionnel : SYGET doit devenir la référence des emplois du temps à la place de GET INJS APP. Présences QR reste le module des présences dans INJS-LMD. Ne déduis pas que l'intégration existe déjà.

Sécurité impérative :
- L'application https://injs.badge-qr-code.pro/ est la PRODUCTION : aucun test, aucune écriture de données, aucune migration, aucun envoi, aucun pointage.
- Ne crée pas de nouvel environnement, base, conteneur ou volume. Ne lance, n'arrête et ne redémarre aucun service. Ne déclenche aucun workflow GitHub ni script de déploiement. Ne lance ni docker compose, ni migrate, ni seed, ni tâche périodique.
- Ne lance aucune requête SQL et ne lis aucune donnée métier. Ne copie ou ne restaure aucune base. Ne modifie pas les fichiers de configuration ni les sources. Reste sur la branche courante.
- Ne révèle aucun secret : pas de fichier .env brut, mot de passe, jeton, clé, chaîne de connexion, données personnelles, ni sortie docker inspect brute. Analyse les variables nécessaires en mémoire et ne rapporte que des états non sensibles ; relis et masque les métadonnées d'infrastructure avant partage.
- N'établis une connexion au VPS que si son accès est déjà autorisé, que son identité SSH a été vérifiée indépendamment et que le réseau de ton environnement le permet. Ne contourne aucune restriction et ne désactive jamais la vérification de clé hôte. Sinon, indique simplement « accès VPS non vérifié ».

Vérifications à réaliser sans rien modifier :
1. Indique la racine Git, la branche et le commit réellement présents dans cet espace. Précise si ces informations concernent un clone source ou une image/service effectivement exécuté : ne les confonds pas.
2. Identifie les services INJS-LMD et Présences QR déjà en cours d'exécution, leurs ports et le code/configuration utilisés dans la mesure vérifiable. Indique l'URL d'aperçu exécutable si l'interface Arena en fournit une ; un lien d'espace de travail n'est pas une URL applicative. N'en déduis pas que cet aperçu est accessible depuis le serveur SYGET.
3. Examine la sélection de base sans afficher ses valeurs sensibles : moteur déclaré, SQLite local ou PostgreSQL local/externe, et si le chemin ou le stockage est réellement séparé de la production. Une variable vue dans /proc, un fichier .env ou un nom différent n'établit pas à lui seul la configuration effectivement chargée ni l'isolation. Si une preuve manque, marque « inconnu ».
4. Vérifie, sans les exécuter, les paramètres et services annexes susceptibles de toucher la production : files et tâches planifiées, Redis, courriels, webhooks, API externes, médias et fichiers partagés. Signale aussi si le profil d'aperçu active une connexion automatique : cet aperçu ne doit pas être considéré comme un accès d'intégration sécurisé sans protections supplémentaires validées.
5. Vérifie si le sous-arbre SYGET-INJS/ est présent. Le code public INJS examiné au commit 93e439ecc1611bdd9a1351b992b5794ffc67bdd7 contient une copie SYGET sans apps/injs_lmd/. Ne suppose ni qu'elle tourne ni qu'elle équivaut à la branche SYGET récente. Ne lance surtout pas son docker-compose.yml : il définit sa propre base et utilise le port 8000.
6. Si et seulement si l'accès VPS est autorisé et l'identité du serveur vérifiée, relève en lecture seule les métadonnées non sensibles des clones et conteneurs existants ; identifie la base réellement ciblée et si une préproduction distincte existe. En cas de doute sur la cible ou le contexte Docker, arrête-toi. Le script d'audit de la PR SYGET #2 peut servir après revue ; il ne fait pas de SQL et anonymise les cibles de base. Ne déclenche pas le workflow de déploiement pour contourner ces vérifications.

Réponds avec un tableau : élément, constat, preuve vérifiée, inconnu/blocage. Termine par « E2E autorisé : oui/non/non confirmé » et les raisons. Il faut confirmer séparément l'isolation de la base ET des services, l'usage de données synthétiques, la version exécutée et la possibilité de communication entre les deux espaces. Ne demande ni ne transmets de secrets.
```

---

Le retour de cette consigne permettra de décider si l'espace existant est réutilisable. Il ne vaut pas validation E2E et n'autorise aucune bascule de production.
