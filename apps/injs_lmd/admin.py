"""Administration Django / Unfold pour `apps.injs_lmd`."""

from django.contrib import admin
from unfold.admin import ModelAdmin

from apps.injs_lmd.models import (
    AnneeAcademiqueRef,
    AuditeurProfilLMD,
    ECUERef,
    EcoleRef,
    ExternalEntityMapping,
    FamilleModuleRef,
    FiliereRef,
    FormateurProfilLMD,
    FormationModuleProfilLMD,
    FormationProfilLMD,
    GroupeProfilLMD,
    IndisponibiliteFormateur,
    InstantaneAttendusSeance,
    MaquetteLMDRef,
    MentionRef,
    NiveauRef,
    NotificationPointageEnQuarantaine,
    ParcoursRef,
    PeriodeProfilLMD,
    SalleProfilINJS,
    SeancePublicationRegistry,
    SemestreRef,
    SyncOutboxEvent,
    UniteEnseignementRef,
)


@admin.register(AnneeAcademiqueRef)
class AnneeAcademiqueRefAdmin(ModelAdmin):
    list_display = ("code", "libelle", "est_courante", "actif")
    list_filter = ("est_courante", "actif")
    search_fields = ("code", "libelle")


@admin.register(EcoleRef)
class EcoleRefAdmin(ModelAdmin):
    list_display = ("code", "libelle", "actif")


@admin.register(MentionRef)
class MentionRefAdmin(ModelAdmin):
    list_display = ("sigle", "libelle", "ecole", "domaine", "actif")
    list_filter = ("ecole", "actif")


@admin.register(FiliereRef)
class FiliereRefAdmin(ModelAdmin):
    list_display = ("code", "sigle", "sigle_source", "libelle", "ecole", "mention", "maquette_publiee", "actif")
    list_filter = ("ecole", "mention", "maquette_publiee", "actif")
    search_fields = ("code", "sigle", "libelle")


@admin.register(NiveauRef)
class NiveauRefAdmin(ModelAdmin):
    list_display = ("code", "libelle", "cycle", "ordre", "credits_annuels_ects", "actif")
    list_filter = ("cycle", "actif")


@admin.register(SemestreRef)
class SemestreRefAdmin(ModelAdmin):
    list_display = ("numero", "code", "libelle", "niveau", "credits_cibles_ects", "actif")
    list_filter = ("niveau", "actif")


@admin.register(ParcoursRef)
class ParcoursRefAdmin(ModelAdmin):
    list_display = ("code", "intitule", "nature_cursus", "ecole", "filiere", "duree_libelle", "actif")
    list_filter = ("nature_cursus", "ecole", "actif")
    search_fields = ("code", "intitule")


@admin.register(FamilleModuleRef)
class FamilleModuleRefAdmin(ModelAdmin):
    list_display = ("code", "libelle", "specialite_syget")
    search_fields = ("code", "libelle")


@admin.register(MaquetteLMDRef)
class MaquetteLMDRefAdmin(ModelAdmin):
    list_display = ("code", "intitule", "filiere", "niveau", "annee_academique", "statut")
    list_filter = ("filiere", "niveau", "statut")
    search_fields = ("code", "intitule")


@admin.register(UniteEnseignementRef)
class UniteEnseignementRefAdmin(ModelAdmin):
    list_display = ("code_technique", "intitule", "filiere", "semestre", "famille", "credits_ects", "ordre")
    list_filter = ("filiere", "semestre", "famille")
    search_fields = ("code_technique", "intitule", "cle_source")


@admin.register(ECUERef)
class ECUERefAdmin(ModelAdmin):
    list_display = ("code_technique", "intitule", "ue", "ordre", "module_syget")
    list_filter = ("ue__filiere", "ue__semestre")
    search_fields = ("code_technique", "intitule", "ue__intitule")


@admin.register(ExternalEntityMapping)
class ExternalEntityMappingAdmin(ModelAdmin):
    list_display = ("entity_type", "source_system", "syget_id", "external_id", "code_metier", "synced_at")
    list_filter = ("entity_type", "source_system")
    search_fields = ("external_id", "code_metier")


@admin.register(IndisponibiliteFormateur)
class IndisponibiliteFormateurAdmin(ModelAdmin):
    list_display = ("formateur", "date_debut", "date_fin", "heure_debut", "heure_fin", "motif", "actif")
    list_filter = ("actif", "date_debut")
    search_fields = ("formateur__nom", "formateur__prenom", "formateur__numero", "motif")


class HistoriqueInteropLectureSeuleAdmin(ModelAdmin):
    """Les changements passent par les services, jamais par un formulaire admin."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SeancePublicationRegistry)
class SeancePublicationRegistryAdmin(HistoriqueInteropLectureSeuleAdmin):
    list_display = (
        "seance_uuid",
        "formation",
        "groupe_principal",
        "snapshot_date",
        "snapshot_heure_debut",
        "statut",
        "etat_pointage",
        "quarantaine_pointage_at",
        "version",
    )
    list_filter = ("statut", "etat_pointage", "type_seance", "formation")
    search_fields = ("seance_uuid", "cle_logique", "snapshot_formateur_nom", "snapshot_salle_nom")


@admin.register(NotificationPointageEnQuarantaine)
class NotificationPointageEnQuarantaineAdmin(HistoriqueInteropLectureSeuleAdmin):
    list_display = (
        "registre",
        "etat_pointage",
        "nb_pointages",
        "motif",
        "historique_outbox_incoherent_observe",
        "recu_at",
    )
    list_filter = ("motif", "etat_pointage", "historique_outbox_incoherent_observe")
    search_fields = ("registre__seance_uuid",)


@admin.register(SyncOutboxEvent)
class SyncOutboxEventAdmin(HistoriqueInteropLectureSeuleAdmin):
    list_display = (
        "id",
        "event_type",
        "registre",
        "seance_version",
        "statut_livraison",
        "tentatives",
        "consomme_par_pull",
        "created_at",
    )
    list_filter = ("event_type", "statut_livraison", "consomme_par_pull")
    search_fields = ("idempotency_key", "event_uuid")


admin.site.register(FormationProfilLMD, ModelAdmin)
admin.site.register(PeriodeProfilLMD, ModelAdmin)
admin.site.register(FormationModuleProfilLMD, ModelAdmin)
admin.site.register(GroupeProfilLMD, ModelAdmin)
admin.site.register(AuditeurProfilLMD, ModelAdmin)
admin.site.register(FormateurProfilLMD, ModelAdmin)
admin.site.register(SalleProfilINJS, ModelAdmin)
admin.site.register(InstantaneAttendusSeance, HistoriqueInteropLectureSeuleAdmin)
