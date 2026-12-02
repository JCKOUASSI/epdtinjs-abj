"""Vecteurs synthétiques liés aux octets réellement émis par l'Outbox SYGET.

Ces tests n'appellent aucune instance INJS et n'attestent pas d'identités QR.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
from pathlib import Path
from uuid import UUID

import pytest

from apps.auditeurs.models import Auditeur
from apps.formations.models import Formation, Formateur, Inscription
from apps.groupes.models import Groupe, GroupeAuditeur
from apps.injs_lmd.models import (
    AuditeurProfilLMD,
    ExternalEntityMapping,
    FormateurProfilLMD,
    FormationProfilLMD,
    GroupeProfilLMD,
    SalleProfilINJS,
)
from apps.injs_lmd.services.sync_presences import (
    _empreinte_metier_seance,
    annuler_ou_supprimer_seance,
    depublier_seance,
    enregistrer_modification_seance,
    livrer_evenements_outbox_vers_presences_qr,
    notifier_etat_pointage_depuis_presences_qr,
    publier_seance,
    reprogrammer_seance_annulee,
    resoudre_auditeurs_attendus,
    synchroniser_snapshot_registre,
)
from apps.parametrage.models import Batiment, Salle, Site
from apps.referentiels.models import Module, Specialite, TypeFormation
from apps.seances.models import Seance

DOSSIER = Path(__file__).resolve().parents[2] / "docs/syget_injs_lmd/vecteurs_synthetiques"
SECRET_TEST = "CLE_PUBLIQUE_FICTIVE_A_NE_JAMAIS_UTILISER"
UUID_SEANCE = UUID("c9e3b0ae-2af1-4d40-8b3c-932580bb7b1b")


@pytest.fixture
def session_synthetique(db):
    typ = TypeFormation.objects.create(pk=900001, code="SYNTH-LMD", libelle="Formation fictive")
    formation = Formation.objects.create(
        pk=900001,
        type_formation=typ,
        intitule="Formation fictive d'interopérabilité",
        vague="VAGUE-TEST",
        date_debut=datetime.date(2035, 1, 1),
        date_fin=datetime.date(2035, 12, 31),
    )
    FormationProfilLMD.objects.create(formation=formation, est_cursus_lmd=True, injs_formation_id="810001")
    specialite = Specialite.objects.create(pk=900001, code="SYNTH-MOD", libelle="Matière fictive")
    module = Module.objects.create(pk=900001, titre="Matière fictive", specialite=specialite)
    enseignant = Formateur.objects.create(
        pk=900001, numero="SYNTH-ENS-1", nom="FICTIF", prenom="Enseignant", email="enseignant@example.invalid"
    )
    FormateurProfilLMD.objects.create(formateur=enseignant, injs_formateur_id="820001")
    site = Site.objects.create(pk=900001, nom="Campus fictif")
    batiment = Batiment.objects.create(pk=900001, site=site, nom="Bâtiment fictif")
    salle = Salle.objects.create(pk=900001, batiment=batiment, nom="Salle fictive")
    SalleProfilINJS.objects.create(
        salle=salle, latitude="0.000000", longitude="0.000000", rayon_geofence_m=100, injs_salle_id="830001"
    )
    g1 = Groupe.objects.create(pk=900001, formation=formation, nom="SYNTH-G1")
    g2 = Groupe.objects.create(pk=900002, formation=formation, nom="SYNTH-G2")
    GroupeProfilLMD.objects.create(groupe=g1, injs_groupe_id="840001")
    GroupeProfilLMD.objects.create(groupe=g2, injs_groupe_id="840002")
    a1 = Auditeur.objects.create(pk=900001, matricule="SYNTH-ETU-1", nom="FICTIF", prenom="Alpha")
    a2 = Auditeur.objects.create(pk=900002, matricule="SYNTH-ETU-2", nom="FICTIF", prenom="Bêta")
    AuditeurProfilLMD.objects.create(auditeur=a1, injs_participant_id="850001")
    AuditeurProfilLMD.objects.create(auditeur=a2, injs_participant_id="850002")
    GroupeAuditeur.objects.create(groupe=g1, auditeur=a1)
    GroupeAuditeur.objects.create(groupe=g2, auditeur=a2)
    seance = Seance.objects.create(
        pk=900001,
        groupe=g1,
        module=module,
        site_nom=site.nom,
        batiment_nom=batiment.nom,
        salle=salle,
        salle_nom=salle.nom,
        formateur_referentiel=enseignant,
        formateur_numero=enseignant.numero,
        formateur_nom=enseignant.nom,
        formateur_prenom=enseignant.prenom,
        formateur_email=enseignant.email,
        date=datetime.date(2035, 4, 12),
        heure_debut=datetime.time(8, 0),
        heure_fin=datetime.time(10, 0),
        duree_minutes=120,
    )
    registre = synchroniser_snapshot_registre(seance)
    registre.seance_uuid = UUID_SEANCE
    registre.save(update_fields=["seance_uuid"])
    registre.groupes_mutualises.add(g2)
    return seance, registre


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_vecteurs_sont_les_octets_et_signatures_emis_par_syget(session_synthetique, settings):
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    seance, registre = session_synthetique
    registre, _ = publier_seance(seance)
    avant = _empreinte_metier_seance(seance, registre)
    seance.heure_debut = datetime.time(9, 0)
    seance.heure_fin = datetime.time(11, 0)
    seance.save(update_fields=["heure_debut", "heure_fin"])
    enregistrer_modification_seance(seance, empreinte_avant=avant, maintenant=datetime.datetime(2034, 1, 1))
    notifier_etat_pointage_depuis_presences_qr(str(UUID_SEANCE), etat_pointage="CLOTUREE", nb_pointages=1)

    recus = []

    def capturer(_url, body, headers):
        recus.append((body, headers))
        return 202, ""

    bilan = livrer_evenements_outbox_vers_presences_qr(
        webhook_url="https://example.invalid/webhook", transport=capturer
    )
    assert bilan == {"processed": 3, "delivered": 3, "failed": 0, "skipped_no_url": 0}
    fichiers = ("publication.json", "modification.json", "cloture.json")
    manifeste = {"secret_test_public": SECRET_TEST, "evenements": []}
    for nom, (body, headers) in zip(fichiers, recus, strict=True):
        payload = json.loads(body)
        assert headers["X-Idempotency-Key"] == payload["idempotency_key"]
        assert headers["X-SYGET-Event-Type"] == payload["event_type"]
        assert (
            headers["X-SYGET-Signature"] == "sha256=" + hmac.new(SECRET_TEST.encode(), body, hashlib.sha256).hexdigest()
        )
        manifeste["evenements"].append({"fichier": nom, "sha256": hashlib.sha256(body).hexdigest(), "headers": headers})
    publication, modification, cloture = (json.loads(body) for body, _headers in recus)
    assert [item["version"] for item in (publication, modification, cloture)] == [1, 2, 3]
    assert [item["event_type"] for item in (publication, modification, cloture)] == [
        "SEANCE_PUBLIEE",
        "SEANCE_MODIFIEE",
        "SEANCE_CLOTUREE",
    ]
    assert publication["programmation"]["heure_debut"] == "08:00"
    assert modification["programmation"]["heure_debut"] == "09:00"
    assert cloture["etat_pointage"] == "CLOTUREE"
    assert publication["est_mutualisee"] and len(publication["groupes"]) == 2
    assert publication["attendus"]["effectif"] == len(publication["attendus"]["liste"]) == 2
    assert all(
        "event_uuid" not in item and "nb_pointages_signales" not in item
        for item in (publication, modification, cloture)
    )
    manifeste_octets = (json.dumps(manifeste, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    for nom, (body, _headers) in zip(fichiers, recus, strict=True):
        assert (DOSSIER / nom).read_bytes() == body
    assert (DOSSIER / "manifeste.json").read_bytes() == manifeste_octets


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_corps_outbox_900_attendus_depasse_limite_injs_rapportee(session_synthetique, settings):
    """Caractérisation hors réseau ; la limite rapportée n'est pas un contrat convenu."""
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    seance, _registre = session_synthetique
    indices = range(2, 900)  # les deux premiers étudiants fictifs existent déjà
    Auditeur.objects.bulk_create(
        [
            Auditeur(
                pk=900001 + i,
                matricule=f"SYNTH-ETU-{i + 1}",
                nom="FICTIF",
                prenom=("Alpha", "Bêta")[i % 2],
            )
            for i in indices
        ]
    )
    AuditeurProfilLMD.objects.bulk_create(
        [AuditeurProfilLMD(auditeur_id=900001 + i, injs_participant_id=str(850001 + i)) for i in indices]
    )
    GroupeAuditeur.objects.bulk_create(
        [GroupeAuditeur(groupe_id=900001 + i % 2, auditeur_id=900001 + i) for i in indices]
    )
    publier_seance(seance)
    transmissions = []

    def capturer(_url, body, headers):
        transmissions.append((body, headers))
        return 202, ""  # transport factice : aucun récepteur INJS n'est contacté

    bilan = livrer_evenements_outbox_vers_presences_qr(
        webhook_url="https://example.invalid/webhook", transport=capturer
    )
    assert bilan == {"processed": 1, "delivered": 1, "failed": 0, "skipped_no_url": 0}
    body, headers = transmissions[0]
    charge = json.loads(body)
    assert charge["event_type"] == "SEANCE_PUBLIEE"
    assert charge["est_mutualisee"] and len(charge["groupes"]) == 2
    assert charge["attendus"]["effectif"] == len(charge["attendus"]["liste"]) == 900
    assert len({a["syget_auditeur_id"] for a in charge["attendus"]["liste"]}) == 900
    assert len(body) == 267169 > 256 * 1024
    assert headers["X-SYGET-Signature"] == "sha256=" + hmac.new(SECRET_TEST.encode(), body, hashlib.sha256).hexdigest()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_vecteurs_depublication_annulation_et_reprogrammation_emis_par_syget(session_synthetique, settings):
    """Les variantes de cycle et leurs signatures viennent de l'Outbox réelle, sans réseau."""
    settings.PRESENCES_QR_WEBHOOK_SECRET = SECRET_TEST
    seance, _registre = session_synthetique
    maintenant = datetime.datetime(2034, 1, 1)
    publier_seance(seance)
    depublier_seance(seance, maintenant=maintenant)
    publier_seance(seance)  # republication de la même séance en version 3
    resultat, evenement_annulation = annuler_ou_supprimer_seance(
        seance, motif="Annulation fictive", maintenant=maintenant
    )
    assert resultat == "ANNULEE_PUBLIEE"
    registre_annule = evenement_annulation.registre

    seance_reprogramme = Seance.objects.create(
        pk=900002,
        groupe_id=900001,
        module_id=900001,
        site_nom="Campus fictif",
        batiment_nom="Bâtiment fictif",
        salle_id=900001,
        salle_nom="Salle fictive",
        formateur_referentiel_id=900001,
        formateur_numero="SYNTH-ENS-1",
        formateur_nom="FICTIF",
        formateur_prenom="Enseignant",
        formateur_email="enseignant@example.invalid",
        date=datetime.date(2035, 4, 13),
        heure_debut=datetime.time(8, 0),
        heure_fin=datetime.time(10, 0),
        duree_minutes=120,
    )
    nouveau_registre = synchroniser_snapshot_registre(seance_reprogramme)
    nouveau_registre.seance_uuid = UUID("6b08ff97-012e-4ae7-a15f-b108881da121")
    nouveau_registre.save(update_fields=["seance_uuid"])
    nouveau_registre.groupes_mutualises.add(Groupe.objects.get(pk=900002))
    reprogrammer_seance_annulee(registre_annule, seance_reprogramme)

    recus = []

    def capturer(_url, body, headers):
        recus.append((body, headers))
        return 202, ""

    bilan = livrer_evenements_outbox_vers_presences_qr(
        webhook_url="https://example.invalid/webhook", transport=capturer
    )
    assert bilan == {"processed": 5, "delivered": 5, "failed": 0, "skipped_no_url": 0}
    assert recus[0][0] == (DOSSIER / "publication.json").read_bytes()
    fichiers = ("depublication.json", "republication.json", "annulation.json", "reprogrammation.json")
    manifeste = {"secret_test_public": SECRET_TEST, "evenements": []}
    for nom, (body, headers) in zip(fichiers, recus[1:], strict=True):
        payload = json.loads(body)
        assert not body.endswith(b"\n")
        assert headers["X-Idempotency-Key"] == payload["idempotency_key"]
        assert headers["X-SYGET-Event-Type"] == payload["event_type"]
        assert (
            headers["X-SYGET-Signature"] == "sha256=" + hmac.new(SECRET_TEST.encode(), body, hashlib.sha256).hexdigest()
        )
        manifeste["evenements"].append({"fichier": nom, "sha256": hashlib.sha256(body).hexdigest(), "headers": headers})

    depubliee, republiee, annulee, reprogrammee = (json.loads(body) for body, _headers in recus[1:])
    assert [(x["event_type"], x["version"]) for x in (depubliee, republiee, annulee, reprogrammee)] == [
        ("SEANCE_DEPUBLIEE", 2),
        ("SEANCE_PUBLIEE", 3),
        ("SEANCE_ANNULEE", 4),
        ("SEANCE_REPROGRAMMEE", 1),
    ]
    assert depubliee["statut"] == "DEPUBLIEE"
    assert republiee["statut"] == "PUBLIEE"
    assert annulee["statut"] == "ANNULEE" and annulee["seance_syget_id"] is None
    assert annulee["annulation"]["annulee"] and annulee["annulation"]["motif"] == "Annulation fictive"
    assert annulee["enseignant"]["nom"] == "FICTIF Enseignant"
    assert annulee["enseignant"]["prenom"] == annulee["enseignant"]["email"] == ""
    assert annulee["salle"]["site_nom"] == annulee["salle"]["batiment_nom"] == ""
    assert reprogrammee["statut"] == "PUBLIEE"
    assert reprogrammee["seance_uuid"] != annulee["seance_uuid"]
    assert reprogrammee["annulation"]["seance_origine_uuid"] == annulee["seance_uuid"]
    assert reprogrammee["programmation"]["date"] == "2035-04-13"
    assert reprogrammee["est_mutualisee"] and len(reprogrammee["groupes"]) == 2
    manifeste_octets = (json.dumps(manifeste, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    for nom, (body, _headers) in zip(fichiers, recus[1:], strict=True):
        assert (DOSSIER / nom).read_bytes() == body
    assert (DOSSIER / "manifeste_cycle.json").read_bytes() == manifeste_octets


def test_histoires_alternatives_ne_sont_pas_un_seul_fil_de_versions():
    """Un type différent change la clé sans rendre deux versions identiques compatibles."""
    for premier, second in (("modification.json", "depublication.json"), ("cloture.json", "republication.json")):
        gauche = json.loads((DOSSIER / premier).read_bytes())
        droite = json.loads((DOSSIER / second).read_bytes())
        assert gauche["seance_uuid"] == droite["seance_uuid"] == str(UUID_SEANCE)
        assert gauche["version"] == droite["version"]
        assert gauche["event_type"] != droite["event_type"]
        assert gauche["idempotency_key"] != droite["idempotency_key"]


@pytest.mark.django_db
def test_caracterisation_attendus_unions_sans_filtre_dinscription(session_synthetique):
    """Comportement actuel, pas une garantie de droit à badger."""
    _seance, registre = session_synthetique
    AuditeurProfilLMD.objects.filter(auditeur_id=900001).update(statut_etudiant="ABANDON")
    GroupeAuditeur.objects.create(groupe_id=900002, auditeur_id=900001)
    assert not Inscription.objects.filter(auditeur_id=900001).exists()

    attendus = resoudre_auditeurs_attendus(registre)
    assert [a["syget_auditeur_id"] for a in attendus] == [900001, 900002]
    assert attendus[0]["statut_etudiant"] == "ABANDON"
    GroupeAuditeur.objects.filter(auditeur_id=900001).delete()
    assert [a["syget_auditeur_id"] for a in resoudre_auditeurs_attendus(registre)] == [900002]


@pytest.mark.django_db
def test_fallback_ignore_les_correspondances_dune_autre_source(session_synthetique):
    _seance, registre = session_synthetique
    AuditeurProfilLMD.objects.filter(auditeur_id=900001).update(injs_participant_id="", dossier_etudiant_uuid=None)
    ExternalEntityMapping.objects.create(
        entity_type=ExternalEntityMapping.EntityType.AUDITEUR,
        source_system=ExternalEntityMapping.SourceSystem.REFERENTIEL_OFFICIEL_INJS,
        syget_id=900001,
        external_id="reference-fictive-non-attestee",
        external_uuid=UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
    )
    attendu = resoudre_auditeurs_attendus(registre)[0]
    assert attendu["syget_auditeur_id"] == 900001
    assert attendu["injs_participant_id"] == ""
    assert attendu["dossier_etudiant_uuid"] is None


@pytest.mark.django_db
@pytest.mark.parametrize("source_autre_creee_en_premier", [True, False])
def test_fallback_utilise_la_source_injs_sans_dependre_de_lordre(session_synthetique, source_autre_creee_en_premier):
    _seance, registre = session_synthetique
    AuditeurProfilLMD.objects.filter(auditeur_id=900001).update(injs_participant_id="", dossier_etudiant_uuid=None)
    dossier = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    sources = [
        (ExternalEntityMapping.SourceSystem.INJS_LMD, "injs-fictif"),
        (ExternalEntityMapping.SourceSystem.PRESENCES_QR, "autre-fictif"),
    ]
    if source_autre_creee_en_premier:
        sources.reverse()
    for source, identifiant in sources:
        ExternalEntityMapping.objects.create(
            entity_type=ExternalEntityMapping.EntityType.AUDITEUR,
            source_system=source,
            syget_id=900001,
            external_id=identifiant,
            external_uuid=dossier if source == ExternalEntityMapping.SourceSystem.INJS_LMD else None,
        )
    attendu = resoudre_auditeurs_attendus(registre)[0]
    assert (attendu["injs_participant_id"], attendu["dossier_etudiant_uuid"]) == ("injs-fictif", str(dossier))


@pytest.mark.django_db
@pytest.mark.parametrize("conflit", ["participant", "dossier"])
def test_identifiants_contradictoires_sont_masques_sans_modifier_les_sources(session_synthetique, conflit):
    _seance, registre = session_synthetique
    dossier = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    autre_dossier = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    profil = AuditeurProfilLMD.objects.get(auditeur_id=900001)
    profil.dossier_etudiant_uuid = dossier
    profil.save(update_fields=["dossier_etudiant_uuid"])
    mapping = ExternalEntityMapping.objects.create(
        entity_type=ExternalEntityMapping.EntityType.AUDITEUR,
        source_system=ExternalEntityMapping.SourceSystem.INJS_LMD,
        syget_id=900001,
        external_id="autre-id" if conflit == "participant" else profil.injs_participant_id,
        external_uuid=autre_dossier if conflit == "dossier" else dossier,
    )
    attendu = resoudre_auditeurs_attendus(registre)[0]
    assert (attendu["injs_participant_id"], attendu["dossier_etudiant_uuid"]) == ("", None)
    profil.refresh_from_db()
    mapping.refresh_from_db()
    assert (profil.injs_participant_id, profil.dossier_etudiant_uuid) == ("850001", dossier)
    assert mapping.external_id == ("autre-id" if conflit == "participant" else "850001")
    assert mapping.external_uuid == (autre_dossier if conflit == "dossier" else dossier)


@pytest.mark.django_db
def test_identifiant_participant_duplique_dans_deux_profils_est_masque_pour_les_deux(session_synthetique):
    _seance, registre = session_synthetique
    AuditeurProfilLMD.objects.filter(auditeur_id=900002).update(injs_participant_id="850001")
    attendus = resoudre_auditeurs_attendus(registre)
    assert [(a["injs_participant_id"], a["dossier_etudiant_uuid"]) for a in attendus] == [("", None), ("", None)]
    assert AuditeurProfilLMD.objects.filter(injs_participant_id="850001").count() == 2


@pytest.mark.django_db
def test_identifiant_duplique_hors_du_groupe_est_egalement_masque(session_synthetique):
    _seance, registre = session_synthetique
    autre = Auditeur.objects.create(matricule="HORS-GROUPE", nom="HORS", prenom="Groupe")
    AuditeurProfilLMD.objects.create(auditeur=autre, injs_participant_id="850001")
    attendus = resoudre_auditeurs_attendus(registre)
    assert [a["injs_participant_id"] for a in attendus] == ["", "850002"]


@pytest.mark.django_db
@pytest.mark.parametrize("collision", ["id", "dossier"])
def test_collision_entre_profil_et_mapping_dune_autre_personne_est_masquee(session_synthetique, collision):
    _seance, registre = session_synthetique
    dossier = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    if collision == "dossier":
        AuditeurProfilLMD.objects.filter(auditeur_id=900001).update(dossier_etudiant_uuid=dossier)
    ExternalEntityMapping.objects.create(
        entity_type=ExternalEntityMapping.EntityType.AUDITEUR,
        source_system=ExternalEntityMapping.SourceSystem.INJS_LMD,
        syget_id=900002,
        external_id="850001" if collision == "id" else "850002",
        external_uuid=dossier if collision == "dossier" else None,
    )
    attendus = resoudre_auditeurs_attendus(registre)
    assert [(a["injs_participant_id"], a["dossier_etudiant_uuid"]) for a in attendus] == [("", None), ("", None)]


@pytest.mark.django_db
def test_collision_dans_une_source_differente_nest_pas_utilisee(session_synthetique):
    _seance, registre = session_synthetique
    ExternalEntityMapping.objects.create(
        entity_type=ExternalEntityMapping.EntityType.AUDITEUR,
        source_system=ExternalEntityMapping.SourceSystem.PRESENCES_QR,
        syget_id=900002,
        external_id="850001",
    )
    attendus = resoudre_auditeurs_attendus(registre)
    assert [a["injs_participant_id"] for a in attendus] == ["850001", "850002"]


@pytest.mark.django_db
def test_identifiants_concordants_sont_conserves(session_synthetique):
    _seance, registre = session_synthetique
    dossier = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    AuditeurProfilLMD.objects.filter(auditeur_id=900001).update(dossier_etudiant_uuid=dossier)
    ExternalEntityMapping.objects.create(
        entity_type=ExternalEntityMapping.EntityType.AUDITEUR,
        source_system=ExternalEntityMapping.SourceSystem.INJS_LMD,
        syget_id=900001,
        external_id="850001",
        external_uuid=dossier,
    )
    attendu = resoudre_auditeurs_attendus(registre)[0]
    assert (attendu["injs_participant_id"], attendu["dossier_etudiant_uuid"]) == ("850001", str(dossier))


@pytest.mark.django_db
def test_cloture_conserve_linstantane_historique_meme_si_les_mappings_changent(session_synthetique):
    from apps.injs_lmd.models import InstantaneAttendusSeance, SeancePublicationRegistry

    _seance, registre = session_synthetique
    historique = resoudre_auditeurs_attendus(registre)[:1]
    historique[0]["injs_participant_id"] = "valeur-historique"
    historique[0]["dossier_etudiant_uuid"] = None
    InstantaneAttendusSeance.objects.create(
        registre=registre, version_seance=1, motif="CLOTURE", effectif=1, attendus_json=historique
    )
    registre.statut = SeancePublicationRegistry.StatutPublication.CLOTUREE
    registre.save(update_fields=["statut"])
    assert resoudre_auditeurs_attendus(registre) == historique
