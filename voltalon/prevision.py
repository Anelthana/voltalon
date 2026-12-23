"""Prévision du prix day-ahead : régression ridge par heure, réentraînée chaque semaine sur 56 jours glissants.

Pour le jour J, seules les données jusqu'à J-1 servent, déjà publiées à la clôture des offres.
"""

from __future__ import annotations

import datetime as dt

import numpy as np

from .typage import JourObserve, Resultat, Vecteur

FENETRE, RIDGE = 56, 3.0  # jours d'apprentissage, pénalité
JOURS_MIN, REENTRAINEMENT = 14, 7
NB_TRAITS = 10
UN_JOUR, UNE_SEMAINE = dt.timedelta(days=1), dt.timedelta(days=7)

Previsions = dict[dt.date, Vecteur]


def sur_96(valeurs: Vecteur) -> Vecteur:
    """Ramène une journée de changement d'heure (92 ou 100 quarts d'heure) à 96."""
    if len(valeurs) == 96:
        return valeurs
    return valeurs[np.minimum((np.arange(96) * len(valeurs) / 96).astype(int), len(valeurs) - 1)]


def _traits(prix: Vecteur, dates: list[dt.date], i: int) -> Vecteur:
    """[96, 10] : prix retardés, résumé de la veille, calendrier."""
    veille, uns, jour = prix[i - 1], np.ones(96), dates[i].weekday()
    return np.c_[
        veille,
        prix[i - 2],
        prix[i - 7],
        veille.mean() * uns,
        veille.max() * uns,
        veille.min() * uns,
        veille[-4:].mean() * uns,
        (jour >= 5) * uns,
        (jour == 0) * uns,
        uns,
    ]


def _apprendre(traits: Vecteur, prix: Vecteur) -> tuple[Vecteur, Vecteur, Vecteur]:
    """Une régression par heure : coefficients, moyennes et écarts-types des traits. traits : [jour, 96, 10]."""
    nb_jours = len(traits)
    x = traits.reshape(nb_jours, 24, 4, NB_TRAITS).transpose(1, 0, 2, 3).reshape(24, -1, NB_TRAITS)
    y = prix.reshape(nb_jours, 24, 4).transpose(1, 0, 2).reshape(24, -1)
    moyenne, ecart_type = x.mean(1, keepdims=True), x.std(1, keepdims=True) + 1e-6
    moyenne[..., -1], ecart_type[..., -1] = 0, 1  # la constante reste telle quelle
    centre = (x - moyenne) / ecart_type
    transpose = centre.transpose(0, 2, 1)
    penalite = RIDGE * np.eye(NB_TRAITS)
    penalite[-1, -1] = 1e-9
    return np.linalg.solve(transpose @ centre + penalite, transpose @ y[..., None]), moyenne, ecart_type


def marcher(jours: dict[dt.date, JourObserve]) -> Previsions:
    """Prévision hors échantillon de chaque jour dont l'historique est continu, et du lendemain du dernier."""
    if len(jours) < 24:
        return {}
    dates = sorted(jours)
    dates.append(dates[-1] + UN_JOUR)
    prix = np.array([sur_96(jours[d]["da"]) if d in jours else np.full(96, np.nan) for d in dates])
    continu = [i >= 7 and dates[i] - dates[i - 7] == UNE_SEMAINE for i in range(len(dates))]
    traits = np.array([_traits(prix, dates, i) if ok else np.zeros((96, NB_TRAITS)) for i, ok in enumerate(continu)])
    previsions: Previsions = {}
    modele, dernier = None, 0
    for i, ok in enumerate(continu):
        if not ok:
            continue
        if modele is None or i - dernier >= REENTRAINEMENT:
            passe = [k for k in range(max(7, i - FENETRE), i) if continu[k]]
            if len(passe) < JOURS_MIN:
                continue
            modele, dernier = _apprendre(traits[passe], prix[passe]), i
        coefficients, moyenne, ecart_type = modele
        centre = (traits[i].reshape(24, 4, NB_TRAITS) - moyenne) / ecart_type
        previsions[dates[i]] = (centre @ coefficients).reshape(96)
    return previsions


def _erreurs(prevus: Vecteur, reels: Vecteur) -> dict[str, float]:
    """Erreur absolue moyenne, erreur quadratique et corrélation de rang moyenne."""
    ecarts = prevus - reels
    rangs = [
        np.corrcoef(p.argsort().argsort(), r.argsort().argsort())[0, 1] for p, r in zip(prevus, reels, strict=True)
    ]
    return {
        "mae": float(abs(ecarts).mean()),
        "rmse": float((ecarts**2).mean() ** 0.5),
        "rang": float(np.mean(rangs)),
    }


def qualite(jours: dict[dt.date, JourObserve], previsions: Previsions, nb_jours: int = 90) -> Resultat | None:
    """Erreurs sur les derniers jours, face à la persistance (veille) et à la semaine passée."""
    comparables = [d for d in sorted(previsions) if d in jours and d - UN_JOUR in jours and d - UNE_SEMAINE in jours]
    dates = comparables[-nb_jours:]
    if not dates:
        return None

    def prix(retard: dt.timedelta) -> Vecteur:
        return np.array([sur_96(jours[d - retard]["da"]) for d in dates])

    reels, prevus = prix(dt.timedelta(0)), np.array([previsions[d] for d in dates])
    return {
        "jours": len(dates),
        "debut": str(dates[0]),
        "fin": str(dates[-1]),
        "modele": _erreurs(prevus, reels),
        "veille": _erreurs(prix(UN_JOUR), reels),
        "semaine": _erreurs(prix(UNE_SEMAINE), reels),
        "quotidien": [
            {"date": str(d), "mae": float(abs(p - r).mean())} for d, p, r in zip(dates, prevus, reels, strict=True)
        ],
    }
