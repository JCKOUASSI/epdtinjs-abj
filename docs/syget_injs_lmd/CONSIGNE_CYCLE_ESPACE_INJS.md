# Consigne INJS : compléter les tests du cycle, sans connexion

Le [rapport relayé](RAPPORT_INJS_TESTS_LOCAUX.md) indique 106 tests Django locaux, puis des passages successifs de 21, 24, 25 et **27 `unittest` purs réussis** depuis un travail INJS basé sur `93e439e` ; le commit testé du dernier passage n'est pas précisé. Les derniers statuts sont rapportés à `0` pour le processus et la commande englobante ; les anciens statuts divergents demeurent distincts. L'arbre et les conditions de l'autre espace ne sont pas reproduits ici ; l'ancien diff et la [reconstitution `aa4b…`](REVUE_STATIQUE_PATCH_INJS_CORRECTIONS.md) ont été revus statiquement. Le patch ultérieur `2676e48…` a été [décodé et revu statiquement](REVUE_STATIQUE_PATCH_INJS_HELPER.md), puis ses 25 tests extraits et les 38 tests d'une [simulation séparée](SIMULATIONS_HORS_LIGNE_INJS.md) ont réussi sur une copie synthétique confinée. Les consignes ci-dessous sont conservées comme historique, **pas à rejouer telles quelles**.

La récupération par `gh` avait échoué avec **403** ; les vecteurs ont ensuite été transférés hors ligne et les tests du cycle réalisés, selon le rapport. Ne pas recopier les fixtures existantes. Aucune de ces étapes n'ajoute de récepteur ni d'accès aux données de démonstration ou de production. La [revue historique du helper](REVUE_STATIQUE_PATCH_INJS_HELPER.md) décrit le correctif de la troisième v2 ; le [nouveau rapport](SIMULATIONS_HORS_LIGNE_INJS.md) couvre les autres simulations exécutées depuis. Convenir des limites de taille et de la transition métier avant connexion et préserver les anciens patchs.

Les deux commandes ci-dessous ont été contrôlées localement sur un **faux dépôt et un faux backend** : la copie est exacte et refuse une deuxième écriture ; la commande `unittest` propage les codes `0` et `1` d'un test simulé. Cela ne vérifie pas le vrai parseur et n'explique pas la divergence précédente de l'outil.

## Message à copier dans l'espace INJS-LMD

```text
Merci pour le rapport. Continue uniquement sur ta branche INJS courante ; ne réinitialise ni n'écrase aucun travail. Il s'agit d'une vérification hors ligne, pas de connecter SYGET ni de débloquer un QR.

1. Identifie le commit courant et l'état Git suivi et non suivi ; rapporte le commit de départ et celui effectivement testé. Pour permettre une revue indépendante, fournis un commit et une référence INJS accessibles depuis GitHub, si leur publication est autorisée, ou un patch expurgé limité au parseur, à ses tests et aux fixtures synthétiques ainsi qu'au fichier de tests Présences modifié. Ne joins ni .env, secret, QR, données personnelles, URL de connexion, journal brut ni fichier de base de données. Ne déduis pas d'un SHA local qu'il est accessible à l'autre espace.

2. Relis le parseur, les tests et leurs imports. Vérifie qu'ils ne lisent ni environnement sensible, ni fichiers de démonstration, et ne démarrent ni processus ni service. Avant exécution, confirme que les protections système de cette sandbox bloquent toute sortie vers la production, y compris depuis du code natif ; l'interception de sockets Python seule ne suffit pas. Si une garantie manque, arrête et rapporte le blocage. Aucune requête applicative, migration, seed, modification ou test contre la production https://injs.badge-qr-code.pro/ ; ne touche pas non plus à backend/db.sqlite3, aux médias ou aux données de l'aperçu. Ne démarre, n'arrête ou ne redémarre aucun serveur, worker, conteneur ou workflow.

3. Ajoute seulement les nouvelles fixtures fictives et des tests unittest en processus, sans nouveau modèle, migration, endpoint, webhook, garde QR ou modification du code Présences QR. Les trois fixtures initiales et leur manifeste doivent rester inchangés. La clé des manifestes est publique et réservée aux tests : ne la configure jamais dans un service. Les corps JSON sont des octets exacts sans saut de ligne final ; ne les reformate pas.

Si gh est disponible, que les contrôles précédents sont satisfaits et que les chemins ont été revus, récupère les quatre nouveaux corps et leur manifeste dans un répertoire temporaire, vérifie les empreintes puis copie-les uniquement si aucun fichier cible n'existe déjà. La récupération de fichiers GitHub n'est pas un appel au service INJS. N'écrase jamais un lien ou une fixture existante :

  set -euo pipefail
  export GIT_OPTIONAL_LOCKS=0
  racine="$(git rev-parse --show-toplevel)"
  backend="$racine/backend"
  python_injs="$backend/.venv/bin/python"
  test -x "$python_injs"  # sinon utiliser l'interpréteur déjà installé, sans rien installer
  cible="$backend/edts/tests/fixtures/syget"
  test -d "$cible"
  test ! -L "$cible"
  # Vérifier que les parents résolus restent dans ce dépôt, y compris en présence de liens.
  "$python_injs" -I -B -c 'import os,sys; root=os.path.realpath(sys.argv[1]); target=os.path.realpath(sys.argv[2]); assert os.path.commonpath([root,target]) == root' "$racine" "$cible"
  for fichier in publication.json modification.json cloture.json manifeste.json; do
    test -f "$cible/$fichier"
    test ! -L "$cible/$fichier"
  done
  (cd "$cible" && sha256sum -c <<'INITIALES'
1d43556fa0890221c93b014bf33947e96708a84874a7968885e796468da81773  publication.json
3635c346ff36dcd165e83b751f4a6db1697a96b18b43d1aca3649013aa1e7539  modification.json
a7654eef1ec3088e94b7d7c9be4991d18b77ef2aea3b784799736cf5ae6dc89d  cloture.json
b530de482f5748fa5a2e955896fa2fa416b8bf9a23cedcdca26a1ca36411a748  manifeste.json
INITIALES
  )
  dossier="$(mktemp -d /tmp/syget-cycle.XXXXXXXX)"
  trap 'rm -rf -- "$dossier"' EXIT
  for fichier in depublication.json republication.json annulation.json reprogrammation.json manifeste_cycle.json; do
    test ! -e "$cible/$fichier"
    test ! -L "$cible/$fichier"
    gh api "repos/JCKOUASSI/epdtinjs-abj/contents/docs/syget_injs_lmd/vecteurs_synthetiques/$fichier?ref=arena%2Fe42869d7-epdtinjs-abj" --jq .content | base64 -d > "$dossier/$fichier"
  done
  (cd "$dossier" && sha256sum -c <<'EMPREINTES'
8915cfd2d2ac49106d552e4bb51791a8ae1b324b97a299f062da358e0e90bc2e  depublication.json
5759d3df6186faadb2f8c7109219f6714cfd7ac08cc6794f9d04b0dd29c5a162  republication.json
58554aacb337a41256188d237545e6c3b6c0f011f0d3932d3e265f301a99d585  annulation.json
a1b9400d40c8c9248979b009f91ac915cb6f5f287348d732548fefa5b358ad50  reprogrammation.json
bbc4d00abca4f21223745b1320c37779f32ea33367256efc7245ca353797b1f3  manifeste_cycle.json
EMPREINTES
  )
  # Création exclusive : un fichier ou lien apparu entre-temps ne sera pas écrasé.
  "$python_injs" -I -B - "$dossier" "$cible" <<'PY'
from pathlib import Path
import sys
source, destination = map(Path, sys.argv[1:])
for name in ('depublication.json', 'republication.json', 'annulation.json', 'reprogrammation.json', 'manifeste_cycle.json'):
    with (destination / name).open('xb') as handle:
        handle.write((source / name).read_bytes())
PY

Si une empreinte ou un chemin diffère, ou si une fixture est déjà présente, arrête-toi et rapporte l'écart ; ne remplace rien. Vérifie aussi l'empreinte des quatre fixtures initiales avant de les utiliser.

4. Ajoute des tests purs, avec les en-têtes de manifeste et les octets non modifiés :
- Vérifier HMAC et analyse de dépublication v2, republication v3, annulation v4 et reprogrammation v1. La reprogrammation a un nouvel UUID, un statut PUBLIEE et une origine référant à l'UUID annulé ; son v1 est celui de la nouvelle séance, pas de l'origine.
- L'annulation contient seance_syget_id=null, un prénom/une adresse enseignant et des noms de site/bâtiment vides dans ce cas précis. Vérifier l'acceptation syntaxique sans inventer de valeur et sans traiter ces champs comme une preuve d'effacement métier.
- Garder séparées les deux histoires alternatives : publication v1 → modification v2 → clôture v3 d'une part ; publication v1 → dépublication v2 → republication v3 → annulation v4 → reprogrammation d'autre part. Elles réutilisent le même UUID fictif et ne sont pas une seule suite chronologique.
- Dans une simulation strictement en mémoire, constater qu'une modification v2 et une dépublication v2 du même UUID ont des clés d'idempotence différentes mais des versions incompatibles. Même observation pour clôture v3 et republication v3. Une simple déduplication par clé ne détecte pas à elle seule ce conflit : le traiter comme conflit simulé, sans effet métier. Simuler également une reprogrammation reçue avant la résolution de l'annulation de son origine et la garder en attente.
- Les tests ne doivent créer ni Participant, ni affectation, ni QR ; ne retire aucune garde existante. Si le parseur refuse l'un des vecteurs ou si son comportement est incertain, rapporte le cas et les octets/empreintes concernés ; ne relâche pas aveuglément les validations pour obtenir un succès.

5. Après avoir revu tous les nouveaux imports et effets de bord, si les protections système sont confirmées, lance uniquement le unittest pur avec l'interpréteur existant, dans un environnement vierge et un HOME/TMPDIR temporaires. Les éventuelles écritures Python doivent rester dans ce dossier ; ne lance pas la suite Django ou une suite générale non revue dans cette étape :

  set -uo pipefail
  racine="$(git rev-parse --show-toplevel)"
  backend="$racine/backend"
  python_injs="$backend/.venv/bin/python"
  test -x "$python_injs" || exit 2
  travail="$(mktemp -d /tmp/syget-unittest-cycle.XXXXXXXX)" || exit 2
  trap 'rm -rf -- "$travail"' EXIT
  env -i PATH=/usr/bin:/bin HOME="$travail" TMPDIR="$travail" PYTHONPATH="$backend" \
    "$python_injs" -B -m unittest edts.tests.test_contrat_syget_pur
  resultat=$?
  printf 'CODE_PROCESSUS_UNITTEST=%s\n' "$resultat"
  exit "$resultat"

Rapporte séparément le code affiché par le processus et celui affiché par l'outil pour la commande englobante, y compris s'ils divergent ; précise le nombre de tests réussis, échoués et ignorés, et les fichiers modifiés. Un dictionnaire de test n'est pas une inbox durable. Ne revendique ni connexion, ni attestation, ni garantie PostgreSQL, ni E2E, ni exécution d'un worker ou propagation d'absence.
```

## Décisions encore ouvertes

La réception durable, la gestion des versions et origines, l'authentification de l'émetteur, la réconciliation des identités et des groupes, la voie QR datée et le fuseau restent à concevoir et valider. Un test de parseur ne confère aucun droit de badgeage. Les versions et la séparation de la base, des fichiers et des services d'une éventuelle préproduction doivent être établies avant tout E2E. Le VPS reste à inventorier en lecture seule avec une identité SSH vérifiée.
