"""Réconciliation sans confusion grade/niveau ni réaffectation silencieuse d'identités."""

from __future__ import annotations

import uuid

import pytest

from apps.auditeurs.models import Auditeur
from apps.formations.models import Formateur
from apps.injs_lmd.models import (
    AuditeurProfilLMD,
    ExternalEntityMapping,
    FormateurProfilLMD,
    NiveauRef,
)
from apps.injs_lmd.services.injs_connector import INJSLMDConnectorClient, ReconciliationINJSError

pytestmark = pytest.mark.django_db


@pytest.fixture
def connector():
    return INJSLMDConnectorClient()


@pytest.fixture
def niveaux():
    return (
        NiveauRef.objects.create(code="L1", libelle="Licence 1"),
        NiveauRef.objects.create(code="L2", libelle="Licence 2"),
    )


def _mapping(personne, entity_type, external_id, code_metier, external_uuid=None):
    return ExternalEntityMapping.objects.create(
        entity_type=entity_type,
        source_system=ExternalEntityMapping.SourceSystem.INJS_LMD,
        syget_id=personne.pk,
        external_id=external_id,
        code_metier=code_metier,
        external_uuid=external_uuid,
    )


@pytest.mark.parametrize("grade_fourni", [None, "", "   "])
def test_import_partiel_preserve_grade_et_autres_donnees(connector, niveaux, grade_fourni):
    l1, l2 = niveaux
    dossier = uuid.uuid4()
    aud = Auditeur.objects.create(
        matricule="MAT-01",
        nom="KOFFI",
        prenom="Awa",
        genre="F",
        grade="A3",
        categorie="Catégorie historique",
        email="existant@example.com",
        telephone_1="01234567",
    )
    profil = AuditeurProfilLMD.objects.create(
        auditeur=aud,
        niveau=l1,
        statut_etudiant="ADMIS",
        sport_specialite="Judo",
        injs_participant_id="501",
        dossier_etudiant_uuid=dossier,
    )
    mapping = _mapping(aud, "AUDITEUR", "501", aud.matricule, dossier)
    ligne = {
        "matricule": "  mat-01  ",
        "niveau_code": "L2",
        "grade": grade_fourni,
        "nom": "",
        "prenom": None,
        "email": " ",
        "telephone": None,
        "statut_etudiant": "",
        "sport_specialite": "",
        "dossier_uuid": "",
    }
    assert connector.reconcilier_etudiants([ligne]) == {"created": 0, "updated": 1}
    assert connector.reconcilier_etudiants([ligne]) == {"created": 0, "updated": 1}
    aud.refresh_from_db()
    profil.refresh_from_db()
    mapping.refresh_from_db()
    assert (aud.grade, aud.nom, aud.prenom, aud.genre) == ("A3", "KOFFI", "Awa", "F")
    assert (aud.categorie, aud.email, aud.telephone_1) == (
        "Catégorie historique",
        "existant@example.com",
        "01234567",
    )
    assert (profil.niveau, profil.statut_etudiant, profil.sport_specialite) == (l2, "ADMIS", "Judo")
    assert profil.dossier_etudiant_uuid == mapping.external_uuid == dossier
    assert profil.injs_participant_id == mapping.external_id == "501"
    assert ExternalEntityMapping.objects.count() == 1


def test_niveau_separe_du_grade_pour_nouveaux_et_historiques(connector, niveaux):
    historique = Auditeur.objects.create(matricule="HIST", nom="HIST", prenom="A", grade="L1")
    assert connector.reconcilier_etudiants(
        [
            {"id": 1, "matricule": "NOUVEAU", "niveau_code": "L1"},
            {"id": 2, "matricule": "AVEC-GRADE", "niveau_code": "L2", "grade": "A4"},
            {"id": 3, "matricule": "HIST", "niveau_code": "L2"},
        ]
    ) == {"created": 2, "updated": 1}
    nouveau = Auditeur.objects.get(matricule="NOUVEAU")
    avec_grade = Auditeur.objects.get(matricule="AVEC-GRADE")
    historique.refresh_from_db()
    assert (nouveau.grade, nouveau.profil_lmd.niveau.code) == ("", "L1")
    assert (avec_grade.grade, avec_grade.profil_lmd.niveau.code) == ("A4", "L2")
    # Aucune correction automatique de données historiques, même si leur grade semble être un niveau.
    assert (historique.grade, historique.profil_lmd.niveau.code) == ("L1", "L2")
    connector.reconcilier_etudiants([{"matricule": "AVEC-GRADE", "grade": "A3"}])
    avec_grade.refresh_from_db()
    assert (avec_grade.grade, avec_grade.profil_lmd.niveau.code) == ("A3", "L2")


def test_import_partiel_enseignant_preserve_profil_et_referentiel(connector):
    ens = Formateur.objects.create(
        numero="ENS-1", nom="YAO", prenom="Aminata", email="ancien@example.com", telephone="0101", organisation="École"
    )
    profil = FormateurProfilLMD.objects.create(
        formateur=ens, injs_formateur_id="99", grade_enseignant="Professeur", email="profil@example.com"
    )
    mapping = _mapping(ens, "FORMATEUR", "99", ens.numero)
    connector.reconcilier_enseignants(
        [{"numero": "ens-1", "grade": "", "nom": "", "prenom": None, "email": "", "organisation": " "}]
    )
    ens.refresh_from_db()
    profil.refresh_from_db()
    mapping.refresh_from_db()
    assert (ens.nom, ens.prenom, ens.email, ens.telephone, ens.organisation) == (
        "YAO",
        "Aminata",
        "ancien@example.com",
        "0101",
        "École",
    )
    assert (profil.grade_enseignant, profil.email, profil.injs_formateur_id) == (
        "Professeur",
        "profil@example.com",
        "99",
    )
    assert mapping.external_id == "99"
    connector.reconcilier_enseignants(
        [{"numero": "ENS-1", "grade": "Maître-assistant", "email": "nouveau@example.com"}]
    )
    ens.refresh_from_db()
    profil.refresh_from_db()
    assert ens.email == profil.email == "nouveau@example.com"
    assert profil.grade_enseignant == "Maître-assistant"


@pytest.mark.parametrize(
    ("methode", "champ", "modele"),
    [
        ("reconcilier_etudiants", "matricule", Auditeur),
        ("reconcilier_enseignants", "numerobadge", Formateur),
    ],
)
def test_limite_identifiant_30_et_rollback_lot(connector, methode, champ, modele):
    reconcilier = getattr(connector, methode)
    count_avant = modele.objects.count()
    cle_modele = "matricule" if modele is Auditeur else "numero"
    identifiant_max = "a" * 30
    assert reconcilier([{champ: identifiant_max, "id": "x" * 64, "nom": "Original"}]) == {
        "created": 1,
        "updated": 0,
    }
    personne = modele.objects.get(**{cle_modele: identifiant_max.upper()})
    avant = list(ExternalEntityMapping.objects.values("syget_id", "external_id", "code_metier"))
    with pytest.raises(ReconciliationINJSError, match="n° 2.*30 caractères.*31 reçus"):
        reconcilier(
            [
                {champ: identifiant_max, "id": "x" * 64, "nom": "Changement à annuler"},
                {champ: "b" * 31, "id": "autre", "nom": "Jamais créé"},
            ]
        )
    personne.refresh_from_db()
    assert personne.nom == "ORIGINAL"
    assert modele.objects.count() == count_avant + 1
    assert list(ExternalEntityMapping.objects.values("syget_id", "external_id", "code_metier")) == avant

    # La limite s'applique après normalisation : ß devient SS en majuscules.
    with pytest.raises(ReconciliationINJSError, match="30 caractères"):
        reconcilier([{champ: "a" * 29 + "ß"}])
    assert modele.objects.count() == count_avant + 1


@pytest.mark.parametrize(
    ("methode", "champ", "modele"),
    [
        ("reconcilier_etudiants", "matricule", Auditeur),
        ("reconcilier_enseignants", "numero", Formateur),
    ],
)
def test_identifiant_externe_trop_long_est_refuse_sans_troncature(connector, methode, champ, modele):
    count_avant = modele.objects.count()
    identifiant_secret = "z" * 65
    with pytest.raises(ReconciliationINJSError, match="identifiant externe dépasse 64 caractères") as exc:
        getattr(connector, methode)([{champ: "MAT-1", "id": identifiant_secret}])
    assert identifiant_secret not in str(exc.value)
    assert modele.objects.count() == count_avant
    assert ExternalEntityMapping.objects.count() == 0


@pytest.mark.parametrize(
    ("methode", "champ", "modele", "type_entite"),
    [
        ("reconcilier_etudiants", "matricule", Auditeur, "AUDITEUR"),
        ("reconcilier_enseignants", "numero", Formateur, "FORMATEUR"),
    ],
)
def test_conflits_identites_dans_les_deux_sens_ne_reaffectent_rien(connector, methode, champ, modele, type_entite):
    reconcilier = getattr(connector, methode)
    count_avant = modele.objects.count()
    reconcilier([{champ: "ID-1", "id": "EXT-1", "nom": "Premier"}])
    reconcilier([{champ: "ID-2", "id": "EXT-2", "nom": "Second"}])
    modele_champ = "matricule" if modele is Auditeur else "numero"
    premier = modele.objects.get(**{modele_champ: "ID-1"})
    second = modele.objects.get(**{modele_champ: "ID-2"})
    avant = list(
        ExternalEntityMapping.objects.filter(entity_type=type_entite)
        .order_by("syget_id")
        .values_list("syget_id", "external_id", "code_metier")
    )
    for ligne in (
        {champ: "ID-2", "id": "EXT-1", "nom": "Ne doit pas écraser"},
        {champ: "ID-NOUVEAU", "id": "EXT-1", "nom": "Ne doit pas être créé"},
        {champ: "ID-1", "id": "EXT-3", "nom": "Ne doit pas écraser"},
    ):
        with pytest.raises(ReconciliationINJSError, match="arbitrage requis"):
            reconcilier([ligne])
    premier.refresh_from_db()
    second.refresh_from_db()
    assert (premier.nom, second.nom, modele.objects.count()) == ("PREMIER", "SECOND", count_avant + 2)
    assert (
        list(
            ExternalEntityMapping.objects.filter(entity_type=type_entite)
            .order_by("syget_id")
            .values_list("syget_id", "external_id", "code_metier")
        )
        == avant
    )


def test_conflit_profil_sans_mapping_et_ids_de_substitution(connector):
    ancien = Auditeur.objects.create(matricule="ANCIEN", nom="KONE", prenom="A")
    AuditeurProfilLMD.objects.create(auditeur=ancien, injs_participant_id="42")
    with pytest.raises(ReconciliationINJSError, match="autre profil"):
        connector.reconcilier_etudiants([{"matricule": "NOUVEAU", "id": 42}])
    assert Auditeur.objects.count() == 1
    assert ExternalEntityMapping.objects.count() == 0

    connector.reconcilier_etudiants([{"matricule": "SUBSTITUT"}])
    sub = Auditeur.objects.get(matricule="SUBSTITUT")
    assert sub.profil_lmd.injs_participant_id == "SUBSTITUT"
    # On n'invente pas une migration du mapping de substitution vers un autre identifiant.
    with pytest.raises(ReconciliationINJSError, match="autre identifiant externe"):
        connector.reconcilier_etudiants([{"matricule": "SUBSTITUT", "id": 52}])
    assert sub.profil_lmd.injs_participant_id == "SUBSTITUT"


def test_id_externe_zero_est_conserve(connector):
    connector.reconcilier_etudiants([{"matricule": "ZERO", "participant_id": 0}])
    assert Auditeur.objects.get(matricule="ZERO").profil_lmd.injs_participant_id == "0"
    assert ExternalEntityMapping.objects.get(entity_type="AUDITEUR").external_id == "0"


def test_alias_externes_concordants_acceptes_apres_normalisation(connector):
    connector.reconcilier_etudiants([{"matricule": "DEUX-ALIAS", "id": 42, "participant_id": " 42 "}])
    auditeur = Auditeur.objects.get(matricule="DEUX-ALIAS")
    assert auditeur.profil_lmd.injs_participant_id == "42"
    assert ExternalEntityMapping.objects.get(syget_id=auditeur.pk).external_id == "42"


@pytest.mark.parametrize("autre", ["43", True, [42]])
def test_alias_externes_contradictoires_ou_invalides_annulent_tout_le_lot(connector, autre):
    with pytest.raises(ReconciliationINJSError) as erreur:
        connector.reconcilier_etudiants(
            [{"matricule": "PREMIER", "id": 1}, {"matricule": "SECOND", "id": 42, "participant_id": autre}]
        )
    assert "n° 2" in str(erreur.value)
    assert not Auditeur.objects.filter(matricule__in=["PREMIER", "SECOND"]).exists()
    assert not ExternalEntityMapping.objects.filter(entity_type="AUDITEUR").exists()
    assert not AuditeurProfilLMD.objects.filter(auditeur__matricule__in=["PREMIER", "SECOND"]).exists()


def test_dossier_uuid_invalide_modifie_ou_deja_attribue_est_refuse(connector):
    dossier = uuid.uuid4()
    connector.reconcilier_etudiants([{"matricule": "A", "id": "1", "dossier_uuid": str(dossier)}])
    a = Auditeur.objects.get(matricule="A")
    for ligne in (
        {"matricule": "A", "id": "1", "dossier_uuid": "non-uuid", "nom": "Modifié"},
        {"matricule": "A", "id": "1", "dossier_uuid": str(uuid.uuid4()), "nom": "Modifié"},
        {"matricule": "B", "id": "2", "dossier_uuid": str(dossier), "nom": "Créé"},
    ):
        with pytest.raises(ReconciliationINJSError):
            connector.reconcilier_etudiants([ligne])
    a.refresh_from_db()
    assert a.nom == "INCONNU"
    assert a.profil_lmd.dossier_etudiant_uuid == dossier
    assert Auditeur.objects.count() == 1
    assert ExternalEntityMapping.objects.get().external_uuid == dossier


def test_casse_historique_reutilisee_et_ambiguite_refusee(connector):
    aud = Auditeur.objects.create(matricule="mat-a", nom="KONE", prenom="A")
    connector.reconcilier_etudiants([{"matricule": "Mat-A", "nom": "Konan"}])
    aud.refresh_from_db()
    assert (aud.matricule, aud.nom, Auditeur.objects.count()) == ("mat-a", "KONAN", 1)
    assert ExternalEntityMapping.objects.get().code_metier == "mat-a"
    Auditeur.objects.create(matricule="MAT-A", nom="AUTRE", prenom="B")
    with pytest.raises(ReconciliationINJSError, match="plusieurs personnes"):
        connector.reconcilier_etudiants([{"matricule": "mat-a", "nom": "Indésirable"}])
    aud.refresh_from_db()
    assert aud.nom == "KONAN"


@pytest.mark.parametrize(
    ("methode", "ligne", "message"),
    [
        ("reconcilier_etudiants", {"matricule": ""}, "obligatoire"),
        ("reconcilier_etudiants", {"matricule": 123}, "doit être du texte"),
        ("reconcilier_enseignants", {"numero": "A", "numerobadge": "B"}, "contradictoires"),
        ("reconcilier_etudiants", {"matricule": "A", "niveau_code": "L99"}, "référentiel"),
        ("reconcilier_etudiants", {"matricule": "A", "statut_etudiant": "INCONNU"}, "contrat source"),
        ("reconcilier_etudiants", {"matricule": "A", "grade": "G" * 21}, "grade dépasse 20"),
        ("reconcilier_enseignants", {"numero": "A", "organisation": "O" * 151}, "organisation dépasse 150"),
    ],
)
def test_lignes_invalides_refusees_explicites(connector, methode, ligne, message):
    avant = (Auditeur.objects.count(), Formateur.objects.count(), ExternalEntityMapping.objects.count())
    with pytest.raises(ReconciliationINJSError, match=message):
        getattr(connector, methode)([ligne])
    assert (Auditeur.objects.count(), Formateur.objects.count(), ExternalEntityMapping.objects.count()) == avant


@pytest.mark.parametrize(
    ("methode", "champ", "modele", "profil"),
    [
        ("reconcilier_etudiants", "matricule", Auditeur, AuditeurProfilLMD),
        ("reconcilier_enseignants", "numero", Formateur, FormateurProfilLMD),
    ],
)
def test_conflit_en_fin_de_lot_annule_creations_et_profils(connector, methode, champ, modele, profil):
    avant = (modele.objects.count(), profil.objects.count(), ExternalEntityMapping.objects.count())
    with pytest.raises(ReconciliationINJSError, match="n° 2.*autre personne"):
        getattr(connector, methode)([{champ: "LIGNE-1", "id": "MEME-ID"}, {champ: "LIGNE-2", "id": "MEME-ID"}])
    assert (modele.objects.count(), profil.objects.count(), ExternalEntityMapping.objects.count()) == avant


def test_reference_inconnue_nefface_pas_le_niveau_existant(connector, niveaux):
    connector.reconcilier_etudiants([{"matricule": "A", "id": 1, "niveau_code": "L1", "grade": "A3"}])
    with pytest.raises(ReconciliationINJSError, match="niveau_code est inconnu"):
        connector.reconcilier_etudiants([{"matricule": "A", "niveau_code": "L99", "grade": "A4"}])
    aud = Auditeur.objects.get(matricule="A")
    assert (aud.grade, aud.profil_lmd.niveau.code) == ("A3", "L1")
