"""
API REST d'Interopérabilité SYGET-INJS LMD ↔ Présences QR & INJS-LMD (Missions 14 & 20).

Authentification supportée :
1. Session Django standard (utilisateurs connectés disposant de `seances.view_seance` / `seances.change_seance`).
2. Jeton de service inter-applicatif via en-tête `Authorization: Bearer <SYGET_INTEROP_API_TOKEN>`
   ou `X-Interop-Token: <SYGET_INTEROP_API_TOKEN>` (permettant à `backend-injs2026` / Présences QR
   de consommer les séances publiées et de notifier les pointages sans couplage de session navigateur).
"""

from __future__ import annotations

import hmac
import json
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models.functions import Coalesce
from django.http import HttpRequest, JsonResponse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from apps.injs_lmd.models import (
    AnneeAcademiqueRef,
    ECUERef,
    FamilleModuleRef,
    FiliereRef,
    MaquetteLMDRef,
    NiveauRef,
    ParcoursRef,
    SeancePublicationRegistry,
    SemestreRef,
    SyncOutboxEvent,
    UniteEnseignementRef,
)
from apps.injs_lmd.services.sync_presences import (
    BarriereQuarantaineOutbox,
    CallbackEnQuarantaine,
    InteropConfigurationError,
    InteropTransactionLivraisonError,
    LectureInteropConflit,
    PointageEnQuarantaine,
    SeanceVerrouilleeError,
    construire_payload_synchronisation,
    depublier_seance,
    lire_attendus_interop,
    livrer_evenements_outbox_vers_presences_qr,
    notifier_etat_pointage_depuis_presences_qr,
    premiere_barriere_quarantaine_outbox,
    publier_planning_groupe,
    publier_seance,
)


def _json_body(request: HttpRequest) -> dict[str, Any]:
    if not request.body:
        return {}
    try:
        body = json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return {}
    return body if isinstance(body, dict) else {}


def _reponse_lecture_interop_conflictuelle(exc: LectureInteropConflit) -> JsonResponse:
    """Refuser une lecture périmée ou une opération avec historique incomplet."""
    return JsonResponse({"detail": str(exc), "seance_uuid": exc.seance_uuid}, status=409)


def _reponse_outbox_suspendue(
    barriere: BarriereQuarantaineOutbox, *, modification_concurrente: bool = False
) -> JsonResponse:
    if modification_concurrente:
        detail = "La barrière Outbox a changé pendant la lecture ; recommencez et examinez la quarantaine."
    elif barriere.suspension_globale_collision_cle:
        detail = (
            "Outbox suspendue localement dès son premier événement après collision de clé ; vérification nécessaire."
        )
    elif barriere.suspension_globale_historique_outbox:
        detail = (
            "Outbox suspendue localement dès son premier événement après constat d'un historique incohérent "
            "lors d'un callback ; vérification nécessaire."
        )
    else:
        detail = "Flux Outbox suspendu à partir d'un événement en quarantaine ; vérification nécessaire."
    return JsonResponse(
        {"detail": detail, "suspendue_par_quarantaine": True, "barriere_quarantaine": barriere.as_dict()}, status=409
    )


def _verifier_acces_interop(request: HttpRequest, *, write: bool = False) -> JsonResponse | None:
    configured_token = getattr(settings, "SYGET_INTEROP_API_TOKEN", "")
    auth_header = request.headers.get("Authorization", "")
    header_token = request.headers.get("X-Interop-Token", "")
    bearer_token = auth_header[7:].strip() if auth_header.startswith("Bearer ") else ""
    provided = bearer_token or header_token

    if (
        isinstance(configured_token, str)
        and configured_token.strip()
        and provided
        and hmac.compare_digest(provided.encode("utf-8"), configured_token.encode("utf-8"))
    ):
        return None

    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return JsonResponse({"detail": "Authentification requise (session ou jeton interop)."}, status=401)

    perm = "seances.change_seance" if write else "seances.view_seance"
    if not user.has_perm(perm):
        return JsonResponse({"detail": "Permission insuffisante."}, status=403)
    return None


class InteropReferentielSummaryAPIView(View):
    """GET /api/interop/referentiel-injs/ — état du référentiel INJS-LMD chargé dans SYGET."""

    def get(self, request: HttpRequest) -> JsonResponse:
        denied = _verifier_acces_interop(request, write=False)
        if denied:
            return denied
        return JsonResponse(
            {
                "source": "SYGET-INJS LMD",
                "annees_academiques": list(AnneeAcademiqueRef.objects.values("id", "code", "libelle", "est_courante")),
                "compteurs": {
                    "filieres": FiliereRef.objects.count(),
                    "parcours_et_offres": ParcoursRef.objects.count(),
                    "niveaux": NiveauRef.objects.count(),
                    "semestres": SemestreRef.objects.count(),
                    "familles_modules": FamilleModuleRef.objects.count(),
                    "maquettes": MaquetteLMDRef.objects.count(),
                    "ues": UniteEnseignementRef.objects.count(),
                    "ecues": ECUERef.objects.count(),
                },
                "filieres": list(
                    FiliereRef.objects.order_by("rang").values(
                        "code", "sigle", "sigle_source", "libelle", "maquette_publiee"
                    )
                ),
            }
        )


class InteropSeancesListAPIView(View):
    """GET /api/interop/seances/ — liste des séances publiées (et filtrables par date/formation/statut)."""

    def get(self, request: HttpRequest) -> JsonResponse:
        denied = _verifier_acces_interop(request, write=False)
        if denied:
            return denied

        statuts_defaut = [
            SeancePublicationRegistry.StatutPublication.PUBLIEE,
            SeancePublicationRegistry.StatutPublication.MODIFIEE,
            SeancePublicationRegistry.StatutPublication.CLOTUREE,
        ]
        statut_param = (request.GET.get("statut") or "").strip().upper()
        qs = SeancePublicationRegistry.objects.select_related(
            "seance__groupe", "formation", "groupe_principal", "module", "ue", "ecue"
        ).prefetch_related("groupes_mutualises")

        if statut_param == "TOUS":
            qs = qs.exclude(statut=SeancePublicationRegistry.StatutPublication.BROUILLON)
        elif statut_param:
            qs = qs.filter(statut=statut_param)
        else:
            qs = qs.filter(statut__in=statuts_defaut)

        date_str = (request.GET.get("date") or "").strip()
        if date_str:
            qs = qs.filter(snapshot_date=date_str)
        formation_id = (request.GET.get("formation_id") or "").strip()
        if formation_id.isdigit():
            qs = qs.filter(formation_id=int(formation_id))

        try:
            items = [construire_payload_synchronisation(reg, event_type="SNAPSHOT") for reg in qs[:500]]
        except LectureInteropConflit as exc:
            # Refuser toute la réponse plutôt que masquer une séance ou fabriquer
            # un historique. L'UUID permet de localiser le cas à examiner.
            return _reponse_lecture_interop_conflictuelle(exc)
        return JsonResponse({"count": len(items), "seances": items})


class InteropSeanceDetailAPIView(View):
    """GET /api/interop/seances/<uuid:seance_uuid>/ — détail contractuel d'une séance par UUID stable."""

    def get(self, request: HttpRequest, seance_uuid) -> JsonResponse:
        denied = _verifier_acces_interop(request, write=False)
        if denied:
            return denied
        reg = (
            SeancePublicationRegistry.objects.select_related(
                "seance__groupe", "formation", "groupe_principal", "module", "ue", "ecue"
            )
            .prefetch_related("groupes_mutualises")
            .filter(seance_uuid=seance_uuid)
            .first()
        )
        if reg is None:
            return JsonResponse({"detail": "Séance publiée introuvable."}, status=404)
        if reg.est_en_quarantaine:
            return _reponse_lecture_interop_conflictuelle(PointageEnQuarantaine(reg.seance_uuid))
        if reg.statut == SeancePublicationRegistry.StatutPublication.BROUILLON:
            return JsonResponse({"detail": "Séance publiée introuvable."}, status=404)
        try:
            return JsonResponse(construire_payload_synchronisation(reg, event_type="SNAPSHOT"))
        except LectureInteropConflit as exc:
            return _reponse_lecture_interop_conflictuelle(exc)


class InteropSeanceAttendusAPIView(View):
    """GET /api/interop/seances/<uuid:seance_uuid>/etudiants-attendus/ — liste exacte résolue des auditeurs."""

    def get(self, request: HttpRequest, seance_uuid) -> JsonResponse:
        denied = _verifier_acces_interop(request, write=False)
        if denied:
            return denied
        reg = SeancePublicationRegistry.objects.filter(seance_uuid=seance_uuid).first()
        if reg is None:
            return JsonResponse({"detail": "Séance publiée introuvable."}, status=404)
        if reg.est_en_quarantaine:
            return _reponse_lecture_interop_conflictuelle(PointageEnQuarantaine(reg.seance_uuid))
        if reg.statut == SeancePublicationRegistry.StatutPublication.BROUILLON:
            return JsonResponse({"detail": "Séance publiée introuvable."}, status=404)
        try:
            statut, version, attendus = lire_attendus_interop(reg)
        except LectureInteropConflit as exc:
            return _reponse_lecture_interop_conflictuelle(exc)
        return JsonResponse(
            {
                "seance_uuid": str(reg.seance_uuid),
                "statut": statut,
                "version": version,
                "effectif": len(attendus),
                "etudiants_attendus": attendus,
            }
        )


class InteropEvenementsListAPIView(View):
    """
    GET /api/interop/evenements/?apres=<id>&non_consommes=1
    Flux incrémental SYGET. Sa consommation par INJS / Présences QR reste à établir.
    """

    def get(self, request: HttpRequest) -> JsonResponse:
        denied = _verifier_acces_interop(request, write=False)
        if denied:
            return denied

        # Ne jamais masquer un événement suspect en continuant le flux : un
        # curseur de consommateur pourrait sinon dépasser le trou définitivement.
        # La barrière considère même les événements déjà acquittés et ceux avant
        # le curseur fourni, jusqu'à arbitrage et reprise convenus séparément.
        apres = (request.GET.get("apres") or "").strip()
        apres_id = None
        if apres:
            # Un curseur invalide ne doit pas être silencieusement remplacé par
            # zéro, ni produire une erreur d'entier hors plage dans la base.
            if not apres.isascii() or not apres.isdecimal() or len(apres) > 19:
                return JsonResponse({"detail": "Curseur apres invalide."}, status=400)
            apres_id = int(apres)
            if apres_id > 2**63 - 1:
                return JsonResponse({"detail": "Curseur apres invalide."}, status=400)
        barriere = premiere_barriere_quarantaine_outbox()
        qs = SyncOutboxEvent.objects.select_related("registre").order_by("id")
        if apres_id is not None:
            if barriere and apres_id >= barriere.evenement_id:
                return _reponse_outbox_suspendue(barriere)
            qs = qs.filter(id__gt=apres_id)
        if (request.GET.get("non_consommes") or "").strip() in {"1", "true", "oui"}:
            qs = qs.filter(consomme_par_pull=False)
        if barriere:
            qs = qs.filter(id__lt=barriere.evenement_id)

        events = [
            {
                "id": e.pk,
                "event_uuid": str(e.event_uuid),
                "idempotency_key": e.idempotency_key,
                "event_type": e.event_type,
                "seance_uuid": str(e.registre.seance_uuid),
                "seance_version": e.seance_version,
                "statut_livraison": e.statut_livraison,
                "consomme_par_pull": e.consomme_par_pull,
                "created_at": e.created_at.isoformat(),
                "payload": e.payload,
            }
            for e in qs[:300]
        ]
        # Une quarantaine commise pendant la construction peut invalider la page
        # entière. Une réponse déjà autorisée ou en vol ne peut pas être rétractée.
        barriere_finale = premiere_barriere_quarantaine_outbox()
        if barriere_finale != barriere:
            return _reponse_outbox_suspendue(barriere_finale or barriere, modification_concurrente=True)
        if barriere and not events:
            return _reponse_outbox_suspendue(barriere)
        reponse = {"count": len(events), "evenements": events}
        if barriere:
            reponse["barriere_quarantaine"] = barriere.as_dict()
        return JsonResponse(reponse)


@method_decorator(csrf_exempt, name="dispatch")
class InteropEvenementAcquitterAPIView(View):
    """POST /api/interop/evenements/<int:event_id>/acquitter/ — acquitte un événement consommé en Pull."""

    def post(self, request: HttpRequest, event_id: int) -> JsonResponse:
        denied = _verifier_acces_interop(request, write=True)
        if denied:
            return denied
        # Verrouiller d'abord le registre comme le callback. Si ce dernier a
        # commencé pour cet événement, son commit ou rollback est vu avant
        # d'autoriser l'acquittement. Aucun verrou n'est maintenu sur du réseau.
        with transaction.atomic():
            registre_id = SyncOutboxEvent.objects.filter(pk=event_id).values_list("registre_id", flat=True).first()
            if registre_id is None:
                return JsonResponse({"detail": "Événement introuvable."}, status=404)
            registre = SeancePublicationRegistry.objects.select_for_update().filter(pk=registre_id).first()
            if registre is None:
                return JsonResponse({"detail": "Événement introuvable."}, status=404)
            barriere = premiere_barriere_quarantaine_outbox()
            if barriere and event_id >= barriere.evenement_id:
                return _reponse_outbox_suspendue(barriere)
            # Préserver la première date d'un push concurrent, sans rétrograder
            # DELIVERED ni laisser une échéance de relance devenue sans objet.
            modifie = SyncOutboxEvent.objects.filter(pk=event_id, registre_id=registre.pk).update(
                consomme_par_pull=True,
                statut_livraison=SyncOutboxEvent.DeliveryStatus.DELIVERED,
                delivered_at=Coalesce("delivered_at", timezone.now()),
                next_retry_at=None,
            )
            if not modifie:
                return JsonResponse({"detail": "Événement introuvable."}, status=404)
        return JsonResponse({"id": event_id, "status": "acquitte"})


@method_decorator(csrf_exempt, name="dispatch")
class InteropNotifierPointageAPIView(View):
    """
    POST /api/interop/seances/<uuid:seance_uuid>/notifier-pointage/
    Callback reçu de Présences QR pour verrouiller la séance (`OUVERTE_EN_COURS`, `DEJA_POINTEE`, `CLOTUREE`).
    """

    def post(self, request: HttpRequest, seance_uuid) -> JsonResponse:
        denied = _verifier_acces_interop(request, write=True)
        if denied:
            return denied
        body = _json_body(request)
        etat_brut = body.get("etat_pointage")
        if not isinstance(etat_brut, str):
            return JsonResponse({"detail": "État de pointage invalide."}, status=400)
        etat = etat_brut.strip().upper()
        nb_brut = body.get("nb_pointages", 0)
        # Les chaînes numériques restent acceptées pour les clients existants ;
        # les booléens et flottants ne sont pas des compteurs fiables.
        if nb_brut is None or nb_brut == "":
            nb_brut = 0
        if isinstance(nb_brut, bool) or not isinstance(nb_brut, (int, str)):
            return JsonResponse({"detail": "Nombre de pointages invalide."}, status=400)
        try:
            nb_pointages = int(nb_brut)
        except ValueError:
            return JsonResponse({"detail": "Nombre de pointages invalide."}, status=400)
        try:
            reg = notifier_etat_pointage_depuis_presences_qr(
                str(seance_uuid),
                etat_pointage=etat,
                nb_pointages=nb_pointages,
            )
        except SeancePublicationRegistry.DoesNotExist:
            return JsonResponse({"detail": "Séance introuvable."}, status=404)
        except LectureInteropConflit as exc:
            return _reponse_lecture_interop_conflictuelle(exc)
        except ValidationError as exc:
            return JsonResponse({"detail": str(exc)}, status=400)
        if isinstance(reg, CallbackEnQuarantaine):
            # Retourner normalement après la transaction du service : lever ici
            # dans une transaction englobante annulerait aussi la protection.
            return JsonResponse(
                {
                    "detail": str(PointageEnQuarantaine(reg.seance_uuid)),
                    "seance_uuid": reg.seance_uuid,
                    "mise_en_quarantaine": True,
                    "resume_enregistre": True,
                },
                status=409,
            )
        return JsonResponse(
            {
                "seance_uuid": str(reg.seance_uuid),
                "statut": reg.statut,
                "etat_pointage": reg.etat_pointage,
                "nb_pointages_signales": reg.nb_pointages_signales,
                "verrouillee": reg.est_verrouillee_par_pointage,
            }
        )


@method_decorator(csrf_exempt, name="dispatch")
class InteropPublierSeanceAPIView(View):
    """POST /api/interop/seances/syget/<int:seance_pk>/publier/ — publie unitairement une séance."""

    def post(self, request: HttpRequest, seance_pk: int) -> JsonResponse:
        denied = _verifier_acces_interop(request, write=True)
        if denied:
            return denied
        from apps.seances.models import Seance

        seance = Seance.objects.filter(pk=seance_pk).first()
        if seance is None:
            return JsonResponse({"detail": "Séance introuvable."}, status=404)
        try:
            reg, evt = publier_seance(seance, actor=request.user)
        except LectureInteropConflit as exc:
            return _reponse_lecture_interop_conflictuelle(exc)
        except SeanceVerrouilleeError as exc:
            return JsonResponse({"detail": str(exc)}, status=409)
        return JsonResponse(
            {
                "seance_uuid": str(reg.seance_uuid),
                "statut": reg.statut,
                "version": reg.version,
                "event_id": evt.pk,
                "event_type": evt.event_type,
            }
        )


@method_decorator(csrf_exempt, name="dispatch")
class InteropDepublierSeanceAPIView(View):
    """POST /api/interop/seances/<uuid:seance_uuid>/depublier/ — dépublie une séance non pointée."""

    def post(self, request: HttpRequest, seance_uuid) -> JsonResponse:
        denied = _verifier_acces_interop(request, write=True)
        if denied:
            return denied
        reg = SeancePublicationRegistry.objects.filter(seance_uuid=seance_uuid).first()
        if reg is None:
            return JsonResponse({"detail": "Registre introuvable."}, status=404)
        try:
            evt = depublier_seance(reg)
        except LectureInteropConflit as exc:
            return _reponse_lecture_interop_conflictuelle(exc)
        except SeanceVerrouilleeError as exc:
            return JsonResponse({"detail": str(exc)}, status=409)
        except ValidationError as exc:
            return JsonResponse({"detail": str(exc)}, status=400)
        # Le service recharge le registre sous verrou : l'objet `reg` obtenu
        # avant l'appel est périmé. Répondre avec la transition effectivement
        # enregistrée, même si une autre transition suit avant cette réponse.
        return JsonResponse(
            {
                "seance_uuid": str(reg.seance_uuid),
                "statut": evt.payload["statut"],
                "version": evt.seance_version,
                "event_id": evt.pk,
                "event_type": evt.event_type,
            }
        )


@method_decorator(csrf_exempt, name="dispatch")
class InteropPublierGroupeAPIView(View):
    """POST /api/interop/groupes/<int:groupe_pk>/publier/ — publie toutes les séances d'un groupe."""

    def post(self, request: HttpRequest, groupe_pk: int) -> JsonResponse:
        denied = _verifier_acces_interop(request, write=True)
        if denied:
            return denied
        from apps.groupes.models import Groupe

        groupe = Groupe.objects.filter(pk=groupe_pk).first()
        if groupe is None:
            return JsonResponse({"detail": "Groupe introuvable."}, status=404)
        try:
            events = publier_planning_groupe(groupe, actor=request.user)
        except LectureInteropConflit as exc:
            return _reponse_lecture_interop_conflictuelle(exc)
        except SeanceVerrouilleeError as exc:
            return JsonResponse({"detail": str(exc)}, status=409)
        return JsonResponse(
            {
                "groupe_id": groupe.pk,
                "nb_evenements": len(events),
                "evenements_ids": [e.pk for e in events],
            }
        )


@method_decorator(transaction.non_atomic_requests, name="dispatch")
@method_decorator(csrf_exempt, name="dispatch")
class InteropFlushOutboxAPIView(View):
    """POST /api/interop/outbox/livrer/ — déclenche la livraison/reprise des événements en attente."""

    def post(self, request: HttpRequest) -> JsonResponse:
        denied = _verifier_acces_interop(request, write=True)
        if denied:
            return denied
        try:
            stats = livrer_evenements_outbox_vers_presences_qr()
        except InteropConfigurationError as exc:
            return JsonResponse({"detail": str(exc)}, status=503)
        except InteropTransactionLivraisonError as exc:
            return JsonResponse({"detail": str(exc)}, status=409)
        if stats.get("suspendue_par_quarantaine"):
            # Le lot peut déjà avoir livré des événements antérieurs : les
            # compteurs sont préservés même si la réponse est un conflit.
            stats["detail"] = "Livraison suspendue à une barrière de quarantaine ; le bilan peut être partiel."
            return JsonResponse(stats, status=409)
        return JsonResponse(stats)
