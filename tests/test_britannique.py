"""Mode Grande-Bretagne, sans réseau : prix, enchères et compteurs synthétiques."""

import datetime as dt
import os

import numpy as np
import pytest
from fastapi.testclient import TestClient

from voltalon import britannique as gb
from voltalon import marche, mesure
from voltalon.app import app

UN_JOUR = dt.timedelta(days=1)
PARC = {
    "T_A-1": {"id": "T_A-1", "nom": "A", "exploitant": "X", "mw": 10.0, "unites": ["A-1"]},
    "T_B-1": {"id": "T_B-1", "nom": "B", "exploitant": "Y", "mw": 20.0, "unites": ["B-1", "B-2"]},
}
DEMANDE = {"batterie": "T_A-1", "date": "2026-06-10"}


def iso(instant):
    return instant.astimezone(gb.UTC).strftime("%Y-%m-%dT%H:%M:%S")


def a_londres(jour, heure):
    return iso(dt.datetime.combine(jour, dt.time(heure), gb.LONDRES))


def publication(jour, compteur=True):
    """A décharge 5 MW toute la journée au programme, livre 6 MW, et vend 10 MW de DCL à 4 £ sur un bloc.
    B ne fait rien."""
    nombre = mesure.demi_heures(jour)
    periodes = range(1, nombre + 1)
    return {
        "ecart": [(p, 50) for p in periodes],
        "jour": [(iso(mesure.minuit(jour) + k * gb.DEMI_HEURE) + "Z", 90) for k in range(nombre)],
        "veille": [(heure, 100) for heure in range(1, nombre // 2 + 1)],
        "programme": [("T_A-1", p, 2.5) for p in periodes],
        "compteur": [("T_A-1", p, 3.0) for p in periodes] if compteur else [],
        "paiement": [],
        "volume": [],
        "reserves": [("A-1", "DCL", 10, 4, a_londres(jour, 7))],
    }


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(marche, "BASE", tmp_path)
    monkeypatch.setattr(mesure, "parc", lambda: PARC)
    return TestClient(app)


def test_mesure_d_un_jour(client, monkeypatch):
    monkeypatch.setattr(mesure, "_telecharger", lambda jour, batteries: publication(jour))
    resultat = client.post("/api/britannique/mesure", json=DEMANDE).json()
    postes = resultat["postes"]
    assert postes["marche"] == pytest.approx(5 * 24 * 100 / 10)  # programme plat : tout au prix de la veille
    assert postes["frequence"] == pytest.approx(10 * 4 * 4 / 10)  # un bloc de 4 h
    # 0,5 MWh d'écart par demi-heure à 50 £, sauf pendant le bloc de fréquence, dont l'énergie n'est pas payée
    assert postes["ecarts"] == pytest.approx(0.5 * (48 - 8) * 50 / 10)
    assert resultat["total"] == pytest.approx(sum(postes.values()))
    assert resultat["total_livres"] == pytest.approx(10 * resultat["total"])
    assert resultat["compteur"]
    assert resultat["definitif"]
    assert resultat["dechargee_mwh"] == pytest.approx(144)
    assert len(resultat["demi_heures"]) == 48
    assert resultat["parc"]["rang"] == 1
    assert resultat["parc"]["batteries"] == 1  # B, immobile, ne compte pas


@pytest.mark.parametrize("change", [{"batterie": "X"}, {"date": "2024-06-10"}, {"date": "2999-01-01"}])
def test_mesure_refusee(client, change):
    assert client.post("/api/britannique/mesure", json=DEMANDE | change).status_code == 422


def test_mesure_sans_compteur(client, monkeypatch):
    monkeypatch.setattr(mesure, "_telecharger", lambda jour, batteries: publication(jour, compteur=False))
    resultat = client.post("/api/britannique/mesure", json=DEMANDE).json()
    assert resultat["postes"]["ecarts"] == 0
    assert not resultat["compteur"]
    assert not resultat["definitif"]
    assert resultat["dechargee_mwh"] is None


def test_marche_de_capacite(client, monkeypatch):
    """Contrat de 12 000 £ par an, dont 10 % versés en décembre ; le mois et l'année de livraison (octobre à septembre)
    sont respectés."""
    poids = [0.08, 0.09, 0.10, 0.11, 0.09, 0.09, 0.08, 0.07, 0.07, 0.07, 0.07, 0.08]
    registre = {
        "source": "",
        "poids": {"2025": poids, "2026": poids},
        "contrats": {"T_A-1": [["X", "2025-10-01", "2026-06-15", 3, 12000]], "T_B-1": []},
    }
    monkeypatch.setattr(mesure, "_contrats", lambda: registre)

    def capacite(*date, batterie="T_A-1"):
        return mesure.capacite(batterie, dt.date(*date))

    assert capacite(2025, 12, 5) == pytest.approx(12000 * 0.10 / 31)
    assert capacite(2026, 1, 1) == pytest.approx(12000 * 0.11 / 31)
    assert capacite(2026, 6, 15) == pytest.approx(12000 * 0.07 / 30)
    assert capacite(2026, 6, 16) == 0  # contrat terminé
    assert capacite(2025, 9, 30) is None  # année sans barème
    assert capacite(2026, 6, 1, batterie="T_B-1") == 0  # aucun contrat
    assert capacite(2026, 6, 1, batterie="T_C-1") is None  # batterie non rattachée
    assert mesure.capacite_du_mois("T_A-1", "2025-12", 10) == round(12000 * 0.10 / 31 * 365 / 10)
    monkeypatch.setattr(mesure, "_telecharger", lambda jour, batteries: publication(jour))
    resultat = client.post("/api/britannique/mesure", json=DEMANDE).json()
    assert resultat["capacite"] == pytest.approx(12000 * 0.07 / 30 / 10)
    assert resultat["total"] == pytest.approx(sum(resultat["postes"].values()))  # compté à part


def test_contrats_livres():
    """Une année de livraison pèse 100 % ; aucune batterie n'a plus de MW sous contrat que sa puissance."""
    registre, puissances = mesure._contrats(), {b["id"]: b["mw"] for b in gb.reglages()["batteries"]}
    for poids in registre["poids"].values():
        assert len(poids) == 12
        assert sum(poids) == pytest.approx(1, abs=1e-6)
    assert len(registre["contrats"]) > 90
    for batterie, contrats in registre["contrats"].items():
        for jour in ("2025-06-15", "2025-12-15", "2026-06-15", "2026-12-15"):
            sous_contrat = sum(mw for _, du, au, mw, _ in contrats if du <= jour <= au)
            assert sous_contrat <= puissances.get(batterie, 1e9), batterie


def revenus(**change):
    """Calcul sur une batterie et une heure ; tout ce qui n'est pas donné vaut zéro."""
    rien = np.zeros((1, 2))
    base = {
        "pn": rien,
        "compteur": rien,
        "volume": rien,
        "paiement": rien,
        "mw_reserves": np.zeros((1, len(gb.PRODUITS), 2)),
        "prix_reserves": np.zeros((len(gb.PRODUITS), 2)),
        "veille": np.array([100.0, 100]),
        "jour": np.array([80.0, 120]),
        "ecart": np.array([50.0, 50]),
    }
    return mesure.calculer(**(base | {nom: np.array(valeur, float) for nom, valeur in change.items()}))


def test_calcul_marche():
    """1 puis 3 MWh : 2 et 2 au prix de la veille, le reste (-1, +1) au prix du jour."""
    resultat = revenus(pn=[[1, 3]], compteur=[[1, 3]])
    assert resultat["marche"].sum() == pytest.approx(400 - 80 + 120)
    assert resultat["ecarts"].sum() == 0


def test_calcul_equilibrage():
    """Paiement publié sans son volume : l'écart de cette demi-heure est ignoré."""
    resultat = revenus(compteur=[[4, 1]], paiement=[[200, 0]])
    assert resultat["equilibrage"].sum() == 200
    assert resultat["ecarts"].tolist() == [[0, 50]]


def test_calcul_volume_accepte():
    """Le volume accepté n'est pas un écart ; sans prix de la veille, le prix du jour prend le relais."""
    resultat = revenus(pn=[[1, 1]], compteur=[[4, 1]], volume=[[3, 0]], paiement=[[200, 0]], veille=[np.nan, np.nan])
    assert resultat["ecarts"].sum() == 0
    assert resultat["marche"].sum() == pytest.approx(200)


def test_calcul_energie_de_frequence():
    """2 MW de réserve basse : 1 MWh d'écart au plus est neutralisé, dans ce sens seulement."""
    mw = np.zeros((1, len(gb.PRODUITS), 2))
    mw[0, gb.PRODUITS.index("DRH")] = 2
    assert revenus(compteur=[[-3, 3]], mw_reserves=mw)["ecarts"].tolist() == [[-100, 150]]


@pytest.mark.parametrize(
    "date, demi_heures, bloc", [("2026-03-29", 46, 6), ("2026-10-25", 50, 10), ("2026-06-10", 48, 8)]
)
def test_changement_d_heure(date, demi_heures, bloc):
    jour = dt.date.fromisoformat(date)
    nuit, matin = a_londres(jour - UN_JOUR, 23), a_londres(jour, 3)
    assert mesure.demi_heures(jour) == demi_heures
    assert gb.demi_heures_bloc("DCL", nuit) == bloc
    assert gb.demi_heures_bloc("PQR", nuit) == 1
    ventes = [("A-1", "DCL", 10, 4, nuit), ("A-1", "DCL", 10, 4, matin)]
    mw = mesure.tableaux(publication(jour) | {"reserves": ventes}, jour, PARC)["mw_reserves"][0, 0]
    vendues = bloc - 2 + 8  # la première heure du bloc de nuit tombe la veille
    assert set(mw[:vendues]) == {10}
    assert mw.sum() == 10 * vendues
    assert gb.grille([("DCL", 10, nuit), ("DCL", 10, matin)], jour, 1, "somme").max() == 10


def test_optimum():
    """Une batterie sans pertes d'une heure utile : achat à l'heure creuse, vente à l'heure pleine, usure prise en
    compte."""
    prix = np.full(24, 50.0)
    prix[3], prix[18] = 10, 100
    gains = gb.optimum([prix, prix[:23], np.full(25, 50.0)], [1, 0.5], rendement=1)
    assert gains[:, 0] == pytest.approx([90, 45])
    assert gains[:, 1] == pytest.approx([90, 45])
    assert gains[:, 2] == pytest.approx([0, 0], abs=1e-6)


def blocs_de_4_h(debut, fin):
    for k in range((fin - debut).days + 2):
        onze_heures = dt.datetime.combine(debut + (k - 1) * UN_JOUR, dt.time(23), gb.LONDRES)
        for bloc in range(6):
            yield iso(onze_heures + bloc * dt.timedelta(hours=4))


def test_projet(client, monkeypatch):
    prix = 80 + 40 * np.sin((np.arange(24) - 14) * np.pi / 6)

    def veille(jours):
        return dict.fromkeys(jours[:-2], prix)  # les deux derniers jours manquent

    def prix_reserves(debut, fin):
        return [{"p": p, "c": 4, "a": t} for t in blocs_de_4_h(debut, fin) for p in gb.PRODUITS[:6]]

    def volumes(nom, unites, debut, fin):
        return [("DCL", 100, t) for t in blocs_de_4_h(debut, fin)]

    monkeypatch.setattr(gb, "charger_veille", veille)
    monkeypatch.setattr(gb, "charger_prix_reserves", prix_reserves)
    monkeypatch.setattr(gb, "charger_volumes", volumes)
    resultat = client.post("/api/britannique", json={"duree": 2, "jours": 20}).json()
    mw = sum(b["mw"] for b in gb.reglages()["batteries"] if gb.longue(b["utile_h"]))
    assert resultat["jours"] == 18
    assert resultat["reserves"] == pytest.approx(100 * 4 * 8760 / mw, rel=0.03)
    assert resultat["total"] == pytest.approx(resultat["reserves"] + resultat["energie"])
    assert resultat["energie"] > 0


def test_liste_des_batteries(client):
    liste, reglages = client.get("/api/britannique/batteries").json(), gb.reglages()
    assert [b["id"] for b in liste["batteries"]] == list(PARC)
    assert set(liste["batteries"][0]) >= {"historique", "capacite"}
    assert liste["postes"] == list(mesure.POSTES)
    assert len(reglages["batteries"]) == 101
    for historique in reglages["historique"].values():
        assert all(len(mois) == len(mesure.POSTES) for mois in historique.values())


def test_telechargement_avec_essais(client, monkeypatch):
    """Une panne passagère est retentée ; une panne durable donne un message clair."""

    class Reponse:
        def __init__(self, code):
            self.status_code = code

        def json(self):
            return {"ok": True}

    codes = iter([503, 200])
    monkeypatch.setattr(gb.time, "sleep", lambda secondes: None)
    monkeypatch.setattr(gb.requests, "get", lambda *a, **k: Reponse(next(codes, 503)))
    assert gb.telecharger("https://exemple.test") == {"ok": True}
    with pytest.raises(ValueError, match="injoignables"):
        gb.telecharger("https://exemple.test")


def test_fichiers_gardes(client):
    """Une période terminée n'est lue qu'une fois ; une période en cours est relue quand le fichier a vieilli."""
    lectures = []

    def lire():
        lectures.append(1)
        return [len(lectures)]

    assert [gb.garder("fini", True, lire), gb.garder("fini", True, lire)] == [[1], [1]]
    assert gb.garder("en_cours", False, lire) == [2]
    os.utime(marche.BASE / "britannique" / "en_cours.json", (0, 0))
    assert gb.garder("en_cours", False, lire) == [3]


def test_lecture_des_sources(client, monkeypatch):
    """Les réponses d'Elexon, de LCCC et de NESO sont ramenées à un même format."""
    jour, hier = "2026-06-10", "2026-06-09"
    segment = {"bmUnit": "T_A-1", "settlementPeriod": 1, "levelFrom": 0, "levelTo": 10}
    debut, milieu, fin = "2026-06-09T23:00:00Z", "2026-06-09T23:15:00Z", "2026-06-09T23:30:00Z"
    accepte = {"bmUnit": "T_A-1", "settlementPeriod": 2, "totalCashflow": 70.0, "totalVolumeAccepted": 1.5}
    reponses = {
        "system-prices": {"data": [{"settlementPeriod": 1, "systemSellPrice": 50}]},
        "market-index": {
            "data": [
                {"startTime": debut, "price": 90, "volume": 5},
                {"startTime": fin, "price": 0, "volume": 0},
            ]
        },
        "datastore_search": {"result": {"records": [{"Settlement_Period": "1", "IMRP_Amount": "100.5"}]}},
        "PN": [
            segment | {"settlementDate": jour, "timeFrom": debut, "timeTo": milieu},
            segment | {"settlementDate": jour, "timeFrom": milieu, "timeTo": fin, "levelFrom": 10},
            segment | {"settlementDate": hier, "timeFrom": debut, "timeTo": fin},
        ],
        "B1610": [{"settlementDate": jour, "bmUnit": "T_A-1", "settlementPeriod": 1, "quantity": 3.0}],
        "/bid/": {"data": [accepte, accepte | {"dataType": "Tagged"}]},
        "/offer/": {"data": []},
    }

    def telecharger(url, parametres=None):
        return next(contenu for morceau, contenu in reponses.items() if morceau in url)

    def interroger_neso(requete):
        assert "2026-06-09T18:00:00" in requete  # cinq heures avant minuit, pour le bloc déjà commencé
        return [{"u": "A-1", "p": "DCL", "q": "10", "c": "4", "a": "2026-06-10T06:00:00"}]

    monkeypatch.setattr(gb, "telecharger", telecharger)
    monkeypatch.setattr(gb, "interroger_neso", interroger_neso)
    assert mesure._telecharger(dt.date.fromisoformat(jour), ["T_A-1"]) == {
        "ecart": [(1, 50)],
        "jour": [(debut, 90)],
        "veille": [(1, 100.5)],
        "programme": [("T_A-1", 1, 3.75)],  # 5 MW puis 10 MW, un quart d'heure chacun
        "compteur": [("T_A-1", 1, 3.0)],
        "paiement": [("T_A-1", 2, 70.0)],
        "volume": [("T_A-1", 2, 1.5)],
        "reserves": [("A-1", "DCL", 10.0, 4.0, "2026-06-10T06:00:00")],
    }


def test_parc_britannique(monkeypatch, tmp_path):
    """Seules les batteries avec un compteur publié et assez puissantes sont gardées, leurs unités regroupées."""

    def unite(nom, elexon, mw):
        return {
            "nationalGridBmUnit": nom,
            "elexonBmUnit": elexon,
            "bmUnitName": f"{elexon} ",
            "leadPartyName": "X",
            "generationCapacity": mw,
        }

    unites = [unite("A-1", "T_A", "50"), unite("A-2", "T_A", "50"), unite("B-1", "V_B", "50"), unite("C-1", "E_C", "2")]
    monkeypatch.setattr(marche, "BASE", tmp_path)
    monkeypatch.setattr(gb, "telecharger", lambda url: unites)
    monkeypatch.setattr(gb, "interroger_neso", lambda requete: [{"u": u} for u in ("A-1", "A-2", "B-1", "C-1", "D-1")])
    assert mesure.parc(corrige=False) == {
        "T_A": {"id": "T_A", "nom": "T_A", "exploitant": "X", "mw": 50.0, "unites": ["A-1", "A-2"]}
    }
