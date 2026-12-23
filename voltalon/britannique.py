"""Grande-Bretagne : revenu simulé d'une batterie en projet. Pour une batterie qui existe, mesure.py calcule son vrai
revenu.

Par MW et par jour, en £ :
- réserves : ce que les batteries de même type ont obtenu ce jour-là aux enchères ;
- énergie : une part du meilleur achat-revente possible aux prix de la veille, plus une somme fixe par heure de
  stockage utile.

Les deux coefficients et la liste des batteries (britannique.json) viennent de validation/grande_bretagne.py.
"""

from __future__ import annotations

import datetime as dt
import json
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

import numpy as np
import requests

from . import marche
from .typage import Resultat, Vecteur

ELEXON = "https://data.elexon.co.uk/bmrs/api/v1"
NESO = "https://api.neso.energy/api/3/action/datastore_search_sql"
ENCHERES = "a63ab354-7e68-44c2-ad96-c6f920c30e85"  # résultats d'enchères de NESO, fichier en cours
LCCC = "https://dp.lowcarboncontracts.uk/api/3/action/datastore_search"
VEILLE = "d0e58993-d8b2-4ab5-90e0-518b1e7b2f1e"  # prix horaires de la veille
SOURCE = (
    "Contains BMRS data © Elexon Limited copyright and database right 2026. "
    "Supported by National Energy SO Open Data. "
    "Contains public sector information licensed under the Open Government Licence v3.0 (LCCC)."
)
LONDRES, UTC = ZoneInfo("Europe/London"), dt.UTC
UN_JOUR, DEMI_HEURE = dt.timedelta(days=1), dt.timedelta(minutes=30)
FREQUENCE = ("DC", "DM", "DR")  # réserves de fréquence, blocs de 4 h ; les autres, demi-heures
PRODUITS = ["DCL", "DCH", "DML", "DMH", "DRL", "DRH", "PQR", "NQR", "PSR", "NSR", "PBR", "NBR"]
DUREE_LONGUE = 1.4  # heures utiles : au-delà, une batterie se comporte comme une « 2 heures »
USURE = 8  # £ par MWh déchargé : en dessous de ce gain, la batterie ne bouge pas
MARGE = 0.9  # part de l'énergie nominale vraiment utilisée
ESSAIS, VALIDITE = 4, 10800  # essais par téléchargement ; secondes avant de relire une période en cours

_verrou = threading.Lock()


def reglages() -> dict[str, Any]:
    return json.loads((Path(__file__).parent / "britannique.json").read_text("utf-8"))


def instant(texte: str) -> dt.datetime:
    """Date ISO avec fuseau, « Z » compris."""
    return dt.datetime.fromisoformat(texte.replace("Z", "+00:00"))


def instant_utc(texte: str) -> dt.datetime:
    """Date ISO sans fuseau, publiée en UTC."""
    return dt.datetime.fromisoformat(texte).replace(tzinfo=UTC)


# --- modèle : fonctions sans accès réseau, utilisées aussi par la validation ------------------------------------


def longue(utile_h: float) -> int:
    return int(utile_h >= DUREE_LONGUE)


def optimum(
    prix: Iterable[Sequence[float] | Vecteur], utiles: Sequence[float] | Vecteur, rendement: float = 0.85
) -> Vecteur:
    """Meilleur achat-revente possible quand les prix de la journée sont connus, en £ par MW : [batterie, jour].

    prix : une liste de prix horaires par jour ; utiles : heures de stockage utiles. La batterie finit la journée
    comme elle l'a commencée."""
    import scipy.sparse as sp
    from scipy.optimize import linprog

    nb_batteries, eta = len(utiles), rendement**0.5
    gains = []
    for prix_du_jour in prix:
        nb_heures = len(prix_du_jour)
        taille = nb_batteries * nb_heures
        un = sp.identity(taille, format="csr")
        heure_suivante = sp.csr_matrix(np.roll(np.eye(nb_heures), -1, 1))
        suivant = sp.kron(sp.identity(nb_batteries), heure_suivante, format="csr")
        cout = np.tile(prix_du_jour, nb_batteries)
        solution = linprog(  # variables : charge, décharge, énergie stockée
            np.r_[cout, USURE - cout, 0 * cout],
            A_eq=sp.hstack([-eta * un, un / eta, suivant - un], format="csc"),
            b_eq=0 * cout,
            bounds=np.c_[np.zeros(3 * taille), np.r_[np.ones(2 * taille), np.repeat(utiles, nb_heures)]],
            method="highs",
        )
        if solution.x is None:
            raise RuntimeError(f"Achat-revente sans solution : {solution.message}")
        charge, decharge = solution.x[:taille], solution.x[taille : 2 * taille]
        gains.append(((decharge - charge) * cout).reshape(nb_batteries, nb_heures).sum(1))
    return np.array(gains).T


def demi_heures_bloc(produit: str, debut: str) -> int:
    """Durée d'un lot d'enchère, en demi-heures. Les blocs de fréquence vont de 23 h à 3 h, 7 h... : 3 ou 5 heures au
    changement d'heure."""
    if produit[:2] not in FREQUENCE:
        return 1
    a_londres = instant_utc(debut).astimezone(LONDRES)
    jour_de_fin = a_londres.date() + (UN_JOUR if a_londres.hour >= 20 else dt.timedelta(0))
    fin = dt.datetime.combine(jour_de_fin, dt.time((a_londres.hour + 4) % 24), LONDRES)
    return round((fin.astimezone(UTC) - instant_utc(debut)) / DEMI_HEURE)


def grille(
    lignes: Iterable[tuple[str, float, str]], premier_jour: dt.date, nb_jours: int, cumul: Literal["somme", "prix"]
) -> Vecteur:
    """[produit, jour, demi-heure] à partir de lignes (produit, valeur, début UTC). Les MW s'additionnent, pas les
    prix."""
    valeurs = np.zeros((len(PRODUITS), nb_jours, 48))
    for produit, valeur, debut in lignes:
        if produit not in PRODUITS:
            continue
        rang = PRODUITS.index(produit)
        cases = set()
        for i in range(demi_heures_bloc(produit, debut)):
            a_londres = (instant_utc(debut) + i * DEMI_HEURE).astimezone(LONDRES)
            cases.add(((a_londres.date() - premier_jour).days, a_londres.hour * 2 + a_londres.minute // 30))
        for jour, demi_heure in cases:
            if 0 <= jour < nb_jours:
                avant = valeurs[rang, jour, demi_heure] if cumul == "somme" else 0
                valeurs[rang, jour, demi_heure] = avant + valeur
    return valeurs


# --- données publiques, gardées dans data/britannique -----------------------------------------------------------


def telecharger(url: str, parametres: Any = None) -> Any:
    """Réponse JSON, avec quelques essais espacés."""
    for essai in range(ESSAIS):
        try:
            reponse = requests.get(url, params=parametres, timeout=90)
            if reponse.status_code == 200:
                return reponse.json()
        except requests.RequestException:
            pass
        time.sleep(3 * 2**essai)
    raise ValueError("Les données britanniques sont injoignables. Réessaie dans quelques minutes.")


def garder(nom: str, terminee: bool, lire: Callable[[], Any]) -> Any:
    """Une période terminée n'est téléchargée qu'une fois ; une période en cours, toutes les 3 heures."""
    chemin = marche.BASE / "britannique" / f"{nom}.json"
    if chemin.exists() and (terminee or time.time() - chemin.stat().st_mtime < VALIDITE):
        return json.loads(chemin.read_text("utf-8"))
    contenu = lire()
    chemin.parent.mkdir(parents=True, exist_ok=True)
    provisoire = chemin.with_suffix(".tmp")
    provisoire.write_text(json.dumps(contenu), "utf-8")
    provisoire.replace(chemin)
    return contenu


def interroger_neso(requete: str) -> list[dict[str, Any]]:
    lignes: list[dict[str, Any]] = telecharger(NESO, {"sql": requete})["result"]["records"]
    time.sleep(1)  # NESO demande d'espacer les requêtes
    return lignes


def _semaines(debut: dt.date, fin: dt.date) -> Iterator[tuple[dt.date, dt.date]]:
    lundi = debut - dt.timedelta(debut.weekday())
    while lundi <= fin:
        yield lundi, lundi + 6 * UN_JOUR
        lundi += 7 * UN_JOUR


def charger_veille(jours: Sequence[dt.date]) -> dict[dt.date, Vecteur]:
    """{jour: prix horaires de la veille}, en £/MWh : 24 heures, sauf 23 et 25 aux changements d'heure."""

    def lire() -> list[tuple[str, int, float]]:
        lignes = []
        for i in range(0, len(jours), 30):
            filtre = {"IMRP_Date": [f"{jour} 00:00:00.0000000" for jour in jours[i : i + 30]]}
            parametres = {"resource_id": VEILLE, "filters": json.dumps(filtre), "limit": 32000}
            lignes += telecharger(LCCC, parametres)["result"]["records"]
        return [(x["IMRP_Date"][:10], int(x["Settlement_Period"]), float(x["IMRP_Amount"])) for x in lignes]

    prix: dict[dt.date, list[float]] = {}
    for jour, _, valeur in sorted(map(tuple, garder(f"veille_{jours[0]}_{jours[-1]}", False, lire))):
        prix.setdefault(dt.date.fromisoformat(jour), []).append(valeur)
    return {jour: np.array(valeurs) for jour, valeurs in prix.items() if len(valeurs) >= 23}


def _encheres(nom: str, champs: str, condition: str, debut: dt.date, fin: dt.date) -> list[dict[str, Any]]:
    """Résultats d'enchères par semaine : une requête chacune, bien sous la limite de 32 000 lignes."""
    regroupement = ' group by "auctionProduct","deliveryStart"' if "sum(" in champs else ""

    def lire_semaine(lundi: dt.date, dimanche: dt.date) -> list[dict[str, Any]]:
        du, au = (dt.datetime.combine(d, dt.time()) - dt.timedelta(hours=2) for d in (lundi, dimanche + UN_JOUR))
        return interroger_neso(
            f'SELECT {champs} from "{ENCHERES}" where {condition}'
            f""" and "deliveryStart">='{du.isoformat()}' and "deliveryStart"<'{au.isoformat()}'{regroupement}"""
        )

    aujourd_hui = dt.datetime.now(LONDRES).date()
    lignes: list[dict[str, Any]] = []
    for lundi, dimanche in _semaines(debut, fin):
        terminee = dimanche < aujourd_hui - UN_JOUR
        fichier = f"{nom}_{lundi}" + ("" if terminee else "_en_cours")
        lignes += garder(fichier, terminee, lambda a=lundi, b=dimanche: lire_semaine(a, b))  # type: ignore[misc]
    return lignes


def _parmi(champ: str, valeurs: Iterable[str]) -> str:
    return f'"{champ}" in ({",".join(f"{chr(39)}{valeur}{chr(39)}" for valeur in valeurs)})'


def charger_prix_reserves(debut: dt.date, fin: dt.date) -> list[dict[str, Any]]:
    """Lignes {p: produit, c: prix en £/MW/h, a: début de livraison}."""
    champs = 'distinct "auctionProduct" p,"clearingPrice" c,"deliveryStart" a'
    return _encheres("reserves", champs, _parmi("auctionProduct", PRODUITS), debut, fin)


def charger_volumes(nom: str, unites: Iterable[str], debut: dt.date, fin: dt.date) -> list[tuple[str, float, str]]:
    """MW retenus aux enchères pour un groupe de batteries, additionnés par produit et par début de livraison."""
    champs = '"auctionProduct" p,"deliveryStart" a,sum("executedQuantity") q'
    lignes = _encheres(f"volumes_{nom}", champs, _parmi("auctionUnit", unites), debut, fin)
    return [(x["p"], float(x["q"]), x["a"]) for x in lignes]


# --- étude ------------------------------------------------------------------------------------------------------


def etude(duree: float = 2.0, rendement: float = 0.85, nb_jours: int = 90) -> Resultat:
    """Revenu simulé des derniers jours pour une batterie qui n'existe pas encore."""
    reglage, utile = reglages(), duree * MARGE * rendement**0.5
    semblables = [b for b in reglage["batteries"] if longue(b["utile_h"]) == longue(utile)]
    unites = [unite for b in semblables for unite in b["unites"]]
    fin = dt.datetime.now(LONDRES).date() - UN_JOUR
    debut = fin - (nb_jours - 1) * UN_JOUR
    with _verrou:  # un seul téléchargement à la fois
        veille = charger_veille([debut + k * UN_JOUR for k in range(nb_jours)])
        lignes = [(x["p"], float(x["c"]), x["a"]) for x in charger_prix_reserves(debut, fin)]
        prix = grille(lignes, debut, nb_jours, "prix")
        groupe = "longues" if longue(utile) else "courtes"
        volumes = grille(charger_volumes(groupe, unites, debut, fin), debut, nb_jours, "somme")
    jours = [d for d in sorted(veille) if prix[:, (d - debut).days].any()]
    if not jours:
        raise ValueError("Pas encore assez de données britanniques pour cette période.")
    rangs = [(d - debut).days for d in jours]
    reserves = (volumes * prix).sum((0, 2))[rangs] / 2 / sum(b["mw"] for b in semblables)
    achat_revente = optimum([veille[d] for d in jours], [utile], rendement)[0]
    energie = reglage["projet"]["capture"] * achat_revente + reglage["projet"]["fixe"] * utile
    mois_du_jour = np.array([f"{d:%Y-%m}" for d in jours])

    def par_an(valeurs: Vecteur) -> float:
        return float(valeurs.mean() * 365)

    mois = []
    for nom in np.unique(mois_du_jour):
        du_mois = mois_du_jour == nom
        mois.append(
            {
                "mois": str(nom),
                "jours": int(du_mois.sum()),
                "reserves": par_an(reserves[du_mois]),
                "energie": par_an(energie[du_mois]),
            }
        )
    return {
        "debut": str(jours[0]),
        "fin": str(jours[-1]),
        "jours": len(jours),
        "utile_h": float(utile),
        "total": par_an(reserves + energie),
        "reserves": par_an(reserves),
        "energie": par_an(energie),
        "mois": mois,
        "quotidien": [
            {"date": str(d), "reserves": float(r), "energie": float(e)}
            for d, r, e in zip(jours, reserves, energie, strict=True)
        ],
        "precision": reglage["precision"],
        "source": SOURCE,
    }
