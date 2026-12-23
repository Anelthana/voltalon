"""Types partagés par les calculs."""

from __future__ import annotations

import datetime as dt
from typing import Any, TypedDict

from numpy.typing import NDArray

Vecteur = NDArray[Any]
Parametres = dict[str, Any]  # un actif, des hypothèses ou une finance, déjà validés par modeles.py
Resultat = dict[str, Any]  # une réponse envoyée telle quelle en JSON
Prix = dict[str, Vecteur]  # une série par nom court (da, id, fcr...), un point par quart d'heure
JourObserve = dict[str, Vecteur]  # les séries publiées d'un jour complet, avec ses instants (ts)


class Jour(TypedDict):
    """Une journée prête pour le moteur."""

    date: dt.date
    ts: Vecteur
    blocs: list[int]  # bloc de 4 h de chaque quart d'heure
    graine: int
    pv: Vecteur  # production solaire possible, MW
    reel: Prix
    prevu: Prix  # plan du cas central
    veille: Prix  # plan du cas prudent
    plafonds: dict[str, Vecteur] | None
    id_vu: Vecteur  # prix intraday tels que l'opérateur les anticipe
    modeles: list[str]  # séries non observées


class Tirage(TypedDict):
    """Un scénario autour du cas central."""

    graine: int
    k_ecart: float
    k_reserve: float
    bruit: float
