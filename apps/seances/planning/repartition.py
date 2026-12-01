"""Répartition temporelle des séances d'un module (décision C2).

Le générateur plaçait historiquement les heures d'un module sur les premiers jours
disponibles : correct sur le volume, pédagogiquement faux. Ce module fournit la
stratégie de répartition, indépendante de toute dépendance Django pour rester
testable seule.

Trois modes :
- ``REGULIER`` (défaut) : une séance par semaine au plus, réparties sur toute la
  fenêtre de programmation ;
- ``SEMI_INTENSIF`` : plusieurs séances par semaine, sans concentration sur un jour ;
- ``INTENSIF`` : regroupement autorisé, uniquement sur demande explicite.

Les valeurs par défaut de chaque mode sont des **paramètres de configuration**, pas
des règles institutionnelles INJS : elles sont surchargeables par formation et par
module (voir ``ParametreGeneral``/``ParametreFormation`` et ``FormationModule``).

La fonction ``proposer_dates`` ne supprime ni n'invente aucune date : elle renvoie une
permutation des dates utilisables, les dates cibles d'abord, puis le reste par ordre
chronologique. Un créneau cible indisponible fait donc simplement glisser la séance
vers la date suivante, sans perte de volume.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import Iterable, Optional, Sequence

MODE_REGULIER = "REGULIER"
MODE_SEMI_INTENSIF = "SEMI_INTENSIF"
MODE_INTENSIF = "INTENSIF"

MODE_CHOICES = (
    (MODE_REGULIER, "Régulier (répartition sur la fenêtre)"),
    (MODE_SEMI_INTENSIF, "Semi-intensif (plusieurs séances par semaine)"),
    (MODE_INTENSIF, "Intensif (regroupement explicitement demandé)"),
)

MODES_VALIDES = frozenset({MODE_REGULIER, MODE_SEMI_INTENSIF, MODE_INTENSIF})

VALEURS_PAR_MODE: dict[str, dict[str, int]] = {
    # 0 sur un plafond signifie « pas de plafond propre au module » : le plafond
    # du groupe (max_seances_par_jour_defaut) continue de s'appliquer.
    MODE_REGULIER: {"max_par_jour": 1, "max_par_semaine": 1, "intervalle_min_jours": 0},
    MODE_SEMI_INTENSIF: {"max_par_jour": 2, "max_par_semaine": 3, "intervalle_min_jours": 1},
    MODE_INTENSIF: {"max_par_jour": 0, "max_par_semaine": 0, "intervalle_min_jours": 0},
}


def normaliser_mode(valeur: Optional[str]) -> str:
    """Retourne un mode connu ; toute valeur vide ou inconnue retombe sur ``REGULIER``."""
    brut = (valeur or "").strip().upper()
    return brut if brut in MODES_VALIDES else MODE_REGULIER


@dataclass(frozen=True)
class RegleRepartition:
    """Règle de répartition applicable à un module, et son origine."""

    mode: str
    max_par_jour: int
    max_par_semaine: int
    intervalle_min_jours: int
    origine: str = "mode"

    @property
    def intensif(self) -> bool:
        return self.mode == MODE_INTENSIF

    def as_dict(self) -> dict:
        return {
            "mode": self.mode,
            "max_par_jour": self.max_par_jour,
            "max_par_semaine": self.max_par_semaine,
            "intervalle_min_jours": self.intervalle_min_jours,
            "origine": self.origine,
        }

    def libelle(self) -> str:
        if self.intensif:
            return "intensif (regroupement demandé)"
        plafond_jour = self.max_par_jour or "plafond du groupe"
        plafond_semaine = self.max_par_semaine or "sans plafond"
        return f"{self.mode} — {plafond_jour} séance(s)/jour, {plafond_semaine} séance(s)/semaine"


def resoudre_regle(
    *,
    mode_module: Optional[str] = None,
    mode_parametres: Optional[str] = None,
    max_par_jour: Optional[int] = None,
    max_par_semaine: Optional[int] = None,
    intervalle_min_jours: Optional[int] = None,
) -> RegleRepartition:
    """Résout la règle effective d'un module.

    Priorité : le mode du module prime sur celui des paramètres ; les plafonds
    explicitement fixés (> 0) priment sur les valeurs du mode, 0 signifiant « suivre
    le mode ». Un module marqué intensif n'hérite jamais des plafonds d'un autre mode.
    """
    mode_module_normalise = (mode_module or "").strip().upper()
    mode = normaliser_mode(mode_module_normalise or mode_parametres)
    origine = "module" if mode_module_normalise in MODES_VALIDES else "parametres"
    defauts = dict(VALEURS_PAR_MODE[mode])

    if mode == MODE_INTENSIF:
        # Un regroupement demandé ne doit pas être bridé par des plafonds hérités :
        # seuls les créneaux du groupe (matin/soir, max_seances_par_jour) limitent.
        return RegleRepartition(
            mode=mode,
            max_par_jour=0,
            max_par_semaine=0,
            intervalle_min_jours=0,
            origine=origine,
        )

    for cle, valeur in (
        ("max_par_jour", max_par_jour),
        ("max_par_semaine", max_par_semaine),
        ("intervalle_min_jours", intervalle_min_jours),
    ):
        if valeur is not None and int(valeur) > 0:
            defauts[cle] = int(valeur)

    return RegleRepartition(mode=mode, origine=origine, **defauts)


def _semaine(date: datetime.date) -> tuple[int, int]:
    annee, numero, _ = date.isocalendar()
    return annee, numero


def _grouper_par_semaine(dates: Sequence[datetime.date]) -> dict[tuple[int, int], list[datetime.date]]:
    groupes: dict[tuple[int, int], list[datetime.date]] = {}
    for date in sorted(dates):
        groupes.setdefault(_semaine(date), []).append(date)
    return groupes


def _quotas(nb_semaines: int, nb_seances: int, max_par_semaine: int) -> list[int]:
    """Répartit ``nb_seances`` séances sur ``nb_semaines`` sans dépasser le plafond.

    Premier tour : une séance par semaine en parcourant les semaines espacées, pour
    éviter de saturer les premières. Tours suivants : une séance de plus par semaine,
    dans la limite du plafond, jusqu'à épuisement du volume.
    """
    if nb_semaines <= 0 or nb_seances <= 0:
        return []
    plafond = max_par_semaine if max_par_semaine > 0 else nb_seances
    quotas = [0] * nb_semaines
    ordre = _semaines_espacees(nb_semaines, min(nb_seances, nb_semaines))
    restant = nb_seances
    while restant > 0:
        progresse = False
        for index in ordre:
            if restant == 0:
                break
            if quotas[index] < plafond:
                quotas[index] += 1
                restant -= 1
                progresse = True
        if not progresse:
            break
    return quotas


def _semaines_espacees(nb_semaines: int, k: int) -> list[int]:
    """Indices de ``k`` semaines réparties régulièrement sur ``nb_semaines``."""
    if k <= 0 or nb_semaines <= 0:
        return []
    if k >= nb_semaines:
        return list(range(nb_semaines))
    if k == 1:
        return [0]
    pas = (nb_semaines - 1) / (k - 1)
    indices = sorted({round(i * pas) for i in range(k)})
    index = 0
    while len(indices) < k:  # pragma: no cover - filet de sécurité numérique
        if index not in indices:
            indices.append(index)
            indices.sort()
        index += 1
    return indices


def _choisir_dans_semaine(
    jours: Sequence[datetime.date],
    quota: int,
    *,
    intervalle_min_jours: int,
    derniere_date: Optional[datetime.date],
) -> list[datetime.date]:
    """Choisit ``quota`` jours dans une semaine, espacés et loin de la séance précédente."""
    jours = list(jours)
    if quota <= 0 or not jours:
        return []
    if quota == 1:
        return [max(jours, key=lambda jour: _eloignement(jour, derniere_date))]

    choisis: list[datetime.date] = []
    pas = max(1, len(jours) // quota)
    for index in range(0, len(jours), pas):
        if len(choisis) == quota:
            break
        candidat = jours[index]
        if derniere_date is not None and intervalle_min_jours > 0:
            candidat = min(
                (jour for jour in jours if jour not in choisis),
                key=lambda jour: (
                    abs((jour - derniere_date).days) < intervalle_min_jours,
                    -(jour - derniere_date).days,
                ),
                default=candidat,
            )
        if candidat not in choisis:
            choisis.append(candidat)
        derniere_date = candidat
    for jour in jours:
        if len(choisis) == quota:
            break
        if jour not in choisis:
            choisis.append(jour)
    return sorted(choisis)[:quota]


def _eloignement(jour: datetime.date, reference: Optional[datetime.date]) -> tuple[int, int]:
    """Clé de préférence : le jour le plus loin de la séance précédente, puis le plus tôt."""
    if reference is None:
        return (0, -jour.toordinal())
    return (abs((jour - reference).days), -jour.toordinal())


def proposer_dates(
    dates_utilisables: Iterable[datetime.date],
    *,
    nb_seances: int,
    regle: RegleRepartition,
) -> tuple[list[datetime.date], dict]:
    """Ordonne les dates candidates : cibles de répartition d'abord, reste ensuite.

    Retourne ``(dates_ordonnees, trace)``. ``dates_ordonnees`` contient exactement les
    mêmes dates que l'entrée, sans doublon ; ``trace`` documente la stratégie retenue
    pour le journal et la prévisualisation.
    """
    dates = sorted(set(dates_utilisables))
    trace: dict = {
        "mode": regle.mode,
        "regle": regle.as_dict(),
        "nb_dates_utilisables": len(dates),
        "nb_seances_demandees": max(0, int(nb_seances)),
        "cibles": [],
        "degrade": False,
        "raison_degradation": "",
    }
    if not dates or nb_seances <= 0:
        return dates, trace

    if regle.intensif:
        trace["cibles"] = [jour.isoformat() for jour in dates[:nb_seances]]
        trace["raison_degradation"] = ""
        return dates, trace

    semaines = _grouper_par_semaine(dates)
    cles = list(semaines.keys())
    quotas = _quotas(len(cles), int(nb_seances), regle.max_par_semaine)
    if len(cles) < int(nb_seances):
        trace["degrade"] = True
        trace["raison_degradation"] = (
            f"{len(cles)} semaine(s) utile(s) pour {nb_seances} séance(s) : "
            "répartition hebdomadaire impossible sans regrouper"
        )

    cibles: list[datetime.date] = []
    derniere: Optional[datetime.date] = None
    plafond_jour = regle.max_par_jour if regle.max_par_jour > 0 else 0
    par_jour: dict[datetime.date, int] = {}
    for index, cle in enumerate(cles):
        quota = quotas[index] if index < len(quotas) else 0
        choisis = _choisir_dans_semaine(
            semaines[cle],
            quota,
            intervalle_min_jours=regle.intervalle_min_jours,
            derniere_date=derniere,
        )
        for jour in choisis:
            if plafond_jour > 0 and par_jour.get(jour, 0) >= plafond_jour:
                continue
            par_jour[jour] = par_jour.get(jour, 0) + 1
            cibles.append(jour)
            derniere = jour

    cibles = sorted(set(cibles))
    trace["cibles"] = [jour.isoformat() for jour in cibles]
    # Filet de sécurité : avec les quotas calculés ci-dessus, cette branche n'est pas
    # atteinte (la dégradation est déjà expliquée plus haut). Elle protège une refonte
    # future du calcul des quotas, qui pourrait rendre la perte silencieuse.
    if len(cibles) < int(nb_seances) and not trace["raison_degradation"]:
        trace["degrade"] = True
        trace["raison_degradation"] = (
            f"{len(cibles)} date(s) cible(s) pour {nb_seances} séance(s) : "
            "le reste sera placé sur les dates suivantes"
        )

    reste = [jour for jour in dates if jour not in set(cibles)]
    return [*cibles, *reste], trace


def mesurer_repartition(dates_placees: Sequence[datetime.date]) -> dict:
    """Mesure l'étalement effectif d'un module : semaines couvertes et densité."""
    dates = sorted(set(dates_placees))
    if not dates:
        return {
            "nb_seances": 0,
            "nb_semaines_couvertes": 0,
            "max_seances_par_semaine": 0,
            "max_seances_par_jour": 0,
            "etale": True,
        }
    semaines = _grouper_par_semaine(dates)
    par_jour: dict[datetime.date, int] = {}
    for date in dates_placees:
        par_jour[date] = par_jour.get(date, 0) + 1
    max_semaine = max(len(jours) for jours in semaines.values())
    max_jour = max(par_jour.values())
    return {
        "nb_seances": len(dates_placees),
        "nb_semaines_couvertes": len(semaines),
        "max_seances_par_semaine": max_semaine,
        "max_seances_par_jour": max_jour,
        "etale": len(semaines) > 1 or len(dates_placees) <= 1,
    }
