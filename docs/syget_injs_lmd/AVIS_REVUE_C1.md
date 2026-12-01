# Revue statique indépendante C1 — avis reçu le 25/11/2026

> **Pièce conservée telle que reçue.** Aucune correction, aucune reformulation. La réponse du
> projet est dans [AVIS_REVUE_C1_REPONSE.md](AVIS_REVUE_C1_REPONSE.md). Les liens internes de
> l'avis ont été neutralisés faute d'objet dans ce dépôt.

**Aucun test, service ou serveur n'a été lancé. Le patch n'a pas été appliqué.** Cette revue
s'appuie sur le texte fourni et sur l'inspection ciblée du code Outbox, des vues API, de la
commande et des tests de contrat.

## Intégrité et portée

Les tailles et empreintes des trois fichiers listés dans le manifeste correspondent aux pièces
jointes : consigne, `REVUE_C1.md` et patch. Le patch reçu sous le nom `revue-c1-code.patch.txt`
fait **1 780 289 octets**, **40 116 lignes**, et son SHA-256 correspond à l'empreinte annoncée.
J'ai relevé **110 chemins distincts**, dans le périmètre déclaré, sans chemin absolu ni composant
`..`.

Je n'ai pas vérifié l'archive ZIP mentionnée dans la notice de transmission : elle n'est pas
jointe ici. Par ailleurs, le commit de base `776d1516…` est absent du dépôt courant, qui est un
autre dépôt, sur la branche `arena/8b6a41c1-backend-injs2026`, HEAD `730c798…`. Je ne peux donc
pas vérifier l'applicabilité du patch sur sa vraie base. Il reste non appliqué.

## Verdicts

| Point examiné | Verdict | Constat statique |
|---|---|---|
| Fencing et acquittement périmé | **À corriger — bloquant** | Le contrôle de génération refuse bien un ancien acquittement. Mais la revendication sélectionne d'abord des lignes, puis les met à jour avec une condition portant seulement sur `pk` et `bail_generation` : l'état et l'échéance du bail ne sont pas revalidés dans cette écriture conditionnelle. Une revendication devenue périmée peut donc, en concurrence avec un acquittement ou une mise en quarantaine, réécrire `APPLIQUE` ou `QUARANTAINE` en `LIVRE`. La lecture, la mise à jour de bail et les transitions ne forment pas une opération atomique de bout en bout. |
| Acquittement d'une remise | **À corriger — bloquant** | `accuser()` vérifie la génération mais pas que la livraison est à l'état `LIVRE` ni qu'un bail actif existe. Or le modèle initialise `bail_generation` à `0` : si une ligne `A_LIVRER` de génération zéro existe, un acquittement de génération `0` peut la rendre terminale sans remise préalable. La vue API vérifie le type entier, mais pas cet état métier. |
| Verrous d'activation | **Conforme pour le nouveau pull ; portée à préciser** | Le nouveau `/api/interop/reprise/evenements/` vérifie l'activation, l'autorisation nominale et la déclaration active du consommateur ; aucune création implicite n'est visible et la déclaration passe par la commande d'exploitation. En revanche, les voies historiques `/api/interop/evenements/` et `/api/interop/outbox/livrer/` ne passent pas par ces trois verrous. C'est cohérent avec le maintien annoncé du flux historique, mais l'affirmation « aucun événement n'est servi sans ces trois verrous » serait donc trop large. |
| Quarantaine | **À corriger si elle doit arrêter le consommateur ; levée conforme** | La sélection du nouveau flux exclut la ligne en `QUARANTAINE`, mais ne semble pas bloquer les événements suivants du même consommateur : elle continue à sélectionner les autres lignes `A_LIVRER`/`LIVRE`. La consigne demande explicitement de vérifier le blocage de la suite ; ce comportement n'est donc pas établi. En revanche, `lever_quarantaine()` exige bien un motif et un décideur non blancs, et la commande relaie ces deux champs. |
| Contrat OpenAPI | **Partiel** | Le test compare les chemins, méthodes annoncées et paramètres de route, et vérifie certains noms de routes. Mais il ne compare pas les schémas complets de requête/réponse ni les codes par opération. La recherche des codes HTTP est globale dans le fichier source ; le contrôle des méthodes repose sur `http_method_names`, qui inclut des méthodes Django par défaut même si la vue n'a pas de gestionnaire correspondant. Il peut donc manquer des divergences réelles. |
| Purge / rétention | **À corriger** | La purge exclut les anomalies encore ouvertes, mais `OutboxAnomalie.livraison` est en `PROTECT`. Une livraison `APPLIQUE` associée à une anomalie résolue reste donc protégée contre la suppression. Le chemin « quarantaine levée, anomalie résolue, livraison ensuite appliquée puis arrivée à rétention » risque de faire échouer la purge. |
| Coût et volumétrie | **Non tranché** | Les mesures rapportées sont séquentielles et locales ; aucune volumétrie cible INJS ni politique de rétention institutionnelle n'est fournie. Je ne peux pas conclure que le coût est acceptable. |

### Risques restant bloquants pour la mise en service

**R-10 reste bloquant** : l'état de reprise ne prouve pas l'application unique chez le
consommateur. Le dossier le reconnaît, et le code statique révèle en plus les courses et la
transition d'acquittement à sécuriser. Les inconnues de volumétrie/rétention, les courses non
testées entre instances, la restauration de production, le déploiement mixte et le retour arrière
de schéma restent également des blocages à lever avant activation. L'avis indépendant ne remplace
pas les accords INJS ni un E2E.

**Conclusion : avis défavorable à l'activation ou à une mise en service sur la base de ce patch en
l'état.** Cela ne préjuge pas de la suite après corrections, tests de concurrence et décision des
responsables. La branche, le HEAD et les fichiers de travail existants n'ont pas été modifiés.
