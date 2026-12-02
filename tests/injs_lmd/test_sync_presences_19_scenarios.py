"""
Suite complète automatisée des 19 scénarios obligatoires (S01 à S19) de synchronisation
SYGET-INJS LMD ↔ Présences QR (Sections 12.11 & 27 du Prompt Maître — Mission 17).
"""

from __future__ import annotations

import datetime
import json

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.auditeurs.models import Auditeur
from apps.formations.models import Formation, FormationModule, Formateur
from apps.groupes.models import ConfigGroupe, Groupe, GroupeAuditeur, JourCours
from apps.injs_lmd.models import (
    GroupeProfilLMD,
    SalleProfilINJS,
    SyncOutboxEvent,
    TypeGroupeLMDChoices,
    TypeLieuINJSChoices,
)
from apps.injs_lmd.services.importer import importer_referentiel_officiel_injs
from apps.injs_lmd.services.sync_presences import (
    SeanceVerrouilleeError,
    _empreinte_metier_seance,
    annuler_ou_supprimer_seance,
    depublier_seance,
    enregistrer_modification_seance,
    livrer_evenements_outbox_vers_presences_qr,
    notifier_etat_pointage_depuis_presences_qr,
    preparer_regeneration_groupe,
    publier_seance,
    reconcilier_registres_apres_regeneration,
    reprogrammer_seance_annulee,
    resoudre_auditeurs_attendus,
    synchroniser_snapshot_registre,
)
from apps.parametrage.models import Batiment, Salle, Site
from apps.referentiels.models import Module, Specialite, TypeFormation
from apps.seances.models import Seance
from apps.seances.repositories import SeanceRepository
from apps.seances.services import PlanningService

User = get_user_model()


@pytest.fixture
def env_sync(db):
    importer_referentiel_officiel_injs(annee_code="2026-2027")
    admin = User.objects.create_superuser("sync_admin", "sync@injs.ci", "Pass1234!")
    site = Site.objects.create(nom="Campus INJS Marcory", actif=True)
    bat = Batiment.objects.create(site=site, nom="Bâtiment Central", actif=True)
    salle1 = Salle.objects.create(batiment=bat, nom="Salle B201", capacite_max=50, actif=True)
    salle2 = Salle.objects.create(batiment=bat, nom="Gymnase Olympique", capacite_max=80, actif=True)
    SalleProfilINJS.objects.create(
        salle=salle1,
        type_lieu=TypeLieuINJSChoices.COURS,
        latitude="5.302140",
        longitude="-3.982410",
        rayon_geofence_m=120,
    )
    SalleProfilINJS.objects.create(
        salle=salle2,
        type_lieu=TypeLieuINJSChoices.SPORT,
        latitude="5.303000",
        longitude="-3.981500",
        rayon_geofence_m=200,
    )

    spec = Specialite.objects.create(code="SPEC-SYNC", libelle="Physiologie de l'effort")
    mod = Module.objects.create(titre="Physiologie musculaire", actif=True, specialite=spec)
    ens1 = Formateur.objects.create(numero="ENS-001", nom="KOFFI", prenom="Serge", email="s.koffi@injs.ci")
    ens2 = Formateur.objects.create(numero="ENS-002", nom="DIALLO", prenom="Fatou", email="f.diallo@injs.ci")
    ens1.specialites.add(spec)
    ens2.specialites.add(spec)

    tf = TypeFormation.objects.create(code="LMD-STAPS", libelle="Licence STAPS")
    formation = Formation.objects.create(
        type_formation=tf,
        intitule="Licence 1 EM 2026-2027",
        vague="VAG-2026-01",
        date_debut=datetime.date(2027, 1, 4),
        date_fin=datetime.date(2027, 1, 29),
    )
    FormationModule.objects.create(
        formation=formation,
        module=mod,
        date_debut=datetime.date(2027, 1, 4),
        date_fin=datetime.date(2027, 1, 29),
        volume_horaire=8,
        site_nom=site.nom,
    )

    g1 = Groupe.objects.create(formation=formation, nom="L1-EM-G1")
    g2 = Groupe.objects.create(formation=formation, nom="L1-EM-G2")
    td1 = Groupe.objects.create(formation=formation, nom="L1-EM-G1-TD1")
    td2 = Groupe.objects.create(formation=formation, nom="L1-EM-G1-TD2")
    GroupeProfilLMD.objects.create(groupe=td1, type_groupe=TypeGroupeLMDChoices.TD, groupe_parent=g1)
    GroupeProfilLMD.objects.create(groupe=td2, type_groupe=TypeGroupeLMDChoices.TD, groupe_parent=g1)

    for grp in (g1, g2, td1, td2):
        ConfigGroupe.objects.create(
            groupe=grp,
            matin_actif=True,
            matin_heure_debut=datetime.time(8, 0),
            matin_heure_fin=datetime.time(12, 0),
            soir_actif=False,
        )
        for j in range(5):
            JourCours.objects.create(groupe=grp, jour=j)

    a1 = Auditeur.objects.create(matricule="ETU-001", nom="AKA", prenom="Brice")
    a2 = Auditeur.objects.create(matricule="ETU-002", nom="BAMBA", prenom="Salimata")
    a3 = Auditeur.objects.create(matricule="ETU-003", nom="COULIBALY", prenom="Idriss")
    GroupeAuditeur.objects.create(groupe=g1, auditeur=a1)
    GroupeAuditeur.objects.create(groupe=g1, auditeur=a2)
    GroupeAuditeur.objects.create(groupe=g2, auditeur=a3)
    GroupeAuditeur.objects.create(groupe=td1, auditeur=a1)
    GroupeAuditeur.objects.create(groupe=td2, auditeur=a2)

    seance = Seance.objects.create(
        groupe=g1,
        module=mod,
        site_nom=site.nom,
        batiment_nom=bat.nom,
        salle_nom=salle1.nom,
        salle=salle1,
        formateur_referentiel=ens1,
        formateur_numero=ens1.numero,
        formateur_nom=ens1.nom,
        formateur_prenom=ens1.prenom,
        formateur_email=ens1.email,
        date=datetime.date(2027, 1, 12),
        heure_debut=datetime.time(8, 0),
        heure_fin=datetime.time(10, 0),
        duree_minutes=120,
    )
    return {
        "admin": admin,
        "formation": formation,
        "mod": mod,
        "salle1": salle1,
        "salle2": salle2,
        "ens1": ens1,
        "ens2": ens2,
        "g1": g1,
        "g2": g2,
        "td1": td1,
        "td2": td2,
        "a1": a1,
        "a2": a2,
        "a3": a3,
        "seance": seance,
    }


@pytest.mark.django_db
class Test19ScenariosSynchronisationPresencesQR:
    def test_s01_s02_brouillon_invisible_puis_publication_initiale(self, env_sync, client, settings):
        settings.SYGET_INTEROP_API_TOKEN = "token-secret-test"
        s = env_sync["seance"]
        reg = synchroniser_snapshot_registre(s)

        # S01a : tant que BROUILLON -> 0 événement Outbox et invisible sur /api/interop/seances/
        assert reg.statut == "BROUILLON"
        assert SyncOutboxEvent.objects.count() == 0
        r_list_draft = client.get("/api/interop/seances/", HTTP_AUTHORIZATION="Bearer token-secret-test")
        assert r_list_draft.status_code == 200
        assert r_list_draft.json()["count"] == 0

        # S01b & S02 : Publication -> SEANCE_PUBLIEE v1 + payload contractuel complet
        reg, evt = publier_seance(s, actor=env_sync["admin"])
        assert reg.statut == "PUBLIEE"
        assert reg.version == 1
        assert evt.event_type == "SEANCE_PUBLIEE"
        assert evt.payload["seance_uuid"] == str(reg.seance_uuid)
        assert evt.payload["enseignant"]["numero_badge"] == "ENS-001"
        assert evt.payload["salle"]["geolocalisation"]["rayon_tolerance_m"] == 120
        assert evt.payload["attendus"]["effectif"] == 2

        r_detail = client.get(
            f"/api/interop/seances/{reg.seance_uuid}/",
            HTTP_AUTHORIZATION="Bearer token-secret-test",
        )
        assert r_detail.status_code == 200
        assert r_detail.json()["seance_uuid"] == str(reg.seance_uuid)

    def test_s03_s04_s05_s06_modifications_horaire_enseignant_groupe_salle(self, env_sync):
        s = env_sync["seance"]
        reg, _ = publier_seance(s)
        uuid_initial = reg.seance_uuid

        # S03 : Modification d'horaire
        avant = _empreinte_metier_seance(s, reg)
        s.heure_debut = datetime.time(9, 0)
        s.heure_fin = datetime.time(11, 0)
        s.save()
        evt3 = enregistrer_modification_seance(s, empreinte_avant=avant)
        reg.refresh_from_db()
        assert reg.seance_uuid == uuid_initial
        assert reg.version == 2
        assert reg.statut == "MODIFIEE"
        assert evt3.event_type == "SEANCE_MODIFIEE"
        assert evt3.payload["programmation"]["heure_debut"] == "09:00"

        # S04 : Changement d'enseignant
        avant = _empreinte_metier_seance(s, reg)
        ens2 = env_sync["ens2"]
        s.formateur_referentiel = ens2
        s.formateur_numero = ens2.numero
        s.formateur_nom = ens2.nom
        s.formateur_prenom = ens2.prenom
        s.save()
        evt4 = enregistrer_modification_seance(s, empreinte_avant=avant)
        reg.refresh_from_db()
        assert reg.seance_uuid == uuid_initial
        assert reg.version == 3
        assert evt4.payload["enseignant"]["numero_badge"] == "ENS-002"

        # S05 : Changement de groupe affecté (g1 -> g2)
        avant = _empreinte_metier_seance(s, reg)
        s.groupe = env_sync["g2"]
        s.save()
        evt5 = enregistrer_modification_seance(s, empreinte_avant=avant)
        reg.refresh_from_db()
        assert reg.seance_uuid == uuid_initial
        assert reg.version == 4
        assert evt5.payload["attendus"]["effectif"] == 1
        assert evt5.payload["attendus"]["liste"][0]["matricule"] == "ETU-003"

        # S06 : Changement de salle (salle1 -> salle2 Gymnase)
        avant = _empreinte_metier_seance(s, reg)
        salle2 = env_sync["salle2"]
        s.salle = salle2
        s.salle_nom = salle2.nom
        s.save()
        evt6 = enregistrer_modification_seance(s, empreinte_avant=avant)
        reg.refresh_from_db()
        assert reg.seance_uuid == uuid_initial
        assert reg.version == 5
        assert evt6.payload["salle"]["salle_nom"] == "Gymnase Olympique"
        assert evt6.payload["salle"]["type_lieu"] == "SPORT"
        assert evt6.payload["salle"]["geolocalisation"]["rayon_tolerance_m"] == 200

    def test_s07_s08_s09_depublication_republication_annulation_et_reprogrammation(self, env_sync):
        s = env_sync["seance"]
        reg, _ = publier_seance(s)
        orig_uuid = reg.seance_uuid

        # S08 : Dépublication d'une séance publiée non pointée
        evt_depub = depublier_seance(reg)
        reg.refresh_from_db()
        assert reg.statut == "DEPUBLIEE"
        assert evt_depub.event_type == "SEANCE_DEPUBLIEE"

        # S09a : Nouvelle publication après dépublication -> conserve l'UUID et incrémente version
        reg_repub, evt_repub = publier_seance(s)
        assert reg_repub.seance_uuid == orig_uuid
        assert reg_repub.statut == "PUBLIEE"
        assert reg_repub.version == 3
        assert evt_repub.event_type == "SEANCE_PUBLIEE"

        # S07 : Annulation motivée d'une séance publiée non pointée
        mode, evt_annul = annuler_ou_supprimer_seance(s, motif="Pluie diluvienne sur terrain extérieur")
        assert mode == "ANNULEE_PUBLIEE"
        reg.refresh_from_db()
        assert reg.statut == "ANNULEE"
        assert reg.motif_annulation == "Pluie diluvienne sur terrain extérieur"
        assert evt_annul.event_type == "SEANCE_ANNULEE"
        assert evt_annul.payload["annulation"]["annulee"] is True

        # S09b : Reprogrammation chaînée à la séance annulée -> SEANCE_REPROGRAMMEE
        nouvelle = Seance.objects.create(
            groupe=env_sync["g1"],
            module=env_sync["mod"],
            salle=env_sync["salle1"],
            salle_nom=env_sync["salle1"].nom,
            formateur_referentiel=env_sync["ens1"],
            formateur_numero=env_sync["ens1"].numero,
            formateur_nom=env_sync["ens1"].nom,
            date=datetime.date(2027, 1, 19),
            heure_debut=datetime.time(14, 0),
            heure_fin=datetime.time(16, 0),
            duree_minutes=120,
        )
        reg_new, evt_reprog = reprogrammer_seance_annulee(reg, nouvelle)
        assert reg_new.seance_uuid != orig_uuid
        assert reg_new.seance_origine_id == reg.pk
        assert evt_reprog.event_type == "SEANCE_REPROGRAMMEE"
        assert evt_reprog.payload["annulation"]["seance_origine_uuid"] == str(orig_uuid)

    @pytest.mark.django_db(transaction=True, serialized_rollback=True)
    def test_s10_s11_s12_idempotence_panne_presences_qr_et_reprise_auto(self, env_sync, settings):
        settings.PRESENCES_QR_WEBHOOK_SECRET = "secret-de-test-dedie-au-webhook"
        s = env_sync["seance"]
        reg, evt1 = publier_seance(s)
        # S10 : Republication répétée sans changement -> aucun doublon d'événement
        _, evt2 = publier_seance(s)
        _, evt3 = publier_seance(s)
        assert evt1.pk == evt2.pk == evt3.pk
        assert SyncOutboxEvent.objects.filter(registre=reg).count() == 1

        # S11 : Panne réseau de Présences QR -> SYGET ne plante pas, événement marqué FAILED avec erreur
        def transport_en_panne(url, payload, headers):
            raise ConnectionError("Service Présences QR temporairement injoignable")

        stats_fail = livrer_evenements_outbox_vers_presences_qr(
            webhook_url="https://presences.injs.ci/webhook",
            transport=transport_en_panne,
        )
        assert stats_fail["failed"] == 1
        evt1.refresh_from_db()
        assert evt1.statut_livraison == "FAILED"
        assert evt1.tentatives == 1
        assert "ConnectionError" in evt1.derniere_erreur

        # S12 : Retour du service -> reprise et livraison idempotente
        recus: list[tuple[str, bytes]] = []

        def transport_ok(url, body, headers):
            recus.append((headers["X-Idempotency-Key"], body))
            return 200, '{"status":"ok"}'

        stats_ok = livrer_evenements_outbox_vers_presences_qr(
            webhook_url="https://presences.injs.ci/webhook",
            transport=transport_ok,
        )
        assert stats_ok["delivered"] == 1
        assert len(recus) == 1
        evt1.refresh_from_db()
        assert evt1.statut_livraison == "DELIVERED"

        # Relance supplémentaire -> 0 renvoi (déjà DELIVERED)
        stats_again = livrer_evenements_outbox_vers_presences_qr(
            webhook_url="https://presences.injs.ci/webhook",
            transport=transport_ok,
        )
        assert stats_again["processed"] == 0

    def test_s13_protection_seance_deja_pointee_contre_suppression_et_regeneration(self, env_sync):
        g1 = env_sync["g1"]
        # Générer 2 séances de 4h (volume_horaire=8h)
        service = PlanningService(SeanceRepository())
        seances_init = service.generer_pour_groupe(g1.pk)
        assert len(seances_init) == 2

        s_pointee = seances_init[0]
        reg_pointee, _ = publier_seance(s_pointee)
        uuid_pointee = reg_pointee.seance_uuid

        # Présences QR notifie un 1er pointage -> DEJA_POINTEE
        notifier_etat_pointage_depuis_presences_qr(
            str(uuid_pointee),
            etat_pointage="DEJA_POINTEE",
            nb_pointages=12,
        )

        # Tentative de suppression manuelle -> refusée !
        with pytest.raises(SeanceVerrouilleeError):
            annuler_ou_supprimer_seance(s_pointee)

        # Tentative de suppression ORM directe -> bloquée par le signal `pre_delete` !
        from django.db import transaction

        with pytest.raises(ValidationError):
            with transaction.atomic():
                s_pointee.delete()

        # Régénération complète du groupe -> la séance pointée survit intacte avec son PK et son UUID !
        seances_apres = service.generer_pour_groupe(g1.pk)
        assert len(seances_apres) == 2
        assert any(s.pk == s_pointee.pk for s in seances_apres)
        reg_pointee.refresh_from_db()
        assert reg_pointee.seance_id == s_pointee.pk
        assert reg_pointee.seance_uuid == uuid_pointee

    def test_s14_s15_s16_mutualisation_sous_groupe_td_tp_et_transfert_etudiant(self, env_sync):
        # S15 : Séance d'un sous-groupe TD1 -> uniquement l'auditeur de TD1 (`ETU-001`), jamais TD2 ni G2 !
        seance_td1 = Seance.objects.create(
            groupe=env_sync["td1"],
            module=env_sync["mod"],
            salle=env_sync["salle1"],
            salle_nom=env_sync["salle1"].nom,
            date=datetime.date(2027, 1, 13),
            heure_debut=datetime.time(8, 0),
            heure_fin=datetime.time(10, 0),
            duree_minutes=120,
        )
        reg_td1, _ = publier_seance(seance_td1)
        attendus_td1 = resoudre_auditeurs_attendus(reg_td1)
        assert [a["matricule"] for a in attendus_td1] == ["ETU-001"]

        # S14 : Séance mutualisée CM (G1 + G2) -> union dédoublonnée exacte (`ETU-001`, `ETU-002`, `ETU-003`)
        reg_cm, _ = publier_seance(env_sync["seance"])
        reg_cm.groupes_mutualises.add(env_sync["g2"])
        attendus_cm = resoudre_auditeurs_attendus(reg_cm)
        assert sorted(a["matricule"] for a in attendus_cm) == ["ETU-001", "ETU-002", "ETU-003"]

        # S16 : Clôture d'une séance passée de TD1 puis transfert de `ETU-001` de TD1 vers TD2
        notifier_etat_pointage_depuis_presences_qr(
            str(reg_td1.seance_uuid),
            etat_pointage="CLOTUREE",
            nb_pointages=1,
        )
        seance_td1_future = Seance.objects.create(
            groupe=env_sync["td1"],
            module=env_sync["mod"],
            salle=env_sync["salle1"],
            salle_nom=env_sync["salle1"].nom,
            date=datetime.date(2027, 1, 20),
            heure_debut=datetime.time(8, 0),
            heure_fin=datetime.time(10, 0),
            duree_minutes=120,
        )
        reg_td1_future, _ = publier_seance(seance_td1_future)

        # Transfert effectif de ETU-001 : retiré de TD1, affecté à TD2
        GroupeAuditeur.objects.filter(groupe=env_sync["td1"], auditeur=env_sync["a1"]).delete()
        GroupeAuditeur.objects.get_or_create(groupe=env_sync["td2"], auditeur=env_sync["a1"])

        # La séance clôturée conserve son instantané historique (`ETU-001`) tandis que la séance future de TD1 est vide !
        reg_td1.refresh_from_db()
        assert [a["matricule"] for a in resoudre_auditeurs_attendus(reg_td1)] == ["ETU-001"]
        assert resoudre_auditeurs_attendus(reg_td1_future) == []

    def test_s17_s18_s19_seance_proche_en_cours_et_cloturee(self, env_sync, client, settings):
        settings.SYGET_INTEROP_API_TOKEN = "token-secret-test"
        s = env_sync["seance"]
        reg, _ = publier_seance(s)
        tz = timezone.get_current_timezone()

        # S17 : 5 minutes avant le début (dans la fenêtre d'ouverture anticipée de 10 min)
        cinq_min_avant = timezone.make_aware(datetime.datetime(2027, 1, 12, 7, 55), tz)
        avant = _empreinte_metier_seance(s, reg)
        s.salle = env_sync["salle2"]
        s.salle_nom = env_sync["salle2"].nom
        s.save()
        with pytest.raises(SeanceVerrouilleeError):
            enregistrer_modification_seance(
                s,
                empreinte_avant=avant,
                confirmer_seance_proche=False,
                maintenant=cinq_min_avant,
            )
        # Avec confirmation explicite tant qu'aucun pointage n'a démarré -> autorisé
        evt17 = enregistrer_modification_seance(
            s,
            empreinte_avant=avant,
            confirmer_seance_proche=True,
            maintenant=cinq_min_avant,
        )
        assert evt17 is not None and evt17.event_type == "SEANCE_MODIFIEE"

        # S18 : Séance en cours (`OUVERTE_EN_COURS` notifié via API callback Présences QR)
        r_cb_open = client.post(
            f"/api/interop/seances/{reg.seance_uuid}/notifier-pointage/",
            data=json.dumps({"etat_pointage": "OUVERTE_EN_COURS", "nb_pointages": 0}),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer token-secret-test",
        )
        assert r_cb_open.status_code == 200
        with pytest.raises(SeanceVerrouilleeError):
            enregistrer_modification_seance(s, confirmer_seance_proche=True)
        with pytest.raises(SeanceVerrouilleeError):
            depublier_seance(reg, confirmer_seance_proche=True)

        # S19 : Séance clôturée (`CLOTUREE`) -> immuabilité totale
        r_cb_close = client.post(
            f"/api/interop/seances/{reg.seance_uuid}/notifier-pointage/",
            data=json.dumps({"etat_pointage": "CLOTUREE", "nb_pointages": 2}),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer token-secret-test",
        )
        assert r_cb_close.status_code == 200
        reg.refresh_from_db()
        assert reg.statut == "CLOTUREE"
        with pytest.raises(SeanceVerrouilleeError):
            enregistrer_modification_seance(s, confirmer_seance_proche=True)
        with pytest.raises(SeanceVerrouilleeError):
            annuler_ou_supprimer_seance(s, confirmer_seance_proche=True)


@pytest.mark.django_db
def test_publication_et_depublication_ui_ne_pretendent_pas_une_livraison(env_sync, client):
    from django.contrib.messages import get_messages
    from django.urls import reverse

    client.force_login(env_sync["admin"])
    seance = env_sync["seance"]
    response = client.post(reverse("injs_lmd:publier_seance_ui", args=[seance.pk]))
    textes = [str(message) for message in get_messages(response.wsgi_request)]
    assert any("publiée dans SYGET" in texte and "Outbox" in texte for texte in textes)
    evt = SyncOutboxEvent.objects.get(registre__seance=seance)
    assert evt.statut_livraison == "PENDING"

    response = client.post(reverse("injs_lmd:publier_groupe_ui", args=[env_sync["g1"].pk]))
    textes = [str(message) for message in get_messages(response.wsgi_request)]
    assert any("publiée(s) dans SYGET" in texte and "Outbox" in texte for texte in textes)
    assert not any("synchronisée(s)" in texte for texte in textes)
    evt.refresh_from_db()
    assert evt.statut_livraison == "PENDING"

    response = client.post(reverse("injs_lmd:depublier_seance_ui", args=[evt.registre.seance_uuid]))
    textes = [str(message) for message in get_messages(response.wsgi_request)]
    assert any("dépubliée dans SYGET" in texte and "Outbox" in texte for texte in textes)
    assert SyncOutboxEvent.objects.filter(registre=evt.registre, event_type="SEANCE_DEPUBLIEE").exists()


def _donnees_seance_pour_regeneration(seance):
    return {
        champ.attname: getattr(seance, champ.attname)
        for champ in Seance._meta.concrete_fields
        if champ.name not in {"id", "created_at"}
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "champ",
    [
        "site_nom",
        "batiment_nom",
        "salle_id",
        "formateur_referentiel_id",
        "formateur_nom",
        "formateur_prenom",
        "formateur_email",
        "duree_minutes",
        "espace_formateur_nom",
    ],
)
def test_regeneration_emet_les_changements_des_champs_transmis(env_sync, champ):
    seance = env_sync["seance"]
    registre, _ = publier_seance(seance)
    donnees = _donnees_seance_pour_regeneration(seance)
    modifications = {
        "site_nom": ("Autre campus fictif", "salle", "site_nom"),
        "batiment_nom": ("Autre bâtiment fictif", "salle", "batiment_nom"),
        "salle_id": (env_sync["salle2"].pk, "salle", "syget_salle_id"),
        "formateur_referentiel_id": (env_sync["ens2"].pk, "enseignant", "syget_formateur_id"),
        "formateur_nom": ("NOM MODIFIÉ", "enseignant", "nom"),
        "formateur_prenom": ("Prénom modifié", "enseignant", "prenom"),
        "formateur_email": ("autre@example.invalid", "enseignant", "email"),
        "duree_minutes": (121, "programmation", "duree_minutes"),
        "espace_formateur_nom": (f" {seance.formateur_nom} ", "enseignant", "nom"),
    }
    valeur, section, cle = modifications[champ]
    donnees["formateur_nom" if champ == "espace_formateur_nom" else champ] = valeur

    with transaction.atomic():
        sanctuarisees, registres = preparer_regeneration_groupe(seance.groupe_id)
        assert not sanctuarisees
        nouvelle = Seance.objects.create(**donnees)
        reconcilier_registres_apres_regeneration(seance.groupe_id, [nouvelle], registres)

    registre.refresh_from_db()
    assert registre.seance_id == nouvelle.pk
    assert (registre.statut, registre.version) == ("MODIFIEE", 2)
    evenement = SyncOutboxEvent.objects.get(registre=registre, event_type="SEANCE_MODIFIEE")
    assert evenement.payload[section][cle] == valeur


@pytest.mark.django_db
def test_regeneration_identique_conserve_identite_sans_evenement_supplementaire(env_sync):
    ancienne = env_sync["seance"]
    registre, publication = publier_seance(ancienne)
    donnees = _donnees_seance_pour_regeneration(ancienne)
    ancien_id = ancienne.pk
    with transaction.atomic():
        sanctuarisees, registres = preparer_regeneration_groupe(ancienne.groupe_id)
        assert not sanctuarisees
        nouvelle = Seance.objects.create(**donnees)
        reconcilier_registres_apres_regeneration(ancienne.groupe_id, [nouvelle], registres)
    registre.refresh_from_db()
    assert nouvelle.pk != ancien_id and registre.seance_id == nouvelle.pk
    assert registre.version == 1 and registre.statut == "PUBLIEE"
    assert list(SyncOutboxEvent.objects.filter(registre=registre)) == [publication]
    assert publication.payload["seance_syget_id"] == ancien_id


@pytest.mark.django_db
@pytest.mark.parametrize("cloturee", [False, True])
def test_regeneration_refuse_cles_logiques_dupliquees_sans_perte(env_sync, cloturee):
    premiere = env_sync["seance"]
    registre_1, _ = publier_seance(premiere)
    donnees = _donnees_seance_pour_regeneration(premiere)
    donnees["date"] += datetime.timedelta(days=1)
    deuxieme = Seance.objects.create(**donnees)
    registre_2, _ = publier_seance(deuxieme)
    # Simuler un historique déjà incohérent, sans le corriger automatiquement.
    registre_2.cle_logique = registre_1.cle_logique
    registre_2.save(update_fields=["cle_logique"])
    if cloturee:
        notifier_etat_pointage_depuis_presences_qr(str(registre_1.seance_uuid), etat_pointage="CLOTUREE")
    nombre_avant = SyncOutboxEvent.objects.count()

    with pytest.raises(ValidationError, match="clés logiques"):
        PlanningService(SeanceRepository()).generer_pour_groupe(premiere.groupe_id)
    registre_1.refresh_from_db()
    registre_2.refresh_from_db()
    assert registre_1.seance_id == premiere.pk and registre_2.seance_id == deuxieme.pk
    assert Seance.objects.filter(pk__in=[premiere.pk, deuxieme.pk]).count() == 2
    assert SyncOutboxEvent.objects.count() == nombre_avant


@pytest.mark.django_db
def test_regeneration_annule_integralement_en_cas_d_erreur_apres_reconciliation(env_sync, monkeypatch):
    from apps.injs_lmd.services import sync_presences

    ancienne = env_sync["seance"]
    ancien_id = ancienne.pk
    registre, publication = publier_seance(ancienne)
    original = sync_presences.reconcilier_registres_apres_regeneration

    def echouer_apres_reconciliation(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("erreur fictive après réconciliation")

    monkeypatch.setattr(sync_presences, "reconcilier_registres_apres_regeneration", echouer_apres_reconciliation)
    with pytest.raises(RuntimeError, match="erreur fictive"):
        PlanningService(SeanceRepository()).generer_pour_groupe(ancienne.groupe_id)
    registre.refresh_from_db()
    assert registre.seance_id == ancien_id and registre.statut == "PUBLIEE" and registre.version == 1
    assert list(Seance.objects.filter(groupe_id=ancienne.groupe_id).values_list("pk", flat=True)) == [ancien_id]
    assert list(SyncOutboxEvent.objects.filter(registre=registre)) == [publication]


@pytest.mark.django_db
def test_publications_individuelles_sequentielles_n_attribuent_pas_la_meme_cle(env_sync):
    premiere = env_sync["seance"]
    registre_1, _ = publier_seance(premiere)
    donnees = _donnees_seance_pour_regeneration(premiere)
    donnees["date"] += datetime.timedelta(days=1)
    registre_2, _ = publier_seance(Seance.objects.create(**donnees))
    assert registre_1.cle_logique != registre_2.cle_logique


@pytest.mark.django_db
def test_regeneration_reserve_la_cle_de_la_seance_cloturee_pas_necessairement_la_premiere(env_sync):
    premiere = env_sync["seance"]
    registre_1, _ = publier_seance(premiere)
    donnees = _donnees_seance_pour_regeneration(premiere)
    donnees_2 = {**donnees, "date": donnees["date"] + datetime.timedelta(days=1)}
    deuxieme = Seance.objects.create(**donnees_2)
    registre_2, _ = publier_seance(deuxieme, rang=2)
    notifier_etat_pointage_depuis_presences_qr(str(registre_2.seance_uuid), etat_pointage="CLOTUREE")
    donnees["heure_debut"] = datetime.time(9, 0)
    donnees["heure_fin"] = datetime.time(11, 0)

    with transaction.atomic():
        sanctuarisees, registres = preparer_regeneration_groupe(premiere.groupe_id)
        assert [s.pk for s in sanctuarisees] == [deuxieme.pk]
        nouvelle = Seance.objects.create(**donnees)
        reconcilier_registres_apres_regeneration(premiere.groupe_id, [nouvelle], registres)

    registre_1.refresh_from_db()
    registre_2.refresh_from_db()
    assert registre_1.seance_id == nouvelle.pk and registre_1.statut == "MODIFIEE"
    assert registre_2.seance_id == deuxieme.pk and registre_2.statut == "CLOTUREE"
    assert registre_1.cle_logique != registre_2.cle_logique
    assert not SyncOutboxEvent.objects.filter(registre=registre_1, event_type="SEANCE_ANNULEE").exists()
    assert SyncOutboxEvent.objects.filter(registre=registre_1, event_type="SEANCE_MODIFIEE").count() == 1


@pytest.mark.django_db
def test_reprogrammation_ne_reattribue_pas_une_seance_deja_publiee(env_sync):
    ancienne = env_sync["seance"]
    donnees = _donnees_seance_pour_regeneration(ancienne)
    origine, _ = publier_seance(ancienne)
    annuler_ou_supprimer_seance(ancienne)
    origine.refresh_from_db()
    donnees["date"] += datetime.timedelta(days=2)
    nouvelle = Seance.objects.create(**donnees)
    cible, evenement = publier_seance(nouvelle)
    nombre_avant = SyncOutboxEvent.objects.count()

    with pytest.raises(ValidationError):
        reprogrammer_seance_annulee(origine, nouvelle)
    cible.refresh_from_db()
    assert cible.seance_origine_id is None
    assert cible.statut == "PUBLIEE" and cible.version == 1
    assert SyncOutboxEvent.objects.count() == nombre_avant
    assert evenement.event_type == "SEANCE_PUBLIEE"


@pytest.mark.django_db
def test_reprogrammation_relit_origine_avant_utilisation(env_sync):
    ancienne = env_sync["seance"]
    donnees = _donnees_seance_pour_regeneration(ancienne)
    origine, _ = publier_seance(ancienne)
    annuler_ou_supprimer_seance(ancienne)
    origine.refresh_from_db()
    assert origine.statut == "ANNULEE"
    notifier_etat_pointage_depuis_presences_qr(str(origine.seance_uuid), etat_pointage="CLOTUREE")
    # L'objet en mémoire n'a volontairement pas été rafraîchi.
    assert origine.statut == "ANNULEE"
    donnees["date"] += datetime.timedelta(days=2)
    nouvelle = Seance.objects.create(**donnees)
    nombre_avant = SyncOutboxEvent.objects.count()

    with pytest.raises(ValidationError):
        reprogrammer_seance_annulee(origine, nouvelle)
    assert not hasattr(nouvelle, "registre_publication")
    assert SyncOutboxEvent.objects.count() == nombre_avant


@pytest.mark.django_db
@pytest.mark.parametrize("passer_objet_perime", [False, True])
def test_synchronisation_snapshot_refuse_une_cloture_relue_sous_verrou(env_sync, passer_objet_perime):
    seance = env_sync["seance"]
    registre, _ = publier_seance(seance)
    notifier_etat_pointage_depuis_presences_qr(str(registre.seance_uuid), etat_pointage="CLOTUREE")
    # Une écriture ORM directe peut contourner les services : elle sert ici à
    # vérifier que le synchroniseur ne réécrit pas le snapshot déjà clôturé.
    date_initiale = seance.date
    Seance.objects.filter(pk=seance.pk).update(date=date_initiale + datetime.timedelta(days=7))
    arguments = {"registre_existant": registre} if passer_objet_perime else {}
    with pytest.raises(SeanceVerrouilleeError):
        synchroniser_snapshot_registre(seance, **arguments)
    registre.refresh_from_db()
    assert registre.snapshot_date == date_initiale
    assert (registre.statut, registre.etat_pointage, registre.version) == ("CLOTUREE", "CLOTUREE", 2)
