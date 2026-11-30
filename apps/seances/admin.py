from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.db import transaction

from shared.admin import AdminModelAdmin

from .models import PlanningAuditLog, PlanningRun, Seance


@admin.register(Seance)
class SeanceAdmin(AdminModelAdmin):
    list_display = ["date", "heure_debut", "heure_fin", "module", "formateur_nom", "groupe"]
    list_filter = ["groupe__formation"]
    search_fields = [
        "groupe__nom",
        "groupe__formation__intitule",
        "module__titre",
        "formateur_nom",
        "formateur_prenom",
        "formateur_numero",
    ]
    date_hierarchy = "date"
    ordering = ["-date", "heure_debut"]
    raw_id_fields = ["groupe", "module", "salle"]
    list_select_related = ("module", "groupe", "groupe__formation", "salle")

    def _possede_registre(self, obj):
        from apps.injs_lmd.models import SeancePublicationRegistry

        return obj is not None and SeancePublicationRegistry.objects.filter(seance_id=obj.pk).exists()

    def has_change_permission(self, request, obj=None):
        # Le formulaire admin ne sait pas émettre les événements de modification.
        # Les séances ayant un registre restent consultables en lecture seule ;
        # leurs changements doivent passer par les parcours de planification.
        return super().has_change_permission(request, obj) and not self._possede_registre(obj)

    def has_delete_permission(self, request, obj=None):
        # Le service de planification doit choisir suppression ou annulation.
        return super().has_delete_permission(request, obj) and not self._possede_registre(obj)

    def _verrouiller_sans_registre(self, ids):
        """Refuser une publication apparue après le contrôle des permissions.

        Appelé dans une transaction ; les services de publication participants
        verrouillent d'abord le registre existant, sinon la séance, puis relisent
        le registre. Cela ne protège pas les écritures directes hors protocole.
        """
        from apps.injs_lmd.models import SeancePublicationRegistry

        registres = SeancePublicationRegistry.objects.select_for_update().filter(seance_id__in=ids)
        if registres.exists():
            raise PermissionDenied("Séance enregistrée : utiliser les opérations de planification.")
        verrouillees = list(
            Seance.objects.select_for_update().filter(pk__in=ids).order_by("pk").values_list("pk", flat=True)
        )
        if len(verrouillees) != len(ids) or registres.exists():
            raise PermissionDenied("Séance enregistrée ou modifiée : utiliser les opérations de planification.")

    def save_model(self, request, obj, form, change):
        with transaction.atomic():
            if change:
                self._verrouiller_sans_registre([obj.pk])
            super().save_model(request, obj, form, change)

    def delete_model(self, request, obj):
        with transaction.atomic():
            self._verrouiller_sans_registre([obj.pk])
            super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        with transaction.atomic():
            ids = list(queryset.order_by("pk").values_list("pk", flat=True).distinct())
            self._verrouiller_sans_registre(ids)
            super().delete_queryset(request, queryset)

    def changelist_view(self, request, extra_context=None):
        # L'action delete_selected écrit ses journaux avant delete_queryset.
        # En cas de refus, annuler également ces journaux de suppression.
        if request.method == "POST":
            with transaction.atomic():
                return super().changelist_view(request, extra_context)
        return super().changelist_view(request, extra_context)

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related(
                "module",
                "groupe",
                "groupe__formation",
                "salle",
            )
        )


@admin.register(PlanningAuditLog)
class PlanningAuditLogAdmin(AdminModelAdmin):
    list_display = ["created_at", "action", "actor", "groupe", "seance"]
    list_filter = ["action"]
    search_fields = ["actor__username", "groupe__nom", "seance__module__titre"]
    date_hierarchy = "created_at"
    ordering = ["-created_at"]
    raw_id_fields = ["groupe", "seance"]

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related(
                "actor",
                "groupe",
                "groupe__formation",
                "seance",
                "seance__module",
            )
        )


@admin.register(PlanningRun)
class PlanningRunAdmin(AdminModelAdmin):
    list_display = ["id", "created_at", "formation", "statut", "actor", "mode"]
    list_display_links = ["id", "created_at"]
    list_filter = ["statut", "mode"]
    search_fields = ["formation__intitule", "actor__username"]
    date_hierarchy = "created_at"
    ordering = ["-created_at"]
    readonly_fields = ["created_at", "finished_at", "synthese", "groupes"]
    autocomplete_fields = ["formation"]
    raw_id_fields = ["actor"]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("formation", "actor")
