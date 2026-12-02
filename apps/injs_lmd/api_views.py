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
import logging
from functools import partial
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models.functions import Coalesce
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.middleware.csrf import CsrfViewMiddleware
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.decorators import decorator_from_middleware, method_decorator
from django.utils.log import log_response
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
from apps.injs_lmd.scope import (
    exiger_seances_pour_session,
    photos_accessibles_session,
    queryset_registres_session,
    registres_autorises_pour_seances,
    verrouiller_registre_session,
)
from apps.injs_lmd.services.reprise_outbox import (
    ConsommateurRefuse,
    EtatIncoherent,
    GenerationPerimee,
    QuarantaineOuverte,
    RepriseDesactivee,
    accuser,
    LIMITE_PAGE_DEFAUT,
    consommateur_pour_api,
    limite_page_max,
    reprise_active,
    revendiquer,
)
from apps.injs_lmd.services.sync_presences import (
    BarriereQuarantaineOutbox,
    CallbackEnQuarantaine,
    InteropConfigurationError,
    InteropTransactionLivraisonError,
    LectureInteropConflit,
    PointageEnQuarantaine,
    SeanceVerrouilleeError,
    SelectionPublicationConcurrente,
    construire_payload_synchronisation,
    depublier_seance,
    lire_attendus_interop,
    livrer_evenements_outbox_vers_presences_qr,
    notifier_etat_pointage_depuis_presences_qr,
    premiere_barriere_quarantaine_outbox,
    publier_planning_groupe,
    publier_seance,
)
from shared.formations_scope import queryset_formations_entieres, utilisateur_voit_toutes_les_formations
from shared.utils.json_limites import profondeur_json_excessive


def _json_body(request: HttpRequest) -> dict[str, Any]:
    if not request.body:
        return {}
    if profondeur_json_excessive(request.body):
        # Borne déterministe avant décodage : le décodeur peut accepter ou
        # refuser une imbrication extrême selon la version de Python.
        return {}
    try:
        body = json.loads(request.body.decode("utf-8"))
    except (ValueError, RecursionError):
        # Un entier hors limite Python ou un JSON trop imbriqué n'est pas un
        # signal exploitable ; l'appelant renvoie 400 sans modifier la séance.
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


def _jeton_interop_valide(request: HttpRequest) -> bool:
    configured_token = getattr(settings, "SYGET_INTEROP_API_TOKEN", "")
    auth_header = request.headers.get("Authorization", "")
    header_token = request.headers.get("X-Interop-Token", "")
    bearer_token = auth_header[7:].strip() if auth_header.startswith("Bearer ") else ""
    provided = bearer_token or header_token
    return bool(
        isinstance(configured_token, str)
        and configured_token.strip()
        and provided
        and hmac.compare_digest(provided.encode("utf-8"), configured_token.encode("utf-8"))
    )


def _verifier_acces_interop(request: HttpRequest, *, write: bool = False) -> JsonResponse | None:
    if _jeton_interop_valide(request):
        return None
    return _verifier_acces_session_interop(request, write=write)


def _verifier_acces_session_interop(request: HttpRequest, *, write: bool = False) -> JsonResponse | None:
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return JsonResponse({"detail": "Authentification requise (session ou jeton interop)."}, status=401)

    perm = "seances.change_seance" if write else "seances.view_seance"
    if not user.has_perm(perm):
        return JsonResponse({"detail": "Permission insuffisante."}, status=403)
    return None


def _acces_global_interop(request: HttpRequest) -> bool:
    """Le jeton de service est global ; une session garde son périmètre métier."""
    return _jeton_interop_valide(request) or utilisateur_voit_toutes_les_formations(getattr(request, "user", None))


def _refuser_outbox_globale_session_limitee(request: HttpRequest) -> JsonResponse | None:
    # Filtrer un flux à curseur global ou relancer seulement un sous-ensemble
    # modifierait ses garanties et pourrait masquer une barrière de quarantaine.
    if not _acces_global_interop(request):
        return JsonResponse(
            {"detail": "Opération Outbox réservée à un accès global ou au jeton de service."}, status=403
        )
    return None


class _ControleCsrfInterop(CsrfViewMiddleware):
    """Employer les contrôles Django, mais toujours retourner une erreur JSON à l'API."""

    def _reject(self, request, reason):
        # Le site peut configurer une redirection HTML pour les formulaires ;
        # elle n'est pas une réponse d'erreur exploitable par les clients API.
        # Ne pas recopier dans la réponse l'origine ou d'autres données fournies.
        response = JsonResponse({"detail": "Jeton ou origine CSRF invalide."}, status=403)
        log_response(
            "Forbidden (CSRF): %s",
            request.path,
            response=response,
            request=request,
            logger=logging.getLogger("django.security.csrf"),
        )
        return response


_proteger_csrf_interop = decorator_from_middleware(_ControleCsrfInterop)


@method_decorator(csrf_exempt, name="dispatch")
class _InteropEcritureAPIView(View):
    """Exempter du CSRF uniquement une requête authentifiée par jeton de service.

    L'exemption externe est nécessaire pour que le middleware global laisse
    passer les clients inter-applicatifs. Une session autorisée repasse ensuite
    par le middleware CSRF Django complet, avant toute opération. Un jeton
    incorrect retombe sur la session et ne dispense donc pas du contrôle CSRF.
    """

    def dispatch(self, request: HttpRequest, *args, **kwargs):
        if request.method in {"GET", "HEAD", "OPTIONS", "TRACE"}:
            return super().dispatch(request, *args, **kwargs)
        handler = super().dispatch
        if _jeton_interop_valide(request):
            return handler(request, *args, **kwargs)
        denied = _verifier_acces_session_interop(request, write=True)
        if denied:
            return denied
        return _proteger_csrf_interop(handler)(request, *args, **kwargs)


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
        global_interop = _acces_global_interop(request)
        qs = SeancePublicationRegistry.objects.select_related(
            "seance__groupe", "formation", "groupe_principal", "module", "ue", "ecue"
        ).prefetch_related("groupes_mutualises")
        if not global_interop:
            qs = queryset_registres_session(request.user, base=qs)

        if statut_param == "TOUS":
            qs = qs.exclude(statut=SeancePublicationRegistry.StatutPublication.BROUILLON)
        elif statut_param:
            qs = qs.filter(statut=statut_param)
        else:
            qs = qs.filter(statut__in=statuts_defaut)

        date_str = (request.GET.get("date") or "").strip()
        if date_str:
            try:
                date = parse_date(date_str)
            except ValueError:
                date = None
            if date is None:
                return JsonResponse({"detail": "Date invalide."}, status=400)
            qs = qs.filter(snapshot_date=date)
        formation_id = (request.GET.get("formation_id") or "").strip()
        if formation_id:
            # Ne pas ignorer un filtre invalide et renvoyer davantage de données
            # que demandé ; contrôler aussi la plage avant conversion ou SQL.
            if not formation_id.isascii() or not formation_id.isdecimal() or len(formation_id) > 19:
                return JsonResponse({"detail": "Filtre formation_id invalide."}, status=400)
            formation_id_int = int(formation_id)
            if formation_id_int > 2**63 - 1:
                return JsonResponse({"detail": "Filtre formation_id invalide."}, status=400)
            qs = qs.filter(formation_id=formation_id_int)

        try:
            photos = [(reg, construire_payload_synchronisation(reg, event_type="SNAPSHOT")) for reg in qs[:500]]
        except LectureInteropConflit as exc:
            # Refuser toute la liste, mais ne pas révéler l'UUID d'une photo
            # historique dont le périmètre n'a pas pu être vérifié.
            if not global_interop:
                return JsonResponse({"detail": "Lecture interop impossible ; vérification nécessaire."}, status=409)
            return _reponse_lecture_interop_conflictuelle(exc)
        items = (
            [photo for _reg, photo in photos] if global_interop else photos_accessibles_session(request.user, photos)
        )
        return JsonResponse({"count": len(items), "seances": items})


class InteropSeanceDetailAPIView(View):
    """GET /api/interop/seances/<uuid:seance_uuid>/ — détail contractuel d'une séance par UUID stable."""

    def get(self, request: HttpRequest, seance_uuid) -> JsonResponse:
        denied = _verifier_acces_interop(request, write=False)
        if denied:
            return denied
        global_interop = _acces_global_interop(request)
        qs = SeancePublicationRegistry.objects.select_related(
            "seance__groupe", "formation", "groupe_principal", "module", "ue", "ecue"
        ).prefetch_related("groupes_mutualises")
        if not global_interop:
            qs = queryset_registres_session(request.user, base=qs)
        reg = qs.filter(seance_uuid=seance_uuid).first()
        if reg is None:
            return JsonResponse({"detail": "Séance publiée introuvable."}, status=404)
        if reg.est_en_quarantaine:
            if not global_interop:
                return JsonResponse({"detail": "Séance publiée introuvable."}, status=404)
            return _reponse_lecture_interop_conflictuelle(PointageEnQuarantaine(reg.seance_uuid))
        if reg.statut == SeancePublicationRegistry.StatutPublication.BROUILLON:
            return JsonResponse({"detail": "Séance publiée introuvable."}, status=404)
        try:
            photo = construire_payload_synchronisation(reg, event_type="SNAPSHOT")
        except LectureInteropConflit as exc:
            if not global_interop:
                return JsonResponse({"detail": "Séance publiée introuvable."}, status=404)
            return _reponse_lecture_interop_conflictuelle(exc)
        if not global_interop and not photos_accessibles_session(request.user, [(reg, photo)]):
            return JsonResponse({"detail": "Séance publiée introuvable."}, status=404)
        return JsonResponse(photo)


class InteropSeanceAttendusAPIView(View):
    """GET /api/interop/seances/<uuid:seance_uuid>/etudiants-attendus/ — liste exacte résolue des auditeurs."""

    def get(self, request: HttpRequest, seance_uuid) -> JsonResponse:
        denied = _verifier_acces_interop(request, write=False)
        if denied:
            return denied
        global_interop = _acces_global_interop(request)
        qs = SeancePublicationRegistry.objects.all()
        if not global_interop:
            qs = queryset_registres_session(request.user, base=qs)
        reg = qs.filter(seance_uuid=seance_uuid).first()
        if reg is None:
            return JsonResponse({"detail": "Séance publiée introuvable."}, status=404)
        if reg.est_en_quarantaine:
            if not global_interop:
                return JsonResponse({"detail": "Séance publiée introuvable."}, status=404)
            return _reponse_lecture_interop_conflictuelle(PointageEnQuarantaine(reg.seance_uuid))
        if reg.statut == SeancePublicationRegistry.StatutPublication.BROUILLON:
            return JsonResponse({"detail": "Séance publiée introuvable."}, status=404)
        try:
            if global_interop:
                statut, version, attendus = lire_attendus_interop(reg)
            else:
                # Contrôler la photo entière, y compris les groupes historiques,
                # avant de livrer sa liste indivisible de participants.
                photo = construire_payload_synchronisation(reg, event_type="SNAPSHOT")
                if not photos_accessibles_session(request.user, [(reg, photo)]):
                    return JsonResponse({"detail": "Séance publiée introuvable."}, status=404)
                statut, version, attendus = photo["statut"], photo["version"], photo["attendus"]["liste"]
        except LectureInteropConflit as exc:
            if not global_interop:
                return JsonResponse({"detail": "Séance publiée introuvable."}, status=404)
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
        denied = _refuser_outbox_globale_session_limitee(request)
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


class InteropEvenementAcquitterAPIView(_InteropEcritureAPIView):
    """POST /api/interop/evenements/<int:event_id>/acquitter/ — acquitte un événement consommé en Pull."""

    def post(self, request: HttpRequest, event_id: int) -> JsonResponse:
        denied = _refuser_outbox_globale_session_limitee(request)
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


class InteropNotifierPointageAPIView(_InteropEcritureAPIView):
    """
    POST /api/interop/seances/<uuid:seance_uuid>/notifier-pointage/
    Callback reçu de Présences QR pour verrouiller la séance (`OUVERTE_EN_COURS`, `DEJA_POINTEE`, `CLOTUREE`).
    """

    def post(self, request: HttpRequest, seance_uuid) -> JsonResponse:
        if (
            not _acces_global_interop(request)
            and not queryset_registres_session(request.user, ecriture=True).filter(seance_uuid=seance_uuid).exists()
        ):
            return JsonResponse({"detail": "Séance introuvable."}, status=404)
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
            with transaction.atomic():
                # Le contrôle initial peut avoir précédé une mutualisation en
                # cours. Relire les droits après acquisition du même verrou que
                # le gestionnaire M2M et conserver ce verrou jusqu'au callback.
                if not _acces_global_interop(request) and not verrouiller_registre_session(
                    request.user, seance_uuid=seance_uuid
                ):
                    return JsonResponse({"detail": "Séance introuvable."}, status=404)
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


class InteropPublierSeanceAPIView(_InteropEcritureAPIView):
    """POST /api/interop/seances/syget/<int:seance_pk>/publier/ — publie unitairement une séance."""

    def post(self, request: HttpRequest, seance_pk: int) -> JsonResponse:
        from apps.seances.models import Seance

        seances = Seance.objects.all()
        if not _acces_global_interop(request):
            seances = seances.filter(groupe__formation_id__in=queryset_formations_entieres(request.user).values("pk"))
        seance = seances.filter(pk=seance_pk).first()
        if seance is None or (
            not _acces_global_interop(request)
            and not registres_autorises_pour_seances(request.user, seances.filter(pk=seance_pk))
        ):
            return JsonResponse({"detail": "Séance introuvable."}, status=404)
        try:
            verifier_acces = (
                None if _acces_global_interop(request) else partial(exiger_seances_pour_session, request.user)
            )
            reg, evt = publier_seance(seance, actor=request.user, verifier_acces=verifier_acces)
        except Http404:
            return JsonResponse({"detail": "Séance introuvable."}, status=404)
        except LectureInteropConflit as exc:
            return _reponse_lecture_interop_conflictuelle(exc)
        except SeanceVerrouilleeError as exc:
            return JsonResponse({"detail": str(exc)}, status=409)
        except ValidationError as exc:
            return JsonResponse({"detail": " ; ".join(exc.messages)}, status=400)
        return JsonResponse(
            {
                "seance_uuid": str(reg.seance_uuid),
                "statut": reg.statut,
                "version": reg.version,
                "event_id": evt.pk,
                "event_type": evt.event_type,
            }
        )


class InteropDepublierSeanceAPIView(_InteropEcritureAPIView):
    """POST /api/interop/seances/<uuid:seance_uuid>/depublier/ — dépublie une séance non pointée."""

    def post(self, request: HttpRequest, seance_uuid) -> JsonResponse:
        registres = SeancePublicationRegistry.objects.all()
        if not _acces_global_interop(request):
            registres = queryset_registres_session(request.user, base=registres, ecriture=True)
        reg = registres.filter(seance_uuid=seance_uuid).first()
        if reg is None:
            return JsonResponse({"detail": "Registre introuvable."}, status=404)
        try:
            with transaction.atomic():
                if not _acces_global_interop(request):
                    reg = verrouiller_registre_session(request.user, seance_uuid=seance_uuid)
                    if reg is None:
                        return JsonResponse({"detail": "Registre introuvable."}, status=404)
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


class InteropPublierGroupeAPIView(_InteropEcritureAPIView):
    """POST /api/interop/groupes/<int:groupe_pk>/publier/ — publie toutes les séances d'un groupe."""

    def post(self, request: HttpRequest, groupe_pk: int) -> JsonResponse:
        from apps.groupes.models import Groupe
        from apps.seances.models import Seance

        groupes = Groupe.objects.all()
        if not _acces_global_interop(request):
            groupes = groupes.filter(formation_id__in=queryset_formations_entieres(request.user).values("pk"))
        groupe = groupes.filter(pk=groupe_pk).first()
        if groupe is None or (
            not _acces_global_interop(request)
            and not registres_autorises_pour_seances(request.user, Seance.objects.filter(groupe_id=groupe_pk))
        ):
            return JsonResponse({"detail": "Groupe introuvable."}, status=404)
        try:
            verifier_acces = (
                None
                if _acces_global_interop(request)
                else partial(exiger_seances_pour_session, request.user, groupe_id=groupe.pk)
            )
            events = publier_planning_groupe(groupe, actor=request.user, verifier_acces=verifier_acces)
        except Http404:
            return JsonResponse({"detail": "Groupe introuvable."}, status=404)
        except SelectionPublicationConcurrente as exc:
            return JsonResponse({"detail": " ; ".join(exc.messages)}, status=409)
        except LectureInteropConflit as exc:
            return _reponse_lecture_interop_conflictuelle(exc)
        except SeanceVerrouilleeError as exc:
            return JsonResponse({"detail": str(exc)}, status=409)
        except ValidationError as exc:
            return JsonResponse({"detail": " ; ".join(exc.messages)}, status=400)
        return JsonResponse(
            {
                "groupe_id": groupe.pk,
                "nb_evenements": len(events),
                "evenements_ids": [e.pk for e in events],
            }
        )


@method_decorator(transaction.non_atomic_requests, name="dispatch")
class InteropFlushOutboxAPIView(_InteropEcritureAPIView):
    """POST /api/interop/outbox/livrer/ — déclenche la livraison/reprise des événements en attente."""

    def post(self, request: HttpRequest) -> JsonResponse:
        denied = _refuser_outbox_globale_session_limitee(request)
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


def _reponse_reprise_inactive() -> JsonResponse:
    """La reprise existe mais n'est pas activée : ne rien servir, le dire explicitement."""
    return JsonResponse(
        {"detail": "Reprise Outbox non activée sur cette instance (INTEROP_REPRISE_OUTBOX_ACTIVE)."},
        status=503,
    )


class InteropRepriseEvenementsAPIView(View):
    """GET /api/interop/reprise/evenements/?consommateur=<nom>&limite=<n>

    Pull **sans curseur** : la sélection se fait par état du journal du consommateur, jamais par
    identifiant d'événement. Réponse : `200` avec la page proposée, `204` si rien n'est à remettre
    (l'absence de contenu ne prouve pas que la file du producteur est vide), `409` si une anomalie
    non résolue suspend le consommateur, `503` si la reprise n'est pas activée, `403` si le
    consommateur n'est pas autorisé, déclaré et actif.
    """

    def get(self, request: HttpRequest) -> JsonResponse | HttpResponse:
        denied = _verifier_acces_interop(request, write=False)
        if denied:
            return denied
        denied = _refuser_outbox_globale_session_limitee(request)
        if denied:
            return denied
        if not reprise_active():
            return _reponse_reprise_inactive()
        try:
            consommateur = consommateur_pour_api(request.GET.get("consommateur") or "")
        except ConsommateurRefuse as exc:
            return JsonResponse({"detail": str(exc)}, status=403)

        limite_brute = (request.GET.get("limite") or "").strip()
        limite = LIMITE_PAGE_DEFAUT
        if limite_brute:
            if not limite_brute.isascii() or not limite_brute.isdecimal():
                return JsonResponse({"detail": "Limite invalide."}, status=400)
            limite = int(limite_brute)
            if limite < 1:
                return JsonResponse({"detail": "Limite invalide."}, status=400)
            limite = min(limite, limite_page_max())

        try:
            propositions = revendiquer(consommateur, limite=limite)
        except QuarantaineOuverte as exc:
            # 409 : le consommateur doit s'arrêter et attendre une levée explicite, pas boucler.
            return JsonResponse({"detail": str(exc), "code": "quarantaine_ouverte"}, status=409)
        if not propositions:
            # 204 explicite : rien à remettre pour ce consommateur à cet instant.
            return HttpResponse(status=204)

        return JsonResponse(
            [
                {
                    "event_uid": str(proposition.evenement.event_uuid),
                    "type": proposition.evenement.event_type,
                    "seance_uuid": str(proposition.evenement.registre.seance_uuid),
                    "version": proposition.evenement.seance_version,
                    "payload": proposition.evenement.payload,
                    "empreinte": proposition.evenement.idempotency_key,
                    "generation": proposition.generation,
                    "tentatives": proposition.tentatives,
                }
                for proposition in propositions
            ],
            safe=False,
        )


class InteropRepriseAccuseAPIView(_InteropEcritureAPIView):
    """POST /api/interop/reprise/evenements/<event_uid>/accuse/

    Acquitte une remise : `APPLIQUE` ou `REJETE`, avec la génération reçue. Un acquittement
    périmé est refusé (`409`) plutôt que d'écraser l'effet d'une remise plus récente. Cette vue
    ne rend pas le consommateur idempotent : l'unicité d'application reste sa responsabilité.
    """

    def post(self, request: HttpRequest, event_uid) -> JsonResponse:
        denied = _refuser_outbox_globale_session_limitee(request)
        if denied:
            return denied
        if not reprise_active():
            return _reponse_reprise_inactive()

        body = _json_body(request)
        try:
            consommateur = consommateur_pour_api(body.get("consommateur") or "")
        except ConsommateurRefuse as exc:
            return JsonResponse({"detail": str(exc)}, status=403)

        etat = str(body.get("etat") or "").strip().upper()
        generation_brute = body.get("generation")
        if isinstance(generation_brute, bool) or not isinstance(generation_brute, int):
            return JsonResponse({"detail": "Génération invalide."}, status=400)

        evenement = SyncOutboxEvent.objects.filter(event_uuid=event_uid).first()
        if evenement is None:
            return JsonResponse({"detail": "Événement introuvable."}, status=404)

        try:
            livraison = accuser(
                consommateur,
                evenement,
                etat=etat,
                generation=generation_brute,
                motif=str(body.get("motif") or ""),
            )
        except RepriseDesactivee:
            return _reponse_reprise_inactive()
        except GenerationPerimee as exc:
            return JsonResponse({"detail": str(exc)}, status=409)
        except EtatIncoherent as exc:
            return JsonResponse({"detail": str(exc)}, status=422)

        return JsonResponse(
            {
                "event_uid": str(evenement.event_uuid),
                "consommateur": consommateur.nom,
                "etat": livraison.etat,
                "accuse_le": livraison.accuse_le.isoformat() if livraison.accuse_le else None,
            }
        )
