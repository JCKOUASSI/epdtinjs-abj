"""
Vues UI de `apps.injs_lmd` intégrées de façon non destructive aux menus existants de SYGET :
- Paramétrage -> Référentiels académiques INJS-LMD & Géofencing salles (M10)
- Formations -> Qualification LMD (Année, Filière, Niveau, Maquette) & Import d'UE/ECUE en 1 clic (M07)
- Formateurs -> Gestion des périodes d'indisponibilité prises en compte par le générateur EDT (M09)
- Séances / Présences QR -> Tableau de bord de publication & Outbox de synchronisation (M15)
"""

from __future__ import annotations

from functools import partial

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.decorators import method_decorator
from django.views import View

from apps.formations.models import FormationModule, FormationPeriode, Formateur
from apps.groupes.models import Groupe
from apps.injs_lmd.models import (
    ECUERef,
    EcoleRef,
    FamilleModuleRef,
    FiliereRef,
    FormationModuleProfilLMD,
    FormationProfilLMD,
    IndisponibiliteFormateur,
    MaquetteLMDRef,
    MentionRef,
    NiveauRef,
    NotificationPointageEnQuarantaine,
    ParcoursRef,
    PeriodeProfilLMD,
    SalleProfilINJS,
    SemestreRef,
    SyncOutboxEvent,
    TypeLieuINJSChoices,
    TypeSeanceLMDChoices,
    UniteEnseignementRef,
)
from apps.injs_lmd.scope import (
    exiger_seances_pour_session,
    queryset_registres_session,
    registres_autorises_pour_seances,
    verrouiller_registre_session,
)
from apps.injs_lmd.services.importer import importer_referentiel_officiel_injs
from apps.injs_lmd.services.sync_presences import (
    InteropConfigurationError,
    InteropTransactionLivraisonError,
    LectureInteropConflit,
    SeanceVerrouilleeError,
    depublier_seance,
    diagnostiquer_livraison_presences_qr,
    livrer_evenements_outbox_vers_presences_qr,
    premiere_barriere_quarantaine_outbox,
    publier_planning_groupe,
    publier_seance,
)
from apps.parametrage.models import Salle
from apps.referentiels.models import Module, Specialite
from apps.seances.models import Seance
from shared.formations_scope import queryset_formations_entieres, utilisateur_voit_toutes_les_formations
from shared.permissions import RoleProtectedMixin


class ReferentielINJSDashboardView(RoleProtectedMixin, View):
    """Tableau de bord des référentiels officiels INJS-LMD et du géofencing des salles (Menu Paramétrage)."""

    permission_required = "parametrage.view_parametregeneral"
    template_name = "injs_lmd/referentiel_dashboard.html"

    def get(self, request):
        filiere_code = (request.GET.get("filiere") or "EM").strip().upper()
        semestre_num = (request.GET.get("semestre") or "1").strip()
        ues_qs = UniteEnseignementRef.objects.select_related(
            "filiere", "semestre", "famille", "maquette"
        ).prefetch_related("ecues")
        if filiere_code:
            ues_qs = ues_qs.filter(filiere__sigle=filiere_code)
        if semestre_num.isdigit():
            ues_qs = ues_qs.filter(semestre__numero=int(semestre_num))

        salles = list(Salle.objects.select_related("batiment__site").order_by("batiment__site__nom", "nom")[:100])
        profils_salles = {p.salle_id: p for p in SalleProfilINJS.objects.filter(salle__in=salles)}
        salles_enrichies = [(s, profils_salles.get(s.pk)) for s in salles]
        niveaux = list(NiveauRef.objects.order_by("ordre", "code"))

        return render(
            request,
            self.template_name,
            {
                "nb_ecoles": EcoleRef.objects.count(),
                "nb_mentions": MentionRef.objects.count(),
                "nb_filieres": FiliereRef.objects.count(),
                "nb_niveaux": len(niveaux),
                "niveaux": niveaux,
                "nb_semestres": SemestreRef.objects.count(),
                "nb_familles": FamilleModuleRef.objects.count(),
                "nb_maquettes": MaquetteLMDRef.objects.count(),
                "nb_ues": UniteEnseignementRef.objects.count(),
                "nb_ecues": ECUERef.objects.count(),
                "nb_parcours": ParcoursRef.objects.count(),
                "filieres": FiliereRef.objects.select_related("ecole", "mention").order_by("rang"),
                "semestres": SemestreRef.objects.select_related("niveau").order_by("numero"),
                "maquettes": MaquetteLMDRef.objects.select_related("filiere", "niveau").order_by(
                    "filiere__rang", "niveau__ordre"
                ),
                "ues_filtrees": ues_qs[:60],
                "filiere_active": filiere_code,
                "semestre_actif": semestre_num,
                "salles_enrichies": salles_enrichies,
                "types_lieu": TypeLieuINJSChoices.choices,
            },
        )

    def post(self, request):
        """Enregistre le profil INJS & Géofencing GPS d'une salle."""
        if not request.user.has_perm("parametrage.change_parametregeneral"):
            messages.error(request, "Permission insuffisante pour modifier le géofencing des salles.")
            return redirect("injs_lmd:referentiel_dashboard")

        salle_id = request.POST.get("salle_id")
        salle = get_object_or_404(Salle, pk=salle_id)
        type_lieu = request.POST.get("type_lieu") or TypeLieuINJSChoices.COURS
        lat_raw = (request.POST.get("latitude") or "").strip().replace(",", ".")
        lon_raw = (request.POST.get("longitude") or "").strip().replace(",", ".")
        rayon_raw = (request.POST.get("rayon_geofence_m") or "150").strip()

        prof, _ = SalleProfilINJS.objects.get_or_create(salle=salle)
        prof.type_lieu = type_lieu
        prof.latitude = lat_raw if lat_raw else None
        prof.longitude = lon_raw if lon_raw else None
        prof.rayon_geofence_m = int(rayon_raw) if rayon_raw.isdigit() else 150
        prof.geofence_actif = request.POST.get("geofence_actif") == "1"
        try:
            prof.full_clean()
            prof.save()
            messages.success(request, f"Profil INJS & Géofence mis à jour pour la salle « {salle.nom} ».")
        except ValidationError as exc:
            messages.error(request, f"Erreur de validation GPS : {exc}")
        return redirect("injs_lmd:referentiel_dashboard")


class ImporterReferentielINJSView(RoleProtectedMixin, View):
    """Action en 1 clic pour (ré)importer de manière idempotente le référentiel officiel INJS."""

    permission_required = "parametrage.change_parametregeneral"

    def post(self, request):
        annee = (request.POST.get("annee") or "2026-2027").strip()
        res = importer_referentiel_officiel_injs(annee_code=annee)
        messages.success(
            request,
            f"Référentiel officiel INJS synchronisé ({res.filieres} filières, {res.maquettes} maquettes, "
            f"{res.ues} UE, {res.ecues} ECUE, {res.offres_hors_lmd} offres hors-LMD).",
        )
        return redirect("injs_lmd:referentiel_dashboard")


class FormationQualificationLMDView(RoleProtectedMixin, View):
    """Permet de qualifier une Formation SYGET avec son contexte LMD (Année, Filière, Niveau, Maquette)."""

    permission_required = "formations.change_formation"

    def post(self, request, formation_pk: int):
        formation = get_object_or_404(queryset_formations_entieres(request.user), pk=formation_pk)
        prof, _ = FormationProfilLMD.objects.get_or_create(formation=formation)
        prof.est_cursus_lmd = request.POST.get("est_cursus_lmd") == "1"
        prof.annee_academique_id = request.POST.get("annee_academique") or None
        prof.filiere_id = request.POST.get("filiere") or None
        prof.parcours_id = request.POST.get("parcours") or None
        prof.niveau_id = request.POST.get("niveau") or None
        prof.maquette_id = request.POST.get("maquette") or None
        prof.save()
        messages.success(
            request,
            "Qualification académique INJS-LMD enregistrée (calendriers opérationnels SYGET inchangés).",
        )
        return redirect("formations:detail", pk=formation.pk)


class ImporterMaquetteDansFormationView(RoleProtectedMixin, View):
    """
    Assistant d'import d'un semestre / d'une maquette officielle INJS dans le programme d'une `Formation` SYGET :
    crée/rattache les `FormationModule` et leur `FormationModuleProfilLMD` (UE + ECUE) en respectant
    strictement les dates de la `Formation` ou de la `FormationPeriode` SYGET choisie.
    """

    permission_required = "formations.change_formation"

    def post(self, request, formation_pk: int):
        formation = get_object_or_404(queryset_formations_entieres(request.user), pk=formation_pk)
        maquette_id = request.POST.get("maquette_id")
        semestre_id = request.POST.get("semestre_id")
        periode_id = request.POST.get("periode_id")
        volume_defaut_raw = (request.POST.get("volume_defaut_h") or "20").strip()
        volume_defaut = int(volume_defaut_raw) if volume_defaut_raw.isdigit() else 20

        maquette = get_object_or_404(MaquetteLMDRef, pk=maquette_id)
        ues_qs = maquette.ues.select_related("semestre", "famille__specialite_syget").prefetch_related("ecues")
        if semestre_id and str(semestre_id).isdigit():
            ues_qs = ues_qs.filter(semestre_id=int(semestre_id))

        periode = (
            FormationPeriode.objects.filter(pk=periode_id, formation=formation).first()
            if (periode_id and str(periode_id).isdigit())
            else None
        )
        if periode and semestre_id and str(semestre_id).isdigit():
            PeriodeProfilLMD.objects.update_or_create(
                periode=periode,
                defaults={"semestre_id": int(semestre_id)},
            )

        default_spec, _ = Specialite.objects.get_or_create(
            code="INJS-GENERAL",
            defaults={"libelle": "Enseignement général INJS"},
        )

        ajoutes = 0
        deja_presents = 0
        for ue in ues_qs:
            spec = ue.famille.specialite_syget if (ue.famille_id and ue.famille.specialite_syget_id) else default_spec
            for ecue in ue.ecues.all():
                mod_syget = ecue.module_syget
                if mod_syget is None:
                    mod_syget = Module.objects.filter(titre__iexact=ecue.intitule).first() or Module.objects.create(
                        titre=ecue.intitule[:200], actif=True, specialite=spec
                    )
                    ecue.module_syget = mod_syget
                    ecue.save(update_fields=["module_syget"])

                fm, created = FormationModule.objects.get_or_create(
                    formation=formation,
                    module=mod_syget,
                    defaults={
                        "periode": periode,
                        "date_debut": periode.date_debut if periode else formation.date_debut,
                        "date_fin": periode.date_fin if periode else formation.date_fin,
                        "volume_horaire": ecue.volume_total_maquette or volume_defaut,
                    },
                )
                FormationModuleProfilLMD.objects.update_or_create(
                    formation_module=fm,
                    defaults={
                        "ue": ue,
                        "ecue": ecue,
                        "type_seance_par_defaut": TypeSeanceLMDChoices.CM,
                    },
                )
                if created:
                    ajoutes += 1
                else:
                    deja_presents += 1

        # Mettre à jour aussi le profil LMD de la formation
        FormationProfilLMD.objects.update_or_create(
            formation=formation,
            defaults={
                "est_cursus_lmd": True,
                "annee_academique": maquette.annee_academique,
                "filiere": maquette.filiere,
                "parcours": maquette.parcours,
                "niveau": maquette.niveau,
                "maquette": maquette,
            },
        )
        messages.success(
            request,
            f"Maquette « {maquette.code} » appliquée : {ajoutes} ECUE/module(s) ajouté(s), "
            f"{deja_presents} déjà présent(s) — calendriers SYGET conservés.",
        )
        return redirect("formations:detail", pk=formation.pk)


class FormateurIndisponibilitesView(RoleProtectedMixin, View):
    """Gestion des périodes d'indisponibilité d'un Formateur (Menu Formateurs — Mission 9)."""

    permission_required = "formations.view_formateur"
    template_name = "injs_lmd/formateur_indisponibilites.html"

    def get(self, request, formateur_pk: int):
        formateur = get_object_or_404(Formateur, pk=formateur_pk)
        indispos = formateur.indisponibilites.all()
        nb_seances = Seance.objects.filter(formateur_referentiel=formateur).count()
        minutes_planifiees = sum(
            Seance.objects.filter(formateur_referentiel=formateur).values_list("duree_minutes", flat=True)
        )
        return render(
            request,
            self.template_name,
            {
                "formateur": formateur,
                "indispos": indispos,
                "nb_seances": nb_seances,
                "heures_planifiees": round((minutes_planifiees or 0) / 60, 1),
            },
        )

    def post(self, request, formateur_pk: int):
        if not request.user.has_perm("formations.change_formateur"):
            messages.error(request, "Permission insuffisante.")
            return redirect("injs_lmd:formateur_indisponibilites", formateur_pk=formateur_pk)
        formateur = get_object_or_404(Formateur, pk=formateur_pk)
        ind = IndisponibiliteFormateur(
            formateur=formateur,
            date_debut=request.POST.get("date_debut"),
            date_fin=request.POST.get("date_fin"),
            heure_debut=request.POST.get("heure_debut") or None,
            heure_fin=request.POST.get("heure_fin") or None,
            motif=(request.POST.get("motif") or "").strip(),
            actif=True,
        )
        try:
            ind.full_clean()
            ind.save()
            messages.success(request, "Période d'indisponibilité enregistrée pour cet enseignant.")
        except ValidationError as exc:
            messages.error(request, f"Erreur : {exc}")
        return redirect("injs_lmd:formateur_indisponibilites", formateur_pk=formateur_pk)


class SupprimerIndisponibiliteFormateurView(RoleProtectedMixin, View):
    permission_required = "formations.change_formateur"

    def post(self, request, pk: int):
        ind = get_object_or_404(IndisponibiliteFormateur, pk=pk)
        fpk = ind.formateur_id
        ind.delete()
        messages.success(request, "Indisponibilité supprimée.")
        return redirect("injs_lmd:formateur_indisponibilites", formateur_pk=fpk)


class SyncPresencesDashboardView(RoleProtectedMixin, View):
    """Tableau de bord de publication et de synchronisation avec Présences QR."""

    permission_required = "seances.view_seance"
    template_name = "injs_lmd/sync_dashboard.html"

    def get(self, request):
        # Cette annotation est réservée à l'affichage ; les gardes relisent la
        # notification en base et ne font pas confiance à une valeur périmée.
        signal_quarantaine = NotificationPointageEnQuarantaine.objects.filter(registre_id=OuterRef("pk"))
        registres_visibles = queryset_registres_session(request.user)
        evenements_visibles = SyncOutboxEvent.objects.filter(registre_id__in=registres_visibles.values("pk"))
        registres = (
            registres_visibles.select_related("formation", "groupe_principal", "module", "seance")
            .annotate(notification_quarantaine_presente=Exists(signal_quarantaine))
            .order_by("-updated_at")[:100]
        )
        evenements = evenements_visibles.select_related("registre").order_by("-id")[:80]
        global_interop = utilisateur_voit_toutes_les_formations(request.user)
        barriere = premiere_barriere_quarantaine_outbox()
        return render(
            request,
            self.template_name,
            {
                "registres": registres,
                "evenements": evenements,
                "perimetre_interop_global": global_interop,
                "etat_livraison": diagnostiquer_livraison_presences_qr(),
                # La barrière reste globale ; ne pas exposer les identifiants
                # d'une autre formation dans une session à périmètre limité.
                "barriere_quarantaine_outbox": barriere if global_interop else None,
                "barriere_globale_masquee": bool(barriere) and not global_interop,
                "nb_publiees": registres_visibles.filter(statut__in=["PUBLIEE", "MODIFIEE"]).count(),
                "nb_verrouillees": registres_visibles.filter(
                    Q(etat_pointage__in=["OUVERTE_EN_COURS", "DEJA_POINTEE", "CLOTUREE"])
                    | Q(statut="CLOTUREE")
                    | Q(nb_pointages_signales__gt=0)
                    | Q(quarantaine_pointage_at__isnull=False)
                    | Q(notifications_pointage_quarantaine__isnull=False)
                )
                .distinct()
                .count(),
                "nb_quarantaines": registres_visibles.filter(
                    Q(quarantaine_pointage_at__isnull=False) | Q(notifications_pointage_quarantaine__isnull=False)
                )
                .distinct()
                .count(),
                "nb_annulees": registres_visibles.filter(statut="ANNULEE").count(),
                "nb_pending": evenements_visibles.filter(statut_livraison="PENDING").count(),
                "nb_failed": evenements_visibles.filter(statut_livraison="FAILED").count(),
                "nb_delivered": evenements_visibles.filter(statut_livraison="DELIVERED").count(),
            },
        )


class PublierPlanningGroupeUIView(RoleProtectedMixin, View):
    permission_required = "seances.change_seance"

    def post(self, request, groupe_pk: int):
        groupe = get_object_or_404(
            Groupe.objects.filter(formation_id__in=queryset_formations_entieres(request.user).values("pk")),
            pk=groupe_pk,
        )
        if not registres_autorises_pour_seances(request.user, Seance.objects.filter(groupe=groupe)):
            raise Http404
        try:
            verifier_acces = (
                None
                if utilisateur_voit_toutes_les_formations(request.user)
                else partial(exiger_seances_pour_session, request.user, groupe_id=groupe.pk)
            )
            events = publier_planning_groupe(groupe, actor=request.user, verifier_acces=verifier_acces)
        except (LectureInteropConflit, ValidationError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                f"{len(events)} séance(s) du groupe « {groupe.nom} » publiée(s) dans SYGET ; "
                "événements disponibles dans l'Outbox.",
            )
        return redirect("seances:preview", groupe_pk=groupe.pk)


class PublierSeanceUIView(RoleProtectedMixin, View):
    permission_required = "seances.change_seance"

    def post(self, request, seance_pk: int):
        seances = Seance.objects.filter(
            groupe__formation_id__in=queryset_formations_entieres(request.user).values("pk")
        )
        seance = get_object_or_404(seances, pk=seance_pk)
        if not registres_autorises_pour_seances(request.user, seances.filter(pk=seance_pk)):
            raise Http404
        try:
            verifier_acces = (
                None
                if utilisateur_voit_toutes_les_formations(request.user)
                else partial(exiger_seances_pour_session, request.user)
            )
            reg, _ = publier_seance(seance, actor=request.user, verifier_acces=verifier_acces)
            messages.success(
                request, f"Séance publiée dans SYGET ; événement disponible dans l'Outbox (UUID : {reg.seance_uuid})."
            )
        except (LectureInteropConflit, ValidationError) as exc:
            messages.error(request, str(exc))
        return redirect("seances:preview", groupe_pk=seance.groupe_id)


class DepublierSeanceUIView(RoleProtectedMixin, View):
    permission_required = "seances.change_seance"

    def post(self, request, seance_uuid):
        reg = get_object_or_404(queryset_registres_session(request.user, ecriture=True), seance_uuid=seance_uuid)
        gpk = reg.seance.groupe_id if reg.seance_id else reg.groupe_principal_id
        try:
            with transaction.atomic():
                reg = verrouiller_registre_session(request.user, seance_uuid=seance_uuid)
                if reg is None:
                    raise Http404
                gpk = reg.seance.groupe_id if reg.seance_id else reg.groupe_principal_id
                depublier_seance(reg)
            messages.info(
                request, f"Séance {reg.seance_uuid} dépubliée dans SYGET ; événement disponible dans l'Outbox."
            )
        except (LectureInteropConflit, SeanceVerrouilleeError, ValidationError) as exc:
            messages.error(request, str(exc))
        if gpk:
            return redirect("seances:preview", groupe_pk=gpk)
        return redirect("injs_lmd:sync_dashboard")


@method_decorator(transaction.non_atomic_requests, name="dispatch")
class RelancerOutboxUIView(RoleProtectedMixin, View):
    permission_required = "seances.change_seance"

    def post(self, request):
        if not utilisateur_voit_toutes_les_formations(request.user):
            raise PermissionDenied
        try:
            stats = livrer_evenements_outbox_vers_presences_qr()
        except (InteropConfigurationError, InteropTransactionLivraisonError) as exc:
            messages.error(request, f"Livraison push impossible : {exc}")
            return redirect("injs_lmd:sync_dashboard")
        if stats.get("suspendue_par_quarantaine"):
            barriere = stats["barriere_quarantaine"]
            if barriere.get("suspension_globale_collision_cle"):
                prefixe = (
                    f"Suspension globale locale dès le premier événement #{barriere['evenement_id']} "
                    f"après collision de clé pour la séance {barriere['seance_uuid']} "
                    "(l'événement frontière n'est pas nécessairement la cause)"
                )
            elif barriere.get("suspension_globale_historique_outbox"):
                prefixe = (
                    f"Suspension globale locale dès le premier événement #{barriere['evenement_id']} "
                    f"après constat d'un historique incohérent lors d'un callback pour la séance "
                    f"{barriere['seance_uuid']} (l'événement frontière n'est pas nécessairement la cause)"
                )
            else:
                prefixe = f"Outbox suspendue à l'événement #{barriere['evenement_id']}"
            messages.warning(
                request,
                f"{prefixe} : {stats['delivered']} livré(s), {stats['failed']} en échec avant suspension. "
                "Examinez la quarantaine ; des échanges déjà autorisés peuvent être en vol.",
            )
        elif diagnostiquer_livraison_presences_qr()["mode"] == "pull":
            messages.info(
                request,
                f"Flux pull disponible : {stats['skipped_no_url']} événement(s) en attente ; "
                "la consommation par un service externe n'est pas confirmée.",
            )
        elif stats["failed"]:
            messages.warning(
                request,
                f"Relance Outbox : {stats['delivered']} livré(s), {stats['failed']} en échec et à reprendre.",
            )
        else:
            messages.success(request, f"Relance Outbox exécutée : {stats['delivered']} livré(s).")
        return redirect("injs_lmd:sync_dashboard")
