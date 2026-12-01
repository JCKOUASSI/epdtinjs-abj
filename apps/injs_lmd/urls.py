"""Routes UI & API d'interopérabilité de `apps.injs_lmd`."""

from django.urls import path

from apps.injs_lmd import api_views, views

app_name = "injs_lmd"

urlpatterns = [
    # Écrans UI intégrés aux menus existants (Paramétrage, Formations, Séances/Présences QR)
    path("referentiel/", views.ReferentielINJSDashboardView.as_view(), name="referentiel_dashboard"),
    path("referentiel/importer/", views.ImporterReferentielINJSView.as_view(), name="importer_referentiel"),
    path("synchronisation/", views.SyncPresencesDashboardView.as_view(), name="sync_dashboard"),
    path(
        "synchronisation/groupe/<int:groupe_pk>/publier/",
        views.PublierPlanningGroupeUIView.as_view(),
        name="publier_groupe_ui",
    ),
    path(
        "synchronisation/seance/<int:seance_pk>/publier/", views.PublierSeanceUIView.as_view(), name="publier_seance_ui"
    ),
    path(
        "synchronisation/seance/<uuid:seance_uuid>/depublier/",
        views.DepublierSeanceUIView.as_view(),
        name="depublier_seance_ui",
    ),
    path("synchronisation/outbox/relancer/", views.RelancerOutboxUIView.as_view(), name="relancer_outbox_ui"),
    path(
        "formations/<int:formation_pk>/qualification-lmd/",
        views.FormationQualificationLMDView.as_view(),
        name="formation_qualification_lmd",
    ),
    path(
        "formations/<int:formation_pk>/importer-maquette/",
        views.ImporterMaquetteDansFormationView.as_view(),
        name="importer_maquette_formation",
    ),
    path(
        "formateurs/<int:formateur_pk>/indisponibilites/",
        views.FormateurIndisponibilitesView.as_view(),
        name="formateur_indisponibilites",
    ),
    path(
        "formateurs/indisponibilites/<int:pk>/supprimer/",
        views.SupprimerIndisponibiliteFormateurView.as_view(),
        name="supprimer_indisponibilite",
    ),
    # API REST d'Interopérabilité Présences QR & INJS-LMD
    path("api/referentiel-injs/", api_views.InteropReferentielSummaryAPIView.as_view(), name="api_referentiel_summary"),
    path("api/seances/", api_views.InteropSeancesListAPIView.as_view(), name="api_seances_list"),
    path("api/seances/<uuid:seance_uuid>/", api_views.InteropSeanceDetailAPIView.as_view(), name="api_seance_detail"),
    path(
        "api/seances/<uuid:seance_uuid>/etudiants-attendus/",
        api_views.InteropSeanceAttendusAPIView.as_view(),
        name="api_seance_attendus",
    ),
    path(
        "api/seances/<uuid:seance_uuid>/notifier-pointage/",
        api_views.InteropNotifierPointageAPIView.as_view(),
        name="api_notifier_pointage",
    ),
    path(
        "api/seances/<uuid:seance_uuid>/depublier/",
        api_views.InteropDepublierSeanceAPIView.as_view(),
        name="api_depublier_seance",
    ),
    path(
        "api/seances/syget/<int:seance_pk>/publier/",
        api_views.InteropPublierSeanceAPIView.as_view(),
        name="api_publier_seance",
    ),
    path(
        "api/groupes/<int:groupe_pk>/publier/",
        api_views.InteropPublierGroupeAPIView.as_view(),
        name="api_publier_groupe",
    ),
    path("api/evenements/", api_views.InteropEvenementsListAPIView.as_view(), name="api_evenements_list"),
    path(
        "api/evenements/<int:event_id>/acquitter/",
        api_views.InteropEvenementAcquitterAPIView.as_view(),
        name="api_evenement_acquitter",
    ),
    path("api/outbox/livrer/", api_views.InteropFlushOutboxAPIView.as_view(), name="api_flush_outbox"),
    # Reprise Outbox v1 (B2) : pull sans curseur + acquittement, inactifs par défaut.
    path(
        "api/reprise/evenements/",
        api_views.InteropRepriseEvenementsAPIView.as_view(),
        name="api_reprise_evenements",
    ),
    path(
        "api/reprise/evenements/<uuid:event_uuid>/accuse/",
        api_views.InteropRepriseAccuseAPIView.as_view(),
        name="api_reprise_accuse",
    ),
]
