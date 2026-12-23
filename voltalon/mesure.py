"""Grande-Bretagne : revenu mesuré d'une batterie, un jour donné, à partir de données publiques. Aucun modèle ici.

Méthode des indices du secteur (Modo Energy la publie), en £, sur la journée de Londres :
- marché : programme déclaré (PN). La part horaire au prix de la veille, le reste au prix du jour (MID) ;
- équilibrage : paiements du Balancing Mechanism ;
- écarts : (compteur - programme - volumes d'équilibrage) x prix de déséquilibre, sans l'énergie livrée en réserve de
  fréquence ;
- réserves : MW retenus aux enchères de NESO x prix d'adjudication ;
- marché de capacité : contrat annuel du registre public, réparti par mois comme les paiements officiels
  (capacite.json). Compté à part.
Hors coûts de réseau et contrats privés, qui ne sont pas publics.

L'énergie livrée en réserve de fréquence (ABSVD) n'est pas publiée par batterie : elle est estimée par l'écart
lui-même, dans la limite des MW vendus.
"""

from __future__ import annotations

import datetime as dt
import json
import threading
from collections.abc import Iterable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from . import britannique as gb
from .britannique import DEMI_HEURE, ELEXON, LONDRES, UN_JOUR, UTC
from .typage import Resultat, Vecteur

# Résultats d'enchères de NESO : un fichier par année d'avril à mars, puis le fichier en cours.
ENCHERES = [
    ("c312358e-87da-480e-88cc-d45c1dce1b41", dt.date(2025, 4, 1), dt.date(2026, 3, 31)),
    (gb.ENCHERES, dt.date(2026, 3, 31), dt.date.max),
]
POSTES = ("marche", "equilibrage", "ecarts", "frequence", "autres_reserves")
PREMIER_JOUR = ENCHERES[0][1]
MW_MIN = 5
JOURS_DEFINITIFS = 45  # Elexon corrige ses chiffres pendant quelques semaines : figés après ce délai
UNITES_PAR_REQUETE = 50
PREFIXES_ELEXON = ("E_", "T_", "2_")

Fiches = dict[str, dict[str, Any]]  # {identifiant Elexon: nom, exploitant, mw, unités aux enchères}
Brut = dict[str, list[Any]]  # données publiées d'un jour, telles que gardées sur disque

_verrou = threading.Lock()


# --- calcul, sans accès réseau ----------------------------------------------------------------------------------


def minuit(jour: dt.date) -> dt.datetime:
    return dt.datetime.combine(jour, dt.time(), LONDRES).astimezone(UTC)


def demi_heures(jour: dt.date) -> int:
    """48, sauf 46 et 50 aux changements d'heure."""
    return round((minuit(jour + UN_JOUR) - minuit(jour)) / DEMI_HEURE)


def calculer(
    pn: Vecteur,
    compteur: Vecteur,
    volume: Vecteur,
    paiement: Vecteur,
    mw_reserves: Vecteur,
    prix_reserves: Vecteur,
    veille: Vecteur,
    jour: Vecteur,
    ecart: Vecteur,
) -> dict[str, Vecteur]:
    """Revenu par poste et par demi-heure, en £.

    pn, compteur, volume, paiement : [batterie, demi-heure] en MWh et en £ ; compteur vaut nan s'il n'est pas encore
    publié. mw_reserves : [batterie, produit, demi-heure] ; prix_reserves : [produit, demi-heure] ; les trois prix :
    [demi-heure], en £/MWh."""
    nb_batteries, nb_periodes = pn.shape
    prix_veille, prix_ecart = np.where(np.isnan(veille), jour, veille), np.nan_to_num(ecart)
    horaire = np.repeat(pn.reshape(nb_batteries, nb_periodes // 2, 2).mean(2), 2, axis=1)
    ecarts = np.nan_to_num(compteur - pn - volume)
    volume_inconnu = (paiement != 0) & (abs(volume) < 1e-6)  # paiement publié sans son volume
    ecarts = np.where(volume_inconnu, 0, ecarts)

    def energie_de_frequence(sens: str) -> Vecteur:
        """MWh que les réserves de fréquence vendues peuvent expliquer, par demi-heure."""
        rangs = [gb.PRODUITS.index(famille + sens) for famille in gb.FREQUENCE]
        return mw_reserves[:, rangs].sum(1) / 2

    hausse, baisse = energie_de_frequence("L"), energie_de_frequence("H")
    revenu_reserves = mw_reserves * prix_reserves / 2
    est_frequence = np.array([produit[:2] in gb.FREQUENCE for produit in gb.PRODUITS])
    return {
        "marche": horaire * prix_veille + (pn - horaire) * jour,
        "equilibrage": paiement,
        "ecarts": (ecarts - np.clip(ecarts, -baisse, hausse)) * prix_ecart,
        "frequence": revenu_reserves[:, est_frequence].sum(1),
        "autres_reserves": revenu_reserves[:, ~est_frequence].sum(1),
    }


# --- marché de capacité -----------------------------------------------------------------------------------------


@lru_cache(1)
def _contrats() -> dict[str, Any]:
    return json.loads((Path(__file__).parent / "capacite.json").read_text("utf-8"))


def _jours_du_mois(jour: dt.date) -> int:
    premier = jour.replace(day=1)
    return ((premier + 32 * UN_JOUR).replace(day=1) - premier).days


def capacite(batterie: str, jour: dt.date) -> float | None:
    """Paiement du marché de capacité ce jour-là, en £. None si aucun contrat public n'a pu être rattaché à cette
    batterie."""
    registre = _contrats()
    if batterie not in registre["contrats"]:
        return None
    annee, mois = str(jour.year - (jour.month < 10)), (jour.month - 10) % 12  # année de livraison, d'octobre à sept.
    if annee not in registre["poids"]:
        return None
    par_an = sum(livres for _, du, au, _, livres in registre["contrats"][batterie] if du <= str(jour) <= au)
    return float(par_an * registre["poids"][annee][mois] / _jours_du_mois(jour))


def capacite_du_mois(batterie: str, mois: str, mw: float) -> int | None:
    """Même paiement sur un mois « 2026-06 », en £/MW/an."""
    premier = dt.date.fromisoformat(f"{mois}-01")
    nb_jours, total = _jours_du_mois(premier), 0.0
    for k in range(nb_jours):
        paiement = capacite(batterie, premier + k * UN_JOUR)
        if paiement is None:
            return None
        total += paiement
    return round(total / nb_jours * 365 / mw)


# --- données publiques ------------------------------------------------------------------------------------------


def _telecharger_parc() -> list[dict[str, Any]]:
    unites = {
        unite["nationalGridBmUnit"]: unite
        for unite in gb.telecharger(f"{ELEXON}/reference/bmunits/all")
        if unite.get("nationalGridBmUnit")
    }
    fiches: Fiches = {}
    requete = f"""SELECT distinct "auctionUnit" u from "{gb.ENCHERES}" where "technologyType"='Batteries'"""
    for ligne in gb.interroger_neso(requete):
        unite = unites.get(ligne["u"])
        if unite is None:
            continue
        identifiant, mw = unite["elexonBmUnit"] or "", float(unite["generationCapacity"] or 0)
        if identifiant[:2] not in PREFIXES_ELEXON or mw < MW_MIN:
            continue
        fiche: dict[str, Any] = {
            "id": identifiant,
            "nom": (unite["bmUnitName"] or identifiant).strip(),
            "exploitant": (unite["leadPartyName"] or "").strip(),
            "mw": mw,
            "unites": [],
        }
        fiches.setdefault(identifiant, fiche)["unites"].append(ligne["u"])
    return sorted(fiches.values(), key=lambda fiche: fiche["nom"].lower())


def parc(corrige: bool = True) -> Fiches:
    """Batteries présentes aux enchères et équipées d'un compteur publié. Relu chaque mois.

    La puissance déclarée à Elexon est parfois fausse, du simple au double : britannique.json donne alors celle que la
    batterie atteint."""
    puissances = gb.reglages()["puissances"] if corrige else {}
    fiches = gb.garder(f"parc_{dt.date.today():%Y-%m}", True, _telecharger_parc)
    return {fiche["id"]: fiche | {"mw": puissances.get(fiche["id"], fiche["mw"])} for fiche in fiches}


def _requete_reserves(fichier: str, debut: dt.datetime, fin: dt.datetime) -> str:
    du, au = ((t.replace(tzinfo=None)).isoformat() for t in (debut - dt.timedelta(hours=5), fin))
    return (
        'SELECT "auctionUnit" u,"auctionProduct" p,"executedQuantity" q,"clearingPrice" c,"deliveryStart" a'
        f""" from "{fichier}" where "technologyType"='Batteries'"""
        f""" and "deliveryStart">='{du}' and "deliveryStart"<'{au}'"""
    )


def _telecharger(jour: dt.date, batteries: Sequence[str]) -> Brut:
    """Tout ce qui est publié pour ce jour, brut. Quatre requêtes à la fois."""
    debut, fin = minuit(jour), minuit(jour + UN_JOUR)
    periode = [("from", f"{debut:%Y-%m-%dT%H:%MZ}"), ("to", f"{fin:%Y-%m-%dT%H:%MZ}")]
    jours_voisins = [("settlementDateFrom", jour - UN_JOUR), ("settlementDateTo", jour + UN_JOUR)]
    lots = [
        [("bmUnit", b) for b in batteries[i : i + UNITES_PAR_REQUETE]]
        for i in range(0, len(batteries), UNITES_PAR_REQUETE)
    ]
    reglement = f"{ELEXON}/balancing/settlement"
    filtre_veille = {
        "resource_id": gb.VEILLE,
        "filters": json.dumps({"IMRP_Date": f"{jour} 00:00:00.0000000"}),
        "limit": 60,
    }
    with ThreadPoolExecutor(4) as fils:

        def lire(url: str, parametres: Any = None) -> Future[Any]:
            return fils.submit(gb.telecharger, url, parametres)

        def acceptations(quoi: str) -> list[Future[Any]]:
            return [
                lire(f"{reglement}/indicative/{quoi}/all/{sens}/{jour}", lot)
                for sens in ("bid", "offer")
                for lot in lots
            ]

        demandes: dict[str, list[Future[Any]]] = {
            "ecart": [lire(f"{reglement}/system-prices/{jour}")],
            "jour": [lire(f"{ELEXON}/balancing/pricing/market-index", [*periode, ("dataProviders", "APXMIDP")])],
            "veille": [lire(gb.LCCC, filtre_veille)],
            "reserves": [
                fils.submit(gb.interroger_neso, _requete_reserves(fichier, debut, fin))
                for fichier, premier, dernier in ENCHERES
                if premier <= jour <= dernier
            ],
            "programme": [lire(f"{ELEXON}/datasets/PN/stream", periode + lot) for lot in lots],
            "compteur": [lire(f"{ELEXON}/datasets/B1610/stream", jours_voisins + lot) for lot in lots],
            "paiement": acceptations("cashflows"),
            "volume": acceptations("volumes"),
        }
        reponses = {nom: [demande.result() for demande in liste] for nom, liste in demandes.items()}

    def lignes(nom: str) -> Iterable[Any]:
        for reponse in reponses[nom]:
            yield from reponse["data"] if isinstance(reponse, dict) else reponse

    def du_jour(nom: str) -> Iterable[Any]:
        return (x for x in lignes(nom) if x["settlementDate"] == str(jour))

    def accepte(nom: str, champ: str) -> list[tuple[str, int, float]]:
        return [
            (x["bmUnit"], x["settlementPeriod"], x[champ])
            for x in lignes(nom)
            if x[champ] and x.get("dataType", "Original") == "Original"
        ]

    programme: dict[tuple[str, int], float] = {}
    for x in du_jour("programme"):  # programme en MW, par segments -> MWh par demi-heure
        cle = x["bmUnit"], x["settlementPeriod"]
        heures = (gb.instant(x["timeTo"]) - gb.instant(x["timeFrom"])).total_seconds() / 3600
        programme[cle] = programme.get(cle, 0) + (x["levelFrom"] + x["levelTo"]) / 2 * heures
    veille = reponses["veille"][0]["result"]["records"]
    return {
        "ecart": [(x["settlementPeriod"], x["systemSellPrice"]) for x in lignes("ecart")],
        "jour": [(x["startTime"], x["price"]) for x in lignes("jour") if x["volume"] > 0],
        "veille": [(int(x["Settlement_Period"]), float(x["IMRP_Amount"])) for x in veille],
        "programme": [(*cle, round(mwh, 5)) for cle, mwh in programme.items() if mwh],
        "compteur": [(x["bmUnit"], x["settlementPeriod"], x["quantity"]) for x in du_jour("compteur")],
        "paiement": accepte("paiement", "totalCashflow"),
        "volume": accepte("volume", "totalVolumeAccepted"),
        "reserves": [(x["u"], x["p"], float(x["q"]), float(x["c"]), x["a"]) for x in lignes("reserves")],
    }


def _definitif(jour: dt.date) -> bool:
    return (dt.date.today() - jour).days > JOURS_DEFINITIFS


def lire(jour: dt.date, fiches: Fiches) -> Brut:
    """Données publiques du jour, gardées dans data/britannique."""
    return gb.garder(f"jour_{jour}", _definitif(jour), lambda: _telecharger(jour, list(fiches)))


def tableaux(brut: Brut, jour: dt.date, fiches: Fiches) -> dict[str, Vecteur]:
    """Données brutes -> arguments de calculer()."""
    nb_periodes, nb_batteries, nb_produits = demi_heures(jour), len(fiches), len(gb.PRODUITS)
    rang = {batterie: i for i, batterie in enumerate(fiches)}
    rang_unite = {unite: rang[b] for b, fiche in fiches.items() for unite in fiche["unites"]}
    par_batterie = {nom: np.zeros((nb_batteries, nb_periodes)) for nom in ("programme", "volume", "paiement")}
    compteur = np.full((nb_batteries, nb_periodes), np.nan)
    prix_veille, prix_jour, prix_ecart = (np.full(nb_periodes, np.nan) for _ in range(3))

    def demi_heure(instant: dt.datetime) -> int:
        return (instant - minuit(jour)) // DEMI_HEURE

    for periode, prix in brut["ecart"]:
        prix_ecart[periode - 1] = prix
    for debut, prix in brut["jour"]:
        if 0 <= (k := demi_heure(gb.instant(debut))) < nb_periodes:
            prix_jour[k] = prix
    for heure, prix in brut["veille"]:
        prix_veille[2 * heure - 2 : 2 * heure] = prix
    for nom, valeurs in par_batterie.items():
        for batterie, periode, valeur in brut[nom]:
            if batterie in rang:
                valeurs[rang[batterie], periode - 1] += valeur
    for batterie, periode, valeur in brut["compteur"]:
        if batterie in rang:
            compteur[rang[batterie], periode - 1] = valeur
    mw_reserves = np.zeros((nb_batteries, nb_produits, nb_periodes))
    prix_reserves = np.zeros((nb_produits, nb_periodes))
    for unite, produit, mw, prix, debut in brut["reserves"]:
        if produit not in gb.PRODUITS:
            continue
        p, premiere = gb.PRODUITS.index(produit), demi_heure(gb.instant_utc(debut))
        derniere = premiere + gb.demi_heures_bloc(produit, debut)
        bloc = slice(max(premiere, 0), max(min(derniere, nb_periodes), 0))
        prix_reserves[p, bloc] = prix
        if unite in rang_unite:
            mw_reserves[rang_unite[unite], p, bloc] += mw
    if np.isnan(prix_jour).all() or not brut["reserves"]:
        raise ValueError("Les données de ce jour ne sont pas encore publiées.")
    return {
        "pn": par_batterie["programme"],
        "compteur": compteur,
        "volume": par_batterie["volume"],
        "paiement": par_batterie["paiement"],
        "mw_reserves": mw_reserves,
        "prix_reserves": prix_reserves,
        "veille": prix_veille,
        "jour": np.where(np.isnan(prix_jour), np.nanmean(prix_jour), prix_jour),
        "ecart": prix_ecart,
    }


# --- mesure d'une batterie --------------------------------------------------------------------------------------


def _ou_rien(valeur: float) -> float | None:
    return None if np.isnan(valeur) else float(valeur)


def mesurer(jour: dt.date, batterie: str) -> Resultat:
    """Revenu mesuré d'une batterie un jour donné, et sa place parmi toutes les autres."""
    hier = dt.datetime.now(LONDRES).date() - UN_JOUR
    if not PREMIER_JOUR <= jour <= hier:
        raise ValueError("Choisis un jour passé, à partir du 1er avril 2025.")
    with _verrou:
        fiches = parc()
        if batterie not in fiches:
            raise ValueError("Batterie inconnue")
        donnees = tableaux(lire(jour, fiches), jour, fiches)
    revenus, fiche, i = calculer(**donnees), fiches[batterie], list(fiches).index(batterie)
    mw = np.array([f["mw"] for f in fiches.values()])
    total = sum(revenus[poste].sum(1) for poste in POSTES) / mw
    mouvement = abs(donnees["pn"]).sum(1) + abs(donnees["volume"]).sum(1) + donnees["mw_reserves"].sum((1, 2))
    actives = (mouvement > 0) | (np.arange(len(fiches)) == i)
    mw_actifs = mw * actives
    compteur, veille = donnees["compteur"][i], donnees["veille"]
    compteur_complet = not np.isnan(compteur).any()
    paiement_capacite = capacite(batterie, jour)
    return {
        "date": str(jour),
        "batterie": {cle: fiche[cle] for cle in ("id", "nom", "exploitant", "mw")},
        "total": float(total[i]),
        "total_livres": float(total[i] * fiche["mw"]),
        "postes": {poste: float(revenus[poste][i].sum() / fiche["mw"]) for poste in POSTES},
        "capacite": None if paiement_capacite is None else paiement_capacite / fiche["mw"],
        "parc": {
            "batteries": int(actives.sum()),
            "mw": float(mw_actifs.sum()),
            "total": float(mw_actifs @ total / mw_actifs.sum()),
            "rang": int((total[actives] > total[i]).sum()) + 1,
            "postes": {poste: float(revenus[poste][actives].sum() / mw_actifs.sum()) for poste in POSTES},
        },
        "compteur": compteur_complet,
        "prix_veille": not np.isnan(veille).any(),
        "source_capacite": _contrats()["source"],
        "definitif": compteur_complet and _definitif(jour),
        "dechargee_mwh": float(np.nansum(np.clip(compteur, 0, None))) if compteur_complet else None,
        "demi_heures": [
            {
                "heure": f"{(minuit(jour) + k * DEMI_HEURE).astimezone(LONDRES):%H:%M}",
                "veille": _ou_rien(veille[k]),
                "programme_mw": float(donnees["pn"][i, k] * 2),
                "compteur_mw": _ou_rien(compteur[k] * 2),
                "revenu": float(sum(revenus[poste][i, k] for poste in POSTES) / fiche["mw"]),
            }
            for k in range(len(veille))
        ],
        "source": gb.SOURCE,
    }
