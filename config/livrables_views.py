"""
Centre de téléchargement direct des 7 livrables SYGET-INJS.
Accessible depuis l'interface web (/livrables/) pour permettre un téléchargement
en 1 clic dans le navigateur sans passer par l'explorateur de fichiers.
"""

from __future__ import annotations

import mimetypes
from pathlib import Path

from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import FileResponse, Http404
from django.shortcuts import render
from django.views import View

LIVRABLES_CATALOGUE = [
    {
        "numero": "1*",
        "slug": "code-source",
        "titre": "Le code source de SYGET",
        "description": (
            "Archive propre du code source complet de SYGET-INJS "
            "(apps, config, shared, templates, static, tests, docs, Dockerfile, requirements.txt)."
        ),
        "filename": "01_code_source_SYGET_INJS.zip",
        "icon": "bi bi-code-slash",
        "badge": "ZIP • Code source",
        "color": "#0284c7",
    },
    {
        "numero": "2*",
        "slug": "copie-syget",
        "titre": "Une copie complète et opérationnelle de SYGET",
        "description": (
            "Copie historique autonome prête à démarrer incluant l'application, la base SQLite pré-remplie "
            "(40 participants, 6 intervenants, 3 groupes, 36 séances), le dump JSON et les scripts de lancement."
        ),
        "filename": "02_copie_complete_SYGET_INJS.zip",
        "icon": "bi bi-box-seam-fill",
        "badge": "ZIP • Clé en main",
        "color": "#7c3aed",
    },
    {
        "numero": "3*",
        "slug": "captures-modules",
        "titre": "Des captures d'écran de tous les modules",
        "description": (
            "11 captures HD historiques (PNG 1600×1000) couvrant Connexion, Accueil, Formations, "
            "Étudiants et Enseignants (anciens menus Auditeurs et Formateurs), Groupes, Séances, "
            "Chevauchements/Audit, Paramétrage, Simulation et Admin + Catalogue PDF."
        ),
        "filename": "03_captures_ecran_modules_SYGET_INJS.zip",
        "icon": "bi bi-images",
        "badge": "ZIP • 11 PNG + PDF",
        "color": "#0ea5e9",
        "alt_slug": "captures-catalogue-pdf",
        "alt_label": "Catalogue PDF",
        "alt_filename": "03_captures_modules/00_Catalogue_Captures_Modules_SYGET_INJS.pdf",
    },
    {
        "numero": "4*",
        "slug": "export-menus",
        "titre": "Un export de ses menus",
        "description": (
            "Export structuré de l'arborescence complète des menus SYGET-INJS : Menu principal, "
            "Sous-menus par module, Menus d'administration et Routes URL techniques."
        ),
        "filename": "04_export_menus_SYGET_INJS.xlsx",
        "icon": "bi bi-list-nested",
        "badge": "XLSX • 4 feuilles",
        "color": "#10b981",
        "alt_slug": "export-menus-zip",
        "alt_label": "Pack ZIP (XLSX+JSON+MD)",
        "alt_filename": "04_export_menus_SYGET_INJS.zip",
    },
    {
        "numero": "5*",
        "slug": "export-seances",
        "titre": "Le fichier d'export « séances »",
        "description": (
            "Fichier Excel officiel généré par SYGET (?format=seances, feuille « Séances ») : "
            "Module (titre), date_journee, N°, intitule, heure_debut, heure_fin, grade, groupe."
        ),
        "filename": "05_export_seances_SYGET_INJS.xlsx",
        "icon": "bi bi-file-earmark-spreadsheet-fill",
        "badge": "XLSX • Officiel",
        "color": "#16a34a",
    },
    {
        "numero": "6*",
        "slug": "exemples-seances-exportees",
        "titre": "Des exemples de séances exportées",
        "description": (
            "20 fichiers d'exemples historiques exportés dans les formats SYGET : Excel (séances, cours, "
            "enseignants, au format historique « formateurs »), PDF A4 Paysage, Synthèse DOCX UP, CSV, API JSON "
            "et archive multi-groupes."
        ),
        "filename": "06_exemples_seances_exportees_SYGET_INJS.zip",
        "icon": "bi bi-collection-fill",
        "badge": "ZIP • 20 exemples",
        "color": "#f59e0b",
    },
    {
        "numero": "7*",
        "slug": "documents-fonctionnement",
        "titre": "Des documents de fonctionnement",
        "description": (
            "Manuel complet de fonctionnement, d'utilisation et d'exploitation technique (Word DOCX + PDF illustrés), "
            "spécification métier détaillée, algorithme de génération, scoring salles et contrat OpenAPI."
        ),
        "filename": "07_documents_fonctionnement_SYGET_INJS.zip",
        "icon": "bi bi-journal-richtext",
        "badge": "ZIP • DOCX + PDF + Specs",
        "color": "#dc2626",
        "alt_slug": "manuel-pdf",
        "alt_label": "Manuel PDF seul",
        "alt_filename": "07c_Manuel_Fonctionnement_SYGET_INJS.pdf",
        "alt2_slug": "manuel-docx",
        "alt2_label": "Manuel Word (.docx)",
        "alt2_filename": "07b_Manuel_Fonctionnement_SYGET_INJS.docx",
    },
]

PACK_GLOBAL = {
    "slug": "tout-en-un",
    "filename": "00_PACK_COMPLET_7_LIVRABLES_SYGET_INJS.zip",
    "titre": "Télécharger les 7 livrables en une seule archive (.zip)",
}


def _livrables_dir() -> Path:
    """Répertoire des livrables téléchargeables.

    `settings.LIVRABLES_DIR` permet de le déplacer (recette, tests, stockage externe) sans
    dépendre de l'arborescence du code.
    """
    configure = getattr(settings, "LIVRABLES_DIR", "")
    return Path(configure) if configure else Path(settings.BASE_DIR) / "livrables_syget"


def _human_size(num_bytes: int) -> str:
    if num_bytes >= 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.2f} Mo"
    return f"{num_bytes / 1024:.1f} Ko"


def _build_slug_map() -> dict[str, Path]:
    base = _livrables_dir()
    mapping: dict[str, Path] = {
        PACK_GLOBAL["slug"]: base / PACK_GLOBAL["filename"],
    }
    for item in LIVRABLES_CATALOGUE:
        mapping[item["slug"]] = base / item["filename"]
        if item.get("alt_slug") and item.get("alt_filename"):
            mapping[item["alt_slug"]] = base / item["alt_filename"]
        if item.get("alt2_slug") and item.get("alt2_filename"):
            mapping[item["alt2_slug"]] = base / item["alt2_filename"]
    return mapping


class LivrablesIndexView(LoginRequiredMixin, View):
    """Page web listant les 7 livrables avec boutons de téléchargement direct."""

    template_name = "livrables/index.html"

    def get(self, request):
        base = _livrables_dir()
        items = []
        for entry in LIVRABLES_CATALOGUE:
            fp = base / entry["filename"]
            enriched = dict(entry)
            enriched["exists"] = fp.is_file()
            enriched["taille"] = _human_size(fp.stat().st_size) if fp.is_file() else "—"
            items.append(enriched)

        pack_fp = base / PACK_GLOBAL["filename"]
        pack_info = {
            **PACK_GLOBAL,
            "exists": pack_fp.is_file(),
            "taille": _human_size(pack_fp.stat().st_size) if pack_fp.is_file() else "—",
        }
        return render(
            request,
            self.template_name,
            {
                "livrables": items,
                "pack_global": pack_info,
            },
        )


class LivrableDownloadView(LoginRequiredMixin, View):
    """Téléchargement binaire direct (Content-Disposition: attachment) d'un livrable."""

    def get(self, request, slug: str):
        mapping = _build_slug_map()
        fp = mapping.get(slug)
        if fp is None or not fp.is_file():
            raise Http404("Fichier livrable introuvable.")
        mime_type, _ = mimetypes.guess_type(fp.name)
        return FileResponse(
            open(fp, "rb"),
            as_attachment=True,
            filename=fp.name,
            content_type=mime_type or "application/octet-stream",
        )
