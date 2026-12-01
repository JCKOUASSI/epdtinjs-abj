"""Confrontation du contrat publié (`docs/openapi.yaml`) au code réellement monté (B2).

Le document est la seule référence qu'un intégrateur INJS reçoit. Une route documentée mais non
montée, une méthode documentée que la vue n'accepte pas ou un paramètre de chemin nommé autrement
produisent une intégration qui échoue en production. Ces tests comparent les deux sources.

Le fichier est lu par un analyseur volontairement minimal : le projet n'embarque pas de
bibliothèque YAML, et ajouter une dépendance de production pour un test de contrat serait
disproportionné. L'analyseur échoue bruyamment si la structure du document change de forme.
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path

import pytest
from django.urls import get_resolver, resolve

RACINE = Path(__file__).resolve().parents[2]
SPEC = RACINE / "docs" / "openapi.yaml"

PREFIXE_HISTORIQUE = "injs-lmd/api/"
ROUTES_IGNOREES = {"api/openapi.yaml"}

CONVERTISSEUR = re.compile(r"<([^:>]+):([^>]+)>")
PARAMETRE = re.compile(r"\{([^}]+)\}")
CHEMIN = re.compile(r"^  (/[^:]+):\s*$")
METHODE = re.compile(r"^    (get|post|put|patch|delete|head|options):\s*$")
CODE = re.compile(r'^        "?([1-5]\d{2})"?:')


def _lignes() -> list[str]:
    return SPEC.read_text(encoding="utf-8").splitlines()


def _chemins_documentes() -> dict[str, set[str]]:
    """Chemins et méthodes de la section `paths:` (analyseur minimal, échec explicite)."""
    chemins: dict[str, set[str]] = {}
    courant: str | None = None
    dans_paths = False
    for ligne in _lignes():
        if ligne.rstrip() == "paths:":
            dans_paths = True
            continue
        if not dans_paths:
            continue
        if ligne and not ligne.startswith(" "):
            break
        correspondance = CHEMIN.match(ligne)
        if correspondance:
            courant = correspondance.group(1).lstrip("/")
            chemins[courant] = set()
            continue
        correspondance = METHODE.match(ligne)
        if correspondance and courant:
            chemins[courant].add(correspondance.group(1))
    assert chemins, "aucun chemin lu : la structure de docs/openapi.yaml a changé"
    return chemins


def _codes_documentes() -> set[str]:
    codes: set[str] = set()
    courant: str | None = None
    dans_paths = False
    in_reponses = False
    for ligne in _lignes():
        if ligne.rstrip() == "paths:":
            dans_paths = True
            continue
        if not dans_paths:
            continue
        if ligne and not ligne.startswith(" "):
            break
        if CHEMIN.match(ligne):
            courant = ligne.strip()
            in_reponses = False
            continue
        if METHODE.match(ligne):
            in_reponses = False
            continue
        if courant and ligne.rstrip() == "      responses:":
            in_reponses = True
            continue
        correspondance = CODE.match(ligne)
        if courant and in_reponses and correspondance:
            codes.add(correspondance.group(1))
        elif in_reponses and ligne.strip() and not ligne.startswith("        "):
            in_reponses = False
    return codes


def _operations_documentees() -> dict[tuple[str, str], set[str]]:
    """Codes de réponse **par opération**, pas seulement l'ensemble des codes du document."""
    operations: dict[tuple[str, str], set[str]] = {}
    chemin: str | None = None
    methode: str | None = None
    in_reponses = False
    dans_paths = False
    for ligne in _lignes():
        if ligne.rstrip() == "paths:":
            dans_paths = True
            continue
        if not dans_paths:
            continue
        if ligne and not ligne.startswith(" "):
            break
        correspondance = CHEMIN.match(ligne)
        if correspondance:
            chemin, methode, in_reponses = correspondance.group(1).lstrip("/"), None, False
            continue
        correspondance = METHODE.match(ligne)
        if correspondance and chemin:
            methode, in_reponses = correspondance.group(1), False
            operations[(chemin, methode)] = set()
            continue
        if chemin and methode and ligne.rstrip() == "      responses:":
            in_reponses = True
            continue
        correspondance = CODE.match(ligne)
        if chemin and methode and in_reponses and correspondance:
            operations[(chemin, methode)].add(correspondance.group(1))
        elif in_reponses and ligne.strip() and not ligne.startswith("        "):
            in_reponses = False
    return operations


def _routes_reelles() -> dict[str, object]:
    routes: dict[str, object] = {}

    def parcourir(patterns, prefixe=""):
        for motif in patterns:
            chemin = prefixe + str(motif.pattern)
            if hasattr(motif, "url_patterns"):
                parcourir(motif.url_patterns, chemin)
            else:
                routes[CONVERTISSEUR.sub(lambda m: "{" + m.group(2) + "}", chemin)] = motif.callback

    parcourir(get_resolver().url_patterns)
    return {
        chemin.lstrip("/"): vue
        for chemin, vue in routes.items()
        if chemin.startswith("api/") and chemin not in ROUTES_IGNOREES
    }


def test_le_document_ne_declare_aucune_route_sans_methode():
    sans_methode = [chemin for chemin, methodes in _chemins_documentes().items() if not methodes]

    assert not sans_methode, f"Chemins documentés sans méthode : {sans_methode}"


def test_chaque_route_documentee_est_reellement_montee():
    manquantes = sorted(set(_chemins_documentes()) - set(_routes_reelles()))

    assert not manquantes, f"Routes documentées mais absentes du code : {manquantes}"


def test_chaque_route_interop_montee_est_documentee():
    non_documentees = sorted(set(_routes_reelles()) - set(_chemins_documentes()))

    assert not non_documentees, f"Routes montées mais non documentées : {non_documentees}"


@pytest.mark.parametrize(
    ("chemin", "methode"),
    [(chemin, methode) for chemin, methodes in sorted(_chemins_documentes().items()) for methode in sorted(methodes)],
)
def test_la_methode_documentee_est_acceptee_par_la_vue(chemin, methode):
    route = _routes_reelles().get(chemin)
    if route is None:  # signalé par le premier test, avec un message plus lisible
        pytest.skip("route absente du code")
    view_class = getattr(route, "view_class", None)
    if view_class is None:
        pytest.skip("vue fonctionnelle : méthode non inspectable statiquement")

    assert methode in view_class.http_method_names, (
        f"{methode.upper()} documenté sur {chemin} mais refusé par {view_class.__name__} "
        f"({view_class.http_method_names})"
    )
    # `http_method_names` contient des méthodes Django par défaut (options, head…) même sans
    # gestionnaire : exiger le gestionnaire évite un faux conforme.
    assert callable(getattr(view_class, methode, None)), (
        f"{methode.upper()} documenté sur {chemin} mais aucun gestionnaire `{methode}` " f"dans {view_class.__name__}"
    )


def test_les_parametres_de_chemin_sont_coherents_avec_le_montage():
    ecarts = []
    reelles = _routes_reelles()
    for chemin in _chemins_documentes():
        if chemin not in reelles:
            continue
        documentes = set(PARAMETRE.findall(chemin))
        concrets = set()
        for candidat in reelles:
            if PARAMETRE.sub("{}", candidat) == PARAMETRE.sub("{}", chemin):
                concrets |= set(PARAMETRE.findall(candidat))
        if documentes != concrets:
            ecarts.append(f"{chemin} : documenté {sorted(documentes)} / monté {sorted(concrets)}")

    assert not ecarts, ecarts


def test_les_codes_d_erreur_documentes_sont_produits_par_le_code():
    source = (RACINE / "apps" / "injs_lmd" / "api_views.py").read_text(encoding="utf-8")
    documentes = {code for code in _codes_documentes() if code.startswith(("4", "5"))}

    absents = sorted(code for code in documentes if not re.search(rf"\b{code}\b", source))

    assert not absents, f"Codes documentés absents d'api_views.py : {absents}"


def test_les_routes_de_reprise_sont_sous_le_prefixe_interop():
    """Écart réel corrigé : elles étaient montées sous `injs-lmd/api/`, donc introuvables par un
    client suivant la spécification."""
    contenu = (RACINE / "apps" / "injs_lmd" / "interop_urls.py").read_text(encoding="utf-8")

    assert 'name="interop_reprise_evenements"' in contenu
    assert 'name="interop_reprise_accuse"' in contenu
    appel = resolve(f"/api/interop/reprise/evenements/{uuid.uuid4()}/accuse/")
    assert appel.url_name == "interop_reprise_accuse"


def test_chaque_operation_declare_au_moins_un_succes():
    """Une opération documentée sans réponse 2xx serait inutilisable par un intégrateur."""
    sans_succes = sorted(
        f"{methode.upper()} {chemin}"
        for (chemin, methode), codes in _operations_documentees().items()
        if not any(code.startswith("2") for code in codes)
    )

    assert not sans_succes, f"Opérations sans réponse de succès : {sans_succes}"


def test_les_codes_produits_dans_la_vue_sont_documentes():
    """Sens inverse du contrôle précédent : un code renvoyé par la vue doit être annoncé.

    Le test lit le code de la classe de vue et y cherche les `status=NNN` littéraux. Les codes
    produits par des fonctions partagées ne sont pas vus : c'est une limite assumée, écrite ici
    pour qu'on ne la confonde pas avec une parité complète du contrat.
    """
    import inspect

    operations = _operations_documentees()
    routes = _routes_reelles()
    ecarts = []
    for chemin, methodes in operations.items():
        route = routes.get(chemin)
        if route is None:
            continue
        view_class = getattr(route, "view_class", None)
        if view_class is None:
            continue
        source = inspect.getsource(view_class)
        documentes = set().union(*(operations.get((chemin, methode), set()) for methode in methodes))
        for code in sorted(set(re.findall(r"status=(\d{3})", source))):
            if code not in documentes:
                ecarts.append(f"{view_class.__name__} renvoie {code} sur {chemin}, non documenté")

    assert not ecarts, ecarts
