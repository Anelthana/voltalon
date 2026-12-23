"""Voltalon face au réel français : chiffres publiés par d'autres, et comportement mesuré des batteries en service."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from . import marche, moteur
from .etudes import jours_simulables
from .execution import en_parallele, executer, memo
from .marche import etirer
from .modeles import PRODUITS, Actif
from .typage import Jour, Parametres, Resultat, Vecteur

JOURS_PAR_MOIS_MIN = 26
JOURS_PARC_MIN = 7
SERIES_RESERVES = ("fcr", "up", "dn", "act_up", "act_dn")


def _references() -> dict[str, Any]:
    return json.loads((Path(__file__).parent / "references.json").read_text("utf-8"))


def _observe(jours: list[Jour]) -> bool:
    """Au plus un jour sur dix avec une réserve modélisée (RTE a quelques trous)."""
    return sum(any(s in jour["modeles"] for s in SERIES_RESERVES) for jour in jours) <= len(jours) / 10


@memo
def calage(hyp: Parametres) -> Resultat:
    """Repère français 2 h face aux chiffres publiés, sur les seuls mois où les réserves sont observées."""
    references, actif = _references(), Actif().model_dump()
    puissance = actif["puissance_mw"]
    par_mois: dict[str, list[Jour]] = {}
    for jour in marche.preparer("FR", jours_simulables(actif), hyp):
        par_mois.setdefault(jour["date"].strftime("%Y-%m"), []).append(jour)
    mois = {nom: jours for nom, jours in par_mois.items() if len(jours) >= JOURS_PAR_MOIS_MIN and _observe(jours)}
    if not mois:
        raise ValueError("Il manque les prix de réserve français. Charge la France dans la page Données.")

    def simuler(actif: Parametres, hyp: Parametres, periode: list[str]) -> list[Vecteur]:
        return [revenus for revenus, _ in executer([(actif, hyp, mois[m], "central", None) for m in periode])]

    def produits_par_mw_an(revenus: Vecteur, realisation: float = 1.0) -> dict[str, float]:
        annuel = revenus.sum((0, 2)) / len(revenus) * 365 / puissance
        return {produit: float(valeur) * realisation for produit, valeur in zip(PRODUITS, annuel, strict=True)}

    revenus = dict(zip(mois, simuler(actif, hyp, list(mois)), strict=True))
    simules = {m: float(r.sum() / len(r) * 365 / puissance) for m, r in revenus.items()}
    mensuel = []
    for source in references["mensuel"]:
        points = [
            {"mois": m, "publie": publie, "voltalon": simules[m], "ecart": simules[m] / publie - 1}
            for m, publie in source["valeurs"].items()
            if m in simules
        ]
        mensuel.append({cle: source[cle] for cle in ("nom", "url", "note")} | {"points": points})
    annuel = []
    for source in references["annuel"]:
        periode = [m for m in mois if source["debut"] <= m <= source["fin"]]
        if not periode:
            continue
        produits = produits_par_mw_an(np.concatenate([revenus[m] for m in periode]))
        avec_leurs_regles = simuler(actif | source["actif"], hyp | source["hypotheses"], periode)
        regles = produits_par_mw_an(np.concatenate(avec_leurs_regles), source["realisation"])
        cles = ("nom", "url", "methode", "note", "total", "produits", "realisation")
        annuel.append(
            {cle: source[cle] for cle in cles}
            | {
                "mois": len(periode),
                "voltalon": sum(produits.values()),
                "voltalon_produits": produits,
                "regles": sum(regles.values()),
                "regles_produits": regles,
            }
        )
    return {
        "mois": [{"mois": m, "voltalon": valeur} for m, valeur in simules.items()],
        "mensuel": mensuel,
        "annuel": annuel,
    }


def _bilan_du_parc(charge: Vecteur, decharge: Vecteur, prix: Vecteur, puissance: float, energie: float) -> Resultat:
    """Indicateurs d'un parc. charge, decharge, prix : [jour, quart d'heure], en MW et €/MWh."""
    nb_jours, net = len(prix), decharge - charge
    profil = net.mean(0).reshape(24, 4).mean(1)
    return {
        "prix_charge": float((charge * prix).sum() / charge.sum()),
        "prix_decharge": float((decharge * prix).sum() / decharge.sum()),
        "rendement": float(decharge.sum() / charge.sum()),
        "cycles": float(decharge.sum() / 4 / nb_jours / energie),
        "valeur": float((net * prix).sum() / 4 / nb_jours * 365 / puissance),
        "profil": [float(x) for x in profil / np.abs(profil).max()],
    }


@memo
def parc_reel(hyp: Parametres) -> Resultat:
    """Le comportement mesuré de toutes les batteries françaises, face à Voltalon sur les mêmes jours et la même durée
    de stockage.

    éCO2mix ne voit presque que les batteries du réseau de transport : cycles et valeur sont rapportés à celles-là."""
    reference = _references()["parc"]
    energie = 10 * reference["energie_mwh"] / reference["puissance_mw"]
    actif = Actif(energie_mwh=energie).model_dump()
    observes, _ = marche.charger("FR")
    dates = [d for d in marche.dates("FR") if all(serie in observes[d] for serie in ("bat_c", "bat_d", "act_up"))]
    if len(dates) < JOURS_PARC_MIN:
        raise ValueError(
            "Il faut au moins 7 jours de mesures du parc français. Actualise la France dans la page Données."
        )
    jours = marche.preparer("FR", dates, hyp, actif["pv_mwc"])
    nb_lots = min(8, len(jours))
    lots = [(actif, hyp, jours[i::nb_lots]) for i in range(nb_lots)]
    simules = {jour["date"]: jour for lot in en_parallele(moteur.programmes, lots) for jour in lot}
    prix = np.array([etirer(jour["reel"]["da"], 96) for jour in jours])

    def mesure(serie: str) -> Vecteur:
        return np.array([etirer(observes[jour["date"]][serie], 96) for jour in jours])

    def simulation(serie: str) -> Vecteur:
        return np.array([etirer(simules[jour["date"]][serie], 96) for jour in jours])

    parc = _bilan_du_parc(mesure("bat_c"), mesure("bat_d"), prix, reference["puissance_mw"], reference["energie_mwh"])
    voltalon = _bilan_du_parc(
        simulation("charge"), simulation("decharge"), prix, actif["puissance_mw"], actif["energie_mwh"]
    )
    return {
        "jours": len(jours),
        "debut": str(dates[0]),
        "fin": str(dates[-1]),
        "prix_moyen": float(prix.mean()),
        "parc": parc,
        "voltalon": voltalon,
        "ref": reference,
        "correlation": float(np.corrcoef(parc["profil"], voltalon["profil"])[0, 1]),
    }
