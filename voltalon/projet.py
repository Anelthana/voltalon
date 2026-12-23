"""Projet de batterie : revenus de la première année, valorisation, choix de la durée, offres de tolling."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import numpy as np

from . import finance as fin
from . import marche
from .etudes import echantillon, part_modelisee
from .execution import executer, memo, niveau, tirages
from .modeles import PRODUITS
from .moteur import Tache
from .typage import Parametres, Resultat, Vecteur

NIVEAUX = (0.1, 0.3, 0.6, 1.0, 1.5)  # niveaux de prix des réserves pour lesquels le dispatch est ré-optimisé
NIVEAUX_TAILLE = (0.1, 0.4, 1.0)  # moins de points pour comparer des durées
INDICATEURS = ("van", "tri", "tri_fonds_propres", "retour", "dscr_min")


def _annee_type(revenus: Vecteur, indicateurs: Vecteur, k_reserve: float) -> dict[str, Any]:
    """Revenus annuels par famille, pour un niveau de prix des réserves."""
    annuel = revenus.sum(2).mean(0) * 365
    produits = dict(zip(PRODUITS, map(float, annuel), strict=True))
    return {
        "k": k_reserve,
        "energie": produits["DA"] + produits["ID"] + produits["aFRR énergie"],
        "reserve": produits["FCR"] + produits["aFRR capacité"],
        "pv": produits["PV"],
        "couts": produits["Coûts"],
        "cycles": float(indicateurs[:, 1].mean() * 365),
        "produits": produits,
        "total": float(annuel.sum()),
    }


@memo
def revenus_an1(actif: Parametres, hyp: Parametres, nb_tirages: int = 24) -> Resultat:
    """Central sur 73 jours de l'année écoulée, à plusieurs niveaux de réserves ; distribution sur 24 d'entre eux."""
    dates, profondeur = echantillon(actif)
    jours = marche.preparer(actif["zone"], dates, hyp, actif["pv_mwc"])
    un_sur_trois = jours[::3]
    taches: list[Tache] = [(actif, hyp, jours, "central", niveau(k)) for k in NIVEAUX]
    taches.append((actif, hyp, un_sur_trois, "central", None))
    taches += [(actif, hyp, un_sur_trois, "central", tirage) for tirage in tirages(nb_tirages)]
    resultats = executer(taches)
    nb_niveaux = len(NIVEAUX)
    grille = [_annee_type(*resultat, k) for k, resultat in zip(NIVEAUX, resultats[:nb_niveaux], strict=True)]
    base, reference = grille[NIVEAUX.index(1.0)], resultats[nb_niveaux][0].sum()
    ratios = [float(r.sum() / reference) if reference > 0 else 1.0 for r, _ in resultats[nb_niveaux + 1 :]]
    return {
        "base": base,
        "grille": grille,
        "ratios": ratios,
        "jours": len(jours),
        "profondeur": profondeur,
        "debut": str(dates[0]),
        "fin": str(dates[-1]),
        "part_modelisee": part_modelisee(jours, base["produits"]),
    }


def niveau_recent(zone: str, nb_jours: int = 60) -> float | None:
    """Prix observés des réserves sur les derniers jours, rapportés à ceux des 365 derniers. None sans prix réels."""
    jours, _ = marche.charger(zone)
    reserves = ("fcr", "up", "dn")
    sommes = [
        jour["fcr"].mean() + jour["up"].mean() + jour["dn"].mean()
        for _, jour in sorted(jours.items())
        if all(serie in jour for serie in reserves)
    ][-365:]
    if len(sommes) < 3 * nb_jours or np.mean(sommes) <= 0:
        return None
    return float(np.mean(sommes[-nb_jours:]) / np.mean(sommes))


def _resume(flux: Resultat) -> Resultat:
    return {cle: flux[cle] for cle in INDICATEURS}


@memo
def valorisation(actif: Parametres, hyp: Parametres, finance: Parametres) -> Resultat:
    """Rentabilité du projet : cas central, P10 et P90, trajectoires de prix et sensibilités."""
    annee = revenus_an1(actif, hyp)
    grille, ratios, puissance = annee["grille"], annee["ratios"], actif["puissance_mw"]
    central = fin.flux_actif(actif, finance, grille)

    def au_quantile(probabilite: float) -> Resultat:
        return fin.flux_actif(actif, finance, grille, float(np.quantile(ratios, probabilite)))

    scenarios = {}
    for nom in (*fin.SCENARIOS, "uniforme"):
        flux = fin.flux_actif(actif, finance | {"scenario": nom}, grille)
        revenus = [(ligne["energie"] + ligne["reserve"] + ligne["pv"]) / puissance for ligne in flux["flux"]]
        scenarios[nom] = _resume(flux) | {"revenus": revenus}
    niveau_actuel = niveau_recent(actif["zone"])
    recent = None
    if niveau_actuel:
        prix_actuels = {"scenario": "uniforme", "erosion_revenus": 0.0, "niveau_reserves": niveau_actuel}
        recent = _resume(fin.flux_actif(actif, finance | prix_actuels, grille)) | {"niveau": niveau_actuel}
    return {
        "central": central,
        "cas": {
            "P10": _resume(au_quantile(0.1)),
            "Central": _resume(central),
            "P90": _resume(au_quantile(0.9)),
        },
        "scenarios": scenarios,
        "recent": recent,
        "proba_van_positive": float(
            np.mean([fin.flux_actif(actif, finance, grille, ratio)["van"] > 0 for ratio in ratios])
        ),
        "sensibilites": fin.sensibilites(actif, finance, grille),
        "revenu_mw": annee["base"]["total"] / puissance,
        "grille": [{"k": point["k"], "revenu_mw": point["total"] / puissance} for point in grille],
        "revenus": {cle: annee[cle] for cle in ("base", "jours", "profondeur", "debut", "fin", "part_modelisee")},
    }


@memo
def dimensionner(
    actif: Parametres, hyp: Parametres, finance: Parametres, durees: Sequence[float], nb_jours: int = 73
) -> Resultat:
    """Compare des durées de stockage à puissance constante, dispatch ré-optimisé à trois niveaux de réserves."""
    dates, _ = echantillon(actif, nb_jours)
    jours, puissance = marche.preparer(actif["zone"], dates, hyp, actif["pv_mwc"]), actif["puissance_mw"]
    variantes = [actif | {"energie_mwh": puissance * duree} for duree in durees]
    resultats = executer([(v, hyp, jours, "central", niveau(k)) for v in variantes for k in NIVEAUX_TAILLE])
    nb_niveaux, options = len(NIVEAUX_TAILLE), []
    for i, (duree, variante) in enumerate(zip(durees, variantes, strict=True)):
        de_la_variante = resultats[nb_niveaux * i : nb_niveaux * (i + 1)]
        grille = [_annee_type(*r, k) for k, r in zip(NIVEAUX_TAILLE, de_la_variante, strict=True)]
        base, flux = grille[-1], fin.flux_actif(variante, finance, grille)
        options.append(
            {
                "duree": duree,
                "energie_mwh": variante["energie_mwh"],
                "revenu_mw": base["total"] / puissance,
                "cycles_an": base["cycles"],
                "van_mw": flux["van"] / puissance,
                "produits": {produit: valeur / puissance for produit, valeur in base["produits"].items()},
                **{cle: flux[cle] for cle in ("capex", "van", "tri", "tri_fonds_propres", "retour")},
            }
        )
    meilleure = max(options, key=lambda option: option["van"])["duree"]
    return {"options": options, "meilleure": meilleure, "jours": len(jours)}


@memo
def comparer_offres(
    actif: Parametres, hyp: Parametres, finance: Parametres, offres: Sequence[Parametres], horizon: int
) -> Resultat:
    """Offres de tolling et vente au marché, ramenées au même horizon."""
    annee = revenus_an1(actif, hyp)
    niveaux, facteurs_energie = fin.trajectoire(finance, horizon)
    revenus = []
    for k_reserve, facteur in zip(niveaux, facteurs_energie, strict=True):
        base = fin.a_niveau(annee["grille"], k_reserve)
        revenus.append((base["energie"] + base["couts"] + base["pv"]) * facteur + base["reserve"])
    marchand = [r * revenus[0] * finance["taux_realisation"] / actif["puissance_mw"] for r in annee["ratios"]]
    offres_classees = fin.tolling(
        offres,
        marchand,
        finance["taux_actualisation"],
        [revenu / revenus[0] for revenu in revenus],
        horizon,
        actif["disponibilite"],
        finance["commission_optimiseur"],
    )
    return {"offres": offres_classees, "horizon": horizon, "part_modelisee": annee["part_modelisee"]}
