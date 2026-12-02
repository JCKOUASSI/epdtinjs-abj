"""Contrat de `apps.injs_lmd.scope` : registres, lots de séances et photographies.

`scope.py` décide, hors de toute vue, si une session humaine peut lire ou modifier un
registre de publication et ce qu'une photographie de pointage peut révéler. Une erreur
ici ne produit pas une page vide mais une fuite : participants d'une autre formation,
identifiant de groupe parent hors périmètre, ou écriture sur un lot mixte.

Ces tests visent les gardes structurelles — payload incomplet, ambigu ou devenu
incohérent — que les tests d'API n'atteignent pas toutes, et le verrouillage.
"""

from __future__ import annotations

import copy
import datetime

import pytest
from django.contrib.auth.models import AnonymousUser, Group, User
from django.core.management import call_command
from django.http import Http404

from apps.formations.models import FormationModule, ResponsableUnitePedagogique
from apps.groupes.models import Groupe
from apps.injs_lmd import scope
from apps.injs_lmd.models import SeancePublicationRegistry
from apps.injs_lmd.services.sync_presences import publier_seance
from apps.referentiels.models import Module
from apps.seances.models import Seance


@pytest.fixture
def perimetre(db, type_formation, module_referentiel, specialite_generale):
    """Deux formations, deux modules, deux groupes : le décor minimal d'un périmètre."""
    call_command("seed_roles", verbosity=0)
    users = {}
    for code, role in (
        ("gestion_a", "GESTIONNAIRE_EDT"),
        ("gestion_b", "GESTIONNAIRE_EDT"),
        ("rup", "RUP_EDT"),
        ("direction", "DIRECTION_EDT"),
    ):
        user = User.objects.create_user(code)
        user.groups.add(Group.objects.get(name=role))
        users[code] = user

    module_rup = module_referentiel
    module_autre = Module.objects.create(titre="Module autre fictif", specialite=specialite_generale)

    formation_a = _formation(type_formation, "Formation Alpha fictive", users["gestion_a"])
    formation_b = _formation(type_formation, "Formation Beta fictive", users["gestion_b"])
    for formation, module in ((formation_a, module_rup), (formation_a, module_autre), (formation_b, module_autre)):
        FormationModule.objects.create(formation=formation, module=module, volume_horaire=8)
    ResponsableUnitePedagogique.objects.create(user=users["rup"], module=module_rup)

    groupe_a = Groupe.objects.create(formation=formation_a, nom="Groupe Alpha fictif")
    groupe_b = Groupe.objects.create(formation=formation_b, nom="Groupe Beta fictif")
    seance_a = _seance(groupe_a, module_autre, 5)
    seance_b = _seance(groupe_b, module_autre, 5)

    registre_a, _ = publier_seance(seance_a)
    registre_b, _ = publier_seance(seance_b)
    return {
        "users": users,
        "formations": {"a": formation_a, "b": formation_b},
        "modules": {"rup": module_rup, "autre": module_autre},
        "groupes": {"a": groupe_a, "b": groupe_b},
        "seances": {"a": seance_a, "b": seance_b},
        "registres": {"a": registre_a, "b": registre_b},
    }


def _formation(type_formation, intitule, responsable):
    from apps.formations.models import Formation

    return Formation.objects.create(
        type_formation=type_formation,
        intitule=intitule,
        responsable=responsable,
        date_debut=datetime.date(2099, 1, 1),
        date_fin=datetime.date(2099, 12, 31),
    )


def _seance(groupe, module, jour):
    return Seance.objects.create(
        groupe=groupe,
        module=module,
        date=datetime.date(2099, 1, jour),
        heure_debut=datetime.time(8),
        heure_fin=datetime.time(10),
        duree_minutes=120,
    )


def _payload(registre, groupe, *, parent=None):
    """Photographie conforme au contrat lu par `photos_accessibles_session`."""
    return {
        "contexte_academique": {
            "formation": {"syget_id": registre.formation_id},
            "module": {"syget_id": registre.module_id} if registre.module_id is not None else None,
        },
        "groupes": [{"syget_groupe_id": groupe.pk, "groupe_parent_id": parent}],
        "attendus": {"liste": [{"groupe_syget_id": groupe.pk}]},
    }


@pytest.mark.django_db
class TestPhotosAccessibles:
    def test_photo_conforme_est_rendue(self, perimetre):
        registre = perimetre["registres"]["a"]
        payload = _payload(registre, perimetre["groupes"]["a"])

        assert scope.photos_accessibles_session(perimetre["users"]["gestion_a"], [(registre, payload)]) == [payload]

    def test_vue_globale_recoit_la_photo_sans_controle_de_structure(self, perimetre):
        """Le jeton inter-applicatif et les rôles globaux ne subissent pas le filtrage."""
        registre = perimetre["registres"]["b"]
        payload = {"contexte_academique": "incohérent"}

        assert scope.photos_accessibles_session(perimetre["users"]["direction"], [(registre, payload)]) == [payload]

    def test_registre_devenu_hors_perimetre_est_masque(self, perimetre):
        """Le registre est relu avant chaque page : un changement de rattachement masque la photo."""
        registre = perimetre["registres"]["a"]
        payload = _payload(registre, perimetre["groupes"]["b"])
        SeancePublicationRegistry.objects.filter(pk=registre.pk).update(formation=perimetre["formations"]["b"])

        assert scope.photos_accessibles_session(perimetre["users"]["gestion_a"], [(registre, payload)]) == []

    @pytest.mark.parametrize(
        "mutation",
        [
            pytest.param(lambda payload: payload.update({"contexte_academique": []}), id="contexte-non-dict"),
            pytest.param(
                lambda payload: payload["contexte_academique"].update({"formation": "formation"}),
                id="formation-non-dict",
            ),
            pytest.param(
                lambda payload: payload["contexte_academique"]["formation"].update({"syget_id": True}),
                id="formation-identifiant-booleen",
            ),
            pytest.param(
                lambda payload: payload["contexte_academique"]["formation"].update({"syget_id": 999_999}),
                id="formation-autre",
            ),
            pytest.param(
                lambda payload: payload["contexte_academique"].update({"module": {"syget_id": 999_999}}),
                id="module-autre",
            ),
            pytest.param(
                lambda payload: payload["contexte_academique"].update({"module": "module"}),
                id="module-non-dict",
            ),
            pytest.param(lambda payload: payload.update({"groupes": {}}), id="groupes-non-liste"),
            pytest.param(lambda payload: payload.update({"attendus": {}}), id="attendus-non-dict"),
            pytest.param(lambda payload: payload.update({"attendus": {"liste": {}}}), id="attendus-liste-non-liste"),
            pytest.param(lambda payload: payload["groupes"].append("groupe"), id="groupe-non-dict"),
            pytest.param(lambda payload: payload["groupes"][0].pop("groupe_parent_id"), id="parent-absent"),
            pytest.param(
                lambda payload: payload["groupes"][0].update({"syget_groupe_id": 0}), id="groupe-identifiant-nul"
            ),
            pytest.param(
                lambda payload: payload["groupes"][0].update({"syget_groupe_id": True}),
                id="groupe-identifiant-booleen",
            ),
            pytest.param(lambda payload: payload["groupes"][0].update({"groupe_parent_id": -1}), id="parent-negatif"),
            pytest.param(lambda payload: payload["groupes"][0].update({"groupe_parent_id": "1"}), id="parent-chaine"),
            pytest.param(
                lambda payload: payload["attendus"].update({"liste": [{"groupe_syget_id": 999_999}]}),
                id="attendu-hors-photo",
            ),
            pytest.param(lambda payload: payload["attendus"].update({"liste": ["attendu"]}), id="attendu-non-dict"),
        ],
    )
    def test_payload_incomplet_ou_ambigu_est_refuse(self, perimetre, mutation):
        registre = perimetre["registres"]["a"]
        payload = _payload(registre, perimetre["groupes"]["a"])
        mutation(payload)

        assert scope.photos_accessibles_session(perimetre["users"]["gestion_a"], [(registre, payload)]) == []

    def test_groupe_de_la_photo_hors_perimetre_est_masque(self, perimetre):
        """Une photo reste indivisible : un seul groupe étranger la fait disparaître entièrement."""
        registre = perimetre["registres"]["a"]
        payload = _payload(registre, perimetre["groupes"]["a"])
        payload["groupes"].append({"syget_groupe_id": perimetre["groupes"]["b"].pk, "groupe_parent_id": None})

        assert scope.photos_accessibles_session(perimetre["users"]["gestion_a"], [(registre, payload)]) == []

    def test_groupe_parent_hors_perimetre_est_masque(self, perimetre):
        """L'identifiant du groupe parent ne doit pas révéler un groupe hors périmètre."""
        registre = perimetre["registres"]["a"]
        payload = _payload(registre, perimetre["groupes"]["a"], parent=perimetre["groupes"]["b"].pk)

        assert scope.photos_accessibles_session(perimetre["users"]["gestion_a"], [(registre, payload)]) == []

    def test_module_absent_du_registre_accepte_un_module_absent_du_payload(self, perimetre):
        registre = perimetre["registres"]["a"]
        SeancePublicationRegistry.objects.filter(pk=registre.pk).update(module=None)
        registre.refresh_from_db()
        payload = _payload(registre, perimetre["groupes"]["a"])
        assert payload["contexte_academique"]["module"] is None

        assert scope.photos_accessibles_session(perimetre["users"]["gestion_a"], [(registre, payload)]) == [payload]

    def test_module_absent_du_registre_refuse_un_module_dans_le_payload(self, perimetre):
        registre = perimetre["registres"]["a"]
        module_id = registre.module_id
        SeancePublicationRegistry.objects.filter(pk=registre.pk).update(module=None)
        registre.refresh_from_db()
        payload = _payload(registre, perimetre["groupes"]["a"])
        payload["contexte_academique"]["module"] = {"syget_id": module_id}

        assert scope.photos_accessibles_session(perimetre["users"]["gestion_a"], [(registre, payload)]) == []

    def test_seules_les_photos_autorisees_sont_rendues(self, perimetre):
        registre_a = perimetre["registres"]["a"]
        registre_b = perimetre["registres"]["b"]
        payload_a = _payload(registre_a, perimetre["groupes"]["a"])
        payload_b = _payload(registre_b, perimetre["groupes"]["b"])

        assert scope.photos_accessibles_session(
            perimetre["users"]["gestion_a"], [(registre_a, payload_a), (registre_b, copy.deepcopy(payload_b))]
        ) == [payload_a]

    def test_rup_voit_la_photo_de_son_module(self, perimetre):
        registre = perimetre["registres"]["a"]
        SeancePublicationRegistry.objects.filter(pk=registre.pk).update(module=perimetre["modules"]["rup"])
        seance_a = perimetre["seances"]["a"]
        Seance.objects.filter(pk=seance_a.pk).update(module=perimetre["modules"]["rup"])
        registre.refresh_from_db()
        payload = _payload(registre, perimetre["groupes"]["a"])

        assert scope.photos_accessibles_session(perimetre["users"]["rup"], [(registre, payload)]) == [payload]

    def test_anonyme_ne_voit_aucune_photo(self, perimetre):
        registre = perimetre["registres"]["a"]
        payload = _payload(registre, perimetre["groupes"]["a"])

        assert scope.photos_accessibles_session(AnonymousUser(), [(registre, payload)]) == []


@pytest.mark.django_db
class TestLotsDeSeances:
    def test_lot_conforme_ne_leve_pas(self, perimetre):
        seance = perimetre["seances"]["a"]

        assert (
            scope.exiger_seances_pour_session(perimetre["users"]["gestion_a"], [seance.pk], groupe_id=seance.groupe_id)
            is None
        )

    def test_vue_globale_accepte_n_importe_quel_lot(self, perimetre):
        ids = [perimetre["seances"]["a"].pk, perimetre["seances"]["b"].pk]

        assert scope.exiger_seances_pour_session(perimetre["users"]["direction"], ids) is None

    def test_groupe_hors_perimetre_est_refuse(self, perimetre):
        seance = perimetre["seances"]["a"]

        with pytest.raises(Http404):
            scope.exiger_seances_pour_session(
                perimetre["users"]["gestion_a"], [seance.pk], groupe_id=perimetre["groupes"]["b"].pk
            )

    def test_seance_inexistante_est_refusee(self, perimetre):
        with pytest.raises(Http404):
            scope.exiger_seances_pour_session(perimetre["users"]["gestion_a"], [999_999])

    def test_seance_hors_perimetre_est_refusee(self, perimetre):
        with pytest.raises(Http404):
            scope.exiger_seances_pour_session(perimetre["users"]["gestion_a"], [perimetre["seances"]["b"].pk])

    def test_seance_d_un_autre_groupe_est_refusee(self, perimetre):
        """Un lot déjà verrouillé ne doit pas permettre de déplacer une séance."""
        seance = perimetre["seances"]["a"]
        autre_groupe = Groupe.objects.create(formation=perimetre["formations"]["a"], nom="Groupe annexe fictif")
        seance_deplacee = _seance(autre_groupe, perimetre["modules"]["autre"], 6)

        with pytest.raises(Http404):
            scope.exiger_seances_pour_session(
                perimetre["users"]["gestion_a"], [seance_deplacee.pk], groupe_id=seance.groupe_id
            )

    def test_lot_avec_registre_hors_perimetre_est_refuse(self, perimetre):
        """Le registre fait foi, même si la séance est visible en lecture."""
        seance_b = perimetre["seances"]["b"]
        perimetre["users"]["gestion_a"].groups.add(Group.objects.get(name="RUP_EDT"))

        with pytest.raises(Http404):
            scope.exiger_seances_pour_session(perimetre["users"]["gestion_a"], [seance_b.pk])

    def test_anonyme_n_a_aucun_lot(self, perimetre):
        with pytest.raises(Http404):
            scope.exiger_seances_pour_session(AnonymousUser(), [perimetre["seances"]["a"].pk])


@pytest.mark.django_db
class TestRegistresAutorisesEtVerrou:
    def test_registres_autorises_pour_vue_globale(self, perimetre):
        seances = Seance.objects.filter(pk=perimetre["seances"]["b"].pk)

        assert scope.registres_autorises_pour_seances(perimetre["users"]["direction"], seances) is True

    def test_registres_autorises_limite_a_son_perimetre(self, perimetre):
        assert (
            scope.registres_autorises_pour_seances(
                perimetre["users"]["gestion_a"], Seance.objects.filter(pk=perimetre["seances"]["a"].pk)
            )
            is True
        )
        assert (
            scope.registres_autorises_pour_seances(
                perimetre["users"]["gestion_a"], Seance.objects.filter(pk=perimetre["seances"]["b"].pk)
            )
            is False
        )

    def test_verrou_retourne_none_sur_seance_uuid_inconnu(self, perimetre):
        import uuid

        assert scope.verrouiller_registre_session(perimetre["users"]["gestion_a"], seance_uuid=uuid.uuid4()) is None

    def test_verrou_retourne_none_hors_perimetre(self, perimetre):
        registre_b = perimetre["registres"]["b"]

        assert (
            scope.verrouiller_registre_session(perimetre["users"]["gestion_a"], seance_uuid=registre_b.seance_uuid)
            is None
        )

    def test_verrou_retourne_le_registre_dans_le_perimetre(self, perimetre):
        registre_a = perimetre["registres"]["a"]

        verrouille = scope.verrouiller_registre_session(
            perimetre["users"]["gestion_a"], seance_uuid=registre_a.seance_uuid
        )

        assert verrouille is not None
        assert verrouille.pk == registre_a.pk


@pytest.mark.django_db
class TestQuerysetRegistres:
    def test_vue_globale_voit_tout(self, perimetre):
        registres = scope.queryset_registres_session(perimetre["users"]["direction"])

        assert {r.pk for r in registres} == {
            perimetre["registres"]["a"].pk,
            perimetre["registres"]["b"].pk,
        }

    def test_gestionnaire_ne_voit_que_sa_formation(self, perimetre):
        registres = scope.queryset_registres_session(perimetre["users"]["gestion_a"])

        assert {r.pk for r in registres} == {perimetre["registres"]["a"].pk}

    def test_ecriture_exige_une_formation_entiere(self, perimetre):
        """Un RUP lit son module mais n'obtient aucun registre en écriture."""
        assert list(scope.queryset_registres_session(perimetre["users"]["rup"], ecriture=True)) == []

    def test_groupe_principal_hors_perimetre_masque_le_registre(self, perimetre):
        registre_a = perimetre["registres"]["a"]
        SeancePublicationRegistry.objects.filter(pk=registre_a.pk).update(groupe_principal=perimetre["groupes"]["b"])

        assert {r.pk for r in scope.queryset_registres_session(perimetre["users"]["gestion_a"])} == set()

    def test_mutualisation_hors_perimetre_masque_le_registre(self, perimetre):
        registre_a = perimetre["registres"]["a"]
        registre_a.groupes_mutualises.add(perimetre["groupes"]["b"])

        assert {r.pk for r in scope.queryset_registres_session(perimetre["users"]["gestion_a"])} == set()

    def test_registre_sans_groupe_principal_reste_visible(self, perimetre):
        registre_a = perimetre["registres"]["a"]
        SeancePublicationRegistry.objects.filter(pk=registre_a.pk).update(groupe_principal=None)

        assert {r.pk for r in scope.queryset_registres_session(perimetre["users"]["gestion_a"])} == {registre_a.pk}

    def test_anonyme_ne_voit_aucun_registre(self, perimetre):
        assert list(scope.queryset_registres_session(AnonymousUser())) == []
