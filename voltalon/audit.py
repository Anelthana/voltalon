"""Audit d'un opérateur : écart entre les revenus réalisés et ce que l'actif pouvait obtenir."""

from __future__ import annotations

import datetime as dt
from typing import NamedTuple

import numpy as np

from . import marche
from .etudes import jours_simulables, par_produit, part_modelisee
from .execution import executer, memo
from .modeles import PRODUITS
from .typage import Parametres, Resultat

JOURS_MAX = 200
INDISPO = "indispo"
ALIAS = {
    "da": "DA",
    "id": "ID",
    "fcr": "FCR",
    "afrr_capacite": "aFRR capacité",
    "afrr_energie": "aFRR énergie",
    "pv": "PV",
    "couts": "Coûts",
    INDISPO: INDISPO,
}
ALIAS_EN = {"afrr_capacity": "aFRR capacité", "afrr_energy": "aFRR énergie", "costs": "Coûts", "outage": INDISPO}
CONSEILS = {
    "DA": "Revoir la stratégie d'offres day-ahead : prévision de prix et heures de charge et décharge.",
    "ID": "Augmenter le réajustement intraday : positions laissées au prix day-ahead.",
    "FCR": "Vérifier les offres FCR : volumes proposés, prix d'offre et blocs perdus.",
    "aFRR capacité": "Vérifier les offres de capacité aFRR : volume réservé et prix d'offre par bloc.",
    "aFRR énergie": "Contrôler le suivi des activations aFRR et le prix d'énergie proposé.",
    "PV": "Contrôler l'écrêtement et l'arbitrage entre injection PV et stockage.",
    "Coûts": "Rapprocher les frais de transaction et de réseau facturés du contrat.",
}


class Ligne(NamedTuple):
    """Une ligne du registre de l'opérateur."""

    date: dt.date
    bloc: int  # bloc de 4 h
    produit: str
    volume: float  # MWh ; pour une indisponibilité, énergie qui n'a pas pu être offerte
    revenu: float  # €


def lire_registre(texte: str) -> list[Ligne]:
    """Registre CSV, en français ou en anglais."""
    produits = ALIAS | ALIAS_EN
    lignes = []
    for numero, champs in enumerate(marche.lire_csv(texte), 2):
        try:
            produit = produits[champs["produit"].lower()]
            instant = marche.horodatage(champs["horodatage"]).astimezone(marche.TZ)
            volume = marche.nombre(champs.get("volume_mwh") or "0")
            revenu = marche.nombre(champs.get("revenu_eur") or "0")
        except KeyError as erreur:
            raise ValueError(
                f"Ligne {numero} : colonne ou produit inconnu ({erreur}). Produits : {', '.join(ALIAS)}"
            ) from erreur
        except ValueError as erreur:
            raise ValueError(f"Ligne {numero} : {erreur}") from erreur
        lignes.append(Ligne(instant.date(), instant.hour // 4, produit, volume, revenu))
    return lignes


@memo
def audit(actif: Parametres, hyp: Parametres, texte: str) -> Resultat:
    """Écart entre le réalisé et ce que l'actif pouvait obtenir : indisponibilité d'abord, puis marché par marché."""
    registre, puissance = lire_registre(texte), actif["puissance_mw"]
    dates = jours_simulables(actif, min(x.date for x in registre), max(x.date for x in registre))
    if len(dates) > JOURS_MAX:
        raise ValueError("Registre limité à 200 jours")
    jours = marche.preparer(actif["zone"], dates, hyp, actif["pv_mwc"])
    disponible = actif | {"disponibilite": 1.0}
    (repere, _), (plafond, _) = executer(
        [(disponible, hyp, jours, "central", None), (disponible, hyp, jours, "plafond", None)]
    )

    # Tableaux [jour, produit, bloc] pour les revenus, [jour, bloc] pour les arrêts.
    rang_du_jour = {d: i for i, d in enumerate(dates)}
    realise, arret = np.zeros_like(repere), np.zeros((len(dates), 6))
    volume, ignores = 0.0, 0
    for ligne in registre:
        i = rang_du_jour.get(ligne.date)
        if i is None:
            ignores += 1
        elif ligne.produit == INDISPO:
            arret[i, ligne.bloc] += ligne.volume / (4 * puissance)
        else:
            realise[i, PRODUITS.index(ligne.produit), ligne.bloc] += ligne.revenu
            if ligne.produit in ("DA", "ID", "aFRR énergie"):
                volume += max(ligne.volume, 0)
    arret = np.clip(arret, 0, 1)
    perte = np.maximum(repere.sum(1), 0) * arret
    residu = realise - repere * (1 - arret[:, None, :])
    pertes_evitees = float((repere.sum(1) * arret).sum() - perte.sum())  # blocs à revenu négatif pendant un arrêt
    total_repere, total_realise, par_an = float(repere.sum()), float(realise.sum()), 365 / len(dates)
    ecarts = {
        produit: float(residu[:, p].sum())
        for p, produit in enumerate(PRODUITS)
        if abs(repere[:, p]).sum() + abs(realise[:, p]).sum() > 0
    }

    actions = [
        {"sujet": produit, "action": CONSEILS[produit], "gain_an": -ecart * par_an}
        for produit, ecart in ecarts.items()
        if ecart < 0
    ]
    if perte.sum() > 0:
        actions.append(
            {
                "sujet": "Disponibilité",
                "action": "Analyser les arrêts et les déplacer hors des blocs les mieux payés.",
                "gain_an": float(perte.sum()) * par_an,
            }
        )
    carte = np.zeros((7, 6))  # [jour de la semaine, bloc]
    for i, d in enumerate(dates):
        carte[d.weekday()] += residu[i].sum(0) - perte[i]
    cascade = [
        {"nom": "Repère central", "valeur": total_repere, "type": "total"},
        {"nom": "Indisponibilité", "valeur": -float(perte.sum()) - pertes_evitees, "type": "ecart"},
        *({"nom": produit, "valeur": ecart, "type": "ecart"} for produit, ecart in ecarts.items()),
        {"nom": "Réalisé", "valeur": total_realise, "type": "total"},
    ]
    totaux_repere, totaux_realise = par_produit(repere), par_produit(realise)
    return {
        "debut": str(dates[0]),
        "fin": str(dates[-1]),
        "jours": len(dates),
        "lignes": len(registre),
        "ignores": ignores,
        "repere": total_repere,
        "plafond": float(plafond.sum()),
        "realise": total_realise,
        "taux": total_realise / total_repere if total_repere > 0 else None,
        "eur_mw_an": {
            "repere": total_repere * par_an / puissance,
            "realise": total_realise * par_an / puissance,
        },
        "disponibilite": float(1 - arret.mean()),
        "volume_mwh": volume,
        "cascade": cascade,
        "produits": [
            {"produit": p, "repere": totaux_repere[p], "realise": totaux_realise[p], "ecart": ecart}
            for p, ecart in ecarts.items()
        ],
        "semaine": [
            {"jour": str(d), "repere": float(repere[i].sum()), "realise": float(realise[i].sum())}
            for i, d in enumerate(dates)
        ],
        "carte": carte.tolist(),
        "actions": sorted(actions, key=lambda action: -action["gain_an"]),
        "part_modelisee": part_modelisee(jours, totaux_repere),
    }


def registre_exemple(actif: Parametres, hyp: Parametres, nb_jours: int = 56) -> str:
    """Registre fictif : opérateur prudent, réserves mal valorisées et deux arrêts."""
    dates = jours_simulables(actif)[-nb_jours - 1 : -1]
    jours = marche.preparer(actif["zone"], dates, hyp, actif["pv_mwc"])
    revenus, _ = executer([(actif | {"disponibilite": 1.0}, hyp, jours, "prudent", None)])[0]
    part_obtenue = dict(zip(PRODUITS, [0.9, 0, 0.95, 0.8, 0.75, 1, 1.05], strict=True))
    code, rng = {produit: alias for alias, produit in ALIAS.items()}, np.random.default_rng(3)
    lignes = ["horodatage;produit;volume_mwh;revenu_eur"]
    for i, d in enumerate(dates):
        for bloc in range(6):
            debut = f"{d}T{bloc * 4:02d}:00"
            if i in (12, 13) or (i == 37 and bloc > 2):
                lignes.append(f"{debut};{INDISPO};{4 * actif['puissance_mw']:.1f};0")
                continue
            for p, produit in enumerate(PRODUITS):
                revenu = revenus[i, p, bloc] * part_obtenue[produit] * rng.normal(1, 0.06)
                if abs(revenu) > 0.005:
                    lignes.append(f"{debut};{code[produit]};;{revenu:.2f}")
    return "\n".join(lignes) + "\n"
