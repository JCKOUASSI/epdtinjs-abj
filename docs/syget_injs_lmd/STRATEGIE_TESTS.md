# STRATÉGIE GLOBALE DE TESTS (SYGET-INJS LMD)

## 1. Pyramide de Validation Exigée
1. **Socle de Non-Régression SYGET (336 tests existants)** : `pytest` complet avec couverture `>= 78 %` (seuil bloquant `50 %`). Aucun test historique désactivé ni affaibli.
2. **Tests Unitaires `INJSAdapter` & Mapping** : import idempotent du référentiel officiel INJS (8 filières, 5 niveaux, 10 semestres, 323 UE, 397 ECUE, 12 familles), unicité des correspondances `ExternalEntityMapping`, gestion sans erreur de l'absence officielle de `MS S8` et des maquettes `F05`–`F08`.
3. **Tests Fonctionnels par Menu (Accueil, Formations, Auditeurs, Formateurs, Paramétrage, Simulation)** : vérification que chaque écran fonctionne à la fois en mode SYGET classique (par niveau administratif/vague) et en mode enrichi INJS-LMD (Filière/Niveau/Semestre/UE/ECUE).
4. **Tests du Moteur EDT & Sanctuarisation** : indisponibilités formateurs, sous-groupes TD/TP, mutualisation CM, conservation du `seance_uuid` après régénération et verrouillage des séances pointées.
5. **Tests d'Intégration et de Synchronisation Présences QR** : couverture intégrale et automatisée des **19 scénarios obligatoires** de la Section 12.11.
