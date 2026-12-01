"""Sous-routes REST montées sous `/api/interop/`."""

from django.urls import path

from apps.injs_lmd import api_views

urlpatterns = [
    path("referentiel-injs/", api_views.InteropReferentielSummaryAPIView.as_view(), name="interop_referentiel_summary"),
    path("seances/", api_views.InteropSeancesListAPIView.as_view(), name="interop_seances_list"),
    path("seances/<uuid:seance_uuid>/", api_views.InteropSeanceDetailAPIView.as_view(), name="interop_seance_detail"),
    path(
        "seances/<uuid:seance_uuid>/etudiants-attendus/",
        api_views.InteropSeanceAttendusAPIView.as_view(),
        name="interop_seance_attendus",
    ),
    path(
        "seances/<uuid:seance_uuid>/notifier-pointage/",
        api_views.InteropNotifierPointageAPIView.as_view(),
        name="interop_notifier_pointage",
    ),
    path(
        "seances/<uuid:seance_uuid>/depublier/",
        api_views.InteropDepublierSeanceAPIView.as_view(),
        name="interop_depublier_seance",
    ),
    path(
        "seances/syget/<int:seance_pk>/publier/",
        api_views.InteropPublierSeanceAPIView.as_view(),
        name="interop_publier_seance",
    ),
    path(
        "groupes/<int:groupe_pk>/publier/",
        api_views.InteropPublierGroupeAPIView.as_view(),
        name="interop_publier_groupe",
    ),
    path("evenements/", api_views.InteropEvenementsListAPIView.as_view(), name="interop_evenements_list"),
    # Reprise Outbox v1 (B2) : pull sans curseur + acquittement, inactifs par défaut.
    path(
        "reprise/evenements/",
        api_views.InteropRepriseEvenementsAPIView.as_view(),
        name="interop_reprise_evenements",
    ),
    path(
        "reprise/evenements/<uuid:event_uid>/accuse/",
        api_views.InteropRepriseAccuseAPIView.as_view(),
        name="interop_reprise_accuse",
    ),
    path(
        "evenements/<int:event_id>/acquitter/",
        api_views.InteropEvenementAcquitterAPIView.as_view(),
        name="interop_evenement_acquitter",
    ),
    path("outbox/livrer/", api_views.InteropFlushOutboxAPIView.as_view(), name="interop_flush_outbox"),
]
