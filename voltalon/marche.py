"""Données de marché : day-ahead (Energy-Charts), réserves françaises (RTE), le reste importé ou modélisé."""

from __future__ import annotations

import csv
import datetime as dt
import io
import os
import sqlite3
import threading
import time
import zlib
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import requests

from .modeles import ZONES
from .prevision import Previsions, marcher, sur_96
from .typage import Jour, JourObserve, Parametres, Prix, Resultat, Vecteur

BASE = Path(os.environ.get("VOLTALON_DATA", Path(__file__).resolve().parent.parent / "data"))
TZ = ZoneInfo("Europe/Paris")
UN_JOUR = dt.timedelta(days=1)
QUART = 900  # secondes

API = "https://api.energy-charts.info/price"
API_RTE = "https://www.services-rte.com/api/public/racoon/procuredReserves"  # interface publique, non documentée
API_RTE_ENERGIE = "https://www.services-rte.com/api/public/mars"
ODRE = "https://odre.opendatasoft.com/api/explore/v2.1/catalog/datasets"
API_ECO2MIX = f"{ODRE}/eco2mix-national-tr/exports/json"
API_REGISTRE = f"{ODRE}/registre-national-installation-production-stockage-electricite-agrege/exports/json"
HORS_CONTINENT = ("2A", "2B", "971", "972", "973", "974", "976")

RESERVES = {("FCR", "UP_DOWN"): "fcr", ("AFRR", "UP"): "up", ("AFRR", "DOWN"): "dn"}
VOLUMES = {"fcr": "q_fcr", "up": "q_up", "dn": "q_dn"}
SENS = (("up", 1), ("dn", -1))
OFFRE_AFRR_MW = 950.0  # offres d'énergie aFRR en France : moyenne de 13 jours relevés de nov. 2025 à déc. 2026
ACHATS_MW = {"fcr": 700.0, "up": 700.0, "dn": 720.0}  # janvier 2026, pour les jours dont le volume n'est pas publié
# aFRR livrée par MW de batterie visible dans éCO2mix, en part du plafond moyen (nov.-déc. 2026, validation/france.py).
# FCR inconnue.
PART_BATTERIES = {"fcr": 1.0, "up": 0.86, "dn": 0.59}
DEBUT_AFRR = dt.date(2026, 1, 1)  # premier jour de publication continue de l'aFRR

SERIES = {
    "da": "Prix day-ahead (€/MWh)",
    "id": "Prix intraday (€/MWh)",
    "fcr": "Capacité FCR (€/MW/h)",
    "up": "Capacité aFRR hausse (€/MW/h)",
    "dn": "Capacité aFRR baisse (€/MW/h)",
    "act_up": "Énergie aFRR hausse (€/MWh)",
    "act_dn": "Énergie aFRR baisse (€/MWh)",
    "tau_up": "Part activée aFRR hausse (0 à 1)",
    "tau_dn": "Part activée aFRR baisse (0 à 1)",
    "bat_c": "Charge du parc de batteries (MW)",
    "bat_d": "Décharge du parc de batteries (MW)",
    "q_fcr": "FCR achetée par RTE (MW)",
    "q_up": "aFRR hausse achetée par RTE (MW)",
    "q_dn": "aFRR baisse achetée par RTE (MW)",
    "parc": "Puissance du parc de batteries (MW)",
}

Points = dict[str, list[tuple[int, float]]]  # {série: [(instant, valeur)]}
Marche = tuple[dict[dt.date, JourObserve], Previsions]

version = 0  # augmente à chaque écriture : les résultats gardés en mémoire en dépendent
_cache: dict[str, Marche] = {}
_verrou = threading.RLock()


# --- base locale ------------------------------------------------------------------------------------------------


@contextmanager
def connexion() -> Iterator[sqlite3.Connection]:
    """Base locale, créée au premier usage. Les écritures sont validées à la sortie, ou annulées en cas d'erreur."""
    BASE.mkdir(parents=True, exist_ok=True)
    base = sqlite3.connect(BASE / "voltalon.db", timeout=30)
    try:
        base.execute(
            "CREATE TABLE IF NOT EXISTS prix(zone TEXT, serie TEXT, ts INTEGER, valeur REAL, source TEXT,"
            " PRIMARY KEY(zone, serie, ts)) WITHOUT ROWID"
        )
        base.execute("CREATE TABLE IF NOT EXISTS actifs(id INTEGER PRIMARY KEY, json TEXT NOT NULL)")
        with base:
            yield base
    finally:
        base.close()


def _minuit(jour: dt.date) -> dt.datetime:
    return dt.datetime(jour.year, jour.month, jour.day, tzinfo=TZ)


def _seconde(jour: dt.date) -> int:
    return int(_minuit(jour).timestamp())


def _date(instant: int) -> dt.date:
    return dt.datetime.fromtimestamp(instant, TZ).date()


def _aujourd_hui() -> dt.date:
    return dt.datetime.now(TZ).date()


def ecrire(
    zone: str,
    serie: str,
    instants: Iterable[int],
    valeurs: Iterable[float | None],
    source: str,
    pas_max: int | None = None,
) -> int:
    """Range une série au quart d'heure ; un pas plus long est répété. Un import n'est jamais écrasé."""
    global version
    points = sorted(
        (int(t), float(v)) for t, v in zip(instants, valeurs, strict=False) if v is not None and np.isfinite(v)
    )
    if not points:
        return 0
    pas_max = pas_max or (14400 if serie in VOLUMES else 3600)
    lignes, pas = [], QUART
    for i, (instant, valeur) in enumerate(points):
        if i + 1 < len(points):
            pas = min(max(points[i + 1][0] - instant, QUART), pas_max)
        lignes += [(zone, serie, instant + k, valeur, source) for k in range(0, pas, QUART)]
    with connexion() as base:
        base.executemany(
            "INSERT INTO prix VALUES(?,?,?,?,?) ON CONFLICT(zone, serie, ts) DO UPDATE SET valeur=excluded.valeur,"
            " source=excluded.source WHERE excluded.source='Import' OR prix.source<>'Import'",
            lignes,
        )
    with _verrou:
        version += 1
        _cache.clear()
    return len(lignes)


def couverture() -> list[Resultat]:
    """Période, nombre de points et sources de chaque série présente dans la base."""
    with connexion() as base:
        lignes = base.execute(
            "SELECT zone, serie, min(ts), max(ts), count(*), group_concat(DISTINCT source) FROM prix"
            " GROUP BY zone, serie"
        ).fetchall()
    return [
        {
            "zone": zone,
            "serie": serie,
            "debut": str(_date(premier)),
            "fin": str(_date(dernier)),
            "points": points,
            "source": source,
        }
        for zone, serie, premier, dernier, points, source in lignes
    ]


def _dernier_instant(serie: str) -> int:
    with connexion() as base:
        return base.execute("SELECT max(ts) FROM prix WHERE zone='FR' AND serie=?", (serie,)).fetchone()[0] or 0


# --- sources publiques ------------------------------------------------------------------------------------------


def _lire_json(url: str, **parametres: Any) -> Any:
    reponse = requests.get(url, params=parametres, timeout=90)
    reponse.raise_for_status()
    return reponse.json()


def _demander_prix(zone: str, debut: dt.date, fin: dt.date) -> requests.Response:
    """Energy-Charts limite le nombre de requêtes : on attend le temps demandé, six essais au plus."""
    for essai in range(6):
        reponse = requests.get(API, params={"bzn": zone, "start": str(debut), "end": str(fin)}, timeout=60)
        if reponse.status_code != 429:
            break
        time.sleep(min(float(reponse.headers.get("Retry-After") or 5 * (essai + 1)), 30))
    return reponse


def synchroniser(zone: str, jours: int = 420, pause: float = 1.5) -> int:
    """Complète l'historique day-ahead ; ne redemande que ce qui manque à la fin."""
    if zone not in ZONES:
        raise ValueError("Zone inconnue")
    fin = _aujourd_hui() + UN_JOUR
    debut = fin - dt.timedelta(days=jours)
    with connexion() as base:
        premier, dernier = base.execute(
            "SELECT min(ts), max(ts) FROM prix WHERE zone=? AND serie='da'", (zone,)
        ).fetchone()
    if dernier and _date(premier) <= debut + 2 * UN_JOUR:
        debut = max(debut, _date(dernier))
    ecrits = 0
    while debut <= fin:
        fin_tranche = min(debut + dt.timedelta(days=180), fin)
        reponse = _demander_prix(zone, debut, fin_tranche)
        if reponse.status_code == 404 and ecrits:
            break
        reponse.raise_for_status()
        contenu = reponse.json()
        ecrits += ecrire(zone, "da", contenu["unix_seconds"], contenu["price"], "Energy-Charts")
        debut = fin_tranche + UN_JOUR
        time.sleep(pause)
    return ecrits


def lire_rte(reponse: Any) -> tuple[int, Points]:
    """Pas en minutes et {série: [(instant, €/MW/h ou MW achetés)]}. RTE publie en € par MW et par pas de temps."""
    pas = int(reponse["timeStep"])
    series: Points = {}
    for ligne in reponse["values"]:
        serie = RESERVES.get((ligne["reserveType"], ligne["direction"]))
        if serie is None or ligne["temporality"] != "DAILY" or ligne["price"] is None:
            continue
        instant = int(dt.datetime.fromisoformat(ligne["startDate"]).timestamp())
        series.setdefault(serie, []).append((instant, float(ligne["price"]) * 60 / pas))
        if ligne.get("quantity") is not None:
            series.setdefault(VOLUMES[serie], []).append((instant, float(ligne["quantity"])))
    return pas, series


def lire_activations(reponse: Any) -> tuple[int, Points]:
    """Part des offres françaises activée et prix moyen de l'énergie aFRR, par quart d'heure."""
    series: Points = {"tau_up": [], "act_up": [], "tau_dn": [], "act_dn": []}
    for ligne in reponse["chartValues"]:
        instant = int(horodatage(ligne["timestamp"]).timestamp())
        for sens_rte, sens in (("upward", "up"), ("downward", "dn")):
            volume = ligne[f"{sens_rte}AfrrActivatedVolumeInFr"]
            prix = ligne[f"{sens_rte}WeightedAveragePriceAfrrActivatedForFr"]
            if volume is None or (prix is None and float(volume) > 0):
                continue
            series[f"tau_{sens}"].append((instant, min(max(float(volume), 0) / OFFRE_AFRR_MW, 1.0)))
            series[f"act_{sens}"].append((instant, float(prix or 0)))
    return 15, {serie: points for serie, points in series.items() if points}


def _completer(url: str, lire: Callable[[Any], tuple[int, Points]], manque: list[dt.date], pause: float) -> int:
    """Télécharge les jours manquants, par tranches de 30 jours au plus."""

    def utc(jour: dt.date) -> str:
        return _minuit(jour).astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    ecrits = 0
    while manque:
        debut = manque[0]
        fin = max(d for d in manque if d < debut + dt.timedelta(days=30)) + UN_JOUR
        manque = [d for d in manque if d >= fin]
        pas, series = lire(_lire_json(url, startDate=utc(debut), endDate=utc(fin)))
        for serie, points in series.items():
            instants, valeurs = zip(*points, strict=True)
            ecrits += ecrire("FR", serie, instants, valeurs, "RTE", pas_max=pas * 60)
        time.sleep(pause)
    return ecrits


def synchroniser_reserves(jours: int = 420, pause: float = 0.5) -> int:
    """Complète FCR, capacité et énergie aFRR françaises ; ne demande que les périodes où il manque un jour."""
    aujourd_hui = _aujourd_hui()
    with connexion() as base:
        connus = {
            serie: {
                _date(instant)
                for (instant,) in base.execute("SELECT ts FROM prix WHERE zone='FR' AND serie=?", (serie,))
            }
            for serie in ("fcr", "up", "dn", "act_up", "act_dn", *VOLUMES.values())
        }

    def complet(jour: dt.date, *reserves: str) -> bool:
        return all(jour in connus[r] and jour in connus[VOLUMES[r]] for r in reserves)

    def energie_a_demander(jour: dt.date) -> bool:
        # la veille est redemandée : RTE complète ses activations avec un peu de retard
        connu = jour in connus["act_up"] and jour in connus["act_dn"]
        return jour < aujourd_hui and (jour >= aujourd_hui - UN_JOUR or not connu)

    tous = [aujourd_hui + (1 - k) * UN_JOUR for k in range(jours, -1, -1)]
    capacite = [d for d in tous if not complet(d, "fcr") or (d >= DEBUT_AFRR and not complet(d, "up", "dn"))]
    energie = [d for d in tous if energie_a_demander(d)]
    return _completer(API_RTE, lire_rte, capacite, pause) + _completer(
        API_RTE_ENERGIE, lire_activations, energie, pause
    )


def synchroniser_parc() -> int:
    """Charge et décharge de toutes les batteries françaises (éCO2mix). Ce flux ne garde qu'environ deux mois :
    chaque lancement complète l'historique local."""
    depart = max(_dernier_instant("bat_d"), time.time() - 100 * 86400) - 2 * 86400
    depuis = dt.datetime.fromtimestamp(depart, dt.UTC)
    lignes = _lire_json(
        API_ECO2MIX,
        select="date_heure,stockage_batterie,destockage_batterie",
        where=f"date_heure >= '{depuis:%Y-%m-%dT%H:%M:%SZ}' and destockage_batterie is not null",
    )
    mesures = sorted(
        (
            int(dt.datetime.fromisoformat(ligne["date_heure"]).timestamp()),
            abs(float(ligne["stockage_batterie"] or 0)),
            abs(float(ligne["destockage_batterie"])),
        )
        for ligne in lignes
    )
    if not mesures:
        return 0
    instants, charge, decharge = zip(*mesures, strict=True)
    source = "RTE éCO2mix"
    return ecrire("FR", "bat_c", instants, charge, source) + ecrire("FR", "bat_d", instants, decharge, source)


def synchroniser_registre(jours: int = 420) -> int:
    """Puissance totale des batteries en service en métropole continentale, jour par jour (registre national)."""
    aujourd_hui = _aujourd_hui()
    if _dernier_instant("parc") >= _seconde(aujourd_hui + UN_JOUR):
        return 0
    exclus = ",".join(f"'{departement}'" for departement in HORS_CONTINENT)
    lignes = _lire_json(
        API_REGISTRE,
        select="datemiseenservice_date,sum(puismaxinstallee) as kw",
        group_by="datemiseenservice_date",
        where=f"codetechnologie='BATTE' and regime='En service' and not codedepartement in ({exclus})",
    )
    mises_en_service = [((x["datemiseenservice_date"] or "")[:10], float(x["kw"] or 0) / 1000) for x in lignes]
    dates_ = [aujourd_hui + (1 - k) * UN_JOUR for k in range(jours + 1, -1, -1)]
    puissance = [sum(mw for debut, mw in mises_en_service if debut <= str(d)) for d in dates_]
    if min(puissance) <= 0:
        return 0
    return ecrire("FR", "parc", map(_seconde, dates_), puissance, "ODRÉ, registre national", pas_max=90000)


# --- imports ----------------------------------------------------------------------------------------------------

COLONNES_EN = {"timestamp": "horodatage", "value": "valeur", "product": "produit", "revenue_eur": "revenu_eur"}


def lire_csv(texte: str) -> list[dict[str, str]]:
    """CSV à en-tête (français ou anglais), séparateur ; ou , et décimale . ou ,"""
    contenu = texte.lstrip("\ufeff").splitlines()
    if not contenu:
        raise ValueError("Fichier vide")
    separateur = ";" if ";" in contenu[0] else ","
    lignes = list(csv.DictReader(io.StringIO("\n".join(contenu)), delimiter=separateur))
    if not lignes:
        raise ValueError("Aucune ligne de données")

    def colonne(nom: str | None) -> str:
        propre = (nom or "").strip().lower()
        return COLONNES_EN.get(propre, propre)

    # une ligne plus longue que l'en-tête donne une liste : on l'ignore
    return [
        {colonne(nom): (valeur or "").strip() for nom, valeur in ligne.items() if not isinstance(valeur, list)}
        for ligne in lignes
    ]


def horodatage(texte: str) -> dt.datetime:
    """Date ISO ; sans fuseau, c'est l'heure de Paris."""
    instant = dt.datetime.fromisoformat(texte.replace("Z", "+00:00"))
    return instant if instant.tzinfo else instant.replace(tzinfo=TZ)


def nombre(texte: str) -> float:
    return float(texte.replace("\u202f", "").replace(" ", "").replace(",", "."))


def importer(zone: str, serie: str, texte: str) -> int:
    """Range une série fournie par l'utilisateur ; rend le nombre de quarts d'heure écrits."""
    if serie not in SERIES or zone not in ZONES:
        raise ValueError("Série ou zone inconnue")
    instants, valeurs = [], []
    for numero, ligne in enumerate(lire_csv(texte), 2):
        try:
            instant = int(horodatage(ligne["horodatage"]).timestamp())
            if instant % QUART:
                raise ValueError("horodatage hors quart d'heure")
            valeurs.append(nombre(ligne["valeur"]))
            instants.append(instant)
        except KeyError:
            raise ValueError("Colonnes attendues : horodatage ; valeur") from None
        except ValueError as erreur:
            raise ValueError(f"Ligne {numero} : {erreur}") from erreur
    return ecrire(zone, serie, instants, valeurs, "Import")


# --- journées prêtes pour le moteur -----------------------------------------------------------------------------


def charger(zone: str) -> Marche:
    """Jours dont le prix day-ahead est complet, avec les autres séries complètes ce jour-là, et les prévisions."""
    with _verrou:
        if zone in _cache:
            return _cache[zone]
        with connexion() as base:
            series = {
                serie: dict(
                    base.execute(
                        "SELECT ts, valeur FROM prix WHERE zone=? AND serie=? ORDER BY ts", (zone, serie)
                    ).fetchall()
                )
                for serie in SERIES
            }
        jours: dict[dt.date, JourObserve] = {}
        prix = series["da"]
        if prix:
            jour, fin = _date(min(prix)), _date(max(prix))
            while jour <= fin:
                instants = range(_seconde(jour), _seconde(jour + UN_JOUR), QUART)
                if all(t in prix for t in instants):
                    completes = {s: valeurs for s, valeurs in series.items() if all(t in valeurs for t in instants)}
                    observe = {s: np.array([valeurs[t] for t in instants]) for s, valeurs in completes.items()}
                    jours[jour] = {"ts": np.array(instants), **observe}
                jour += UN_JOUR
        _cache[zone] = (jours, marcher(jours))
        return _cache[zone]


def dates(zone: str, debut: dt.date | None = None, fin: dt.date | None = None) -> list[dt.date]:
    """Jours simulables : prix complets, veille connue et prévision disponible."""
    jours, previsions = charger(zone)
    return [
        d
        for d in sorted(previsions)
        if d in jours and d - UN_JOUR in jours and (debut is None or d >= debut) and (fin is None or d <= fin)
    ]


def etirer(valeurs: Vecteur, longueur: int) -> Vecteur:
    """Ramène une journée à une autre longueur (changement d'heure), en répétant ou sautant des points."""
    if len(valeurs) == longueur:
        return valeurs
    positions = (np.arange(longueur) * len(valeurs) / longueur).astype(int)
    return valeurs[np.minimum(positions, len(valeurs) - 1)]


def profil_pv(jour: dt.date, heures: Vecteur, rng: np.random.Generator) -> Vecteur:
    """Production PV pour 1 MWc : géométrie solaire à 46° N et nébulosité tirée au sort (modélisé)."""
    rang = jour.timetuple().tm_yday
    declinaison, latitude = np.radians(23.45 * np.sin(2 * np.pi * (284 + rang) / 365)), np.radians(46)
    angle = np.radians(15 * (heures - 13))
    hauteur = np.sin(latitude) * np.sin(declinaison) + np.cos(latitude) * np.cos(declinaison) * np.cos(angle)
    return np.clip(hauteur, 0, None) ** 1.15 * 0.88 * rng.beta(4, 2)


def _utile(taux: Vecteur, prix: Vecteur, da: Vecteur, sens: int) -> Vecteur:
    """Une offre d'énergie calée sur le prix day-ahead n'est activée que si le prix d'activation la rémunère."""
    return np.where(sens * (prix - da) >= 0, taux, 0.0)


def _a_l_energie(jour: JourObserve, sens: str) -> bool:
    return f"tau_{sens}" in jour and f"act_{sens}" in jour


def _plan(passe: list[JourObserve], modele: Prix, blocs: Vecteur, da: Vecteur) -> Prix:
    """Ce qu'un opérateur peut attendre la veille : moyenne par bloc des 7 derniers jours connus, sinon le modèle.

    da : prix day-ahead attendus. passe : ces derniers jours, du plus récent au plus ancien."""
    bloc_du_quart = np.minimum(np.arange(96) // 16, 5)

    def par_bloc(valeurs: Vecteur) -> Vecteur:
        return np.bincount(bloc_du_quart, weights=valeurs, minlength=6) / 16

    plan = {"da": da, "id": da}
    for serie in VOLUMES:
        moyennes = [par_bloc(sur_96(jour[serie])) for jour in passe if serie in jour]
        plan[serie] = np.mean(moyennes, 0)[blocs] if moyennes else modele[serie]
    for sens, signe in SENS:
        tau, act = f"tau_{sens}", f"act_{sens}"
        observes = [
            (sur_96(_utile(jour[tau], jour[act], jour["da"], signe)), sur_96(jour[act] - jour["da"]))
            for jour in passe
            if _a_l_energie(jour, sens)
        ]
        if observes:
            poids = sum(taux.sum() for taux, _ in observes)
            prime = sum((taux * ecart).sum() for taux, ecart in observes) / poids if poids > 0 else 0.0
            plan[tau] = np.mean([par_bloc(taux) for taux, _ in observes], 0)[blocs]
            plan[act] = da + prime
        else:
            plan[tau], plan[act] = modele[tau], da + modele[act] - modele["da"]
    return plan


def _plafonds(jour: JourObserve, blocs: Vecteur, zone: str) -> Prix | None:
    """Part de sa puissance qu'une batterie peut vendre dans chaque réserve, par bloc. En France, RTE n'achète pas plus
    en moyenne. Ailleurs, une réserve sans prix réel importé ne rapporte rien."""
    if zone != "FR":
        return {serie: np.full(max(blocs) + 1, float(serie in jour)) for serie in VOLUMES}
    if "parc" not in jour:
        return None
    effectif = np.bincount(blocs)
    achats = {s: jour.get(volume, np.full(len(blocs), ACHATS_MW[s])) for s, volume in VOLUMES.items()}
    return {s: np.bincount(blocs, weights=mw / jour["parc"]) / effectif for s, mw in achats.items()}


def _prix_modelises(da: Vecteur, blocs: Vecteur, hyp: Parametres, rng: np.random.Generator) -> Prix:
    """Prix plausibles des marchés sans source, autour des hypothèses. L'ordre des tirages fixe les résultats."""
    nb_quarts = len(da)
    choc, alea = np.zeros(nb_quarts), rng.normal(0, 1, nb_quarts)
    for t in range(1, nb_quarts):
        choc[t] = 0.9 * choc[t - 1] + 0.436 * alea[t]

    def reserve(niveau: float, forme: Sequence[float]) -> Vecteur:
        return (niveau * np.asarray(forme) * rng.lognormal(-0.045, 0.3, 6))[blocs]

    taux = np.full(nb_quarts, hyp["taux_activation"])
    return {
        "da": da,
        "id": da + hyp["volatilite_id"] * max(da.std(), 5) * choc,
        "fcr": reserve(hyp["fcr_eur_mw_h"], [1.15, 1, 0.95, 0.9, 1, 1]),
        "up": reserve(hyp["afrr_hausse_eur_mw_h"], [0.7, 1.1, 0.9, 0.85, 1.5, 0.95]),
        "dn": reserve(hyp["afrr_baisse_eur_mw_h"], [1.3, 0.9, 1.1, 1.3, 0.6, 0.8]),
        "act_up": da + hyp["prime_activation"],
        "act_dn": da - hyp["prime_activation"],
        "tau_up": taux,
        "tau_dn": taux,
    }


def _prix_reels(jour: JourObserve, modele: Prix) -> Prix:
    """Prix publiés ; le modèle comble les séries absentes. Taux et prix d'activation vont ensemble."""
    reel = {serie: jour.get(serie, valeurs) for serie, valeurs in modele.items()}
    for sens, signe in SENS:
        tau, act = f"tau_{sens}", f"act_{sens}"
        if _a_l_energie(jour, sens):
            reel[tau] = _utile(jour[tau], jour[act], jour["da"], signe)
        else:
            reel[tau], reel[act] = modele[tau], modele[act]
    return reel


def preparer(zone: str, jours_voulus: Iterable[dt.date], hyp: Parametres, pv_mwc: float = 0.0) -> list[Jour]:
    """Assemble les entrées du moteur. `modeles` liste les séries non observées."""
    jours, previsions = charger(zone)
    prets: list[Jour] = []
    for date in jours_voulus:
        jour, hier = jours[date], jours.get(date - UN_JOUR)
        if hier is None or date not in previsions:
            continue
        da, nb_quarts = jour["da"], len(jour["da"])
        heures = np.array([dt.datetime.fromtimestamp(int(t), TZ).hour for t in jour["ts"]])
        blocs = heures // 4
        graine = zlib.crc32(f"{zone}{date}".encode())
        rng = np.random.default_rng(graine)
        modele = _prix_modelises(da, blocs, hyp, rng)
        pv = pv_mwc * profil_pv(date, heures + np.arange(nb_quarts) % 4 / 4, rng)
        reel = _prix_reels(jour, modele)
        passe = [jours[d] for k in range(1, 8) if (d := date - k * UN_JOUR) in jours]
        reserves_d_hier = {serie: etirer(hier[serie], nb_quarts) for serie in VOLUMES if serie in hier}
        ecart_id, clairvoyance = reel["id"] - da, hyp["clairvoyance_id"]
        brouillard = (1 - clairvoyance) * ecart_id.std() * rng.normal(0, 1, nb_quarts)
        prets.append(
            {
                "date": date,
                "ts": jour["ts"],
                "blocs": [int(b) for b in blocs],
                "graine": graine,
                "pv": pv,
                "reel": reel,
                "prevu": _plan(passe, modele, blocs, etirer(previsions[date], nb_quarts)),
                "veille": _plan(passe, modele, blocs, etirer(hier["da"], nb_quarts)) | reserves_d_hier,
                "plafonds": _plafonds(jour, blocs, zone),
                "id_vu": da + clairvoyance * ecart_id + brouillard,
                "modeles": [serie for serie in ("id", *VOLUMES) if serie not in jour]
                + [f"act_{sens}" for sens, _ in SENS if not _a_l_energie(jour, sens)],
            }
        )
    return prets
