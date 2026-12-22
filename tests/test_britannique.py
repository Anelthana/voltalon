"""Mode Grande-Bretagne, sans réseau : prix et enchères synthétiques."""
import datetime as dt
import numpy as np, pytest
from fastapi.testclient import TestClient
from voltalon import britannique as gb, marche
from voltalon.app import app

UN = dt.timedelta(1)


def _iso(t):
    return t.astimezone(gb.UTC).strftime("%Y-%m-%dT%H:%M:%S")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(marche, "BASE", tmp_path)
    def prix(debut, fin):
        t0, n = dt.datetime.combine(debut, dt.time(), gb.UTC), ((fin - debut).days + 1) * 48
        return [(_iso(t0 + k * dt.timedelta(minutes=30)) + "Z", 80 + 40 * np.sin((k / 2 - 14) * np.pi / 6)) for k in range(n)]
    def blocs(debut, fin):
        for k in range((fin - debut).days + 1):
            for b in range(6):
                yield _iso(dt.datetime.combine(debut + (k - 1) * UN, dt.time(23), gb.LONDRES) + b * dt.timedelta(hours=4))
    monkeypatch.setattr(gb, "charger_prix", prix)
    monkeypatch.setattr(gb, "charger_prix_reserves", lambda a, b: [dict(p=p, c=4, a=t) for t in blocs(a, b) for p in gb.PRODUITS[:6]])
    monkeypatch.setattr(gb, "charger_volumes", lambda nom, unites, a, b: [(p, 10 * len(unites), t) for t in blocs(a, b) for p in ("DCL", "DCH")])
    return TestClient(app)


def test_etude_projet_et_existante(client):
    l = client.get("/api/britannique/batteries").json()
    assert len(l) == 100
    p = client.post("/api/britannique", json=dict(duree=2, jours=20)).json()
    assert p["mode"] == "projet" and p["jours"] >= 18 and p["longue"] and p["reserves"] > 0
    assert p["total"] == pytest.approx(p["reserves"] + p["energie"])
    e = client.post("/api/britannique", json=dict(batterie=l[0]["id"], jours=20)).json()
    # 10 MW par unité dans deux produits à 4 £, 24 h sur 24
    unites = next(len(b["unites"]) for b in gb.reglages()["batteries"] if b["id"] == l[0]["id"])
    assert e["mode"] == "existante" and e["reserves"] == pytest.approx(2 * 10 * unites * 4 * 8760 / l[0]["mw"], rel=.06)
    assert client.post("/api/britannique", json=dict(batterie="X")).status_code == 422


def test_reserves_sans_fuite():
    """La part de réserve et les habitudes d'un jour ne dépendent que des jours précédents."""
    d = dt.date(2026, 6, 10)
    lignes = lambda q: [("DCL", q if k == 0 else 10, _iso(dt.datetime.combine(d - (k + 1) * UN, dt.time(23), gb.LONDRES) + b * dt.timedelta(hours=4)))
                        for k in range(9) for b in range(6)]
    assert gb.parts(lignes(10), [d], 100) == gb.parts(lignes(9999), [d], 100)
    assert gb.parts(lignes(10), [d], 100)[d][1] == pytest.approx(.05)       # 10 MW dans un seul des deux sens
    C = np.full((12, 20, 48), 3.0)
    V = np.random.default_rng(0).uniform(0, 5, C.shape)
    W = V.copy(); W[:, 10:] = 99
    assert gb.habitudes(V, C, 10, 50) == gb.habitudes(W, C, 10, 50)


def test_calage_de_l_energie():
    """Retrouve des coefficients connus ; une batterie peu observée reste proche de l'échelle commune."""
    rng = np.random.default_rng(0)
    X, mw, s = rng.uniform(1, 9, (2, 5, 400)), np.full(5, 20.0), np.array([.6, .8, 1, 1.2, 1.4])
    b, e = gb.caler(X, np.tensordot([.4, 1.5], X, 1) * s[:, None], mw)
    assert b == pytest.approx([.4, 1.5], rel=.1) and e == pytest.approx(s, abs=.05)
    _, court = gb.caler(X[:, :, :5], np.tensordot([.4, 1.5], X[:, :, :5], 1) * s[:, None], mw)
    assert abs(court - 1).max() < abs(e - 1).max()


def test_journee_de_londres():
    """Le changement d'heure ne décale pas les demi-heures."""
    j = [dt.date(2026, 10, 24), dt.date(2026, 10, 26)]
    P = gb.prix_par_jour([("2026-10-23T23:00:00Z", 1.0), ("2026-10-24T22:30:00Z", 2.0), ("2026-10-26T00:00:00Z", 3.0)], j)
    assert P[0, 0] == 1 and P[0, 47] == 2 and P[1, 0] == 3
