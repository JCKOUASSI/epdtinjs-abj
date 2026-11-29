"""
Base ModelAdmin partagée : réduit les temps de chargement sur grosses tables.
"""

from django.db import router, transaction
from unfold.admin import ModelAdmin as UnfoldModelAdmin


class AtomicChangelistActionsMixin:
    """Annule aussi les journaux admin si une action de suppression est refusée."""

    def changelist_view(self, request, extra_context=None):
        if request.method == "POST":
            with transaction.atomic(using=router.db_for_write(self.model)):
                return super().changelist_view(request, extra_context)
        return super().changelist_view(request, extra_context)


class AdminModelAdmin(UnfoldModelAdmin):
    """
    - show_full_result_count=False : pas de COUNT(*) sur toute la table (séances, inscriptions…)
    - list_per_page / list_max_show_all : limite le HTML généré
    """

    show_full_result_count = False
    list_per_page = 50
    list_max_show_all = 100
