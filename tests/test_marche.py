"""Données de marché : lecture des sources, imports, prévision."""

import datetime as dt

import numpy as np
import pytest
from conftest import Reponse

from voltalon import calage, marche
from voltalon.modeles import Hypotheses
from voltalon.prevision import marcher

HYP = Hypotheses().model_dump()
UN_JOUR = dt.timedelta(days=1)
PRODUITS_RTE = (("FCR", "UP_DOWN", 1), ("AFRR", "UP", 2), ("AFRR", "DOWN", 3), ("MFRR", "UP", 99))


def lignes_rte(jour, prix=1.5, trou=None):
    """Une journée publiée par RTE. trou : quart d'heure sans prix d'aFRR."""
    minuit = dt.datetime(jour.year, jour.month, jour.day, tzinfo=marche.TZ).timestamp()
    lignes = []
    for i in range(96):
        debut = dt.datetime.fromtimestamp(minuit + 900 * i, marche.TZ).isoformat()
        for reserve, sens, facteur in PRODUITS_RTE:
            absent = reserve == "AFRR" and i == trou
            lignes.append(
                {
                    "startDate": debut,
                    "reserveType": reserve,
                    "direction": sens,
                    "temporality": "DAILY",
                    "price": None if absent else prix * facteur,
                    "quantity": 600,
                }
            )
        annuel = {"reserveType": "FCR", "direction": "UP_DOWN", "temporality": "YEARLY", "price": 999}
        lignes.append({"startDate": debut, **annuel})
    return lignes


def publication_rte(jour, **options):
    return {"timeStep": 15, "values": lignes_rte(jour, **options)}


def test_lecture_des_prix_rte():
    """Unité, tri des produits, volumes achetés."""
    _, series = marche.lire_rte(publication_rte(dt.date(2026, 11, 3)))
    assert set(series) == {"fcr", "up", "dn", "q_fcr", "q_up", "q_dn"}
    assert series["q_up"][0][1] == 600
    assert series["fcr"][0][1] == 6
    assert series["dn"][0][1] == 18
    assert len(series["up"]) == 96


def test_trous_et_imports(client):
    """Un trou est laissé au modèle ; un import n'est jamais écrasé."""
    complet, troue, importe = marche.dates("FR")[-5:-2]
    csv = f"horodatage;valeur\n{importe}T00:00;50\n{importe}T00:15;50"
    client.post("/api/donnees/importer", json={"zone": "FR", "serie": "fcr", "csv": csv})
    for jour, trou in ((complet, None), (troue, 40), (importe, None)):
        pas, series = marche.lire_rte(publication_rte(jour, trou=trou))
        for serie, points in series.items():
            marche.ecrire("FR", serie, *zip(*points, strict=True), "RTE", pas_max=pas * 60)
    a, b, c = marche.preparer("FR", [complet, troue, importe], HYP)
    assert a["modeles"] == ["id", "act_up", "act_dn"]
    assert (a["reel"]["up"] == 12).all()
    assert {"up", "dn"} <= set(b["modeles"])
    assert "fcr" not in b["modeles"]
    assert (b["veille"]["up"] == 12).all()
    assert list(c["reel"]["fcr"][:3]) == [50, 50, 6]


def test_demandes_a_rte(client, monkeypatch):
    """Seuls les jours absents sont demandés, et les activations de la veille, que RTE complète avec retard."""
    demandes = []

    def repondre(url, params, timeout):
        demandes.append(params)
        debut, fin = (marche.horodatage(params[cle]).astimezone(marche.TZ).date() for cle in ("startDate", "endDate"))
        lignes = [x for k in range((fin - debut).days) for x in lignes_rte(debut + k * UN_JOUR)]
        activations = [
            {
                "timestamp": ligne["startDate"],
                "upwardAfrrActivatedVolumeInFr": 95,
                "downwardAfrrActivatedVolumeInFr": 0,
                "upwardWeightedAveragePriceAfrrActivatedForFr": 200,
                "downwardWeightedAveragePriceAfrrActivatedForFr": None,
            }
            for ligne in lignes
            if ligne["reserveType"] == "MFRR"
        ]
        return Reponse({"timeStep": 15, "values": lignes, "chartValues": activations})

    monkeypatch.setattr(marche.requests, "get", repondre)
    marche.synchroniser_reserves(jours=3, pause=0)
    assert len(demandes) == 2  # une demande par flux
    marche.synchroniser_reserves(jours=3, pause=0)
    assert len(demandes) == 3  # seules les activations de la veille sont redemandées
    _, series = marche.lire_activations(repondre("", demandes[-1], 0).json())
    assert series["tau_up"][0][1] == pytest.approx(0.1)
    assert series["act_up"][0][1] == 200
    assert series["tau_dn"][0][1] == 0


def test_parc_reel(client, reponse_http):
    """Un parc qui charge en heures creuses et décharge en pointe est lu, stocké et comparé."""
    dates = marche.dates("FR")[-9:]
    jours, _ = marche.charger("FR")
    instants = [int(t) for d in dates for t in jours[d]["ts"]]

    def point(instant):
        heure = dt.datetime.fromtimestamp(instant, marche.TZ).hour
        return {
            "date_heure": dt.datetime.fromtimestamp(instant, dt.UTC).isoformat(),
            "stockage_batterie": -100 if heure == 4 else 0,
            "destockage_batterie": 80 if heure == 19 else 0,
        }

    reponse_http([point(t) for t in instants])
    assert marche.synchroniser_parc() == 2 * len(instants)
    jours, _ = marche.charger("FR")
    assert jours[dates[0]]["bat_c"].max() == 100
    assert jours[dates[0]]["bat_d"].min() == 0
    for serie, valeur in (("act_up", 100.0), ("act_dn", 100.0), ("tau_up", 0.0), ("tau_dn", 0.0)):
        marche.ecrire("FR", serie, instants, [valeur] * len(instants), "essai")
    resultat = calage.parc_reel(HYP)
    parc = resultat["parc"]
    assert resultat["jours"] >= 7
    assert parc["rendement"] == pytest.approx(0.8)
    assert parc["profil"][4] == -1
    assert parc["profil"][19] == pytest.approx(0.8)


def test_import_remplace_le_modele(client):
    date = marche.dates("FR")[-1]
    csv = "horodatage;valeur\n" + "\n".join(f"{date}T{h:02d}:00;{20 + h},5" for h in range(0, 24, 4))
    reponse = client.post("/api/donnees/importer", json={"zone": "FR", "serie": "fcr", "csv": csv})
    assert reponse.json()["points"] == 96, reponse.text
    jour = marche.preparer("FR", [date], HYP)[0]
    assert "fcr" not in jour["modeles"]
    assert jour["reel"]["fcr"][0] == 20.5


@pytest.mark.parametrize("csv", ["", "a;b\n1;2", "horodatage;valeur\n2026-11-01T00:07;5", "horodatage;valeur\nx;5"])
def test_import_refuse(client, csv):
    reponse = client.post("/api/donnees/importer", json={"zone": "FR", "serie": "fcr", "csv": csv})
    assert reponse.status_code == 422


def test_ecriture_annulee_en_cas_d_erreur(client):
    """Une erreur au milieu d'une écriture ne laisse rien dans la base."""
    with pytest.raises(RuntimeError), marche.connexion() as base:
        base.execute("INSERT INTO actifs(json) VALUES('{}')")
        raise RuntimeError
    assert client.get("/api/actifs").json() == []


def test_prevision_sans_fuite(client):
    """Changer le jour J ne doit pas changer la prévision de J."""
    jours, previsions = marche.charger("FR")
    date = sorted(previsions)[20]
    modifies = {d: dict(jour) for d, jour in jours.items()}
    modifies[date]["da"] = modifies[date]["da"] + 500
    assert np.allclose(marcher(modifies)[date], previsions[date])


def test_calage(client, monkeypatch):
    """Seuls les mois complets aux réserves observées sont comparés, avec nos réglages puis avec ceux de la source."""
    with pytest.raises(ValueError, match="réserve"):
        calage.calage(HYP)
    jours, _ = marche.charger("FR")
    instants = [int(t) for jour in jours.values() for t in jour["ts"]]
    for serie, valeur in {
        "fcr": 8,
        "up": 11,
        "dn": 8,
        "act_up": 150,
        "act_dn": 20,
        "tau_up": 0.1,
        "tau_dn": 0.1,
    }.items():
        marche.ecrire("FR", serie, instants, [float(valeur)] * len(instants), "essai")
    identite = {"nom": "Essai", "url": "", "note": ""}
    annuel = {
        "methode": "",
        "total": 100000,
        "produits": {},
        "debut": "2026-10",
        "fin": "2026-10",
        "actif": {},
        "hypotheses": {},
        "realisation": 0.5,
    }
    references = {
        "mensuel": [identite | {"valeurs": {"2026-10": 100000, "2020-01": 1}}],
        "annuel": [identite | annuel, identite | annuel | {"debut": "2020-01", "fin": "2020-12"}],
    }
    monkeypatch.setattr(calage, "_references", lambda: references)
    resultat = calage.calage(HYP)
    assert "2026-10" in [m["mois"] for m in resultat["mois"]]
    assert "2026-11" not in [m["mois"] for m in resultat["mois"]]  # mois incomplet
    (point,) = resultat["mensuel"][0]["points"]
    assert point["ecart"] == pytest.approx(point["voltalon"] / 100000 - 1)
    (source,) = resultat["annuel"]
    assert source["voltalon"] == pytest.approx(point["voltalon"])
    assert source["regles"] == pytest.approx(0.5 * source["voltalon"])
