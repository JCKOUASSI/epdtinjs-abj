from django.apps import AppConfig


class InjsLmdConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.injs_lmd"
    verbose_name = "Référentiels INJS-LMD & Synchronisation Présences QR"

    def ready(self) -> None:
        from apps.injs_lmd import signals  # noqa: F401
