"""Voltalon face au revenu de vraies batteries britanniques.

    python validation/grande_bretagne.py

Mesure le revenu de chaque batterie, chaque jour, avec voltalon/mesure.py, simule les mêmes jours, puis écrit
validation/resultats.json et voltalon/britannique.json. Environ deux heures de téléchargement la première fois
(une quinzaine de secondes par jour, gardées dans data/britannique), trois minutes ensuite.

Deux périodes, sans jour en commun :
- « reglage », avril à décembre 2026 : sert à choisir le modèle « projet » et ses deux coefficients ;
- « test », novembre 2025 à mars 2026 : téléchargée et ouverte seulement une fois la forme du modèle figée, le
  23 décembre 2026.
Deux modèles : « projet » (voltalon/britannique.py) et « standard », le moteur des autres pays.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
from scipy.optimize import nnls

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from voltalon import britannique as gb
from voltalon import mesure, moteur
from voltalon.britannique import UN_JOUR
from voltalon.mesure import Fiches
from voltalon.modeles import Actif, Hypotheses
from voltalon.moteur import Tache
from voltalon.prevision import marcher
from voltalon.typage import Jour, Prix, Resultat, Vecteur

PERIODES = {
    "reglage": (dt.date(2026, 4, 1), dt.date(2026, 12, 14)),
    "test": (dt.date(2025, 11, 15), dt.date(2026, 3, 31)),
}
FIN_DE_SELECTION = dt.date(2026, 11, 30)  # les batteries sont choisies, et leur durée mesurée, d'avril à novembre
HISTORIQUE = 77  # jours de prix avant le premier jour simulé par le modèle standard
DUREES = (0.5, 0.75, 1, 1.25, 1.5, 2, 2.25, 2.5, 3)  # heures nominales simulées par le modèle standard, on interpole
RENDEMENT = 0.85
JOURS_PAR_LOT, PROCESSUS = 32, 6
NB_POSTES_ENERGIE = 3  # les premiers de mesure.POSTES ; les suivants sont des réserves
RESERVES_DU_STANDARD = slice(2, 4)  # FCR et capacité aFRR, dans l'ordre des produits du moteur


class Encheres(NamedTuple):
    """Ce qu'un opérateur voit des marchés, un jour donné."""

    prix_du_jour: list[tuple[str, float]]  # (instant, £/MWh)
    reserves: set[tuple[str, float, str]]  # (produit, £/MW/h, début)


class Periode(NamedTuple):
    """Mesures de toutes les batteries sur une période."""

    jours: list[dt.date]
    revenus: Vecteur  # [poste, batterie, jour], £
    compteurs: Vecteur  # [batterie, jour, demi-heure], MWh
    veille: list[Vecteur]  # prix horaires de la veille, un tableau par jour
    encheres: list[Encheres]
    puissance_max: Vecteur  # [batterie, jour], MW, au programme ou aux enchères


def arrondi(valeur: Any) -> float:
    return round(float(valeur), 3)


def jours_entre(premier: dt.date, dernier: dt.date) -> list[dt.date]:
    return [premier + i * UN_JOUR for i in range((dernier - premier).days + 1)]


# --- réel -------------------------------------------------------------------------------------------------------


def mesurer(jours: list[dt.date], fiches: Fiches) -> Periode:
    revenus, compteurs, veille, encheres, puissance_max = [], [], [], [], []
    for jour in jours:
        brut = mesure.lire(jour, fiches)
        donnees = mesure.tableaux(brut, jour, fiches)
        postes = mesure.calculer(**donnees)
        revenus.append([postes[poste].sum(1) for poste in mesure.POSTES])
        compteur = donnees["compteur"][:, :48]  # 46 demi-heures au passage à l'heure d'été : complétées par zéro
        compteurs.append(np.pad(compteur, ((0, 0), (0, 48 - compteur.shape[1]))))
        prix = np.where(np.isnan(donnees["veille"]), donnees["jour"], donnees["veille"])
        veille.append(prix.reshape(-1, 2).mean(1))
        puissance_max.append(np.maximum(abs(donnees["pn"]).max(1) * 2, donnees["mw_reserves"].max((1, 2))))
        reserves = {(produit, prix, debut) for _, produit, _, prix, debut in brut["reserves"]}
        encheres.append(Encheres(brut["jour"], reserves))
    return Periode(
        jours,
        np.array(revenus).transpose(1, 2, 0),
        np.array(compteurs).transpose(1, 0, 2),
        veille,
        encheres,
        np.array(puissance_max).T,
    )


def puissances_a_corriger(fiches: Fiches, puissance_max: Vecteur) -> dict[str, float]:
    """Puissances que la batterie dépasse de plus de 10 %, ou n'approche jamais à 12 % près. On retient sa 5e plus
    haute journée, au programme ou aux enchères, pour écarter une valeur isolée."""
    atteintes = np.sort(puissance_max, 1)[:, -5]
    return {
        batterie: round(float(mw), 1)
        for (batterie, fiche), mw in zip(fiches.items(), atteintes, strict=True)
        if mw and not 0.88 <= mw / fiche["mw"] <= 1.1
    }


def actives(compteurs: Vecteur, mw: Vecteur) -> Vecteur:
    """Batteries dont le compteur est complet et qui bougent au moins neuf jours sur dix."""
    energie = np.nan_to_num(compteurs)
    complet = np.isnan(compteurs).mean((1, 2)) < 0.02
    bouge = (abs(energie).sum(2) > 0.05 * mw[:, None]).mean(1) > 0.9
    return complet & bouge & (energie.max((1, 2)) > 0) & (energie.min((1, 2)) < 0)


def duree_utile(compteur: Vecteur, mw: float) -> float:
    """Plus longue décharge nette en 48 h, faute de fiche technique publique."""
    cumul = np.r_[0, np.cumsum(np.nan_to_num(compteur).ravel())]
    fenetres = [cumul[debut : debut + 97] for debut in range(0, len(cumul) - 49, 48)]
    return np.quantile([(f - np.minimum.accumulate(f)).max() for f in fenetres], 0.98) / mw


def historique(periode: Periode, fiches: Fiches, mw: Vecteur) -> dict[str, dict[str, list[int]]]:
    """Revenu mesuré par mois complet, en £/MW/an et par poste, pour chaque batterie active ce mois-là."""
    mois_du_jour = np.array([f"{jour:%Y-%m}" for jour in periode.jours])
    resultat: dict[str, dict[str, list[int]]] = {batterie: {} for batterie in fiches}
    for mois in np.unique(mois_du_jour):
        du_mois = mois_du_jour == mois
        premier = dt.date.fromisoformat(f"{mois}-01")
        if du_mois.sum() != ((premier + 32 * UN_JOUR).replace(day=1) - premier).days:
            continue
        for i, batterie in enumerate(fiches):
            revenus, compteur = periode.revenus[:, i, du_mois], periode.compteurs[i, du_mois]
            if (abs(revenus).sum(0) > 0).mean() > 0.9 and np.isnan(compteur).mean() < 0.05:
                resultat[batterie][str(mois)] = [round(float(x)) for x in revenus.mean(1) * 365 / mw[i]]
    return resultat


# --- modèle « projet » ------------------------------------------------------------------------------------------


def reserves_des_autres(reserves: Vecteur, mw: Vecteur, utiles: Vecteur) -> Vecteur:
    """Pour chaque batterie, ce que les autres batteries de même type ont obtenu ce jour-là, en £ par MW."""
    types = np.array([gb.longue(utile) for utile in utiles])
    poids = mw[None] * (types[:, None] == types[None]) * (1 - np.eye(len(mw)))
    return poids @ reserves / poids.sum(1)[:, None]


def regler(energie: Vecteur, facteurs: Vecteur, mw: Vecteur) -> Vecteur:
    """Deux coefficients positifs, communs à toutes les batteries : revenu d'énergie du parc = coefficients . facteurs.

    facteurs : [facteur, batterie, jour]."""
    du_parc = mw @ energie / mw.sum()
    facteurs_du_parc = np.einsum("i,fij->fj", mw, facteurs) / mw.sum()
    echelle = np.sqrt(np.maximum(abs(du_parc), 60))  # les jours très chers ne doivent pas tout décider
    return nnls((facteurs_du_parc / echelle).T, du_parc / echelle)[0]


# --- modèle « standard » ----------------------------------------------------------------------------------------


def prix_et_reserves(
    encheres: Sequence[Encheres], jours: list[dt.date]
) -> tuple[dict[dt.date, Prix], dict[dt.date, Prix]]:
    """Prix au quart d'heure et réserves par bloc, sur des jours EFA (23 h à 23 h)."""
    prix: dict[int, float] = {}
    reserves: dict[int, dict[str, float]] = {}
    for jour_publie in encheres:
        prix.update({int(gb.instant(debut).timestamp()): valeur for debut, valeur in jour_publie.prix_du_jour})
        for produit, valeur, debut in jour_publie.reserves:
            if produit[:2] in gb.FREQUENCE:
                reserves.setdefault(int(gb.instant_utc(debut).timestamp()), {})[produit] = valeur
    prix_par_jour, reserves_par_jour = {}, {}
    demi_heures = np.arange(48)
    for jour in jours:
        debut_efa, fin_efa = (
            int(dt.datetime.combine(d, dt.time(23), gb.LONDRES).timestamp()) for d in (jour - UN_JOUR, jour)
        )
        connus = [prix.get(instant) for instant in range(debut_efa, fin_efa, 1800)]
        if len(connus) != 48 or connus.count(None) > 2:
            continue
        presents = np.array([valeur is not None for valeur in connus])
        complet = np.interp(demi_heures, np.flatnonzero(presents), [v for v in connus if v is not None])
        prix_par_jour[jour] = {"da": np.repeat(complet, 2)}
        blocs = [reserves.get(debut_efa + 14400 * bloc, {}) for bloc in range(6)]
        if all(len(bloc) == 6 for bloc in blocs):
            reserves_par_jour[jour] = {produit: np.array([bloc[produit] for bloc in blocs]) for produit in blocs[0]}
    return prix_par_jour, reserves_par_jour


def entrees_du_moteur(encheres: Sequence[Encheres], cibles: list[dt.date]) -> list[Jour]:
    """FCR = Dynamic Moderation, aFRR = Dynamic Containment sans activation."""
    prix, reserves = prix_et_reserves(encheres, jours_entre(cibles[0] - HISTORIQUE * UN_JOUR, cibles[-1]))
    previsions, zeros, blocs = marcher(prix), np.zeros(96), np.arange(96) // 16

    def series(da: Vecteur, par_bloc: Prix) -> Prix:
        return {
            "da": da,
            "id": da,
            "fcr": (par_bloc["DML"] + par_bloc["DMH"])[blocs],
            "up": par_bloc["DCL"][blocs],
            "dn": par_bloc["DCH"][blocs],
            "act_up": da,
            "act_dn": da,
            "tau_up": zeros,
            "tau_dn": zeros,
        }

    entrees: list[Jour] = []
    for jour in cibles:
        veille = jour - UN_JOUR
        semaine = [reserves[d] for k in range(1, 8) if (d := jour - k * UN_JOUR) in reserves]
        if jour not in reserves or jour not in previsions or not semaine or veille not in prix:
            continue
        attendues = {produit: np.mean([passe[produit] for passe in semaine], 0) for produit in semaine[0]}
        entrees.append(
            {
                "date": jour,
                "ts": zeros,
                "blocs": blocs.tolist(),
                "graine": 0,
                "pv": zeros,
                "reel": series(prix[jour]["da"], reserves[jour]),
                "prevu": series(previsions[jour], attendues),
                "veille": series(prix[veille]["da"], attendues),
                "plafonds": None,
                "id_vu": previsions[jour],
                "modeles": [],
            }
        )
    return entrees


def _revenus_par_mw(tache: Tache) -> Vecteur:
    return moteur.lot(tache)[0].sum(2) / tache[0]["puissance_mw"]


def simuler_standard(jours: list[Jour], utiles: Vecteur) -> Vecteur:
    """Modèle standard, sans plafond de réserves : [batterie, jour, produit] en £ par MW."""
    actif = Actif(rendement=RENDEMENT, tarif_soutirage=0, cout_usage=8).model_dump()
    hyp = Hypotheses().model_dump() | {"heures_afrr": 0.25, "seuil_offre": 0.5}
    lots = [jours[i : i + JOURS_PAR_LOT] for i in range(0, len(jours), JOURS_PAR_LOT)]
    taches: list[Tache] = [
        (actif | {"energie_mwh": actif["puissance_mw"] * duree}, hyp, lot, "central", None)
        for duree in DUREES
        for lot in lots
    ]
    with ProcessPoolExecutor(PROCESSUS) as processus:
        morceaux = list(processus.map(_revenus_par_mw, taches, chunksize=2))
    par_duree = np.array([np.concatenate(morceaux[i : i + len(lots)]) for i in range(0, len(morceaux), len(lots))])
    # chaque batterie se place entre deux durées simulées
    nominales = np.clip(utiles / (gb.MARGE * RENDEMENT**0.5), DUREES[0], DUREES[-1])
    rang = np.clip(np.searchsorted(DUREES, nominales) - 1, 0, len(DUREES) - 2)
    poids = ((nominales - np.array(DUREES)[rang]) / np.diff(DUREES)[rang])[:, None, None]
    return par_duree[rang] * (1 - poids) + par_duree[rang + 1] * poids


# --- comparaison ------------------------------------------------------------------------------------------------


def par_an(mw: Vecteur, valeurs: Vecteur) -> int:
    """Moyenne du parc en £/MW/an. valeurs : [batterie, jour] en £ par MW."""
    return round(float(mw @ valeurs.mean(1) / mw.sum() * 365))


def noter(mw: Vecteur, reel: Vecteur, simule: Vecteur, reserves: Vecteur) -> Resultat:
    """Totaux en £/MW/an, puis erreurs relatives au revenu réel moyen, pondérées par la puissance. Intervalle : tirage
    de semaines entières."""
    poids = mw / mw.sum()
    parc_reel, parc_simule = poids @ reel, poids @ simule
    batterie_reel, batterie_simule = reel.mean(1), simule.mean(1)
    semaines, moyenne = reel.shape[1] // 7, parc_reel.mean()
    tirages = np.random.default_rng(0).integers(0, semaines, (4000, semaines))
    jours = (tirages[:, :, None] * 7 + np.arange(7)).reshape(4000, -1)
    rapports = parc_reel[jours].sum(1) / parc_simule[jours].sum(1)
    return {
        "total": round(float(poids @ simule.mean(1) * 365)),
        "reserves": round(float(poids @ reserves.mean(1) * 365)),
        "energie_et_equilibrage": round(float(poids @ (simule - reserves).mean(1) * 365)),
        "reel_sur_simule": arrondi(parc_reel.sum() / parc_simule.sum()),
        "intervalle_95": [arrondi(x) for x in np.quantile(rapports, [0.025, 0.975])],
        "erreur_jour_du_parc": arrondi(abs(parc_reel - parc_simule).mean() / moyenne),
        "erreur_par_batterie": arrondi((poids @ (batterie_reel - batterie_simule) ** 2) ** 0.5 / moyenne),
        "erreur_une_batterie_un_jour": arrondi((poids @ abs(reel - simule)).mean() / moyenne),
        "par_batterie_10_50_90": [arrondi(x) for x in np.quantile(batterie_reel / batterie_simule, [0.1, 0.5, 0.9])],
        "correlation_entre_jours": arrondi(np.corrcoef(parc_reel, parc_simule)[0, 1]),
        "correlation_entre_batteries": arrondi(np.corrcoef(batterie_reel, batterie_simule)[0, 1]),
    }


def ecrire(chemin: Path, contenu: Any, indent: int | None = None) -> None:
    chemin.write_text(json.dumps(contenu, ensure_ascii=False, indent=indent) + "\n", "utf-8", newline="\n")


def main() -> None:
    fiches = mesure.parc(corrige=False)
    periodes = {nom: mesurer(jours_entre(*bornes), fiches) for nom, bornes in PERIODES.items()}
    corrigees = puissances_a_corriger(fiches, np.concatenate([p.puissance_max for p in periodes.values()], 1))
    for batterie, puissance in corrigees.items():
        fiches[batterie]["mw"] = puissance
    mw = np.array([fiche["mw"] for fiche in fiches.values()])
    par_mois: dict[str, dict[str, list[int]]] = {batterie: {} for batterie in fiches}
    for periode in periodes.values():
        for batterie, mois in historique(periode, fiches, mw).items():
            par_mois[batterie].update(mois)
    print("revenus réels mesurés", flush=True)

    reglage = periodes["reglage"].compteurs[:, : (FIN_DE_SELECTION - PERIODES["reglage"][0]).days + 1]
    choisies = actives(reglage, mw)
    utiles = np.array([duree_utile(compteur, p) for compteur, p in zip(reglage, mw, strict=True)])
    toutes_encheres = sorted(
        (jour for periode in periodes.values() for jour in periode.encheres),
        key=lambda jour: min(debut for debut, _ in jour.prix_du_jour),
    )
    premier_simulable = PERIODES["test"][0] + HISTORIQUE * UN_JOUR
    coefficients: Vecteur = np.zeros(2)
    resultats: dict[str, Resultat] = {}
    for nom, periode in periodes.items():  # le réglage d'abord : il fixe les coefficients utilisés pour le test
        gardees = choisies if nom == "reglage" else choisies & actives(periode.compteurs, mw)
        p, utile = mw[gardees], utiles[gardees]
        postes = periode.revenus[:, gardees] / p[:, None]
        energie, reserves = postes[:NB_POSTES_ENERGIE].sum(0), postes[NB_POSTES_ENERGIE:].sum(0)
        reel = energie + reserves
        facteurs = np.array([gb.optimum(periode.veille, utile), np.repeat(utile[:, None], len(periode.veille), 1)])
        if nom == "reglage":
            coefficients = regler(energie, facteurs, p)
        reserves_simulees = reserves_des_autres(reserves, p, utile)
        simule = np.tensordot(coefficients, facteurs, 1) + reserves_simulees
        jours = entrees_du_moteur(toutes_encheres, [d for d in periode.jours if d >= premier_simulable])
        rangs = [(jour["date"] - periode.jours[0]).days for jour in jours]
        standard = simuler_standard(jours, utile)
        reserves_standard = standard[:, :, RESERVES_DU_STANDARD].sum(2)
        resultats[nom] = {
            "du": str(periode.jours[0]),
            "au": str(periode.jours[-1]),
            "jours": len(periode.jours),
            "batteries": int(gardees.sum()),
            "mw": round(float(p.sum())),
            "reel": {
                "total": par_an(p, reel),
                "reserves": par_an(p, reserves),
                "energie_et_equilibrage": par_an(p, energie),
                **{poste: par_an(p, valeurs) for poste, valeurs in zip(mesure.POSTES, postes, strict=True)},
            },
            "projet": noter(p, reel, simule, reserves_simulees),
            "standard": {
                "jours": len(jours),
                "reel": par_an(p, reel[:, rangs]),
                "reel_reserves": par_an(p, reserves[:, rangs]),
                **noter(p, reel[:, rangs], standard.sum(2), reserves_standard),
            },
        }
        print(nom, "simulé", flush=True)

    unite = "£/MW/an, moyenne pondérée par la puissance, hors marché de capacité"
    ecrire(Path(__file__).parent / "resultats.json", {"unite": unite, **resultats}, indent=1)
    test = resultats["test"]
    erreurs = (
        "reel_sur_simule",
        "intervalle_95",
        "erreur_jour_du_parc",
        "erreur_par_batterie",
        "par_batterie_10_50_90",
    )
    batteries = [
        {
            "id": batterie,
            "nom": fiche["nom"],
            "unites": fiche["unites"],
            "mw": fiche["mw"],
            "utile_h": arrondi(utile),
        }
        for (batterie, fiche), utile, choisie in zip(fiches.items(), utiles, choisies, strict=True)
        if choisie
    ]
    ecrire(
        Path(gb.__file__).parent / "britannique.json",
        {
            "source": gb.SOURCE,
            "projet": {"capture": arrondi(coefficients[0]), "fixe": round(float(coefficients[1]), 2)},
            "precision": {cle: test[cle] for cle in ("du", "au", "jours", "batteries")}
            | {cle: test["projet"][cle] for cle in erreurs},
            "batteries": batteries,
            "puissances": corrigees,
            "postes": mesure.POSTES,
            "historique": {batterie: mois for batterie, mois in par_mois.items() if mois},
        },
    )
    print(json.dumps(resultats, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
