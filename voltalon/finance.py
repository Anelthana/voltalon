"""Flux de trésorerie, indicateurs d'investissement et comparaison d'offres de tolling."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import numpy as np
from scipy.optimize import brentq

from .typage import Parametres, Resultat, Vecteur

# Trajectoires à long terme : années avant que les réserves atteignent leur plancher, plancher (part du niveau
# de départ), évolution annuelle des revenus d'énergie. Hypothèses de Voltalon, pas des prévisions publiées.
SCENARIOS: dict[str, dict[str, float]] = {
    "rapide": {"annees": 3, "plancher": 0.2, "energie": -0.02},
    "central": {"annees": 6, "plancher": 0.25, "energie": 0.0},
    "lent": {"annees": 12, "plancher": 0.4, "energie": 0.01},
}
PLUS_LENT = {"rapide": "lent", "central": "lent", "lent": "central", "uniforme": "lent"}
CHAMPS = ("energie", "reserve", "pv", "couts", "cycles")
PERTE_PV = 0.995  # part de la production solaire gardée d'une année à l'autre
SOH_MIN = 0.3

Grille = Sequence[dict[str, Any]]  # revenus annuels (€) et cycles pour plusieurs niveaux de réserves k, croissants


def trajectoire(finance: Parametres, nb_annees: int) -> tuple[Vecteur, Vecteur]:
    """Pour chaque année : niveau des prix de réserve et facteur appliqué aux revenus d'énergie."""
    annees = np.arange(nb_annees)
    if finance["scenario"] == "uniforme":
        erosion = (1 - finance["erosion_revenus"]) ** annees
        return erosion * finance["niveau_reserves"], erosion
    scenario = SCENARIOS[finance["scenario"]]
    avancement = np.minimum(annees / scenario["annees"], 1)
    niveaux = finance["niveau_reserves"] * (1 - (1 - scenario["plancher"]) * avancement)
    return niveaux, (1 + scenario["energie"]) ** annees


def a_niveau(grille: Grille, niveau: float) -> dict[str, float]:
    """Revenus de l'actif quand les réserves valent `niveau` fois leur prix actuel. La grille vient de dispatchs
    ré-optimisés : quand les réserves baissent, la batterie se reporte sur l'arbitrage."""
    niveaux = [point["k"] for point in grille]
    return {champ: float(np.interp(niveau, niveaux, [point[champ] for point in grille])) for champ in CHAMPS}


def van(flux: Sequence[float], taux: float) -> float:
    """Valeur actuelle nette ; le premier flux est à l'instant zéro."""
    return float(sum(montant / (1 + taux) ** annee for annee, montant in enumerate(flux)))


def tri(flux: Sequence[float]) -> float | None:
    """Taux de rentabilité interne. None quand les flux ne changent pas de signe ou qu'aucun taux entre -90 % et
    1000 % ne convient."""
    if not min(flux) < 0 < max(flux):
        return None
    if van(flux, -0.9) * van(flux, 10) >= 0:
        return None
    return float(brentq(lambda taux: van(flux, taux), -0.9, 10))


def retour(flux: Sequence[float]) -> float | None:
    """Années avant que le cumul redevienne positif."""
    cumul = 0.0
    for annee, montant in enumerate(flux):
        if annee and cumul < 0 <= cumul + montant:
            return round(annee - 1 + -cumul / montant, 2)
        cumul += montant
    return None


def annuite(capital: float, taux: float, nb_annees: int) -> float:
    return capital / nb_annees if taux == 0 else capital * taux / (1 - (1 + taux) ** -nb_annees)


def flux_actif(
    actif: Parametres, finance: Parametres, grille: Grille, k_revenu: float = 1.0, k_reserve: float = 1.0
) -> Resultat:
    """Flux annuels d'un projet et indicateurs. k_revenu et k_reserve multiplient tous les revenus, ou les réserves."""
    puissance_kw, energie_kwh = actif["puissance_mw"] * 1000, actif["energie_mwh"] * 1000
    nb_annees, realisation = finance["duree_ans"], finance["taux_realisation"]
    capex = (
        energie_kwh * finance["capex_kwh"]
        + puissance_kw * finance["capex_kw"]
        + actif["pv_mwc"] * 1000 * finance["capex_pv_kwc"]
    )
    dette = capex * finance["part_dette"]
    duree_dette = min(finance["duree_dette"], nb_annees)
    service = annuite(dette, finance["taux_dette"], duree_dette) if dette else 0.0
    niveaux, facteurs_energie = trajectoire(finance, nb_annees)
    soh, reste_du, amortissement_ajoute = 1.0, dette, 0.0
    lignes: list[dict[str, Any]] = []
    for annee in range(1, nb_annees + 1):
        investissement = 0.0
        if annee == finance["annee_augmentation"]:
            investissement = (1 - soh) * energie_kwh * finance["cout_augmentation_kwh"]
            soh, amortissement_ajoute = 1.0, investissement / (nb_annees - annee + 1)
        base = a_niveau(grille, niveaux[annee - 1] * k_reserve)
        facteur = facteurs_energie[annee - 1] * k_revenu * realisation
        # L'énergie suit le SoH ; les réserves, vendues en puissance, n'en perdent que la moitié.
        energie = (base["energie"] + base["couts"]) * soh * facteur
        reserve = base["reserve"] * (1 + soh) / 2 * k_revenu * realisation
        pv = base["pv"] * PERTE_PV ** (annee - 1) * facteur
        brut = energie + reserve + pv
        commission = max(brut, 0) * finance["commission_optimiseur"]
        opex = puissance_kw * finance["opex_kw_an"] * (1 + finance["inflation_opex"]) ** (annee - 1)
        ebitda = brut - commission - opex
        rembourse = annee <= duree_dette
        interets = reste_du * finance["taux_dette"] if rembourse else 0.0
        service_annee = service if rembourse else 0
        amortissement = capex / nb_annees
        if annee >= finance["annee_augmentation"] > 0:
            amortissement += amortissement_ajoute
        impot = max(ebitda - amortissement, 0) * finance["impot"]
        impot_apres_interets = max(ebitda - amortissement - interets, 0) * finance["impot"]
        lignes.append(
            {
                "annee": annee,
                "soh": soh,
                "niveau_reserves": float(niveaux[annee - 1] * k_reserve),
                "energie": energie,
                "reserve": reserve,
                "pv": pv,
                "commission": -commission,
                "opex": -opex,
                "ebitda": ebitda,
                "investissement": -investissement,
                "impot": -impot,
                "flux_projet": ebitda - impot - investissement,
                "service_dette": -service_annee,
                "flux_fonds_propres": ebitda - impot_apres_interets - investissement - service_annee,
                "dscr": (ebitda - impot_apres_interets) / service if service_annee else None,
            }
        )
        reste_du -= service_annee - interets
        usure = finance["degradation_1000_cycles"] * base["cycles"] * soh / 1000
        soh = max(soh - finance["degradation_calendaire"] - usure, SOH_MIN)
    projet = [-capex] + [ligne["flux_projet"] for ligne in lignes]
    fonds_propres = [-(capex - dette)] + [ligne["flux_fonds_propres"] for ligne in lignes]
    return {
        "capex": capex,
        "van": van(projet, finance["taux_actualisation"]),
        "tri": tri(projet),
        "tri_fonds_propres": tri(fonds_propres),
        "retour": retour(projet),
        "dscr_min": min((ligne["dscr"] for ligne in lignes if ligne["dscr"] is not None), default=None),
        "flux": lignes,
        "projet": projet,
    }


def sensibilites(actif: Parametres, finance: Parametres, grille: Grille) -> list[Resultat]:
    """Variation de la VAN pour chaque facteur, dans le sens défavorable puis favorable. Le plus fort d'abord."""
    reference = flux_actif(actif, finance, grille)["van"]

    def ecart(change: Parametres | None = None, k_revenu: float = 1.0, k_reserve: float = 1.0) -> float:
        return flux_actif(actif, finance | (change or {}), grille, k_revenu, k_reserve)["van"] - reference

    def fois(facteur: float, *champs: str) -> Parametres:
        return {champ: finance[champ] * facteur for champ in champs}

    capex = ("capex_kwh", "capex_kw", "capex_pv_kwc")
    usure = ("degradation_calendaire", "degradation_1000_cycles")
    taux = finance["taux_actualisation"]
    effets = [
        ("Revenus ±20 %", ecart(k_revenu=0.8), ecart(k_revenu=1.2)),
        ("Prix des réserves ±50 %", ecart(k_reserve=0.5), ecart(k_reserve=1.5)),
        ("CAPEX ±20 %", ecart(fois(1.2, *capex)), ecart(fois(0.8, *capex))),
        (
            "Taux d'actualisation ±2 pts",
            ecart({"taux_actualisation": taux + 0.02}),
            ecart({"taux_actualisation": max(taux - 0.02, 0)}),
        ),
        (
            "Saturation : rapide ou lente",
            ecart({"scenario": "rapide"}),
            ecart({"scenario": PLUS_LENT[finance["scenario"]]}),
        ),
        ("OPEX ±20 %", ecart(fois(1.2, "opex_kw_an")), ecart(fois(0.8, "opex_kw_an"))),
        ("Dégradation ±30 %", ecart(fois(1.3, *usure)), ecart(fois(0.7, *usure))),
    ]
    resultats = [{"facteur": nom, "bas": bas, "haut": haut} for nom, bas, haut in effets]
    return sorted(resultats, key=lambda x: -max(abs(x["bas"]), abs(x["haut"])))


def tolling(
    offres: Sequence[Parametres],
    marchand: Sequence[float],
    taux: float,
    profil: Sequence[float],
    horizon: int,
    disponibilite: float,
    commission: float,
) -> list[Resultat]:
    """Ramène chaque offre au même horizon : contrat, puis vente au marché jusqu'au terme.

    marchand : tirages du revenu marchand an 1, €/MW/an, coûts et disponibilité déduits.
    profil : évolution annuelle du revenu marchand, 1 en an 1.
    """
    annees = np.arange(horizon)
    marche = np.asarray(marchand, float)[:, None] * np.asarray(profil, float)[:horizon]  # [tirage, année]
    au_marche = marche * (1 - commission)
    actualisation = (1 + taux) ** -(annees + 1.0)

    def bilan(nom: str, contrat: str, revenus: Vecteur, duree: int, garanti: Vecteur) -> Resultat:
        valeurs = revenus @ actualisation
        equivalents = valeurs / actualisation.sum()
        van_p50 = float(np.quantile(valeurs, 0.5))
        return {
            "nom": nom,
            "type": contrat,
            "duree_ans": duree,
            "p10": float(np.quantile(equivalents, 0.1)),
            "p50": float(np.quantile(equivalents, 0.5)),
            "p90": float(np.quantile(equivalents, 0.9)),
            "van_p50": van_p50,
            "annuel": [float(x) for x in np.quantile(revenus, 0.5, axis=0)],
            "part_garantie": float(garanti @ actualisation / max(van_p50, 1e-9)),
        }

    resultats = [bilan("Vente au marché", "marché", au_marche, 0, np.zeros(horizon))]
    for offre in offres:
        points_manquants = max(offre["dispo_garantie"] - disponibilite, 0) * 100
        apres_penalite = max(1 - points_manquants * offre["penalite"] / 100, 0)
        fixe = offre["fixe_eur_mw_an"] * (1 + offre["indexation"]) ** annees * apres_penalite
        part = offre["part_proprietaire"]
        if offre["type"] == "fixe":
            contrat, garanti = np.broadcast_to(fixe, marche.shape), fixe
        elif offre["type"] == "plancher":
            contrat, garanti = fixe + part * np.maximum(marche - fixe, 0), fixe
        else:
            contrat, garanti = part * marche, np.zeros(horizon)
        sous_contrat = annees < offre["duree_ans"]
        revenus = np.where(sous_contrat, contrat, au_marche)
        resultats.append(bilan(offre["nom"], offre["type"], revenus, offre["duree_ans"], garanti * sous_contrat))
    reference = resultats[0]["p50"]
    for resultat in resultats:
        resultat["ecart_marche"] = resultat["p50"] - reference
    return sorted(resultats, key=lambda x: -x["p50"])
