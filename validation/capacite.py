"""Contrats du marché de capacité des batteries britanniques, un par un.

    python validation/capacite.py

Relit le registre public de NESO et écrit voltalon/capacite.json. À relancer après chaque enchère (mars) et chaque
1er octobre.

Le registre ne donne pas l'identifiant Elexon : chaque batterie est reliée à son contrat par le code postal du site,
relevé à la main dans sites_capacite.json (codes postaux, puis filtre facultatif sur le numéro de contrat). Les
centrales à gaz voisines sont écartées. Montant annuel = MW contractés x prix de l'enchère, indexé sur l'inflation pour
les enchères T-4 et T-3 seulement. Un contrat couvrant plusieurs batteries est réparti selon leur puissance.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import re
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, NamedTuple

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from voltalon import mesure

NESO = "https://api.neso.energy/api/3/action/datastore_search"
CONTRATS = "25a5fa2e-873d-41c5-8aaf-fbc2b06d79e6"
SITES_CM = "790f5fa0-f8eb-4d82-b98d-0d34d3e404e8"
PRIX = "784fa703-1460-42cd-a8bb-fba4dcabac8d"
POIDS = "https://www.emrsettlement.co.uk/document/settlement-data/historical-monthly-weighting-factors/"
IPC = "https://www.ons.gov.uk/generator?format=csv&uri=/economy/inflationandpriceindices/timeseries/d7bt/mm23"
SOURCE = (
    "Supported by National Energy SO Open Data. "
    "Contains public sector information licensed under the Open Government Licence v3.0 (ONS). "
    "Monthly weighting factors: EMR Settlement Limited."
)
ANNEES = (2024, 2025, 2026)  # années de livraison, d'octobre à septembre
MOIS_D_HIVER = ["OCT", "NOV", "DEC", "JAN", "FEB", "MAR", "APR"]
STOCKAGE = re.compile("attery|torage|BESS|ithium")
PERIODE = r"(\d\d/\d\d/\d{4}) - (\d\d/\d\d/\d{4})"
AUTRES_MW = {"T_WBURB-43": 31}  # machine du même contrat, absente des enchères (T_WBURB-41)
LIGNES_PAR_PAGE = 10000

Ligne = dict[str, Any]  # une ligne du registre, avec ses titres de colonnes d'origine


class Obligation(NamedTuple):
    debut: dt.date
    fin: dt.date
    mw: float


class Paiement(NamedTuple):
    """Une année de livraison d'un contrat."""

    contrat: str
    debut: str
    fin: str
    mw: float
    livres: int  # par an
    puissance: float  # puissance raccordée du contrat, pour contrôle


# --- lecture ----------------------------------------------------------------------------------------------------


def lire_registre(fichier: str) -> list[Ligne]:
    lignes: list[Ligne] = []
    while True:
        parametres: dict[str, str | int] = {"resource_id": fichier, "limit": LIGNES_PAR_PAGE, "offset": len(lignes)}
        reponse = requests.get(NESO, params=parametres, timeout=120)
        reponse.raise_for_status()
        lignes += reponse.json()["result"]["records"]
        time.sleep(1.5)  # NESO demande d'espacer les requêtes
        if len(lignes) % LIGNES_PAR_PAGE or not lignes:
            return lignes


def lire_csv(url: str) -> list[list[str]]:
    reponse = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=60)
    reponse.raise_for_status()
    return list(csv.reader(io.StringIO(reponse.text)))


def poids_mensuels() -> dict[int, list[float]]:
    """{année de livraison: part du paiement annuel versée chaque mois, d'octobre à septembre}"""
    poids: dict[int, list[float]] = {}
    annee = None
    for ligne in lire_csv(POIDS):
        titre = re.match(r"(\d{4})/\d{4} Delivery", ligne[0] if ligne else "")
        if titre:
            annee = int(titre[1])
            poids[annee] = []
        elif annee and len(ligne) > 1 and re.fullmatch(r"[\d.]+", ligne[1]):
            poids[annee].append(float(ligne[1]) / 100)
    return {annee: poids[annee] for annee in ANNEES}


def indice_d_hiver() -> Callable[[int], float]:
    """Indice des prix moyen d'octobre à avril, par année de début."""
    lignes = lire_csv(IPC)
    indices = {x[0]: float(x[1]) for x in lignes if len(x) == 2 and re.fullmatch(r"\d{4} [A-Z]{3}", x[0])}

    def moyenne(annee: int) -> float:
        valeurs = [indices[f"{annee + (rang > 2)} {mois}"] for rang, mois in enumerate(MOIS_D_HIVER)]
        return sum(valeurs) / len(valeurs)

    return moyenne


# --- contrats ---------------------------------------------------------------------------------------------------


def cle(ligne: Ligne) -> tuple[str, ...]:
    """Un contrat et ses sites portent les mêmes quatre champs."""
    return ligne["CMU ID"], ligne["Delivery Year"], ligne["Type"], ligne["Auction Name"]


def obligations(contrat: Ligne) -> list[Obligation]:
    """Volumes nets des échanges s'il y en a eu, sinon volume gagné à l'enchère.

    Contrat racheté (ST) : une ligne par enchère d'origine, chacune avec ses propres échanges. Le résumé y répète le
    total : on ne le lit pas."""

    def date(texte: str) -> dt.date:
        return dt.datetime.strptime(texte, "%d/%m/%Y").date()

    if contrat["Type"] == "ST":
        echanges = dict(re.findall(r"(T\d+): ([\d.]+) MW", contrat["List of Traded Capacity Obligations"] or ""))
        periodes = re.findall(rf"(T\d+): {PERIODE}", contrat["Period for which the transfer applies"] or "")
        return [Obligation(date(du), date(au), float(echanges[numero])) for numero, du, au in periodes]
    if resume := contrat["Capacity obligation Summary"]:
        return [
            Obligation(date(du), date(au), float(mw)) for du, au, mw in re.findall(rf"{PERIODE}:\s*([\d.]+) MW", resume)
        ]
    mw = float(contrat["Auction Acquired Capacity Obligation"] or 0)
    annees = map(int, re.findall(r"(\d{4})/\d{4}", contrat["Delivery Years for which Agreement Valid"] or ""))
    return [Obligation(dt.date(annee, 10, 1), dt.date(annee + 1, 9, 30), mw) for annee in annees]


def date_de_resiliation(contrat: Ligne) -> dt.date:
    if not str(contrat["Capacity Agreement has been Terminated"]).startswith("Y"):
        return dt.date.max
    texte = str(contrat["Date of Termination of Capacity Agreement"] or "")[:10]
    return dt.date.fromisoformat(texte) if texte else dt.date.max


def paiements(contrat: Ligne, enchere: Ligne, indice: Callable[[int], float]) -> Iterator[Paiement]:
    """Ce que le contrat rapporte chaque année de livraison."""
    resiliation = date_de_resiliation(contrat)
    prix = float(enchere["Clearing Price_GBP per kW per year"])
    base = re.search(r"(\d{4})/", str(enchere["Base Period for the Agreement"] or ""))
    indexe = base and re.search(r"\(T-[34]\)", contrat["Auction Name"])
    for annee in ANNEES:
        for obligation in obligations(contrat):
            debut = max(obligation.debut, dt.date(annee, 10, 1))
            fin = min(obligation.fin, dt.date(annee + 1, 9, 30), resiliation)
            if not obligation.mw or debut > fin:
                continue
            inflation = indice(annee - 1) / indice(int(base[1])) if base and indexe else 1
            yield Paiement(
                contrat["CMU ID"],
                str(debut),
                str(fin),
                obligation.mw,
                round(obligation.mw * 1000 * prix * inflation),
                float(contrat["Connection or DSR Capacity"] or 0),
            )


def resume_du_site(batteries: str, mw: float, lignes: list[Paiement]) -> str:
    """Contrats en vigueur au 15 juin de chaque année, pour relire le rattachement à l'œil."""
    colonnes = [f"{batteries[:44]:45}{mw:6.0f} MW"]
    for jour in ("2025-06-15", "2026-06-15", "2027-06-15"):
        actifs = [p for p in lignes if p.debut <= jour <= p.fin]
        puissance, livres = sum(p.puissance for p in actifs), sum(p.livres for p in actifs) / mw
        colonnes.append(f"{puissance:4.0f} MW {livres:7.0f} £/MW {'+'.join(p.contrat for p in actifs)}")
    return " | ".join(colonnes)


def main() -> None:
    fiches, indice = mesure.parc(), indice_d_hiver()
    registre = [ligne for ligne in lire_registre(CONTRATS) if ligne["Capacity Agreement Awarded"] == "Yes"]
    adresses: dict[tuple[str, ...], str] = {}
    stockage = set()
    for site in lire_registre(SITES_CM):
        adresses.setdefault(cle(site), re.sub(r"\s", "", str(site["Location and Post Code"]).upper()))
        if STOCKAGE.search(f"{site['Description of CMU Components']} {site['Primary Fuel of Component']}"):
            stockage.add(cle(site))
    encheres = {ligne["Auction Name"]: ligne for ligne in lire_registre(PRIX)}
    sites = json.loads((Path(__file__).parent / "sites_capacite.json").read_text("utf-8"))
    contrats: dict[str, list[list[Any]]] = {}
    for noms, (codes_postaux, filtre) in sites.items():
        batteries = [b for b in noms.split() if b in fiches]
        mw_du_site = sum(fiches[b]["mw"] + AUTRES_MW.get(b, 0) for b in batteries)
        lignes = [
            paiement
            for contrat in registre
            if cle(contrat) in stockage
            and any(code in adresses.get(cle(contrat), "") for code in codes_postaux.split())
            and re.match(filtre, contrat["CMU ID"])
            for paiement in paiements(contrat, encheres[contrat["Auction Name"]], indice)
        ]
        for batterie in batteries:
            part = fiches[batterie]["mw"]
            contrats[batterie] = [
                [p.contrat, p.debut, p.fin, round(p.mw * part / mw_du_site, 3), round(p.livres * part / mw_du_site)]
                for p in sorted(lignes, key=lambda p: (p.debut, p.contrat))
            ]
        print(resume_du_site(noms, mw_du_site, lignes))
    contenu = {
        "source": SOURCE,
        "releve": str(dt.date.today()),
        "poids": poids_mensuels(),
        "contrats": dict(sorted(contrats.items())),
    }
    (Path(mesure.__file__).parent / "capacite.json").write_text(json.dumps(contenu) + "\n", "utf-8", newline="\n")


if __name__ == "__main__":
    main()
