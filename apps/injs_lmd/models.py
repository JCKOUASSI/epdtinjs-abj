"""
Modèles complets de l'application découplée `apps.injs_lmd`.

Principes architecturaux (ADR-001 à ADR-004) :
1. Purement additif : aucune modification destructive des modèles SYGET historiques.
2. Source de vérité respectée :
   - INJS-LMD / Référentiel officiel INJS pour l'architecture académique (Écoles, Mentions,
     Filières F01..F08, Parcours, Niveaux L1..M2, Semestres S1..S10, Familles, Maquettes, UE, ECUE).
   - SYGET pour les calendriers opérationnels, le scoring salles, la simulation et la publication EDT.
   - Présences QR pour les pointages, retards, absences et clôtures de séances.
3. Identifiants stables : table universelle `ExternalEntityMapping` + `SeancePublicationRegistry`
   doté d'un `seance_uuid` (UUIDv4) permanent qui survit aux régénérations et protège les séances pointées.
"""

from __future__ import annotations

import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

# =============================================================================
# 1. SOCLE RÉFÉRENTIEL ACADÉMIQUE INJS-LMD
# =============================================================================


class AnneeAcademiqueRef(models.Model):
    """Année académique officielle INJS (ex: 2026-2027)."""

    code = models.CharField(max_length=20, unique=True, help_text="Format normalisé AAAA-AAAA, ex: 2026-2027")
    libelle = models.CharField(max_length=100)
    date_debut_indicative = models.DateField(
        null=True,
        blank=True,
        help_text="Date indicative LMD (ne remplace jamais les calendriers opérationnels SYGET).",
    )
    date_fin_indicative = models.DateField(null=True, blank=True)
    est_courante = models.BooleanField(default=False)
    actif = models.BooleanField(default=True)
    injs_external_id = models.CharField(max_length=64, blank=True, default="", db_index=True)

    class Meta:
        verbose_name = "Année académique INJS"
        verbose_name_plural = "Années académiques INJS"
        ordering = ["-code"]

    def __str__(self) -> str:
        return self.code


class EcoleRef(models.Model):
    """École interne de l'INJS Abidjan (`ENSEPS`, `ENSEP`)."""

    code = models.CharField(max_length=20, unique=True)
    libelle = models.CharField(max_length=200)
    actif = models.BooleanField(default=True)

    class Meta:
        verbose_name = "École INJS"
        verbose_name_plural = "Écoles INJS"
        ordering = ["code"]

    def __str__(self) -> str:
        return f"{self.code} — {self.libelle}"


class MentionRef(models.Model):
    """Mention LMD officielle (`STAPS`, `STASE`)."""

    sigle = models.CharField(max_length=20, unique=True)
    libelle = models.CharField(max_length=220)
    domaine = models.CharField(max_length=150, blank=True, default="")
    ecole = models.ForeignKey(EcoleRef, on_delete=models.PROTECT, related_name="mentions")
    actif = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Mention LMD"
        verbose_name_plural = "Mentions LMD"
        ordering = ["sigle"]

    def __str__(self) -> str:
        return f"{self.sigle} — {self.libelle}"


class FiliereRef(models.Model):
    """Filière officielle INJS (`F01` à `F08`)."""

    code = models.CharField(max_length=16, unique=True, help_text="Code officiel F01..F08")
    sigle = models.CharField(
        max_length=20, unique=True, help_text="Sigle opérationnel (EM, APA, ES, MS, AND, LOI, ECJP, GER)"
    )
    sigle_source = models.CharField(
        max_length=30,
        blank=True,
        default="",
        help_text="Sigle exact tel qu'écrit dans le classeur source INJS (vide pour F05, F06, F08).",
    )
    libelle = models.CharField(max_length=220)
    rang = models.PositiveSmallIntegerField(default=1)
    ecole = models.ForeignKey(EcoleRef, on_delete=models.PROTECT, related_name="filieres")
    mention = models.ForeignKey(MentionRef, on_delete=models.PROTECT, related_name="filieres")
    diplomes_prepares = models.CharField(max_length=220, blank=True, default="")
    maquette_publiee = models.BooleanField(
        default=False,
        help_text="Vrai uniquement lorsque le classeur officiel INJS publie des UE/ECUE (F01..F04).",
    )
    actif = models.BooleanField(default=True)
    injs_external_id = models.CharField(max_length=64, blank=True, default="", db_index=True)

    class Meta:
        verbose_name = "Filière INJS"
        verbose_name_plural = "Filières INJS"
        ordering = ["rang", "code"]

    def __str__(self) -> str:
        return f"{self.code} ({self.sigle}) — {self.libelle}"


class CycleLMDChoices(models.TextChoices):
    LICENCE = "LICENCE", "Licence (LMD)"
    MASTER = "MASTER", "Master (LMD)"
    DOCTORAT = "DOCTORAT", "Doctorat (LMD)"
    CONCOURS_PC = "CONCOURS_PC", "Concours Professorat de Collège"
    CYCLE_PRO = "CYCLE_PRO", "Cycle Professionnel"
    FORMATION_CARTE = "FORMATION_CARTE", "Formation à la carte"


class NiveauRef(models.Model):
    """Niveau académique (`L1`, `L2`, `L3`, `M1`, `M2`, `CP1`, `CP2`, `D1_3`)."""

    code = models.CharField(max_length=20, unique=True)
    libelle = models.CharField(max_length=120)
    cycle = models.CharField(max_length=24, choices=CycleLMDChoices.choices, default=CycleLMDChoices.LICENCE)
    ordre = models.PositiveSmallIntegerField(default=1)
    credits_annuels_ects = models.PositiveSmallIntegerField(default=60)
    sanction_diplome = models.CharField(max_length=200, blank=True, default="")
    actif = models.BooleanField(default=True)
    injs_external_id = models.CharField(max_length=64, blank=True, default="", db_index=True)

    class Meta:
        verbose_name = "Niveau académique INJS"
        verbose_name_plural = "Niveaux académiques INJS"
        ordering = ["ordre", "code"]

    def __str__(self) -> str:
        return f"{self.code} — {self.libelle}"


class SemestreRef(models.Model):
    """Semestre LMD officiel (`S1` à `S10`, 30 ECTS cibles)."""

    numero = models.PositiveSmallIntegerField(
        unique=True,
        validators=[MinValueValidator(1), MaxValueValidator(16)],
    )
    code = models.CharField(max_length=12, unique=True, help_text="Ex: S1, S2, ..., S10")
    libelle = models.CharField(max_length=100, help_text="Libellé exact du référentiel INJS, ex: Semestre 1 (M1/S7)")
    niveau = models.ForeignKey(NiveauRef, on_delete=models.PROTECT, related_name="semestres")
    credits_cibles_ects = models.PositiveSmallIntegerField(default=30)
    actif = models.BooleanField(default=True)
    injs_external_id = models.CharField(max_length=64, blank=True, default="", db_index=True)

    class Meta:
        verbose_name = "Semestre LMD"
        verbose_name_plural = "Semestres LMD"
        ordering = ["numero"]

    def __str__(self) -> str:
        return f"{self.code} — {self.libelle}"


class ParcoursRef(models.Model):
    """Parcours / offre académique LMD ou hors-LMD officielle de l'INJS."""

    code = models.CharField(max_length=40, unique=True)
    intitule = models.CharField(max_length=240)
    nature_cursus = models.CharField(max_length=24, choices=CycleLMDChoices.choices, default=CycleLMDChoices.LICENCE)
    ecole = models.ForeignKey(EcoleRef, on_delete=models.PROTECT, related_name="parcours", null=True, blank=True)
    filiere = models.ForeignKey(FiliereRef, on_delete=models.SET_NULL, related_name="parcours", null=True, blank=True)
    duree_libelle = models.CharField(max_length=80, blank=True, default="")
    conditions_acces = models.TextField(blank=True, default="")
    categorie = models.CharField(max_length=100, blank=True, default="")
    actif = models.BooleanField(default=True)
    injs_external_id = models.CharField(max_length=64, blank=True, default="", db_index=True)

    class Meta:
        verbose_name = "Parcours / Offre INJS"
        verbose_name_plural = "Parcours & Offres INJS"
        ordering = ["nature_cursus", "code"]

    def __str__(self) -> str:
        return f"{self.code} — {self.intitule}"


class FamilleModuleRef(models.Model):
    """Les 12 familles officielles de modules du classeur INJS (reliées à `referentiels.Specialite`)."""

    code = models.CharField(max_length=60, unique=True)
    libelle = models.CharField(max_length=200, unique=True)
    specialite_syget = models.ForeignKey(
        "referentiels.Specialite",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="familles_injs",
    )

    class Meta:
        verbose_name = "Famille de modules INJS"
        verbose_name_plural = "Familles de modules INJS"
        ordering = ["code"]

    def __str__(self) -> str:
        return f"{self.code} — {self.libelle}"


class MaquetteLMDRef(models.Model):
    """Maquette pédagogique officielle INJS (ex: Licence EM, Master EM — 20 maquettes par niveau)."""

    class StatutChoices(models.TextChoices):
        BROUILLON = "BROUILLON", "Brouillon"
        VALIDEE = "VALIDEE", "Validée (Immuable)"
        ARCHIVEE = "ARCHIVEE", "Archivée"

    code = models.CharField(max_length=50, unique=True, help_text="Ex: MAQ-EM-L1")
    intitule = models.CharField(max_length=220)
    filiere = models.ForeignKey(FiliereRef, on_delete=models.CASCADE, related_name="maquettes")
    parcours = models.ForeignKey(
        ParcoursRef, on_delete=models.SET_NULL, null=True, blank=True, related_name="maquettes"
    )
    niveau = models.ForeignKey(NiveauRef, on_delete=models.PROTECT, related_name="maquettes")
    annee_academique = models.ForeignKey(
        AnneeAcademiqueRef,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="maquettes",
    )
    statut = models.CharField(max_length=20, choices=StatutChoices.choices, default=StatutChoices.VALIDEE)
    anomalie_source = models.TextField(
        blank=True,
        default="",
        help_text="Trace honnête des écarts du classeur officiel (ex: absence officielle de MS S8).",
    )
    injs_external_id = models.CharField(max_length=64, blank=True, default="", db_index=True)

    class Meta:
        verbose_name = "Maquette LMD INJS"
        verbose_name_plural = "Maquettes LMD INJS"
        ordering = ["filiere__rang", "niveau__ordre"]

    def __str__(self) -> str:
        return f"{self.code} — {self.intitule}"


class UniteEnseignementRef(models.Model):
    """Unité d'Enseignement (UE) officielle INJS (323 UE dans les maquettes STAPS)."""

    cle_source = models.CharField(
        max_length=255,
        unique=True,
        help_text="Clé métier exacte de la feuille 8 du classeur INJS : « Filière|Semestre|UE ».",
    )
    code_technique = models.CharField(
        max_length=48,
        unique=True,
        help_text="Identifiant technique déterministe dérivé du rang (non présenté comme code ministériel).",
    )
    intitule = models.CharField(max_length=240)
    maquette = models.ForeignKey(MaquetteLMDRef, on_delete=models.CASCADE, related_name="ues")
    filiere = models.ForeignKey(FiliereRef, on_delete=models.CASCADE, related_name="ues")
    semestre = models.ForeignKey(SemestreRef, on_delete=models.PROTECT, related_name="ues")
    famille = models.ForeignKey(
        FamilleModuleRef,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ues",
    )
    credits_ects = models.PositiveSmallIntegerField(default=0)
    ordre = models.PositiveSmallIntegerField(default=1)
    reference_source = models.CharField(max_length=255, blank=True, default="")
    injs_external_id = models.CharField(max_length=64, blank=True, default="", db_index=True)

    class Meta:
        verbose_name = "Unité d'Enseignement (UE)"
        verbose_name_plural = "Unités d'Enseignement (UE)"
        ordering = ["filiere__rang", "semestre__numero", "ordre"]

    def __str__(self) -> str:
        return f"[{self.filiere.sigle} {self.semestre.code}] {self.intitule} ({self.credits_ects} ECTS)"


class ECUERef(models.Model):
    """Élément Constitutif d'UE (397 ECUE officiels), mappé vers `referentiels.Module` dans SYGET."""

    code_technique = models.CharField(max_length=56, unique=True)
    ue = models.ForeignKey(UniteEnseignementRef, on_delete=models.CASCADE, related_name="ecues")
    ordre = models.PositiveSmallIntegerField(default=1)
    intitule = models.CharField(max_length=240)
    volume_cm = models.PositiveSmallIntegerField(default=0)
    volume_td = models.PositiveSmallIntegerField(default=0)
    volume_tp = models.PositiveSmallIntegerField(default=0)
    module_syget = models.ForeignKey(
        "referentiels.Module",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ecues_injs",
        help_text="Module opérationnel SYGET correspondant à cet ECUE.",
    )
    injs_external_id = models.CharField(max_length=64, blank=True, default="", db_index=True)

    class Meta:
        verbose_name = "Élément Constitutif d'UE (ECUE)"
        verbose_name_plural = "Éléments Constitutifs d'UE (ECUE)"
        ordering = ["ue", "ordre"]
        constraints = [
            models.UniqueConstraint(fields=["ue", "ordre"], name="uniq_injs_ecue_ue_ordre"),
        ]

    @property
    def volume_total_maquette(self) -> int:
        return int(self.volume_cm + self.volume_td + self.volume_tp)

    def __str__(self) -> str:
        return f"{self.code_technique} — {self.intitule}"


class TypeSeanceLMDChoices(models.TextChoices):
    CM = "CM", "CM (Cours magistral)"
    TD = "TD", "TD (Travaux dirigés)"
    TP = "TP", "TP / Pratique APS"
    STAGE = "STAGE", "Stage"
    EVALUATION = "EVALUATION", "Évaluation"
    SEMINAIRE = "SEMINAIRE", "Séminaire de recherche"
    AUTRE = "AUTRE", "Autre"


class TypeGroupeLMDChoices(models.TextChoices):
    PROMOTION_CM = "PROMOTION_CM", "Promotion entière / Cours Magistral"
    TD = "TD", "Groupe de Travaux Dirigés (TD)"
    TP = "TP", "Sous-groupe TP / Pratique APS"
    SPECIALITE_APS = "SPECIALITE_APS", "Groupe de Spécialité Sportive (APS)"


class StatutEtudiantINJSChoices(models.TextChoices):
    PRE_INSCRIT = "PRE_INSCRIT", "Pré-inscrit"
    INSCRIT = "INSCRIT", "Inscrit"
    EN_COURS = "EN_COURS", "En cours"
    ADMIS = "ADMIS", "Admis(e)"
    REDOUBLE = "REDOUBLE", "Redouble"
    AJOURNE = "AJOURNE", "Ajourné(e)"
    EXCLU = "EXCLU", "Exclu(e)"
    DIPLOME = "DIPLOME", "Diplômé(e)"
    ABANDON = "ABANDON", "Abandon"


class TypeLieuINJSChoices(models.TextChoices):
    COURS = "COURS", "Salle de cours"
    AMPHI = "AMPHI", "Amphithéâtre (CM)"
    TD = "TD", "Salle de TD"
    TP = "TP", "Salle de TP"
    SPORT = "SPORT", "Terrain / Gymnase / Installation sportive"
    INFORMATIQUE = "INFORMATIQUE", "Salle informatique"
    LABORATOIRE = "LABORATOIRE", "Laboratoire"
    AUTRE = "AUTRE", "Autre"


# =============================================================================
# 2. TABLE UNIVERSELLE D'IDENTIFIANTS STABLES INTER-APPLICATIFS
# =============================================================================


class ExternalEntityMapping(models.Model):
    """Correspondance déterministe et auditée entre SYGET, INJS-LMD et Présences QR."""

    class EntityType(models.TextChoices):
        ANNEE_ACADEMIQUE = "ANNEE_ACADEMIQUE", "Année académique"
        FILIERE = "FILIERE", "Filière"
        PARCOURS = "PARCOURS", "Parcours / Offre"
        MAQUETTE = "MAQUETTE", "Maquette LMD"
        NIVEAU = "NIVEAU", "Niveau académique"
        SEMESTRE = "SEMESTRE", "Semestre LMD"
        FAMILLE_MODULE = "FAMILLE_MODULE", "Famille de modules"
        UE = "UE", "Unité d'Enseignement"
        ECUE = "ECUE", "ECUE"
        FORMATION = "FORMATION", "Formation SYGET"
        PERIODE = "PERIODE", "Période de formation"
        MODULE = "MODULE", "Module SYGET"
        GROUPE = "GROUPE", "Groupe / Sous-groupe"
        AUDITEUR = "AUDITEUR", "Étudiant / Participant"
        FORMATEUR = "FORMATEUR", "Enseignant / Intervenant"
        SITE = "SITE", "Site"
        BATIMENT = "BATIMENT", "Bâtiment"
        SALLE = "SALLE", "Salle"
        VAGUE = "VAGUE", "Vague / Cohorte"
        SEANCE = "SEANCE", "Séance EDT"

    class SourceSystem(models.TextChoices):
        REFERENTIEL_OFFICIEL_INJS = "REFERENTIEL_OFFICIEL_INJS", "Référentiel officiel INJS (XLSX/JSON)"
        INJS_LMD = "INJS_LMD", "Application métier INJS-LMD"
        PRESENCES_QR = "PRESENCES_QR", "Module Présences QR"

    entity_type = models.CharField(max_length=32, choices=EntityType.choices, db_index=True)
    source_system = models.CharField(
        max_length=32,
        choices=SourceSystem.choices,
        default=SourceSystem.INJS_LMD,
        db_index=True,
    )
    syget_id = models.PositiveBigIntegerField(db_index=True)
    external_id = models.CharField(max_length=128, db_index=True)
    external_uuid = models.UUIDField(null=True, blank=True, db_index=True)
    code_metier = models.CharField(max_length=255, blank=True, default="", db_index=True)
    metadata = models.JSONField(default=dict, blank=True)
    synced_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Correspondance externe (SYGET ↔ INJS)"
        verbose_name_plural = "Correspondances externes (SYGET ↔ INJS)"
        constraints = [
            models.UniqueConstraint(
                fields=["entity_type", "source_system", "syget_id"],
                name="uniq_mapping_entity_source_syget",
            ),
            models.UniqueConstraint(
                fields=["entity_type", "source_system", "external_id"],
                name="uniq_mapping_entity_source_extid",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.entity_type}:{self.syget_id} ↔ {self.source_system}:{self.external_id}"


# =============================================================================
# 3. PROFILS D'EXTENSION NON-DESTRUCTIFS DES ENTITÉS SYGET (MISSIONS 7 À 11)
# =============================================================================


class FormationProfilLMD(models.Model):
    """Qualification académique INJS-LMD d'une `Formation` SYGET (calendriers SYGET préservés)."""

    formation = models.OneToOneField(
        "formations.Formation",
        on_delete=models.CASCADE,
        related_name="profil_lmd",
    )
    est_cursus_lmd = models.BooleanField(default=False)
    annee_academique = models.ForeignKey(
        AnneeAcademiqueRef,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="formations_syget",
    )
    filiere = models.ForeignKey(
        FiliereRef,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="formations_syget",
    )
    parcours = models.ForeignKey(
        ParcoursRef,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="formations_syget",
    )
    niveau = models.ForeignKey(
        NiveauRef,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="formations_syget",
    )
    maquette = models.ForeignKey(
        MaquetteLMDRef,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="formations_syget",
    )
    injs_formation_id = models.CharField(max_length=64, blank=True, default="", db_index=True)

    class Meta:
        verbose_name = "Qualification LMD de Formation"
        verbose_name_plural = "Qualifications LMD de Formations"

    def __str__(self) -> str:
        return f"Profil LMD — {self.formation}"


class PeriodeProfilLMD(models.Model):
    """Associe une `FormationPeriode` SYGET à un `SemestreRef` LMD sans altérer ses dates/rythmes."""

    periode = models.OneToOneField(
        "formations.FormationPeriode",
        on_delete=models.CASCADE,
        related_name="profil_lmd",
    )
    semestre = models.ForeignKey(
        SemestreRef,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="periodes_syget",
    )

    class Meta:
        verbose_name = "Qualification Semestre LMD de Période"
        verbose_name_plural = "Qualifications Semestre LMD de Périodes"

    def __str__(self) -> str:
        return f"{self.periode} → {self.semestre or 'Hors semestre LMD'}"


class FormationModuleProfilLMD(models.Model):
    """Qualifie un `FormationModule` SYGET avec son UE, son ECUE et la répartition CM/TD/TP."""

    formation_module = models.OneToOneField(
        "formations.FormationModule",
        on_delete=models.CASCADE,
        related_name="profil_lmd",
    )
    ue = models.ForeignKey(
        UniteEnseignementRef,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="formation_modules_syget",
    )
    ecue = models.ForeignKey(
        ECUERef,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="formation_modules_syget",
    )
    type_seance_par_defaut = models.CharField(
        max_length=16,
        choices=TypeSeanceLMDChoices.choices,
        default=TypeSeanceLMDChoices.CM,
    )
    volume_cm = models.PositiveSmallIntegerField(default=0)
    volume_td = models.PositiveSmallIntegerField(default=0)
    volume_tp = models.PositiveSmallIntegerField(default=0)

    class Meta:
        verbose_name = "Qualification UE/ECUE de Module de Formation"
        verbose_name_plural = "Qualifications UE/ECUE de Modules de Formation"

    def __str__(self) -> str:
        return f"{self.formation_module} ({self.ecue or self.ue or self.type_seance_par_defaut})"


class GroupeProfilLMD(models.Model):
    """Étend `groupes.Groupe` pour gérer les sous-groupes TD/TP et la filiation promotion → TD → TP."""

    groupe = models.OneToOneField(
        "groupes.Groupe",
        on_delete=models.CASCADE,
        related_name="profil_lmd",
    )
    type_groupe = models.CharField(
        max_length=20,
        choices=TypeGroupeLMDChoices.choices,
        default=TypeGroupeLMDChoices.TD,
    )
    groupe_parent = models.ForeignKey(
        "groupes.Groupe",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sous_groupes_lmd",
        help_text="Groupe parent (ex: Promotion L1-EM pour le sous-groupe L1-EM-G1-TP1).",
    )
    niveau = models.ForeignKey(
        NiveauRef,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="groupes_syget",
    )
    semestre = models.ForeignKey(
        SemestreRef,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="groupes_syget",
    )
    sport_specialite = models.CharField(max_length=80, blank=True, default="")
    injs_groupe_id = models.CharField(max_length=64, blank=True, default="", db_index=True)

    class Meta:
        verbose_name = "Profil LMD de Groupe"
        verbose_name_plural = "Profils LMD de Groupes"

    def clean(self) -> None:
        super().clean()
        if self.groupe_parent_id and self.groupe_id and self.groupe_parent_id == self.groupe_id:
            raise ValidationError({"groupe_parent": "Un groupe ne peut pas être son propre parent."})
        if self.groupe_parent_id and self.groupe_id and self.groupe_parent.formation_id != self.groupe.formation_id:
            raise ValidationError({"groupe_parent": "Le groupe parent doit appartenir à la même formation."})

    def __str__(self) -> str:
        return f"{self.groupe} ({self.get_type_groupe_display()})"


class AuditeurProfilLMD(models.Model):
    """Informations académiques INJS-LMD rattachées à un `Auditeur` SYGET."""

    auditeur = models.OneToOneField(
        "auditeurs.Auditeur",
        on_delete=models.CASCADE,
        related_name="profil_lmd",
        verbose_name="Étudiant",
    )
    annee_academique = models.ForeignKey(
        AnneeAcademiqueRef,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="auditeurs_syget",
    )
    filiere = models.ForeignKey(
        FiliereRef,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="auditeurs_syget",
    )
    parcours = models.ForeignKey(
        ParcoursRef,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="auditeurs_syget",
    )
    niveau = models.ForeignKey(
        NiveauRef,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="auditeurs_syget",
    )
    statut_etudiant = models.CharField(
        max_length=20,
        choices=StatutEtudiantINJSChoices.choices,
        default=StatutEtudiantINJSChoices.INSCRIT,
    )
    sport_specialite = models.CharField(max_length=80, blank=True, default="")
    sexe = models.CharField(max_length=1, choices=[("M", "M"), ("F", "F")], blank=True, default="")
    email = models.EmailField(blank=True, default="")
    telephone = models.CharField(max_length=30, blank=True, default="")
    injs_participant_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    dossier_etudiant_uuid = models.UUIDField(null=True, blank=True, db_index=True)

    class Meta:
        verbose_name = "Profil académique LMD d'étudiant"
        verbose_name_plural = "Profils académiques LMD d'étudiants"

    def __str__(self) -> str:
        return f"Profil LMD — {self.auditeur}"


class FormateurProfilLMD(models.Model):
    """Informations RH / Enseignant INJS-LMD rattachées à un `Formateur` SYGET."""

    class StatutEnseignantChoices(models.TextChoices):
        PERMANENT = "PERMANENT", "Enseignant permanent"
        VACATAIRE = "VACATAIRE", "Enseignant vacataire"
        MISSIONNAIRE = "MISSIONNAIRE", "Intervenant missionnaire"

    formateur = models.OneToOneField(
        "formations.Formateur",
        on_delete=models.CASCADE,
        related_name="profil_lmd",
        verbose_name="Enseignant",
    )
    grade_enseignant = models.CharField(max_length=100, blank=True, default="")
    statut_enseignant = models.CharField(
        max_length=20,
        choices=StatutEnseignantChoices.choices,
        default=StatutEnseignantChoices.PERMANENT,
    )
    ecole_rattachement = models.ForeignKey(
        EcoleRef,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="formateurs_syget",
    )
    volume_statutaire_annuel_h = models.PositiveSmallIntegerField(default=0)
    email = models.EmailField(blank=True, default="")
    telephone = models.CharField(max_length=30, blank=True, default="")
    injs_formateur_id = models.CharField(max_length=64, blank=True, default="", db_index=True)

    class Meta:
        verbose_name = "Profil enseignant INJS"
        verbose_name_plural = "Profils enseignants INJS"

    def __str__(self) -> str:
        return f"Profil Enseignant — {self.formateur}"


class IndisponibiliteFormateur(models.Model):
    """Période d'indisponibilité d'un formateur prise en compte par le générateur EDT SYGET."""

    formateur = models.ForeignKey(
        "formations.Formateur",
        on_delete=models.CASCADE,
        related_name="indisponibilites",
        verbose_name="Enseignant",
    )
    date_debut = models.DateField()
    date_fin = models.DateField()
    heure_debut = models.TimeField(
        null=True,
        blank=True,
        help_text="Vide = journée entière indisponible.",
    )
    heure_fin = models.TimeField(null=True, blank=True)
    motif = models.CharField(max_length=200, blank=True, default="")
    actif = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Indisponibilité d'enseignant"
        verbose_name_plural = "Indisponibilités d'enseignants"
        ordering = ["-date_debut", "formateur__nom"]

    def clean(self) -> None:
        super().clean()
        if self.date_debut and self.date_fin and self.date_fin < self.date_debut:
            raise ValidationError({"date_fin": "La date de fin doit être postérieure ou égale à la date de début."})
        if bool(self.heure_debut) != bool(self.heure_fin):
            raise ValidationError("Renseignez à la fois l'heure de début et l'heure de fin, ou laissez les deux vides.")
        if self.heure_debut and self.heure_fin and self.heure_fin <= self.heure_debut:
            raise ValidationError({"heure_fin": "L'heure de fin doit être strictement après l'heure de début."})

    def bloque_creneau(self, jour, h_debut, h_fin) -> bool:
        if not self.actif:
            return False
        if not (self.date_debut <= jour <= self.date_fin):
            return False
        if self.heure_debut is None or self.heure_fin is None:
            return True
        return self.heure_debut < h_fin and h_debut < self.heure_fin

    def __str__(self) -> str:
        return f"{self.formateur} indisponible du {self.date_debut} au {self.date_fin}"


class SalleProfilINJS(models.Model):
    """Métadonnées INJS & Géofencing Présences QR rattachées à une `Salle` SYGET."""

    salle = models.OneToOneField(
        "parametrage.Salle",
        on_delete=models.CASCADE,
        related_name="profil_injs",
    )
    type_lieu = models.CharField(
        max_length=20,
        choices=TypeLieuINJSChoices.choices,
        default=TypeLieuINJSChoices.COURS,
    )
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    rayon_geofence_m = models.PositiveSmallIntegerField(
        default=150,
        validators=[MinValueValidator(10), MaxValueValidator(2000)],
        help_text="Rayon autorisé en mètres pour la validation GPS Présences QR.",
    )
    geofence_actif = models.BooleanField(default=True)
    injs_salle_id = models.CharField(max_length=64, blank=True, default="", db_index=True)

    class Meta:
        verbose_name = "Profil INJS & Géofence de Salle"
        verbose_name_plural = "Profils INJS & Géofence de Salles"

    @property
    def a_coordonnees_gps(self) -> bool:
        return self.latitude is not None and self.longitude is not None

    def __str__(self) -> str:
        return f"{self.salle} ({self.get_type_lieu_display()})"


# =============================================================================
# 4. REGISTRE PERMANENT DES SÉANCES & SYNCHRONISATION PRÉSENCES QR (M12, M14, M15)
# =============================================================================


class SeancePublicationRegistry(models.Model):
    """
    Identité permanente (`seance_uuid`) d'une séance SYGET pour l'interopérabilité Présences QR.

    - Survit à la suppression/recréation technique d'une ligne `seances.Seance` (`SET_NULL`)
      grâce à sa `cle_logique` de réconciliation.
    - La formation et le groupe principal sont protégés contre les suppressions
      ORM afin de conserver le registre, même après annulation. Les signaux
      couvrent certains autres liens et les services de cycle de vie protègent
      les séances ouvertes, pointées ou clôturées. Ces protections ne couvrent
      pas les écritures directes hors protocole.
    """

    class StatutPublication(models.TextChoices):
        BROUILLON = "BROUILLON", "Brouillon (non publié)"
        PUBLIEE = "PUBLIEE", "Publiée vers Présences QR"
        MODIFIEE = "MODIFIEE", "Publiée et modifiée"
        DEPUBLIEE = "DEPUBLIEE", "Dépubliée (retirée avant pointage)"
        ANNULEE = "ANNULEE", "Annulée (tracée)"
        CLOTUREE = "CLOTUREE", "Clôturée (immuable)"

    class EtatPointageExterne(models.TextChoices):
        AUCUN = "AUCUN", "Aucun pointage enregistré"
        OUVERTE_EN_COURS = "OUVERTE_EN_COURS", "Séance QR ouverte / en cours"
        DEJA_POINTEE = "DEJA_POINTEE", "Au moins un pointage enregistré"
        CLOTUREE = "CLOTUREE", "Présences clôturées"

    seance_uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    seance = models.OneToOneField(
        "seances.Seance",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="registre_publication",
    )
    formation = models.ForeignKey(
        "formations.Formation",
        on_delete=models.PROTECT,
        related_name="registres_seances",
    )
    groupe_principal = models.ForeignKey(
        "groupes.Groupe",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="registres_seances_principales",
    )
    groupes_mutualises = models.ManyToManyField(
        "groupes.Groupe",
        blank=True,
        related_name="registres_seances_mutualisees",
        help_text="Groupes supplémentaires attendus lorsque la séance est mutualisée (ex: CM commun G1+G2).",
    )
    module = models.ForeignKey(
        "referentiels.Module",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="registres_seances",
    )
    ue = models.ForeignKey(
        UniteEnseignementRef,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="registres_seances",
    )
    ecue = models.ForeignKey(
        ECUERef,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="registres_seances",
    )
    type_seance = models.CharField(
        max_length=16,
        choices=TypeSeanceLMDChoices.choices,
        default=TypeSeanceLMDChoices.CM,
    )
    cle_logique = models.CharField(
        max_length=180,
        blank=True,
        default="",
        db_index=True,
        help_text="Clé déterministe (formation:groupe:module:rang) pour réconcilier l'UUID lors d'une régénération.",
    )
    statut = models.CharField(
        max_length=16,
        choices=StatutPublication.choices,
        default=StatutPublication.BROUILLON,
        db_index=True,
    )
    etat_pointage = models.CharField(
        max_length=20,
        choices=EtatPointageExterne.choices,
        default=EtatPointageExterne.AUCUN,
        db_index=True,
    )
    nb_pointages_signales = models.PositiveIntegerField(default=0)
    quarantaine_pointage_at = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
        db_index=True,
        help_text="Protection conservatoire après un callback contradictoire ; ne prouve pas un pointage réel.",
    )
    version = models.PositiveIntegerField(default=1)
    est_publiee_au_moins_une_fois = models.BooleanField(default=False)
    motif_annulation = models.CharField(max_length=255, blank=True, default="")
    seance_origine = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reprogrammations",
    )

    # Snapshot fidèle permettant de conserver l'historique même après annulation logique
    snapshot_date = models.DateField(null=True, blank=True)
    snapshot_heure_debut = models.TimeField(null=True, blank=True)
    snapshot_heure_fin = models.TimeField(null=True, blank=True)
    snapshot_salle_id = models.PositiveBigIntegerField(null=True, blank=True)
    snapshot_salle_nom = models.CharField(max_length=150, blank=True, default="")
    snapshot_formateur_id = models.PositiveBigIntegerField(null=True, blank=True)
    snapshot_formateur_numero = models.CharField(max_length=50, blank=True, default="")
    # Deux champs de séance de 150 caractères, séparés par un espace.
    snapshot_formateur_nom = models.CharField(max_length=301, blank=True, default="")
    dernier_payload = models.JSONField(default=dict, blank=True)

    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="seances_publiees_syget",
    )
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Registre de publication de séance"
        verbose_name_plural = "Registres de publication des séances"
        ordering = ["-snapshot_date", "snapshot_heure_debut"]

    @property
    def est_en_quarantaine(self) -> bool:
        """Protéger aussi une notification anormale dont l'horodatage manque.

        La requête n'utilise pas le cache de relations de l'instance. Les
        appelants qui écrivent doivent toujours relire sous le verrou du registre.
        Une notification et sa date sont normalement écrites ensemble : une
        notification sans date signale une incohérence à arbitrer, pas une levée.
        """
        if self.quarantaine_pointage_at is not None:
            return True
        if self.pk is None:
            return False
        return (
            NotificationPointageEnQuarantaine.objects.using(self._state.db or "default")
            .filter(registre_id=self.pk)
            .exists()
        )

    @property
    def est_protegee_hors_quarantaine(self) -> bool:
        """État protecteur enregistré, sans déduire une quarantaine de son absence."""
        return (
            self.etat_pointage
            in {
                self.EtatPointageExterne.OUVERTE_EN_COURS,
                self.EtatPointageExterne.DEJA_POINTEE,
                self.EtatPointageExterne.CLOTUREE,
            }
            or self.statut == self.StatutPublication.CLOTUREE
            or self.nb_pointages_signales > 0
        )

    @property
    def est_verrouillee_par_pointage(self) -> bool:
        return self.est_protegee_hors_quarantaine or self.est_en_quarantaine

    def __str__(self) -> str:
        return f"Séance {self.seance_uuid} [{self.statut} v{self.version}]"


class NotificationPointageEnQuarantaine(models.Model):
    """Signal normalisé conservé sans prétendre qu'il a été appliqué.

    Sans identifiant de notification distant, les mêmes état et compteur sont
    dédupliqués par registre : il ne s'agit pas d'un journal de tous les appels.
    Le motif d'absence indique ce qui était visible juste avant ce nouveau
    signal, pas le contenu ni la date d'un signal antérieur manquant. Le marqueur
    d'historique peut avoir été ajouté lors d'un rejeu du même couple : `recu_at`
    n'établit donc pas la date de cette observation supplémentaire.
    """

    MOTIF_ABSENCE_NOTIFICATION_OBSERVEE = "QUARANTAINE_SANS_NOTIFICATION"
    MOTIF_COLLISION_CLE_OUTBOX = "CLE_OUTBOX_DEJA_UTILISEE"
    MOTIF_HISTORIQUE_OUTBOX_INCOHERENT = "HISTORIQUE_OUTBOX_INCOHERENT"

    registre = models.ForeignKey(
        SeancePublicationRegistry,
        on_delete=models.PROTECT,
        related_name="notifications_pointage_quarantaine",
    )
    etat_pointage = models.CharField(max_length=20, choices=SeancePublicationRegistry.EtatPointageExterne.choices)
    nb_pointages = models.PositiveIntegerField()
    motif = models.CharField(max_length=40)
    historique_outbox_incoherent_observe = models.BooleanField(
        default=False,
        editable=False,
        help_text=(
            "Historique courant incohérent observé lors d'un callback de ce couple ; "
            "l'observation peut dater d'un rejeu postérieur à recu_at."
        ),
    )
    recu_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Notification de pointage en quarantaine"
        verbose_name_plural = "Notifications de pointage en quarantaine"
        constraints = [
            models.UniqueConstraint(
                fields=["registre", "etat_pointage", "nb_pointages"],
                name="uniq_quarantaine_signal_pointage",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.registre.seance_uuid} — {self.etat_pointage} ({self.nb_pointages})"


class InstantaneAttendusSeance(models.Model):
    """Photographie horodatée à publication, début de pointage ou clôture d'une séance."""

    registre = models.ForeignKey(
        SeancePublicationRegistry,
        on_delete=models.CASCADE,
        related_name="instantanes_attendus",
    )
    version_seance = models.PositiveIntegerField(default=1)
    motif = models.CharField(max_length=40, default="PUBLICATION")
    effectif = models.PositiveIntegerField(default=0)
    attendus_json = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Instantané des attendus de séance"
        verbose_name_plural = "Instantanés des attendus de séances"
        ordering = ["-created_at"]


class SyncOutboxEvent(models.Model):
    """
    Boîte d'envoi transactionnelle (Outbox Pattern) vers Présences QR et INJS-LMD.

    Exposée en Pull et en Push Webhook signé. Une barrière locale freine les
    événements à partir du premier événement d'un registre en quarantaine ;
    après collision de clé constatée par callback, elle commence au premier
    événement de toute l'Outbox. Elle ne révoque pas les échanges déjà autorisés.
    Un identifiant n'est pas un ordre de commit : le
    curseur `apres` peut manquer un événement. Déduplication, reprise et ordre
    distants restent à établir ; le pull et le push partagent le statut.
    """

    class EventType(models.TextChoices):
        SEANCE_PUBLIEE = "SEANCE_PUBLIEE", "Séance publiée"
        SEANCE_MODIFIEE = "SEANCE_MODIFIEE", "Séance modifiée"
        SEANCE_DEPUBLIEE = "SEANCE_DEPUBLIEE", "Séance dépubliée"
        SEANCE_ANNULEE = "SEANCE_ANNULEE", "Séance annulée"
        SEANCE_REPROGRAMMEE = "SEANCE_REPROGRAMMEE", "Séance reprogrammée"
        SEANCE_CLOTUREE = "SEANCE_CLOTUREE", "Séance clôturée"

    class DeliveryStatus(models.TextChoices):
        PENDING = "PENDING", "En attente d'envoi / consommation"
        DELIVERED = "DELIVERED", "Livré / acquitté"
        FAILED = "FAILED", "Échec (en attente de reprise)"

    event_uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    idempotency_key = models.CharField(max_length=140, unique=True)
    registre = models.ForeignKey(
        SeancePublicationRegistry,
        on_delete=models.CASCADE,
        related_name="evenements_sync",
    )
    event_type = models.CharField(max_length=28, choices=EventType.choices, db_index=True)
    seance_version = models.PositiveIntegerField(default=1)
    payload = models.JSONField(default=dict)
    statut_livraison = models.CharField(
        max_length=16,
        choices=DeliveryStatus.choices,
        default=DeliveryStatus.PENDING,
        db_index=True,
    )
    tentatives = models.PositiveSmallIntegerField(default=0)
    code_http_dernier = models.PositiveSmallIntegerField(null=True, blank=True)
    derniere_erreur = models.TextField(blank=True, default="")
    consomme_par_pull = models.BooleanField(default=False, db_index=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    next_retry_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Événement de synchronisation Présences QR"
        verbose_name_plural = "Événements de synchronisation Présences QR"
        ordering = ["id"]

    def __str__(self) -> str:
        return f"#{self.pk} {self.event_type} ({self.registre.seance_uuid} v{self.seance_version}) [{self.statut_livraison}]"


class ConsommateurOutboxPrototype(models.Model):
    """Identité fictive de test : ni authentification ni inscription opérationnelle."""

    identifiant = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    nom = models.CharField(max_length=64, unique=True)

    class Meta:
        verbose_name = "Consommateur Outbox expérimental"
        verbose_name_plural = "Consommateurs Outbox expérimentaux"


class ReceptionOutboxPrototype(models.Model):
    """Déclaration de réception simulée, distincte de l'acquittement historique.

    La FK bloque certaines suppressions de l'événement référencé tant que la
    déclaration existe. Elle ne conserve ni les événements encore non déclarés
    ni un historique immuable. Elle affecte aussi les suppressions legacy.
    """

    consommateur = models.ForeignKey(
        ConsommateurOutboxPrototype,
        on_delete=models.PROTECT,
        related_name="receptions",
    )
    evenement = models.ForeignKey(
        SyncOutboxEvent,
        to_field="event_uuid",
        db_column="evenement_uuid",
        on_delete=models.PROTECT,
        related_name="receptions_prototype",
    )
    declaree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Réception Outbox expérimentale"
        verbose_name_plural = "Réceptions Outbox expérimentales"
        constraints = [
            models.UniqueConstraint(fields=["consommateur", "evenement"], name="uniq_outbox_proto_reception")
        ]


class BailOutboxPrototype(models.Model):
    """Bail fictif par événement et consommateur ; ni identité ni livraison réelles.

    La FK bloque certaines suppressions dès la revendication, mais les événements
    non revendiqués et les écritures hors protocole ne sont pas protégés.
    """

    consommateur = models.ForeignKey(ConsommateurOutboxPrototype, on_delete=models.PROTECT, related_name="baux")
    evenement = models.ForeignKey(
        SyncOutboxEvent,
        to_field="event_uuid",
        db_column="evenement_uuid",
        on_delete=models.PROTECT,
        related_name="baux_prototype",
    )
    identifiant = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    generation = models.PositiveBigIntegerField(default=1)
    expire_le = models.DateTimeField()
    reception_declaree_le = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Bail Outbox expérimental"
        verbose_name_plural = "Baux Outbox expérimentaux"
        constraints = [
            models.UniqueConstraint(fields=["consommateur", "evenement"], name="uniq_outbox_proto_bail"),
            models.CheckConstraint(check=models.Q(generation__gte=1), name="ck_outbox_proto_bail_generation"),
        ]


# =============================================================================
# 4. REPRISE OUTBOX v1 — SOCLE INERTE (R-10)
# =============================================================================
#
# Ces trois tables matérialisent la cible de la spécification `SPECIFICATION_REPRISE_OUTBOX_V1.md`.
# **Aucune sélection ne les utilise** : la reprise reste désactivée par défaut
# (`INTEROP_REPRISE_OUTBOX_ACTIVE=False`) et le pull actuel conserve son curseur `apres`.
# Elles n'ont donc aucun effet sur les échanges tant que B2 n'est pas activé explicitement.
# Elles ne réutilisent pas les tables du prototype (`ConsommateurOutboxPrototype`,
# `ReceptionOutboxPrototype`, `BailOutboxPrototype`) dont le retour arrière détruit baux et
# réceptions.


class OutboxConsommateur(models.Model):
    """Identité durable d'un consommateur logique de la file Outbox.

    L'empreinte du jeton est stockée, jamais le jeton. Un consommateur inactif n'est pas
    sélectionné : l'historique reste, l'identité est conservée.
    """

    nom = models.CharField(max_length=64, unique=True)
    actif = models.BooleanField(default=True)
    jeton_hash = models.CharField(max_length=128, blank=True, default="")
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Consommateur Outbox"
        verbose_name_plural = "Consommateurs Outbox"
        ordering = ["nom"]

    def __str__(self) -> str:
        return f"{self.nom}{'' if self.actif else ' (inactif)'}"


class OutboxLivraison(models.Model):
    """État durable d'un couple (événement, consommateur) — journal de reprise.

    Sélection par état, **jamais par identifiant** : c'est ce qui supprime le trou par ordre
    de commit. Un bail expiré autorise une nouvelle remise avec une génération supérieure ;
    un acquittement d'une génération antérieure est refusé. La quarantaine suspend la
    sélection du couple sans supprimer la ligne.
    """

    class Etat(models.TextChoices):
        A_LIVRER = "A_LIVRER", "À livrer"
        LIVRE = "LIVRE", "Livré, non appliqué"
        APPLIQUE = "APPLIQUE", "Appliqué chez le consommateur"
        REJETE = "REJETE", "Rejeté motivé"
        QUARANTAINE = "QUARANTAINE", "En quarantaine"

    ETATS_TERMINAUX = frozenset({Etat.APPLIQUE, Etat.REJETE})

    evenement = models.ForeignKey(
        SyncOutboxEvent,
        to_field="event_uuid",
        db_column="evenement_uuid",
        on_delete=models.PROTECT,
        related_name="livraisons_reprise",
        verbose_name="Événement",
    )
    consommateur = models.ForeignKey(
        OutboxConsommateur,
        on_delete=models.PROTECT,
        related_name="livraisons",
        verbose_name="Consommateur",
    )
    etat = models.CharField(max_length=12, choices=Etat.choices, default=Etat.A_LIVRER, db_index=True)
    tentatives = models.PositiveSmallIntegerField(default=0)
    bail_jusqua = models.DateTimeField(null=True, blank=True)
    bail_generation = models.PositiveIntegerField(default=0)
    premiere_lecture_le = models.DateTimeField(null=True, blank=True)
    accuse_le = models.DateTimeField(null=True, blank=True)
    motif = models.TextField(blank=True, default="")
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Livraison Outbox"
        verbose_name_plural = "Livraisons Outbox"
        ordering = ["evenement_id", "consommateur_id"]
        constraints = [
            models.UniqueConstraint(fields=["evenement", "consommateur"], name="uniq_outbox_livraison_par_consommateur")
        ]
        indexes = [models.Index(fields=["consommateur", "etat"], name="ix_outbox_livraison_sel")]

    def __str__(self) -> str:
        return f"{self.consommateur} ← #{self.evenement_id} [{self.etat}]"


class OutboxAnomalie(models.Model):
    """Constat conservé (conflit, incohérence) — jamais effacé pour faire disparaître un écart.

    Une anomalie non résolue bloque la purge du couple concerné.
    """

    livraison = models.ForeignKey(
        OutboxLivraison,
        on_delete=models.PROTECT,
        related_name="anomalies",
        verbose_name="Livraison",
    )
    nature = models.CharField(max_length=64)
    empreinte = models.CharField(max_length=128, blank=True, default="")
    constate_le = models.DateTimeField(auto_now_add=True)
    resolu_par = models.CharField(
        max_length=150,
        blank=True,
        default="",
        help_text="Décideur ayant levé la quarantaine (jamais déduit automatiquement).",
    )
    resolu_le = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Anomalie Outbox"
        verbose_name_plural = "Anomalies Outbox"
        ordering = ["-constate_le"]

    def __str__(self) -> str:
        return f"{self.nature} — {self.livraison_id}"
