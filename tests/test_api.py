"""API, export Excel et accès MCP."""

import io
import zipfile

import pytest

from voltalon import marche
from voltalon.classeur import _colonne, _noms_uniques
from voltalon.modeles import Actif

BASE = {"actif": Actif().model_dump()}


def test_audit_se_referme(client):
    """La cascade va du repère au réalisé sans reste, et la carte répartit le même écart."""
    registre = client.post("/api/audit/exemple", json=BASE)
    assert registre.status_code == 200, registre.text
    audit = client.post("/api/audit", json=BASE | registre.json()).json()
    *etapes, final = audit["cascade"]
    assert sum(etape["valeur"] for etape in etapes) == pytest.approx(final["valeur"], abs=0.01)
    assert 0 < audit["taux"] < 1
    assert sum(map(sum, audit["carte"])) == pytest.approx(audit["realise"] - audit["repere"], abs=0.01)


def test_etudes(client):
    dates = [str(d) for d in marche.dates("FR")]
    offre = {"nom": "x", "type": "plancher", "fixe_eur_mw_an": 5e4, "part_proprietaire": 0.5}
    demandes = {
        "dispatch": {"date": dates[-1]},
        "rejeu": {"debut": dates[-5], "fin": dates[-1]},
        "valorisation": {},
        "dimensionnement": {"durees": [1, 2]},
        "tolling": {"offres": [offre]},
    }
    for chemin, demande in demandes.items():
        reponse = client.post(f"/api/{chemin}", json=BASE | demande)
        assert reponse.status_code == 200, (chemin, reponse.text)
    reponse = client.get("/api/marche?zone=FR")
    assert reponse.status_code == 200
    assert reponse.json()["qualite"]["jours"] > 10


def test_demandes_refusees(client):
    assert client.get("/api/marche?zone=BE").status_code == 422
    assert client.post("/api/rejeu", json=BASE | {"debut": "2020-01-01", "fin": "2020-01-05"}).status_code == 422
    assert client.post("/api/valorisation", json={"actif": {"puissance_mw": -1}}).status_code == 422


def test_interface(client):
    """Les modules sont servis avec un type que le navigateur accepte, et une politique de sécurité stricte."""
    page, module = client.get("/"), client.get("/static/js/app.js")
    assert "/static/js/app.js" in page.text
    assert "default-src 'self'" in page.headers["Content-Security-Policy"]
    assert module.headers["content-type"].startswith("text/javascript")


def test_actifs_enregistres(client):
    identifiant = client.post("/api/actifs", json={"actif": {"nom": "Test"}}).json()["id"]
    modifie = client.post("/api/actifs", json={"actif": {"nom": "Test 2"}, "id": identifiant})
    assert modifie.json()["id"] == identifiant
    assert [a["actif"]["nom"] for a in client.get("/api/actifs").json()] == ["Test 2"]
    assert client.post("/api/actifs", json={"actif": {}, "id": 999}).status_code == 422
    assert client.delete(f"/api/actifs/{identifiant}").json()["supprimes"] == 1
    assert client.get("/api/actifs").json() == []


def test_export_excel(client):
    feuilles = [["A/B", [["x", 1.5], ["<é>", None]]]]
    archive = zipfile.ZipFile(io.BytesIO(client.post("/api/classeur", json={"feuilles": feuilles}).content))
    feuille = archive.read("xl/worksheets/sheet1.xml").decode()
    assert "&lt;é&gt;" in feuille
    assert '<c r="B1"><v>1.5</v></c>' in feuille
    assert [_colonne(i) for i in (0, 25, 26, 701, 702)] == ["A", "Z", "AA", "ZZ", "AAA"]
    assert _noms_uniques(["a", "A", "", "x/y"]) == ["a", "A 2", "Feuille", "x y"]


def test_mcp(client):
    def appeler(methode, parametres=None):
        message = {"jsonrpc": "2.0", "id": 1, "method": methode, "params": parametres or {}}
        return client.post("/mcp", json=message).json()

    def outil(**arguments):
        return appeler("tools/call", {"name": "valoriser_actif", "arguments": arguments})["result"]

    assert appeler("initialize")["result"]["serverInfo"]["name"] == "voltalon"
    assert len(appeler("tools/list")["result"]["tools"]) == 4
    assert outil()["isError"] is False
    assert outil(actif={"puissance_mw": -1})["isError"] is True
    assert appeler("tools/call", {"name": "inconnu"})["error"]["code"] == -32602
    assert appeler("inconnue")["error"]["code"] == -32601
    assert client.post("/mcp", json={"method": "notifications/initialized"}).status_code == 202


def test_jeton(client, monkeypatch):
    """Avec un jeton, l'API est fermée et l'interface reste visible."""
    monkeypatch.setattr("voltalon.app.JETON", "essai")
    assert client.get("/api/etat").status_code == 401
    assert client.get("/api/etat", headers={"Authorization": "Bearer essai"}).status_code == 200
    assert client.get("/").status_code == 200
