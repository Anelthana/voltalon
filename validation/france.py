"""Quelle part de l'aFRR française les batteries livrent-elles ? Personne ne la publie ; ce script l'estime.

Quand RTE active l'aFRR, les batteries qui la fournissent changent de puissance au même moment. On relie donc, au quart
d'heure, la puissance nette de toutes les batteries (éCO2mix) aux volumes activés (RTE), en variations, en retirant le
profil habituel de la journée et l'effet du prix. éCO2mix donne une valeur instantanée et RTE une moyenne : la réponse
s'étale sur deux quarts d'heure, on additionne les deux.

éCO2mix ne voit presque que les batteries raccordées au réseau de transport : la réponse est donc rapportée à leur
puissance, puis comparée au plafond moyen (achats de RTE / puissance de tout le parc). Le script mesure aussi les cycles
réels, qui règlent `cout_usage`.

Relancer : python validation/france.py   (environ une minute ; complète les données françaises du logiciel)
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from voltalon import execution, marche
from voltalon.modeles import Actif, Hypotheses
from voltalon.typage import Resultat, Vecteur

REGIONS = f"{marche.ODRE}/eco2mix-regional-tr/exports/json"
EN_SERVICE = "codetechnologie='BATTE' and regime='En service'"
RETARDS = (-1, 0, 1, 2)  # -1 est un témoin : une batterie ne réagit pas à une activation future
RETARDS_RETENUS = [RETARDS.index(0), RETARDS.index(1)]
SERIES = ("bat_c", "bat_d", "tau_up", "tau_dn", "da")
JOURS_MIN = 30
TIRAGES = 500


class Mesures(NamedTuple):
    """Tableaux [jour, quart d'heure] ; puissances en MW, prix en €/MWh."""

    net: Vecteur  # décharge moins charge de toutes les batteries
    hausse: Vecteur  # aFRR activée
    baisse: Vecteur
    prix: Vecteur

    def jours(self, choix: Any) -> Mesures:
        return Mesures(*(tableau[choix] for tableau in self))


class Visibles(NamedTuple):
    """Batteries que éCO2mix montre."""

    mw: float
    mwh: float
    regions: dict[str, dict[str, float]]


# --- lecture ----------------------------------------------------------------------------------------------------


def lire_json(url: str, **parametres: str) -> Any:
    reponse = requests.get(url, params=parametres, timeout=100)
    reponse.raise_for_status()
    return reponse.json()


def batteries_visibles(debut: dt.date) -> Visibles:
    """Batteries du réseau de transport, dans les régions où éCO2mix montre une décharge."""
    decharge_max: dict[str, float] = {}
    for point in lire_json(
        REGIONS,
        select="code_insee_region,destockage_batterie",
        where=f"date_heure >= '{debut}T00:00:00Z' and destockage_batterie is not null",
    ):
        code = point["code_insee_region"]
        decharge_max[code] = max(decharge_max.get(code, 0.0), abs(float(point["destockage_batterie"])))
    regions: dict[str, dict[str, float]] = {}
    for site in lire_json(
        marche.API_REGISTRE,
        select="coderegion,region,gestionnaire,puismaxinstallee,energiestockable",
        where=EN_SERVICE,
    ):
        vide = {"transport_mw": 0.0, "transport_mwh": 0.0, "distribution_mw": 0.0}
        region = regions.setdefault(
            site["region"], vide | {"eco2mix_max_mw": decharge_max.get(site["coderegion"], 0.0)}
        )
        mw = float(site["puismaxinstallee"] or 0) / 1000
        if site["gestionnaire"] == "RTE":
            region["transport_mw"] += mw
            region["transport_mwh"] += float(site["energiestockable"] or 0) / 1000 if mw else 0
        else:
            region["distribution_mw"] += mw
    vues = [region for region in regions.values() if region["eco2mix_max_mw"] > 0]
    return Visibles(
        mw=sum(region["transport_mw"] for region in vues),
        mwh=sum(region["transport_mwh"] for region in vues),
        regions={
            nom: {cle: round(valeur, 1) for cle, valeur in region.items()} for nom, region in sorted(regions.items())
        },
    )


def rendement_registre() -> Resultat:
    """Énergie injectée / soutirée sur un an, pour les rares sites du registre qui publient les deux."""
    sites = lire_json(
        marche.API_REGISTRE,
        select="energieannuelleglissanteinjectee as i,energieannuelleglissantesoutiree as s",
        where="codetechnologie='BATTE' and energieannuelleglissantesoutiree > 0 "
        "and energieannuelleglissanteinjectee > 0 and datemiseenservice_date < date'2025-07-01'",
    )
    injectee, soutiree = (np.array([float(site[cle]) for site in sites]) for cle in ("i", "s"))
    return {
        "sites": len(sites),
        "pondere": round(float(injectee.sum() / soutiree.sum()), 3),
        "median": round(float(np.median(injectee / soutiree)), 3),
    }


def mesures_completes() -> tuple[list[dt.date], Mesures]:
    """Jours de 24 h où toutes les séries sont connues."""
    jours, _ = marche.charger("FR")
    dates = [d for d in sorted(jours) if all(s in jours[d] for s in SERIES) and len(jours[d]["ts"]) == 96]
    charge, decharge, hausse, baisse, prix = (np.array([jours[d][s] for d in dates]) for s in SERIES)
    offre = marche.OFFRE_AFRR_MW
    return dates, Mesures(decharge - charge, hausse * offre, baisse * offre, prix)


# --- estimation -------------------------------------------------------------------------------------------------


def reponse(mesures: Mesures, pas: int = 1) -> tuple[Vecteur, Vecteur]:
    """MW du parc par MW activé, à la hausse et à la baisse, pour chaque retard."""
    quarts = np.arange(max(RETARDS) + pas, 96 + min(RETARDS))

    def variation(serie: Vecteur, retard: int = 0) -> Vecteur:
        """Variation, moins sa moyenne à la même heure sur tous les jours."""
        ecart = serie[:, quarts - retard] - serie[:, quarts - retard - pas]
        return (ecart - ecart.mean(0)).ravel()

    explications = [
        *(variation(mesures.hausse, retard) for retard in RETARDS),
        *(-variation(mesures.baisse, retard) for retard in RETARDS),
        variation(mesures.prix),
    ]
    coefficients = np.linalg.lstsq(np.c_[tuple(explications)], variation(mesures.net), rcond=None)[0]
    nombre = len(RETARDS)
    return coefficients[:nombre], coefficients[nombre : 2 * nombre]


def part(mesures: Mesures, pas: int = 1) -> Vecteur:
    """Part des activations livrée par le parc : [hausse, baisse]."""
    return np.array([sum(sens[r] for r in RETARDS_RETENUS) for sens in reponse(mesures, pas)])


def lisser(serie: Vecteur) -> Vecteur:
    """Moyenne avec le quart d'heure précédent."""
    return np.c_[serie[:, :1], (serie[:, 1:] + serie[:, :-1]) / 2]


def arrondir(valeurs: Any, decimales: int = 3) -> Any:
    return np.round(valeurs, decimales).tolist()


def intervalle_95(tirages: Any, decimales: int = 3) -> Any:
    return arrondir(np.quantile(tirages, [0.025, 0.975], axis=0).T, decimales)


def valeur_de_l_energie(dates: list[dt.date], mesures: Mesures, visibles: Visibles, tirages: list[Vecteur]) -> Resultat:
    """Valeur de l'énergie, k€/MW/an. Réel reconstitué : aFRR livrée au prix de RTE, tout le reste au prix day-ahead."""
    hyp, observes = Hypotheses().model_dump(), marche.charger("FR")[0]
    jours = marche.preparer("FR", dates, hyp)
    simules = [dates.index(jour["date"]) for jour in jours]
    mesures, nombre = mesures.jours(simules), len(simules)
    prix_hausse, prix_baisse = (np.array([observes[dates[i]][s] for i in simules]) for s in ("act_up", "act_dn"))

    def reel(choix: Vecteur) -> tuple[float, float]:
        """Valeur au marché, puis de l'aFRR."""
        m = mesures.jours(choix)
        part_hausse, part_baisse = part(m)
        hors_afrr = m.net - part_hausse * lisser(m.hausse) + part_baisse * lisser(m.baisse)
        afrr = part_hausse * m.hausse * prix_hausse[choix] - part_baisse * m.baisse * prix_baisse[choix]

        def par_mw_an(euros: Vecteur) -> float:
            return float(euros.sum() / 4 / len(choix) * 365 / visibles.mw / 1e3)

        return par_mw_an(hors_afrr * m.prix), par_mw_an(afrr)

    choix = [tirage[tirage < nombre] for tirage in tirages]
    sommes_reelles = np.array([reel(c) for c in choix]).sum(1)
    actif = Actif(energie_mwh=10 * visibles.mwh / visibles.mw).model_dump()
    revenus, _ = execution.executer([(actif, hyp, jours, "central", None)])[0]
    par_jour = revenus.sum(2) * 36.5 / 1e3
    simule_marche, simule_afrr = par_jour[:, 0] + par_jour[:, 1], par_jour[:, 4]
    sommes_simulees = [(simule_marche + simule_afrr)[c].mean() for c in choix]
    marche_reel, afrr_reel = reel(np.arange(nombre))
    return {
        "unite": "k€/MW/an",
        "reel": {"marche": round(marche_reel, 1), "afrr": round(afrr_reel, 1)},
        "reel_somme_95": intervalle_95(sommes_reelles, 1),
        "simule": {"marche": round(float(simule_marche.mean()), 1), "afrr": round(float(simule_afrr.mean()), 1)},
        "ecart_somme_95": intervalle_95(sommes_reelles - sommes_simulees, 1),
    }


def retrouver_une_part_connue(mesures: Mesures, rng: np.random.Generator) -> list[Resultat]:
    """Parc d'un autre jour, plus une réponse connue : la méthode doit la retrouver."""
    reponse_unitaire, resultats = lisser(mesures.hausse) - lisser(mesures.baisse), []
    for injectee in (0.1, 0.3, 0.6):
        essais = [
            part(mesures._replace(net=mesures.net[rng.permutation(len(mesures.net))] + injectee * reponse_unitaire))
            for _ in range(20)
        ]
        resultats.append({"injectee": injectee, "retrouvee": arrondir(np.mean(essais, 0))})
    return resultats


def main() -> None:
    marche.synchroniser("FR")
    marche.synchroniser_reserves()
    marche.synchroniser_parc()
    marche.synchroniser_registre()
    dates, mesures = mesures_completes()
    nombre = len(dates)
    if nombre < JOURS_MIN:
        sys.exit(f"{nombre} jours complets : éCO2mix ne garde que deux mois, relance le logiciel régulièrement.")
    rng = np.random.default_rng(1)
    tirages = [rng.integers(0, nombre, nombre) for _ in range(TIRAGES)]
    part_connue = retrouver_une_part_connue(mesures, rng)
    melanges = [rng.permutation(nombre) for _ in range(TIRAGES)]
    autre_jour = [part(mesures._replace(hausse=mesures.hausse[i], baisse=mesures.baisse[i])) for i in melanges]

    observes, _ = marche.charger("FR")
    jours = [observes[d] for d in dates]
    achats = {s: np.mean([jour[s].mean() for jour in jours if s in jour]) for s in marche.VOLUMES.values()}
    achats_afrr = np.array([achats["q_up"], achats["q_dn"]])
    puissance_du_parc = float(np.mean([jour["parc"].mean() for jour in jours if "parc" in jour]))
    visibles, part_livree = batteries_visibles(dates[0]), part(mesures)
    plafond_par_mw, livree_par_mw = achats_afrr / puissance_du_parc, part_livree * achats_afrr / visibles.mw
    decharge_moyenne = np.mean([jour["bat_d"].mean() for jour in jours])
    energie_rendue, energie_prise = (sum(jour[s].sum() for jour in jours) for s in ("bat_d", "bat_c"))
    moitie = np.arange(nombre) < nombre // 2
    resultats = {
        "debut": str(dates[0]),
        "fin": str(dates[-1]),
        "jours": nombre,
        "part_hausse_baisse": arrondir(part_livree),
        "intervalle_95": intervalle_95([part(mesures.jours(tirage)) for tirage in tirages]),
        "par_retard": {"retards": RETARDS, "hausse_baisse": [arrondir(sens) for sens in reponse(mesures)]},
        "variations_30_min": arrondir(part(mesures, pas=2)),
        "premiere_moitie": arrondir(part(mesures.jours(moitie))),
        "seconde_moitie": arrondir(part(mesures.jours(~moitie))),
        "activations_d_un_autre_jour": intervalle_95(autre_jour),
        "part_connue": part_connue,
        "achats_mw": {serie: round(float(mw)) for serie, mw in achats.items()},
        "parc_mw": round(puissance_du_parc),
        "visible_mw": round(visibles.mw),
        "visible_mwh": round(visibles.mwh),
        "cycles_par_jour": round(float(decharge_moyenne * 24 / visibles.mwh), 3),
        "plafond_par_mw": arrondir(plafond_par_mw),
        "afrr_par_mw_visible": arrondir(livree_par_mw),
        "part_du_plafond": arrondir(livree_par_mw / plafond_par_mw),
        "regions": visibles.regions,
        "rendement_mesure": round(float(energie_rendue / energie_prise), 3),
        "rendement_registre": rendement_registre(),
        "energie": valeur_de_l_energie(dates, mesures, visibles, tirages),
    }
    texte = json.dumps(resultats, ensure_ascii=False, indent=1)
    (Path(__file__).parent / "resultats_france.json").write_text(texte + "\n", "utf-8")
    print(texte)


if __name__ == "__main__":
    main()
