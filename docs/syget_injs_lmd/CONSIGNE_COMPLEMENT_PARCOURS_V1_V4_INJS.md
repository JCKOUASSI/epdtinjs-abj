# Complément de revue hors ligne : parcours v1–v4

## Objet et limites

Ce complément rend transmissibles les **deux tests purs** déjà exécutés dans des copies synthétiques SYGET. Il ne remplace ni ne modifie le patch cumulatif `46e528…` ou son archive `a43097b8…`. Il ne constitue ni un nouveau patch cumulatif, ni une autorisation d'appliquer quoi que ce soit à l'arbre INJS. Sa réception et sa revue dans l'autre espace ne sont pas encore confirmées.

Le test existant `test_annulation_v4_seule_ne_resout_pas_l_origine_metier` couvre déjà une arrivée de v4 avant v1, suivie de v1, v2, v3 et du drainage de v4. Le complément ajoute explicitement **la réception v1→v2→v3→v4 dans l'ordre**, ainsi qu'un contrôle distinct pour v4 reçue en avance. Chaque test utilise les deux valeurs du booléen de simulation d'annulation directe ; cela ne choisit pas une règle métier. Le helper et les événements sont fictifs et en mémoire : ce n'est pas une inbox, une API HTTP, un test QR ni un E2E.

La revue INJS précédente a porté sur trois fichiers séparés, **sans test exécuté** faute de confinement système démontré ; le SHA du ZIP n'y a pas été vérifié. Les résultats ci-dessous proviennent uniquement de copies synthétiques de l'espace SYGET.

## Fichier à transmettre et identités

Le [fragment de code](complements/fragment_parcours_v1_v4.py.txt) est également reproduit ci-dessous pour faciliter une transmission textuelle. Il contient **deux méthodes `test_…` et une méthode auxiliaire**, pas trois tests. Ses octets sont encodés en UTF-8 avec fins de ligne LF, sans BOM et avec un seul LF final : **3 736 octets**, SHA-256 :

```text
373a1c40077a442e7e3bf786c26c1376a8a4d1bd9956603c41ef41fa62985c50
```

Comparer l'empreinte aux octets reçus par un canal distinct ; une empreinte démontre la concordance des octets, pas à elle seule leur provenance. Si la copie du bloc ci-dessous change les fins de ligne ou les espaces, ne pas l'exécuter avant de reconstituer et de vérifier les octets exacts.

| Référence | SHA-256 et portée |
| --- | --- |
| Patch INJS reçu `2c7869…` | `2c7869a85059c07f87af15275eca75fff8eb4d868660a44b815a54020e5e0cd7` ; cumulatif, base `93e439ecc1611bdd9a1351b992b5794ffc67bdd7` rapportée. |
| Proposition revue `46e528…` | `46e528f5bb9784b7b13d694a151f24775c87ed4601a779ef036179f5a474ca68` ; autre patch cumulatif, **pas un delta à appliquer sur le premier**. |
| Fichier de tests issu de `2c7869…` | **38 675 octets**, SHA-256 `095dd561ec721db7f0defa1a175923625f1949f79df9099a6fce1d52a54cec23` ; **27** méthodes de test. |
| Fichier de tests issu de `46e528…` | **60 028 octets**, SHA-256 `dc89c85e953c9490c0e66c5785037afff0407a6bccaacdbe9b36c4725b2857dd` ; **37** méthodes de test. |

Le fragment n'est **pas autonome** : il est destiné à la classe `ContratSygetVecteursTests` d'un des deux fichiers ci-dessus, après leurs méthodes existantes et avant le `if __name__ == "__main__":` de niveau module. Le parseur, les fixtures et helpers proviennent de la référence choisie. Ne pas l'ajouter à un fichier de l'arbre INJS de travail.

## Revue et répétition facultative

1. Conserver la branche courante, l'état suivi et les anciens fichiers non suivis. Examiner le fragment statiquement et relever la référence et les empreintes réellement disponibles. Si une référence diffère ou manque, s'arrêter et le signaler ; ne remplacer aucun fichier existant.
2. Si une copie synthétique neuve est nécessaire, la préparer **hors de tout dépôt**, avec le seul fichier Présences public de base dont le blob vaut `b29cfc5c6ed157804b6bef9dd179c7f1e98c12f0`, puis y appliquer un seul patch après `git apply --check`. Pour `46e528…`, suivre la [consigne initiale](CONSIGNE_REVUE_CONFLITS_ESPACE_INJS.md) ; pour `2c7869…`, appliquer les mêmes garde-fous en vérifiant sa propre empreinte indiquée ci-dessus et ses blobs. Utiliser une copie distincte pour chaque référence ; ne rien appliquer dans l'arbre INJS ni par-dessus l'autre patch. Contrôler les fixtures et le SHA du fichier de tests avant toute suite. Si la base ou les références ne peuvent pas être vérifiées, s'arrêter et le signaler.
3. Pour reproduire les fichiers déjà testés ici, travailler sur les **octets** de ce fichier de tests vérifié (`source`) et du fragment vérifié (`fragment`). Le marqueur ci-dessous doit apparaître exactement une fois à la fin du fichier, au niveau module. Insérer les méthodes avec les quatre espaces d'indentation conservés ; l'expression suivante décrit l'assemblage, sans écriture ni exécution de tests :

   ```python
   marqueur = b'if __name__ == "__main__":\n'
   assert source.count(marqueur) == 1
   complete = source.replace(marqueur, fragment + b'\n\n\n' + marqueur, 1)
   ```

   Créer le résultat en mode exclusif dans une **autre** copie temporaire neuve hors dépôt, avec seulement le parseur et les fixtures synthétiques nécessaires ; ne pas écraser la copie source. Vérifier les octets, les chemins sans liens et que les méthodes existantes sont inchangées. Les identités obtenues ici sont :

   | Fichier complété | Taille | SHA-256 | Tests purs réussis ici |
   | --- | ---: | --- | ---: |
   | `2c7869…` + fragment | 42 414 octets | `c294776401157340775c6b8f290b3343fb76c20988ec0f9df7b0e88d1085b7c1` | 29 |
   | `46e528…` + fragment | 63 767 octets | `d5f64e1d769e8ac9f3143ffa80964368177d8f984d085604624817cad7dff738` | 39 |

   Les résultats sont **distincts et non additifs**. Chaque nombre compte des méthodes de test, non les sous-cas du booléen. Les 27 et 37 méthodes précédentes sont conservées à AST identique ; leurs helpers ne sont pas nécessairement identiques entre les deux références.
4. Ne répéter les tests qu'après avoir établi au niveau système l'absence de sortie réseau et le refus des sockets et sous-processus natifs, ainsi que la limitation des lectures et l'interdiction des écritures hors du périmètre temporaire. Une interception Python seule ne suffit pas. **Si le confinement n'est pas démontré, ne pas exécuter les tests et rapporter le blocage.** Ne pas installer de dépendances ni lancer Django, une base, un service, un worker ou une suite générale. Aucune production ni donnée d'aperçu ne doit être sollicitée.
5. Rapporter la branche et le HEAD, les empreintes et différences observées, la préservation des fichiers, les garanties d'isolation effectivement constatées et, seulement si des tests sont exécutés, leurs réussites, échecs, erreurs, ignorés et les codes du processus et de sa commande englobante. Ne transmettre ni secret, donnée personnelle, QR réel, base ou journal brut.

Le parseur et son plafond restent inchangés ; l'autorisation métier, les conflits découverts après application et les grandes charges restent des arbitrages distincts. Les essais locaux n'établissent ni persistance, ni transaction, ni concurrence, ni connexion entre systèmes. Voir le [retour de revue et ses limites](RETOUR_REVUE_INJS_CONFLITS_ORIGINE.md).

## Fragment à examiner

Les octets du bloc, hors balises Markdown, correspondent au fichier joint. Ce fragment n'est pas un module autonome et ne doit pas être exécuté directement.

```python
    def _verifier_parcours_alternatif_complet(self, *, v4_en_avance, autoriser_directe):
        """Évaluer uniquement le helper en mémoire, sans décision métier."""
        publication, h_publication = self._vecteur("publication.json")
        depub, h_depub = self._vecteur_cycle("depublication.json")
        republ, h_republ = self._vecteur_cycle("republication.json")
        annulation, h_annulation = self._vecteur_cycle("annulation.json")
        reprog, h_reprog = self._vecteur_cycle("reprogrammation.json")
        origine = json.loads(publication)["seance_uuid"]
        uuid_reprog = json.loads(reprog)["seance_uuid"]
        boite = _ReprogrammationOrigineMemoireDeTest(
            self.secret_cycle_test, autoriser_annulation_directe=autoriser_directe,
        )
        self.assertEqual(boite.recevoir(reprog, h_reprog), "EN_ATTENTE_ORIGINE")
        self.assertEqual(boite.evenements_observes, [])
        if v4_en_avance:
            self.assertEqual(boite.recevoir(annulation, h_annulation), "EN_ATTENTE_VERSION")
            self.assertEqual(boite.en_attente_par_version[origine][4], json.loads(annulation))
            self.assertNotIn(origine, boite.annulees_resolues)

        parcours = [
            (1, "SEANCE_PUBLIEE", publication, h_publication),
            (2, "SEANCE_DEPUBLIEE", depub, h_depub),
            (3, "SEANCE_PUBLIEE", republ, h_republ),
        ]
        for version, _, corps, entetes in parcours:
            resultat = boite.recevoir(corps, entetes)
            if v4_en_avance and version == 3:
                self.assertEqual(resultat, "ANNULEE_ET_ORIGINE_RESOLUE")
            else:
                self.assertEqual(resultat, "OBSERVE")
                self.assertEqual(boite.derniere_version[origine], version)
                self.assertNotIn(origine, boite.annulees_resolues)
                self.assertEqual(len(boite.en_attente_par_origine[origine]), 1)
                self.assertEqual(
                    [(e["version"], e["event_type"]) for e in boite.evenements_observes],
                    [(v, t) for v, t, _, _ in parcours[:version]],
                )
        if not v4_en_avance:
            self.assertEqual(boite.recevoir(annulation, h_annulation), "ANNULEE_ET_ORIGINE_RESOLUE")

        self.assertEqual(boite.derniere_version[origine], 4)
        self.assertIn(origine, boite.annulees_resolues)
        self.assertEqual(boite.en_attente_par_version[origine], {})
        self.assertNotIn(origine, boite.en_attente_par_origine)
        self.assertEqual(
            boite.historique_par_uuid[origine],
            ["SEANCE_PUBLIEE", "SEANCE_DEPUBLIEE", "SEANCE_PUBLIEE", "SEANCE_ANNULEE"],
        )
        self.assertEqual(
            [(e["seance_uuid"], e["version"], e["event_type"]) for e in boite.evenements_observes],
            [
                (origine, 1, "SEANCE_PUBLIEE"),
                (origine, 2, "SEANCE_DEPUBLIEE"),
                (origine, 3, "SEANCE_PUBLIEE"),
                (origine, 4, "SEANCE_ANNULEE"),
                (uuid_reprog, 1, "SEANCE_REPROGRAMMEE"),
            ],
        )

    def test_parcours_complet_v1_a_v4_recu_dans_l_ordre(self):
        for autorisee in (False, True):
            with self.subTest(autorisation_directe=autorisee):
                self._verifier_parcours_alternatif_complet(
                    v4_en_avance=False, autoriser_directe=autorisee,
                )

    def test_parcours_complet_v4_avant_v1_applique_v1_a_v4_dans_l_ordre(self):
        for autorisee in (False, True):
            with self.subTest(autorisation_directe=autorisee):
                self._verifier_parcours_alternatif_complet(
                    v4_en_avance=True, autoriser_directe=autorisee,
                )
```
