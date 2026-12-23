"""Exécution des calculs : plusieurs processus, résultats gardés en mémoire et sur disque, scénarios tirés au sort."""

from __future__ import annotations

import atexit
import functools
import hashlib
import json
import multiprocessing
import os
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import ProcessPoolExecutor
from typing import Any, ParamSpec, TypeVar

import numpy as np

from . import marche, moteur
from .moteur import Tache
from .typage import Resultat, Tirage, Vecteur

P = ParamSpec("P")
R = TypeVar("R")
T = TypeVar("T")

VERSION_CALCUL = 9  # à augmenter quand le moteur change
NB_PROCESSUS = max(1, min(6, (os.cpu_count() or 2) - 2))
JOURS_PAR_LOT = 16
JOURS_SUR_PLACE = 12  # en dessous, lancer des processus coûte plus que le calcul
RESULTATS_GARDES = 64

_bassin: ProcessPoolExecutor | None = None
_verrou = threading.Lock()
_resultats: OrderedDict[str, Any] = OrderedDict()


def _suivre_le_parent() -> None:
    """Au démarrage d'un processus de calcul : il s'arrête avec le programme, même si celui-ci est tué."""
    parent = multiprocessing.parent_process()
    if parent is None:
        return

    def attendre() -> None:
        parent.join()
        os._exit(1)

    threading.Thread(target=attendre, daemon=True).start()


def _processus() -> ProcessPoolExecutor:
    global _bassin
    with _verrou:
        if _bassin is None:
            # Un fil d'algèbre linéaire par processus : sinon chacun réserve près de 800 Mo.
            os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
            # "spawn" partout : sous Linux, dupliquer un serveur à plusieurs fils peut le bloquer
            contexte = multiprocessing.get_context("spawn")
            _bassin = ProcessPoolExecutor(NB_PROCESSUS, mp_context=contexte, initializer=_suivre_le_parent)
            atexit.register(_bassin.shutdown, wait=False, cancel_futures=True)
        return _bassin


def en_parallele(fonction: Callable[[T], R], elements: Iterable[T]) -> Iterator[R]:
    return _processus().map(fonction, elements)


def _empreinte(*elements: Any) -> str:
    return hashlib.sha1(json.dumps(elements, sort_keys=True, default=str).encode()).hexdigest()


def memo(fonction: Callable[P, R]) -> Callable[P, R]:
    """Garde les derniers résultats ; toute nouvelle donnée de marché change la clé."""

    @functools.wraps(fonction)
    def avec_memoire(*args: P.args, **kwargs: P.kwargs) -> R:
        cle = _empreinte(fonction.__name__, marche.version, args, kwargs)
        if cle not in _resultats:
            _resultats[cle] = fonction(*args, **kwargs)
        resultat: R = _resultats[cle]
        while len(_resultats) > RESULTATS_GARDES:
            _resultats.popitem(last=False)
        return resultat

    return avec_memoire


def sur_disque(fonction: Callable[..., Resultat]) -> Callable[..., Resultat]:
    """Garde le résultat entre deux lancements ; la clé dépend des données présentes pour la zone."""

    @functools.wraps(fonction)
    def avec_fichier(zone: str, *args: Any) -> Resultat:
        donnees = [serie for serie in marche.couverture() if serie["zone"] == zone]
        cle = _empreinte(VERSION_CALCUL, fonction.__name__, zone, args, donnees)
        chemin = marche.BASE / "cache" / f"{cle}.json"
        if chemin.exists():
            return json.loads(chemin.read_text("utf-8"))
        resultat = fonction(zone, *args)
        chemin.parent.mkdir(parents=True, exist_ok=True)
        provisoire = chemin.with_suffix(f".{threading.get_ident()}.tmp")
        provisoire.write_text(json.dumps(resultat), "utf-8")
        provisoire.replace(chemin)
        return resultat

    return avec_fichier


def executer(taches: Sequence[Tache]) -> list[tuple[Vecteur, Vecteur]]:
    """Revenus et indicateurs de chaque tâche (voir moteur.lot). Petits lots sur place, le reste en parallèle."""
    if sum(len(jours) for _, _, jours, _, _ in taches) <= JOURS_SUR_PLACE:
        return [moteur.lot(tache) for tache in taches]
    lots: list[Tache] = []
    origines = []
    for i, (actif, hyp, jours, mode, tirage) in enumerate(taches):
        for debut in range(0, len(jours), JOURS_PAR_LOT):
            lots.append((actif, hyp, jours[debut : debut + JOURS_PAR_LOT], mode, tirage))
            origines.append(i)
    morceaux: list[list[tuple[Vecteur, Vecteur]]] = [[] for _ in taches]
    for i, morceau in zip(origines, en_parallele(moteur.lot, lots), strict=True):
        morceaux[i].append(morceau)
    return [
        (np.concatenate([revenus for revenus, _ in m]), np.concatenate([indicateurs for _, indicateurs in m]))
        for m in morceaux
    ]


def tirages(nombre: int, graine: int = 7) -> list[Tirage]:
    """Scénarios autour du central, par quantiles stratifiés pour stabiliser P10 et P90."""
    from scipy.stats import norm

    rng = np.random.default_rng(graine)

    def quantiles() -> Vecteur:
        return norm.ppf((rng.permutation(nombre) + 0.5) / nombre)

    ecart, reserve, bruit = quantiles(), quantiles(), np.abs(quantiles())
    return [
        {
            "graine": i,
            "k_ecart": float(np.exp(0.18 * ecart[i])),
            "k_reserve": float(np.exp(0.3 * reserve[i])),
            "bruit": float(8 * bruit[i]),
        }
        for i in range(nombre)
    ]


def niveau(k_reserve: float) -> Tirage | None:
    """Scénario où seuls les prix des réserves changent."""
    if k_reserve == 1:
        return None
    return {"graine": 0, "k_ecart": 1.0, "k_reserve": k_reserve, "bruit": 0.0}
