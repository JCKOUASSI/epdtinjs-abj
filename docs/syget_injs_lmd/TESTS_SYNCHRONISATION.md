# CAHIER DES 19 SCÉNARIOS DE TESTS DE SYNCHRONISATION PRÉSENCES QR (SECTIONS 12.11 & 27)

Scénarios automatisés **locaux** dans `tests/injs_lmd/test_sync_presences_19_scenarios.py` ; ils utilisent des objets et des transports de test. Ils ne démontrent pas la compatibilité ni la livraison vers une instance Présences QR déployée. Les essais complémentaires de signature et de réconciliation sont décrits dans le [guide de sécurisation](GUIDE_SECURISATION_INTEROP.md).

| # | Scénario obligatoire | Événement / Comportement vérifié par test automatisé | Statut |
|---|---|---|---|
| **S01** | Création d'une séance en brouillon puis publication | Tant que `BROUILLON` : 0 événement émis, invisible sur `/api/interop/seances/`. À la publication : statut `PUBLIEE`, `version=1`, émission `SEANCE_PUBLIEE`. | **VALIDÉ (PASS)** |
| **S02** | Payload initial pour Présences QR | Construction locale du payload avec `seance_uuid`, contexte LMD, salle + géolocalisation, enseignant (`numero_badge`) et liste résolue des attendus. | **TEST LOCAL (PASS)** |
| **S03** | Modification d'horaire d'une séance publiée non pointée | Conservation du même `seance_uuid`, `version=2`, statut `MODIFIEE`, émission `SEANCE_MODIFIEE`. | **VALIDÉ (PASS)** |
| **S04** | Changement d'enseignant (`Formateur`) | Conservation du `seance_uuid`, mise à jour `numero_badge`/`injs_formateur_id`, `version+1`, émission `SEANCE_MODIFIEE`. | **VALIDÉ (PASS)** |
| **S05** | Changement de groupe affecté | Conservation du `seance_uuid`, recalcul immédiat des attendus du nouveau groupe, `version+1`, émission `SEANCE_MODIFIEE`. | **VALIDÉ (PASS)** |
| **S06** | Changement de salle | Conservation du `seance_uuid`, mise à jour salle + type de lieu + rayon géofence, `version+1`, émission `SEANCE_MODIFIEE`. | **VALIDÉ (PASS)** |
| **S07** | Annulation motivée d'une séance publiée non pointée | Statut `ANNULEE` + motif conservé, registre préservé, émission locale de `SEANCE_ANNULEE` dans l'Outbox ; l'invalidation distante du QR reste à vérifier. | **VALIDÉ (PASS)** |
| **S08** | Dépublication d'une séance publiée sans aucun pointage | Retrait contrôlé (`DEPUBLIEE`) et émission `SEANCE_DEPUBLIEE` dans l'Outbox. | **VALIDÉ (PASS)** |
| **S09** | Nouvelle publication après dépublication ou reprogrammation | Réactivation propre avec `version+1` (et nouveau `seance_uuid` chaîné par `seance_origine_uuid` + `SEANCE_REPROGRAMMEE` lors d'une reprogrammation post-annulation). | **VALIDÉ (PASS)** |
| **S10** | Synchronisation répétée (idempotence) | Les appels séquentiels de test ne créent pas de doublon local. Les appels de livraison entrelacés peuvent néanmoins renvoyer le même événement ; l'idempotence distante n'est pas démontrée. | **TEST LOCAL (PASS)** |
| **S11** | Indisponibilité réseau de Présences QR | L'action utilisateur dans SYGET réussit ; l'événement passe en `FAILED` dans l'Outbox avec trace de l'erreur et compteur de tentatives. | **VALIDÉ (PASS)** |
| **S12** | Relance après panne simulée | Une nouvelle invocation du service avec un transport de test réussi marque l’événement `DELIVERED`. Aucun planificateur ni ordre distant strict n’est démontré. | **TEST LOCAL (PASS)** |
| **S13** | Protection d'une séance déjà pointée (`DEJA_POINTEE`) | Refus strict de suppression manuelle ou ORM (`pre_delete`) et **sanctuarisation intégrale lors d'une régénération complète du groupe** (`generer_pour_groupe`). | **VALIDÉ (PASS)** |
| **S14** | Séance à groupe mutualisé (ex. CM commun G1 + G2) | Les étudiants attendus retournent exactement l'union dédoublonnée des membres de G1 et G2. | **VALIDÉ (PASS)** |
| **S15** | Séance de sous-groupe (`TD1` ou `TP1`) | Les étudiants attendus retournent **uniquement** les membres de `TD1` (jamais `TD2` ni `G2`). | **VALIDÉ (PASS)** |
| **S16** | Étudiant transféré d'un groupe `TD1` vers `TD2` | Après modification effective des lignes de groupe dans le test, l'étudiant n'est plus attendu en `TD1` et l'instantané clôturé reste intact. Une désinscription seule n'est pas filtrée automatiquement. | **TEST LOCAL (PASS)** |
| **S17** | Modification d'une séance proche de son début (≤ 10 min) | Garde-fou actif exigeant confirmation explicite avant l'ouverture QR, et émission d'un événement local si confirmée avant 1er pointage. | **VALIDÉ (PASS)** |
| **S18** | Tentative de modification/dépublication d'une séance en cours (`OUVERTE_EN_COURS`) | Blocage local après réception de l'état ; le retour depuis le vrai système QR n'est pas établi. | **TEST LOCAL (PASS)** |
| **S19** | Tentative de modification/suppression d'une séance clôturée (`CLOTUREE`) | Refus local dans les services testés ; instantané de clôture figé. Les courses inter-systèmes restent à tester. | **TEST LOCAL (PASS)** |
