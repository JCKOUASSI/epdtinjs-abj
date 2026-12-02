# Consigne historique INJS : transfert des vecteurs fictifs sans accès GitHub

> **Étape rapportée exécutée : ne pas recopier ni relancer ce message.** Les cinq fixtures sont désormais indiquées comme présentes ; des passages ultérieurs rapportent 25 puis 27 tests purs réussis, sans nouveau passage Django. Le [rapport actualisé](RAPPORT_INJS_TESTS_LOCAUX.md) et la [revue statique du patch `aa4b…` reconstitué](REVUE_STATIQUE_PATCH_INJS_CORRECTIONS.md) précisent les limites et les écarts du collage ; le patch ultérieur `2676e48…` a depuis été [décodé et revu statiquement](REVUE_STATIQUE_PATCH_INJS_HELPER.md). Les conditions et l'arbre de l'autre espace n'ont pas été reproduits ici. Depuis, les 25 tests extraits puis 38 tests d'une [simulation distincte](SIMULATIONS_HORS_LIGNE_INJS.md) ont réussi dans une copie synthétique confinée.

Le dépôt SYGET est privé ; le `gh` de l'espace INJS avait rapporté une erreur d'autorisation 403. Le message historique ci-dessous transmettait seulement des **données fictives** par la conversation, sans clé d'accès, sans appel à GitHub ni au service INJS. Le [script SYGET correspondant](../../scripts/transferer_vecteurs_cycle_hors_ligne.py) et ses tests ont été vérifiés sur un faux clone ; le transfert dans l'autre espace est celui rapporté par l'utilisateur.

## Message historique envoyé dans l'espace INJS-LMD

```text
Merci pour le rapport et pour l'arrêt sur 403. Ne réessaie pas gh dans cette étape et ne demande ni ne partage de jeton. Continue sur ta branche courante, sans réinitialiser le travail. Le patch existant doit rester intact pour la revue indépendante.

Tu peux récupérer les cinq nouvelles fixtures sans réseau en utilisant le paquet de données synthétiques ci-dessous. Il ne contient aucun code exécutable, aucune donnée réelle et aucun secret opérationnel : la clé HMAC qu'il contient est publique et réservée aux tests. Les corps décodés sont des octets UTF-8 exacts ; ne les reformate pas.

Règles : aucune interaction avec la production https://injs.badge-qr-code.pro/, backend/db.sqlite3, les médias ou les données d'aperçu. Ne démarre ni n'arrête serveur, worker, conteneur ou workflow. Ne modifie ni modèle, migration, endpoint, QR ou garde ; ne crée aucun Participant ni affectation. Ne lance pas de suite Django. Les conditions d'isolement précédemment rapportées restent obligatoires pour exécuter les tests ; si elles ne peuvent plus être confirmées, arrête et rapporte le blocage.

Le paquet est du JSON UTF-8 comprimé avec zlib puis encodé en base64. C'est un dictionnaire nom de fichier → contenu UTF-8, pas un programme. Pour le décoder, utilise uniquement la bibliothèque standard, sans eval, exec ou extraction d'archive : base64.b64decode("".join(PAQUET.split()), validate=True), puis zlib.decompress, json.loads et text.encode("utf-8"). Avant décompression, vérifie que SHA-256 des octets comprimés vaut :

c5e3b22fa513e030d19b4ebf3df5f7f358305acf976d64b4b4c7c3e52025d6f6

PAQUET :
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
vUt0klV/9SeIs7+j

Vérifie que les cinq noms sont exactement ceux ci-dessous, puis calcule le SHA-256 des octets de chaque contenu décodé :

8915cfd2d2ac49106d552e4bb51791a8ae1b324b97a299f062da358e0e90bc2e  depublication.json
5759d3df6186faadb2f8c7109219f6714cfd7ac08cc6794f9d04b0dd29c5a162  republication.json
58554aacb337a41256188d237545e6c3b6c0f011f0d3932d3e265f301a99d585  annulation.json
a1b9400d40c8c9248979b009f91ac915cb6f5f287348d732548fefa5b358ad50  reprogrammation.json
bbc4d00abca4f21223745b1320c37779f32ea33367256efc7245ca353797b1f3  manifeste_cycle.json

Avant toute écriture, vérifie à nouveau : racine Git INJS courante, cible backend/edts/tests/fixtures/syget existante et non liée, parents résolus dans ce dépôt, fichiers initiaux ordinaires sans lien et empreintes exactes suivantes ; les cinq cibles doivent être toutes absentes et ne pas être des liens, même cassés :

1d43556fa0890221c93b014bf33947e96708a84874a7968885e796468da81773  publication.json
3635c346ff36dcd165e83b751f4a6db1697a96b18b43d1aca3649013aa1e7539  modification.json
a7654eef1ec3088e94b7d7c9be4991d18b77ef2aea3b784799736cf5ae6dc89d  cloture.json
b530de482f5748fa5a2e955896fa2fa416b8bf9a23cedcdca26a1ca36411a748  manifeste.json

Vérifie également les signatures HMAC-SHA256 des quatre corps à l'aide du manifeste décodé et de sa clé publique fictive, sur les octets UTF-8 restaurés, sans re-sérialiser le JSON. Arrête et rapporte toute différence sans écrire de fichier. Après validation de tous les contrôles, crée exclusivement les cinq fichiers cibles avec le mode Python "xb" : aucune écriture ne doit écraser un fichier existant. En cas d'échec partiel, rapporte les noms créés et arrête sans nettoyage automatique. Ne modifie aucune des quatre fixtures initiales.

Ajoute ensuite uniquement des tests unittest purs pour : dépublication v2, republication v3, annulation v4 et reprogrammation v1 avec nouvel UUID et origine ; champs vides ou null de l'annulation ; signatures et en-têtes exacts ; histoires alternatives séparées ; conflit simulé entre deux types différents pour le même UUID/version malgré des clés d'idempotence différentes ; reprogrammation reçue avant son origine annulée, maintenue en attente dans une simulation en mémoire. Ne relâche pas les validations du parseur pour forcer un succès et ne revendique aucun effet métier, QR ou inbox durable.

Après revue des imports et confirmation de l'isolement système, lance uniquement le unittest pur avec l'interpréteur existant, un environnement vierge et HOME/TMPDIR temporaires. Rapporte distinctement le code du processus et le statut affiché par la commande englobante, les nombres de tests, les fichiers modifiés et les éventuels blocages. Aucun test du nouveau cycle n'a encore été exécuté.

Joins à ta réponse le patch expurgé syget-offline-review.patch pour que l'utilisateur puisse le transmettre dans la conversation SYGET ; si la pièce jointe n'est pas possible, affiche son contenu complet après vérification qu'il ne contient ni secret ni donnée personnelle. Ne le commite ou ne le publie pas simplement pour contourner l'erreur 403.
```
