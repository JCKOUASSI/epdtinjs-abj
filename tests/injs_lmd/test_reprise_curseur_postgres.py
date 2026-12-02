"""Explorations PostgreSQL jetable : ni protocole de reprise ni verrou en production.

Les deux expériences de verrouillage utilisent une requête ou un verrou
consultatif hypothétiques, et ne modifient pas l'API ni les producteurs.
"""

from __future__ import annotations

import json
import queue
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import OperationalError, connection, transaction

from apps.injs_lmd.models import SeancePublicationRegistry, SyncOutboxEvent
from apps.injs_lmd.services import sync_presences
from tests.injs_lmd.test_concurrence_interop_postgres import _attendre_blocage, _dans_fil, _seul_fil
from tests.injs_lmd.test_concurrence_interop_postgres import evenement_commis as evenement_commis


def _sqlstate(erreur):
    cause = erreur.__cause__
    return getattr(cause, "sqlstate", None) or getattr(cause, "pgcode", None)


def _rapport_curseur(*, curseur_id, apres_page_id=None, candidats=False):
    sortie = StringIO()
    options = {
        "database": "default",
        "curseur_id": curseur_id,
        "apres_page_id": apres_page_id,
        "max_examines": 10,
        "max_affiches": 10,
        "stdout": sortie,
    }
    if candidats:
        with pytest.raises(CommandError, match="non acquitté"):
            call_command("examiner_curseur_outbox_interop", **options)
    else:
        call_command("examiner_curseur_outbox_interop", **options)
    return json.loads(sortie.getvalue())


@pytest.mark.django_db
def test_examen_curseur_reussit_en_transaction_postgres_read_only(evenement_commis):
    evenement_id, _ = evenement_commis

    def operation():
        with transaction.atomic():
            with connection.cursor() as curseur:
                curseur.execute("SET TRANSACTION READ ONLY")
            return _rapport_curseur(curseur_id=evenement_id, candidats=True)

    rapport = _seul_fil(operation)
    assert rapport["evenements_examines"] == rapport["non_acquittes_pull"] == 1
    assert rapport["ids_non_acquittes_pull"] == [evenement_id]
    assert rapport["barriere_quarantaine"] == "NON_EVALUEE"
    assert rapport["reprise_autorisee"] is False and rapport["curseur_sur"] == "INDETERMINE"


@pytest.mark.django_db
@pytest.mark.parametrize("commit_lent", [True, False])
def test_examen_pagine_peut_manquer_un_commit_tardif(evenement_commis, commit_lent):
    """Une page sans candidat ne prouve pas que les petits IDs sont tous visibles."""
    initial_id, _ = evenement_commis
    registre_id = SyncOutboxEvent.objects.get(pk=initial_id).registre_id
    _seul_fil(lambda: SyncOutboxEvent.objects.filter(pk=initial_id).update(consomme_par_pull=True))
    lent_insere = threading.Event()
    liberer = threading.Event()
    identifiants = queue.Queue(maxsize=1)

    def lent():
        def operation():
            try:
                with transaction.atomic():
                    evenement = SyncOutboxEvent.objects.create(
                        registre_id=registre_id,
                        event_type="SEANCE_MODIFIEE",
                        idempotency_key="curseur-lent-fictif-" + uuid.uuid4().hex,
                        payload={"secret": "NE-PAS-AFFICHER"},
                    )
                    identifiants.put(evenement.pk)
                    lent_insere.set()
                    if not liberer.wait(timeout=15):
                        raise TimeoutError("Le test n'a pas libéré la transaction lente.")
                    if not commit_lent:
                        raise RuntimeError("rollback fictif")
                    return evenement.pk
            except RuntimeError as exc:
                assert not commit_lent and str(exc) == "rollback fictif"
                return None

        return _dans_fil(operation)

    def rapide():
        # Acquittement fictif déjà commis pour que la première page puisse
        # réussir sans candidat ; cet état ne prouve pas de réception distante.
        return SyncOutboxEvent.objects.create(
            registre_id=registre_id,
            event_type="SEANCE_MODIFIEE",
            idempotency_key="curseur-rapide-fictif-" + uuid.uuid4().hex,
            consomme_par_pull=True,
        ).pk

    with ThreadPoolExecutor(max_workers=1) as executeur:
        avenir = executeur.submit(lent)
        try:
            assert lent_insere.wait(timeout=8)
            lent_id = identifiants.get(timeout=8)
            rapide_id = _seul_fil(rapide)
            assert initial_id < lent_id < rapide_id
            premiere = _seul_fil(lambda: _rapport_curseur(curseur_id=rapide_id))
            assert premiere["evenements_examines"] == premiere["acquittes_pull"] == 2
            assert premiere["non_acquittes_pull"] == 0 and premiere["dernier_id_examine"] == rapide_id
            assert not premiere["autres_lignes_visibles"] and not premiere["exhaustivite_garantie"]
        finally:
            liberer.set()
        assert avenir.result(timeout=30) == (lent_id if commit_lent else None)

    suivante = _seul_fil(lambda: _rapport_curseur(curseur_id=rapide_id, apres_page_id=rapide_id))
    assert suivante["evenements_examines"] == 0 and not suivante["exhaustivite_garantie"]
    relecture = _seul_fil(lambda: _rapport_curseur(curseur_id=rapide_id, candidats=commit_lent))
    assert relecture["ids_non_acquittes_pull"] == ([lent_id] if commit_lent else [])
    assert relecture["reprise_autorisee"] is False and relecture["curseur_sur"] == "INDETERMINE"


@pytest.mark.django_db
def test_skip_locked_hypothetique_peut_sauter_un_petit_id_deja_commis(evenement_commis):
    """Une requête avec SKIP LOCKED n'établit pas un préfixe de traitement."""
    petit_id, _ = evenement_commis
    registre_id = SyncOutboxEvent.objects.get(pk=petit_id).registre_id
    grand_id = _seul_fil(
        lambda: SyncOutboxEvent.objects.create(
            registre_id=registre_id,
            event_type="SEANCE_MODIFIEE",
            idempotency_key="skip-locked-fictif-" + uuid.uuid4().hex,
        ).pk
    )
    assert petit_id < grand_id
    verrou_pris = threading.Event()
    liberer = threading.Event()

    def detenir_petit():
        def operation():
            with transaction.atomic():
                SyncOutboxEvent.objects.select_for_update().get(pk=petit_id)
                verrou_pris.set()
                if not liberer.wait(timeout=15):
                    raise TimeoutError("Le test n'a pas libéré le verrou.")

        return _dans_fil(operation)

    def verifier_nowait():
        try:
            with transaction.atomic():
                SyncOutboxEvent.objects.select_for_update(nowait=True).get(pk=petit_id)
        except OperationalError as exc:
            return _sqlstate(exc)
        return None

    def lire_skip_locked(apres_id=None):
        with transaction.atomic():
            qs = SyncOutboxEvent.objects.select_for_update(skip_locked=True).order_by("pk")
            if apres_id is not None:
                qs = qs.filter(pk__gt=apres_id)
            return list(qs.values_list("pk", flat=True))

    with ThreadPoolExecutor(max_workers=1) as executeur:
        avenir = executeur.submit(detenir_petit)
        try:
            assert verrou_pris.wait(timeout=8)
            assert _seul_fil(verifier_nowait) == "55P03"  # la ligne commise est réellement verrouillée
            assert _seul_fil(lire_skip_locked) == [grand_id]
        finally:
            liberer.set()
        avenir.result(timeout=30)
    assert _seul_fil(lambda: lire_skip_locked(apres_id=grand_id)) == []
    assert _seul_fil(lire_skip_locked) == [petit_id, grand_id]
    # Le pull actuel n'utilise pas cette requête ; aucun acquittement ni effet
    # distant n'est simulé ici, seulement un curseur avancé après SKIP LOCKED.


@pytest.mark.django_db
def test_sequence_cachee_peut_desordonner_ids_meme_sous_verrou_global(evenement_commis):
    """Séquence et table synthétiques, pas la configuration réelle de l'Outbox."""
    jeton = uuid.uuid4().hex
    nom_sequence, nom_table = "test_seq_" + jeton, "test_tab_" + jeton
    sequence_sql = connection.ops.quote_name(nom_sequence)
    table_sql = connection.ops.quote_name(nom_table)
    cle_globale = uuid.uuid4().int % (2**63)
    premier_commis = threading.Event()
    grand_commis = threading.Event()
    autoriser_petit = threading.Event()
    ids_grand = queue.Queue(maxsize=1)

    def creer_objets_fictifs():
        with connection.cursor() as curseur:
            curseur.execute(f"CREATE SEQUENCE {sequence_sql} START WITH 1 CACHE 3")
            curseur.execute(f"CREATE TABLE {table_sql} (id BIGINT PRIMARY KEY)")

    def supprimer_objets_fictifs():
        with connection.cursor() as curseur:
            curseur.execute(f"DROP TABLE IF EXISTS {table_sql}")
            curseur.execute(f"DROP SEQUENCE IF EXISTS {sequence_sql}")

    def inserer_sous_verrou():
        # Le verrou est pris avant nextval et reste détenu jusqu'au commit.
        with connection.cursor() as curseur:
            curseur.execute("SELECT pg_advisory_xact_lock(%s)", [cle_globale])
            curseur.execute(f"INSERT INTO {table_sql} (id) VALUES (nextval(%s::regclass)) RETURNING id", [nom_sequence])
            return curseur.fetchone()[0]

    def premiere_session():
        def operation():
            with transaction.atomic():
                premier_id = inserer_sous_verrou()
            premier_commis.set()
            if not autoriser_petit.wait(timeout=15):
                raise TimeoutError("Le test n'a pas libéré la première session.")
            # Même connexion : les valeurs réservées par son premier nextval
            # sont conservées après commit lorsque CACHE vaut 3.
            with transaction.atomic():
                suivant_id = inserer_sous_verrou()
            return premier_id, suivant_id

        return _dans_fil(operation)

    def seconde_session():
        def operation():
            if not premier_commis.wait(timeout=8):
                raise TimeoutError("Le premier événement n'est pas commis.")
            with transaction.atomic():
                identifiant = inserer_sous_verrou()
            ids_grand.put(identifiant)
            grand_commis.set()
            return identifiant

        return _dans_fil(operation)

    def lire(apres_id=None):
        with connection.cursor() as curseur:
            if apres_id is None:
                curseur.execute(f"SELECT id FROM {table_sql} ORDER BY id")
            else:
                curseur.execute(f"SELECT id FROM {table_sql} WHERE id > %s ORDER BY id", [apres_id])
            return [ligne[0] for ligne in curseur.fetchall()]

    try:
        _seul_fil(creer_objets_fictifs)
        with ThreadPoolExecutor(max_workers=2) as executeur:
            premiere = executeur.submit(premiere_session)
            seconde = executeur.submit(seconde_session)
            try:
                assert grand_commis.wait(timeout=8)
                grand_id = ids_grand.get(timeout=8)
                assert grand_id == 4 and _seul_fil(lire) == [1, 4]
            finally:
                autoriser_petit.set()
            assert premiere.result(timeout=30) == (1, 2)
            assert seconde.result(timeout=30) == grand_id
        assert _seul_fil(lambda: lire(apres_id=grand_id)) == []
        assert _seul_fil(lire) == [1, 2, 4]
    finally:
        _seul_fil(supprimer_objets_fictifs)


@pytest.mark.django_db
def test_verrou_global_tardif_hypothetique_peut_interbloquer_deux_callbacks(evenement_commis, monkeypatch):
    """Un verrou global tardif et une transaction englobante peuvent former un cycle réel."""
    evenement_id, _ = evenement_commis
    premier_registre = SyncOutboxEvent.objects.get(pk=evenement_id).registre
    premier_id = premier_registre.pk
    premier_uuid = str(premier_registre.seance_uuid)

    def creer_second():
        registre = SeancePublicationRegistry.objects.create(
            formation_id=premier_registre.formation_id,
            statut="PUBLIEE",
            est_publiee_au_moins_une_fois=True,
        )
        sync_presences._emettre_evenement_outbox(registre, "SEANCE_PUBLIEE")
        return registre.pk, str(registre.seance_uuid)

    second_id, second_uuid = _seul_fil(creer_second)
    emettre_original = sync_presences._emettre_evenement_outbox
    role_fil = threading.local()
    global_pris = threading.Event()
    seconde_demande = threading.Event()
    poursuivre_premier = threading.Event()
    pids = [queue.Queue(maxsize=1), queue.Queue(maxsize=1)]
    cle_globale_fictive = uuid.uuid4().int % (2**63)

    def emettre_avec_verrou_hypothetique(registre, event_type):
        # Expérience uniquement : le véritable service n'a pas ce verrou.
        # Le callback détient déjà le verrou du registre avant l'émission.
        if role_fil.nom == "second":
            seconde_demande.set()
        with connection.cursor() as curseur:
            curseur.execute("SELECT pg_advisory_xact_lock(%s)", [cle_globale_fictive])
        if role_fil.nom == "premier" and registre.pk == premier_id:
            global_pris.set()
            if not poursuivre_premier.wait(timeout=15):
                raise TimeoutError("Le test n'a pas libéré le premier callback.")
        return emettre_original(registre, event_type)

    monkeypatch.setattr(sync_presences, "_emettre_evenement_outbox", emettre_avec_verrou_hypothetique)

    def traiter(nom):
        def operation():
            role_fil.nom = nom
            pids[1 if nom == "second" else 0].put(connection.connection.get_backend_pid())
            try:
                with transaction.atomic():
                    if nom == "premier":
                        resultat = sync_presences.notifier_etat_pointage_depuis_presences_qr(
                            premier_uuid, etat_pointage="CLOTUREE"
                        )
                        assert not isinstance(resultat, sync_presences.CallbackEnQuarantaine)
                    resultat = sync_presences.notifier_etat_pointage_depuis_presences_qr(
                        second_uuid, etat_pointage="CLOTUREE"
                    )
                    assert not isinstance(resultat, sync_presences.CallbackEnQuarantaine)
                return "commis", None
            except OperationalError as exc:
                return "erreur", _sqlstate(exc)

        return _dans_fil(operation)

    with ThreadPoolExecutor(max_workers=2) as executeur:
        premier = executeur.submit(traiter, "premier")
        try:
            assert global_pris.wait(timeout=8)
            pid_premier = pids[0].get(timeout=8)
            second = executeur.submit(traiter, "second")
            pid_second = pids[1].get(timeout=8)
            assert seconde_demande.wait(timeout=8)
            assert _attendre_blocage(pid_second, pid_premier), "Le second callback n'attend pas le verrou global."
        finally:
            poursuivre_premier.set()
        resultats = [premier.result(timeout=30), second.result(timeout=30)]

    assert sorted(resultats) == [("commis", None), ("erreur", "40P01")]
    premier_statut = SeancePublicationRegistry.objects.get(pk=premier_id).statut
    second_statut = SeancePublicationRegistry.objects.get(pk=second_id).statut
    assert second_statut == "CLOTUREE"
    assert premier_statut == ("CLOTUREE" if resultats[0][0] == "commis" else "PUBLIEE")
    assert SyncOutboxEvent.objects.filter(registre_id=second_id, event_type="SEANCE_CLOTUREE").count() == 1
    assert SyncOutboxEvent.objects.filter(registre_id=premier_id, event_type="SEANCE_CLOTUREE").count() == int(
        resultats[0][0] == "commis"
    )
