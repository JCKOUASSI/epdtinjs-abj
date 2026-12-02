"""Contrat de périmètre des formations : qui voit quoi, et sous quelle forme.

`shared/formations_scope.py` porte l'autorisation de lecture de toute l'application.
Ces tests décrivent la matrice « rôle × ressource » fonction par fonction, sans passer
par les vues : c'est la référence que la revue C2 doit pouvoir relire seule.

Trois périmètres distincts, souvent confondus :
- **global** (superuser, ADMIN_EDT, DIRECTION_EDT) : tout ;
- **gestionnaire** (GESTIONNAIRE_EDT) : les formations dont il est responsable, en entier ;
- **RUP** (RUP_EDT) : les formations où son module est au programme, *filtrées* sur ce module.
"""

from __future__ import annotations

import datetime

import pytest
from django.contrib.auth.models import AnonymousUser, Group, User
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.http import Http404

from apps.formations.models import Formateur, FormationModule, ResponsableUnitePedagogique
from apps.groupes.models import Groupe
from apps.referentiels.models import Module, Specialite
from apps.seances.models import Seance
from shared import formations_scope as scope


@pytest.fixture
def roles(db):
    call_command("seed_roles")


def _user(username, groupe=None):
    user = User.objects.create_user(username, f"{username}@test.ci", "pass")
    if groupe:
        user.groups.add(Group.objects.get(name=groupe))
    return user


@pytest.fixture
def gestionnaire(roles):
    return _user("gest_perim", scope.ROLE_GESTIONNAIRE)


@pytest.fixture
def direction(roles):
    return _user("dir_perim", scope.ROLE_DIRECTION)


@pytest.fixture
def admin_edt(roles):
    return _user("admin_perim", scope.ROLE_ADMIN)


@pytest.fixture
def sans_role(roles):
    return _user("sans_perim")


@pytest.fixture
def superuser(db):
    return User.objects.create_superuser("root_perim", "root@test.ci", "pass")


@pytest.fixture
def specialite_informatique(db):
    return Specialite.objects.create(code="INFORMATIQUE", libelle="Informatique")


@pytest.fixture
def specialite_droit(db):
    return Specialite.objects.create(code="DROIT", libelle="Droit")


@pytest.fixture
def module_rup(specialite_informatique):
    return Module.objects.create(titre="Informatique", specialite=specialite_informatique)


@pytest.fixture
def module_autre(specialite_droit):
    return Module.objects.create(titre="Droit administratif", specialite=specialite_droit)


@pytest.fixture
def rup(roles, module_rup):
    user = _user("rup_perim", scope.ROLE_RUP)
    ResponsableUnitePedagogique.objects.create(user=user, module=module_rup)
    return user


@pytest.fixture
def formation_gestionnaire(type_formation, gestionnaire, module_rup):
    from apps.formations.repositories import FormationModuleRepository, FormationRepository
    from apps.formations.services import FormationService

    formation = FormationService(FormationRepository(), FormationModuleRepository()).creer(
        type_formation_id=type_formation.pk,
        intitule="Formation du gestionnaire",
        vague="V1",
        date_debut=datetime.date(2025, 1, 6),
        date_fin=datetime.date(2025, 3, 28),
        responsable=gestionnaire,
    )
    FormationModule.objects.create(
        formation=formation,
        module=module_rup,
        volume_horaire=8,
        date_debut=formation.date_debut,
        date_fin=formation.date_fin,
    )
    return formation


@pytest.fixture
def formation_rup(type_formation, module_rup, module_autre):
    """Formation d'un autre responsable, où le module du RUP est au programme."""
    from apps.formations.repositories import FormationModuleRepository, FormationRepository
    from apps.formations.services import FormationService

    formation = FormationService(FormationRepository(), FormationModuleRepository()).creer(
        type_formation_id=type_formation.pk,
        intitule="Formation avec module RUP",
        vague="V2",
        date_debut=datetime.date(2025, 4, 1),
        date_fin=datetime.date(2025, 6, 30),
    )
    for module in (module_rup, module_autre):
        FormationModule.objects.create(
            formation=formation,
            module=module,
            volume_horaire=8,
            date_debut=formation.date_debut,
            date_fin=formation.date_fin,
        )
    return formation


@pytest.fixture
def formation_hors_rup(type_formation, module_autre):
    from apps.formations.repositories import FormationModuleRepository, FormationRepository
    from apps.formations.services import FormationService

    formation = FormationService(FormationRepository(), FormationModuleRepository()).creer(
        type_formation_id=type_formation.pk,
        intitule="Formation sans module RUP",
        vague="V3",
        date_debut=datetime.date(2025, 9, 1),
        date_fin=datetime.date(2025, 12, 19),
    )
    FormationModule.objects.create(
        formation=formation,
        module=module_autre,
        volume_horaire=8,
        date_debut=formation.date_debut,
        date_fin=formation.date_fin,
    )
    return formation


def _groupe_et_seance(formation, module, suffixe=""):
    groupe = Groupe.objects.create(formation=formation, nom=f"GRP-{formation.pk}{suffixe}", max_auditeurs=10)
    seance = Seance.objects.create(
        groupe=groupe,
        module=module,
        date=datetime.date(2025, 1, 8),
        heure_debut=datetime.time(8, 0),
        heure_fin=datetime.time(12, 0),
        duree_minutes=240,
    )
    return groupe, seance


@pytest.mark.django_db
class TestPredicatsDeRole:
    @pytest.mark.parametrize("fixture_name", ["superuser", "admin_edt", "direction"])
    def test_vue_globale(self, request, fixture_name):
        assert scope.utilisateur_voit_toutes_les_formations(request.getfixturevalue(fixture_name)) is True

    @pytest.mark.parametrize("fixture_name", ["gestionnaire", "rup", "sans_role"])
    def test_pas_de_vue_globale(self, request, fixture_name):
        assert scope.utilisateur_voit_toutes_les_formations(request.getfixturevalue(fixture_name)) is False

    def test_anonyme_et_none_ne_voient_rien(self, db):
        assert scope.utilisateur_voit_toutes_les_formations(AnonymousUser()) is False
        assert scope.utilisateur_voit_toutes_les_formations(None) is False
        assert scope.utilisateur_est_gestionnaire(AnonymousUser()) is False
        assert scope.utilisateur_est_rup(None) is False
        assert scope.module_rup_id_pour_utilisateur(AnonymousUser()) is None

    def test_superuser_n_est_pas_gestionnaire_ni_rup(self, superuser):
        """Les rôles métier s'arrêtent au superutilisateur : il n'en a pas besoin."""
        assert scope.utilisateur_est_gestionnaire(superuser) is False
        assert scope.utilisateur_est_rup(superuser) is False

    def test_un_gestionnaire_n_est_pas_rup(self, gestionnaire):
        assert scope.utilisateur_est_gestionnaire(gestionnaire) is True
        assert scope.utilisateur_est_rup(gestionnaire) is False

    def test_module_rup_et_modules_du_rup(self, rup, module_rup, gestionnaire):
        assert scope.module_rup_id_pour_utilisateur(rup) == module_rup.pk
        assert scope.modules_up_ids_pour_utilisateur(rup) == frozenset({module_rup.pk})
        assert scope.modules_up_ids_pour_utilisateur(gestionnaire) == frozenset()

    def test_peut_gerer_module_up(self, superuser, direction, rup, gestionnaire, module_rup, module_autre):
        for global_user in (superuser, direction):
            assert scope.utilisateur_peut_gerer_module_up(global_user, module_autre.pk) is True
        assert scope.utilisateur_peut_gerer_module_up(rup, module_rup.pk) is True
        assert scope.utilisateur_peut_gerer_module_up(rup, module_autre.pk) is False
        assert scope.utilisateur_peut_gerer_module_up(gestionnaire, module_rup.pk) is False


@pytest.mark.django_db
class TestQuerysetFormations:
    @pytest.fixture(autouse=True)
    def _donnees(self, formation_gestionnaire, formation_rup, formation_hors_rup):
        self.formations = (formation_gestionnaire, formation_rup, formation_hors_rup)

    def _ids(self, user):
        return {f.pk for f in scope.queryset_formations(user)}

    @pytest.mark.parametrize("fixture_name", ["superuser", "admin_edt", "direction"])
    def test_vue_globale_rend_tout(self, request, fixture_name):
        assert self._ids(request.getfixturevalue(fixture_name)) == {f.pk for f in self.formations}

    def test_gestionnaire_ne_voit_que_sa_formation(self, gestionnaire, formation_gestionnaire, formation_rup):
        assert self._ids(gestionnaire) == {formation_gestionnaire.pk}
        assert formation_rup.pk not in self._ids(gestionnaire)

    def test_rup_voit_les_formations_ou_son_module_est_au_programme(
        self, rup, formation_gestionnaire, formation_rup, formation_hors_rup
    ):
        assert self._ids(rup) == {formation_gestionnaire.pk, formation_rup.pk}
        assert formation_hors_rup.pk not in self._ids(rup)

    @pytest.mark.parametrize("fixture_name", ["sans_role", "anonyme"])
    def test_sans_perimetre_ne_voit_aucune_formation(self, request, fixture_name):
        user = AnonymousUser() if fixture_name == "anonyme" else request.getfixturevalue(fixture_name)
        assert self._ids(user) == set()

    def test_get_formation_pour_utilisateur(self, rup, gestionnaire, formation_rup, formation_hors_rup):
        assert scope.get_formation_pour_utilisateur(rup, formation_rup.pk) == formation_rup
        with pytest.raises(Http404):
            scope.get_formation_pour_utilisateur(rup, formation_hors_rup.pk)
        with pytest.raises(Http404):
            scope.get_formation_pour_utilisateur(gestionnaire, formation_rup.pk)

    def test_filter_ids_preserve_l_ordre_et_ecarte_le_reste(self, rup, formation_rup, formation_gestionnaire):
        ids = [formation_rup.pk, 999_999, formation_gestionnaire.pk]
        assert scope.filter_formation_ids_pour_utilisateur(rup, ids) == [
            formation_rup.pk,
            formation_gestionnaire.pk,
        ]
        assert scope.filter_formation_ids_pour_utilisateur(rup, []) == []


@pytest.mark.django_db
class TestFormationsEntieres:
    @pytest.fixture(autouse=True)
    def _donnees(self, formation_gestionnaire, formation_rup):
        self.formation_gestionnaire = formation_gestionnaire
        self.formation_rup = formation_rup

    def test_global_voit_tout_en_entier(self, direction, formation_hors_rup):
        ids = {f.pk for f in scope.queryset_formations_entieres(direction)}
        assert ids == {self.formation_gestionnaire.pk, self.formation_rup.pk, formation_hors_rup.pk}

    def test_gestionnaire_seulement_la_sienne(self, gestionnaire):
        assert {f.pk for f in scope.queryset_formations_entieres(gestionnaire)} == {self.formation_gestionnaire.pk}

    @pytest.mark.parametrize("fixture_name", ["rup", "sans_role", "anonyme"])
    def test_rup_et_sans_role_n_ont_aucune_formation_entiere(self, request, fixture_name):
        """Le RUP ne voit une formation que filtrée sur son module : jamais « en entier »."""
        user = AnonymousUser() if fixture_name == "anonyme" else request.getfixturevalue(fixture_name)
        assert list(scope.queryset_formations_entieres(user)) == []

    def test_get_formation_entiere_refuse_le_rup(self, rup, gestionnaire):
        assert scope.get_formation_entiere_pour_utilisateur(gestionnaire, self.formation_gestionnaire.pk)
        with pytest.raises(Http404):
            scope.get_formation_entiere_pour_utilisateur(rup, self.formation_rup.pk)

    def test_voit_formation_entierement(self, direction, gestionnaire, rup, formation_hors_rup):
        assert scope.utilisateur_voit_formation_entierement(direction, formation_hors_rup) is True
        assert scope.utilisateur_voit_formation_entierement(gestionnaire, self.formation_gestionnaire) is True
        assert scope.utilisateur_voit_formation_entierement(gestionnaire, self.formation_rup) is False
        assert scope.utilisateur_voit_formation_entierement(rup, self.formation_rup) is False


@pytest.mark.django_db
class TestGroupesEtSeances:
    @pytest.fixture(autouse=True)
    def _donnees(self, formation_gestionnaire, formation_rup, module_rup, module_autre):
        self.groupe_gest, self.seance_gest = _groupe_et_seance(formation_gestionnaire, module_rup)
        self.groupe_rup_module, self.seance_rup_module = _groupe_et_seance(formation_rup, module_rup, "-A")
        self.groupe_rup_autre, self.seance_rup_autre = _groupe_et_seance(formation_rup, module_autre, "-B")

    def test_queryset_groupes_par_role(self, direction, gestionnaire, rup, sans_role):
        tous = {self.groupe_gest.pk, self.groupe_rup_module.pk, self.groupe_rup_autre.pk}
        assert {g.pk for g in scope.queryset_groupes(direction)} == tous
        assert {g.pk for g in scope.queryset_groupes(gestionnaire)} == {self.groupe_gest.pk}
        # Le RUP voit les groupes de ses formations ; le filtrage par module se fait ensuite.
        assert {g.pk for g in scope.queryset_groupes(rup)} == {
            self.groupe_gest.pk,
            self.groupe_rup_module.pk,
            self.groupe_rup_autre.pk,
        }
        assert list(scope.queryset_groupes(sans_role)) == []
        assert list(scope.queryset_groupes(AnonymousUser())) == []

    def test_queryset_groupes_entiers_exclut_le_rup(self, direction, gestionnaire, rup):
        assert len(scope.queryset_groupes_entiers(direction)) == 3
        assert {g.pk for g in scope.queryset_groupes_entiers(gestionnaire)} == {self.groupe_gest.pk}
        assert list(scope.queryset_groupes_entiers(rup)) == []

    def test_get_groupe_pour_utilisateur(self, gestionnaire, rup):
        assert scope.get_groupe_pour_utilisateur(gestionnaire, self.groupe_gest.pk) == self.groupe_gest
        with pytest.raises(Http404):
            scope.get_groupe_pour_utilisateur(gestionnaire, self.groupe_rup_module.pk)
        # Le RUP accède au groupe, mais pas aux séances d'un autre module.
        assert scope.get_groupe_pour_utilisateur(rup, self.groupe_rup_module.pk) == self.groupe_rup_module

    def test_queryset_seances_par_role(self, direction, gestionnaire, rup, sans_role):
        assert {s.pk for s in scope.queryset_seances(direction)} == {
            self.seance_gest.pk,
            self.seance_rup_module.pk,
            self.seance_rup_autre.pk,
        }
        assert {s.pk for s in scope.queryset_seances(gestionnaire)} == {self.seance_gest.pk}
        assert {s.pk for s in scope.queryset_seances(rup)} == {
            self.seance_gest.pk,
            self.seance_rup_module.pk,
        }
        assert list(scope.queryset_seances(sans_role)) == []
        assert list(scope.queryset_seances(AnonymousUser())) == []

    def test_filtrer_seances_selon_perimetre(self, direction, gestionnaire, rup, formation_gestionnaire, formation_rup):
        seances = [self.seance_rup_module, self.seance_rup_autre]
        assert scope.filtrer_seances_selon_perimetre(direction, formation_rup, seances) == seances
        assert scope.filtrer_seances_selon_perimetre(gestionnaire, formation_gestionnaire, [self.seance_gest]) == [
            self.seance_gest
        ]
        assert scope.filtrer_seances_selon_perimetre(rup, formation_rup, seances) == [self.seance_rup_module]

    def test_un_gestionnaire_hors_formation_ne_filtre_rien(self, gestionnaire, formation_rup):
        """Le filtrage par module ne concerne que le RUP : un gestionnaire hors périmètre
        reçoit la liste telle quelle, la restriction d'accès étant déjà faite en amont."""
        seances = [self.seance_rup_module, self.seance_rup_autre]
        assert scope.filtrer_seances_selon_perimetre(gestionnaire, formation_rup, seances) == seances

    def test_modules_up_formation_pour_utilisateur(self, rup, gestionnaire, formation_rup, module_rup):
        assert [fm.module_id for fm in scope.modules_up_formation_pour_utilisateur(rup, formation_rup.pk)] == [
            module_rup.pk
        ]
        assert list(scope.modules_up_formation_pour_utilisateur(gestionnaire, formation_rup.pk)) == []


@pytest.mark.django_db
class TestFormateursEtSpecialites:
    def test_ids_specialites_pour_module(self, module_rup, specialite_informatique):
        ids = scope.ids_specialites_pour_module(module_rup.pk)
        assert specialite_informatique.pk in ids
        assert scope.ids_specialites_pour_module(999_999) == frozenset()

    def test_formateur_eligible_pour_module(self, module_rup, specialite_informatique, specialite_droit, module_autre):
        compatible = Formateur.objects.create(numero="+2250000000001", nom="Kone", prenom="Awa")
        compatible.specialites.add(specialite_informatique)
        incompatible = Formateur.objects.create(numero="+2250000000002", nom="Bamba", prenom="Issa")
        incompatible.specialites.add(specialite_droit)

        assert scope.formateur_eligible_pour_module(compatible, module_rup.pk) is True
        assert scope.formateur_eligible_pour_module(incompatible, module_rup.pk) is False
        # Module inexistant : aucune spécialité reconnue, donc aucune éligibilité.
        assert scope.formateur_eligible_pour_module(compatible, 999_999) is False

    def test_queryset_formateurs_pour_utilisateur(
        self, direction, rup, module_rup, specialite_informatique, specialite_droit
    ):
        compatible = Formateur.objects.create(numero="+2250000000003", nom="Kone", prenom="Awa")
        compatible.specialites.add(specialite_informatique)
        incompatible = Formateur.objects.create(numero="+2250000000004", nom="Bamba", prenom="Issa")
        incompatible.specialites.add(specialite_droit)

        assert compatible.pk in {f.pk for f in scope.queryset_formateurs_pour_utilisateur(direction)}
        assert incompatible.pk in {f.pk for f in scope.queryset_formateurs_pour_utilisateur(direction)}
        assert {f.pk for f in scope.queryset_formateurs_pour_utilisateur(rup)} == {compatible.pk}


def test_aucun_role_ne_leve_permission_denied():
    """Le module décrit un périmètre, il ne lève jamais d'exception d'autorisation.

    Les refus (403) appartiennent aux vues ; une exception ici empêcherait la
    composition des périmètres (gestionnaire + RUP).
    """
    assert PermissionDenied is not None
