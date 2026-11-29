# Consigne historique pour l'espace INJS-LMD : parseur initial

> **Étape rapportée exécutée ; ne pas copier ni relancer la procédure ci-dessous telle quelle.** Le [rapport actualisé](RAPPORT_INJS_TESTS_LOCAUX.md) indique **106 tests Django** puis **25 et 27 tests purs réussis** dans des passages distincts, notamment un test local du seuil de retard, la clôture répétée et le cycle synthétique ; l'arbre et les conditions de l'autre espace ne sont pas revérifiés ici. Il conserve la divergence des statuts des anciennes commandes ; le dernier passage pur est rapporté à `0` aux deux niveaux. Les essais antérieurs portaient sur des changements non committés au HEAD `93e439e` ; le dernier patch est rapporté comme basé sur ce commit, sans nouveau commit testé communiqué ; l'ancien diff et la [reconstitution `aa4b…`](REVUE_STATIQUE_PATCH_INJS_CORRECTIONS.md) ont été revus statiquement ici, sans exécution ; le patch ultérieur `2676e48…` a d'abord été [décodé et revu statiquement](REVUE_STATIQUE_PATCH_INJS_HELPER.md). Depuis, ses 25 tests extraits puis 38 tests d'une [simulation séparée](SIMULATIONS_HORS_LIGNE_INJS.md) ont réussi dans une copie synthétique confinée, distincte de l'autre espace.

La consigne historique ci-dessous demandait un **parseur de contrat et des tests hors ligne**, pas un webhook activé. Elle se fondait sur la première exécution de 105 tests, qui ne couvrait pas le calcul automatique du retard. Pour la suite, utiliser la [consigne complémentaire sur le cycle](CONSIGNE_CYCLE_ESPACE_INJS.md). La validation du worker, de la propagation d'absences et de l'E2E reste ouverte.

## Message historique envoyé à l'espace INJS

```text
Merci pour les 105 tests INJS locaux rapportés. Continue sur ta branche INJS courante, sans changer de branche. SYGET doit être la référence des emplois du temps ; Présences QR reste dans INJS-LMD. Cette première exécution de 105 tests ne démontre pas de liaison SYGET–QR, ni de calcul automatique du retard, de worker testé ou de propagation des absences.

Périmètre strict :
- Ne touche ni à la production https://injs.badge-qr-code.pro/, ni à backend/db.sqlite3, aux médias ou aux données de démonstration. Pas de démarrage, arrêt ou redémarrage de serveur, worker ou conteneur ; pas de workflow, seed, déploiement, migration sur une base existante, ni appel réseau applicatif. Les migrations automatiques de la seule base SQLite de test en mémoire sont acceptables après vérification des garde-fous.
- Ne récupère, ne lis et ne divulgue aucun secret réel, jeton, QR, .env brut, connexion DB ou journal nominatif. Le seul secret figurant dans les vecteurs est public et exclusivement destiné aux tests hors ligne : ne le configure dans aucun service.
- Ne modifie pas les protections QR v2 ni le parcours legacy, ne force pas un statut, ne crée aucun faux Participant métier pour débloquer une occurrence, ne branche pas de route ou de webhook et ne modifie pas les modèles ou migrations applicatifs. Pas de changement de comportement de production dans cette étape.
- Vérifie le HEAD, les modifications suivies et non suivies, ainsi que les scripts et effets de bord avant toute exécution. Si le code a évolué depuis 93e439ecc1611bdd9a1351b992b5794ffc67bdd7, réexamine les différences pertinentes et les protections avant de continuer. Ne réinitialise et n'écrase aucun travail existant.

1. Récupère en lecture seule les quatre vecteurs ci-dessous dans un dossier temporaire, puis vérifie leurs empreintes avant de les copier comme fixtures de test. Les fichiers de corps JSON sont des octets exacts sans saut de ligne final : ne les reformate pas. Avant la commande, vérifie que les répertoires parents de `backend/edts/tests/fixtures/syget` ne redirigent pas hors du dépôt ; sinon arrête-toi. Cette récupération de fichiers GitHub n'est pas un appel aux services de production INJS.

  set -euo pipefail
  export GIT_OPTIONAL_LOCKS=0
  git branch --show-current
  git rev-parse HEAD
  git status --short
  dossier="$(mktemp -d /tmp/syget-vecteurs.XXXXXXXX)"
  trap 'rm -rf -- "$dossier"' EXIT
  for fichier in publication.json modification.json cloture.json manifeste.json; do
    gh api "repos/JCKOUASSI/epdtinjs-abj/contents/docs/syget_injs_lmd/vecteurs_synthetiques/$fichier?ref=arena%2Fe42869d7-epdtinjs-abj" --jq .content | base64 -d > "$dossier/$fichier"
  done
  (cd "$dossier" && sha256sum -c <<'EMPREINTES'
1d43556fa0890221c93b014bf33947e96708a84874a7968885e796468da81773  publication.json
3635c346ff36dcd165e83b751f4a6db1697a96b18b43d1aca3649013aa1e7539  modification.json
a7654eef1ec3088e94b7d7c9be4991d18b77ef2aea3b784799736cf5ae6dc89d  cloture.json
b530de482f5748fa5a2e955896fa2fa416b8bf9a23cedcdca26a1ca36411a748  manifeste.json
EMPREINTES
  )
  cible="$(git rev-parse --show-toplevel)/backend/edts/tests/fixtures/syget"
  test ! -e "$cible"  # chaque test est une commande distincte sous set -e
  test ! -L "$cible"  # ne jamais écraser une fixture existante ou un lien
  mkdir -p "$cible"
  cp -- "$dossier"/*.json "$cible/"

Une empreinte différente ou un chemin cible préexistant arrête l'opération : ne la mets pas simplement à jour et ne l'écrase pas. Avant la copie, vérifier aussi que les répertoires parents ne redirigent pas hors du dépôt. Les quatre fixtures ajoutées sont des données fictives, pas des données de l'aperçu. La copie est nécessaire car le dossier temporaire est supprimé à la fin de la commande.

2. Ajouter par exemple backend/edts/moteur/contrat_syget_pur.py : une fonction Python pure, sans import des settings Django, réseau, sous-processus ou base, qui vérifie la signature sha256= sur les octets bruts avec hmac.compare_digest, puis décode UTF-8 et JSON. Refuser JSON malformé, clés dupliquées et nombres non finis ; vérifier source SYGET-INJS, UUID, version entière positive non booléenne, type connu et concordance des en-têtes X-Idempotency-Key / X-SYGET-Event-Type avec le corps signé et la clé syget:<uuid>:v<version>:<event_type>. Les noms d'en-têtes HTTP sont insensibles à la casse. Traiter les valeurs facultatives sans inventer d'identités ou de référentiels. Aucun endpoint, modèle, migration, donnée de présence ou QR ne doit être créé.

3. Ajouter backend/edts/tests/test_contrat_syget_pur.py avec une suite unittest en processus, bibliothèques standard seulement, en utilisant les trois corps et le manifeste :
- accepter les signatures exactes pour publication v1, modification v2 et clôture v3 ; constater les deux groupes et le changement d'horaire ;
- refuser un octet ou un espace ajouté avec l'ancienne signature, une mauvaise signature, un en-tête contredit, un UUID ou une version mal formés, un type inconnu et une clé JSON dupliquée même si le corps modifié est re-signé avec la clé fictive ;
- simuler seulement dans un dictionnaire de test le rejeu de mêmes octets, une même clé avec octets différents et l'arrivée de v2 avant v1 : pas de second effet simulé, conflit et mise en attente du trou. Un dictionnaire n'est pas une boîte de réception durable ni une preuve de concurrence ; la clôture ne déclenche ni QR ni callback ;
- ne pas prétendre que l'analyse cryptographique atteste les participants ou résout les appartenances. Les IDs externes sont fictifs ; plusieurs groupes SYGET ne correspondent pas automatiquement au seul groupe d'une AffectationCreneau INJS. Ne suggère pas groupe=None comme solution : dans le code inspecté, autorisation_badgeage ne vérifie alors pas l'appartenance du participant, même si d'autres contrôles subsistent. Ce comportement legacy ne doit pas être modifié aveuglément.

4. Compléter séparément les tests du calcul du retard dans presences/test_seances_edt.py, avec les fixtures synthétiques existantes, le client Django en processus et une horloge contrôlée : à l'instant exact début + tolérance attendre PRESENT, juste après attendre RETARD, en restant dans la fenêtre de scan et avec un QR de test valide. Vérifier que les tests exercent bien le calcul automatique du scan, pas une saisie manuelle ; s'ils appellent directement un service, préciser ce qui n'est pas testé au niveau API. Ajouter si possible un test d'appel répété de clôture sur les mêmes données fictives, sans doublonner les absences. Ne pas modifier les gardes v2 pour rendre ces tests positifs.

5. Avant d'exécuter quoi que ce soit, relis les nouveaux tests et leurs imports, et confirme que la sandbox empêche au niveau système toute sortie vers la production, y compris depuis le code natif ; le blocage des sockets Python du lanceur n'est pas une isolation OS. Vérifie aussi l'absence d'écriture directe hors des médias et journaux temporaires. Si une garantie manque, rapporte le blocage sans la contourner.

Si les contrôles de l'étape 5 sont satisfaits, lance le unittest pur puis les quatre groupes Django fixes avec le lanceur déjà vérifié. Adapte python_injs uniquement si l'interpréteur existant a un autre chemin ; ne l'installe pas. Une différence Git due aux nouveaux tests revus est attendue, mais aucune autre modification ne doit être écrasée. Le lanceur ne découvre pas automatiquement le nouveau unittest pur, d'où la commande séparée :

  set -euo pipefail
  backend="$(git rev-parse --show-toplevel)/backend"
  python_injs="$backend/.venv/bin/python"
  test -x "$python_injs"
  travail="$(mktemp -d /tmp/syget-unittest.XXXXXXXX)"
  trap 'rm -rf -- "$travail"' EXIT
  env -i PATH=/usr/bin:/bin HOME="$travail" PYTHONPATH="$backend" \
    "$python_injs" -B -m unittest edts.tests.test_contrat_syget_pur
  lanceur="$(mktemp /tmp/tests-injs-isoles.XXXXXXXX.py)"
  trap 'rm -f -- "$lanceur"; rm -rf -- "$travail"' EXIT
  gh api 'repos/JCKOUASSI/epdtinjs-abj/contents/scripts/tests_injs_isoles.py?ref=arena%2Fe42869d7-epdtinjs-abj' --jq .content | base64 -d > "$lanceur"
  printf '%s  %s\n' '287e812b50d0c9285caae129d7da9b23a2d1024a0a9eeac96cda12d0740a9e0b' "$lanceur" | sha256sum -c -
  env -i PATH=/usr/bin:/bin "$python_injs" -B "$lanceur" --backend "$backend"

Ne lance pas une suite générale non revue ni n'installe de dépendances. Ces commandes utilisent uniquement la base de test en mémoire si le lanceur et les contrôles préalables réussissent ; une sortie réseau ou une écriture inattendue doit arrêter le test et être rapportée.

Rapporte branche et commit de départ, liste des fichiers de code/test ajoutés ou modifiés, contrôles d'isolation, nombre exact de tests exécutés/réussis/échoués/ignorés par groupe, et résultats par scénario (signature, rejeu, trou, seuil du retard, clôture répétée). Précise les éventuels blocages. N'affirme pas qu'un récepteur réel, une attestation, un worker planifié, une propagation d'absence, un navigateur, Flutter, PostgreSQL concurrent ou un E2E ont été testés. Ne partage ni logs bruts ni jetons.
```

## Après cette étape seulement

La validation du parseur ne suffit pas à créer une séance badgeable. Il faudra établir une réception durable et sécurisée, le lien UUID SYGET ↔ registre et affectation INJS, l'attestation des `Participant` et des groupes, une convention de fuseau et une voie datée respectant les gardes existantes. Puis qualifier une cible locale/préproduction réellement communicante et isolée avant le cycle E2E. Le VPS reste à inventorier séparément en lecture seule avec une identité SSH vérifiée ; ne pas toucher aux données de production.
