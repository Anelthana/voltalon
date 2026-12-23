import datetime as dt, io, zipfile
import numpy as np, pytest
from fastapi.testclient import TestClient
from voltalon import etudes, finance, marche, moteur
from voltalon.modeles import Actif, Finance, Hypotheses, Offre


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Base neuve à chaque test : l'ordre des tests ne compte pas. Prix synthétiques couvrant le changement d'heure d'octobre."""
    monkeypatch.setattr(marche, "BASE", tmp_path); marche._cache.clear()
    t0 = int(dt.datetime(2026, 9, 1, tzinfo=marche.TZ).timestamp())
    t = np.arange(t0, int(dt.datetime(2026, 11, 10, tzinfo=marche.TZ).timestamp()), 900)
    hh = (t - t0) / 3600
    p = 70 + 45 * np.sin((hh - 14) * np.pi / 6) + np.random.default_rng(1).normal(0, 9, len(t))
    marche.ecrire("FR", "da", t, p, "test")
    from voltalon.app import app
    return TestClient(app)


H = Hypotheses().model_dump()


def jours(n=6, pv=0.0):
    return marche.preparer("FR", marche.dates("FR")[-n:], H, pv)


@pytest.mark.parametrize("params", [{}, dict(pv_mwc=20, export_mw=8, import_mw=0), dict(marches=["DA"]),
                                    dict(marches=["FCR", "aFRR"]), dict(energie_mwh=80, cycles_max_jour=.7)])
def test_contraintes_physiques(client, params):
    a = Actif(**params).model_dump()
    P, E, eta = a["puissance_mw"], a["energie_mwh"], a["rendement"] ** .5
    X, Y = a["export_mw"] or P, P if a["import_mw"] is None else a["import_mw"]
    for j in jours(3, a["pv_mwc"]):
        for mode in ("plafond", "central", "prudent"):
            x, rev, k = moteur.simuler_jour(a, H, j, mode)
            b = np.array(j["blocs"]); f, u, n = x["f"][b], x["u"][b], x["n"][b]; e = 1e-4
            up, dn = j["reel"]["tau_up"] * u - x["wu"], j["reel"]["tau_dn"] * n - x["wn"]
            assert up.min() >= -e and dn.min() >= -e
            assert x["s"].min() >= a["soc_min"] * E - e and x["s"].max() <= a["soc_max"] * E + e
            assert (x["d"] - x["c"] + f + u).max() <= P + e and (x["c"] - x["d"] + f + n).max() <= P + e
            net = x["d"] + x["v"] - x["c"]
            assert (net + f + u).max() <= X + e and (f + n - net).max() <= Y + e
            assert np.allclose(net, x["g"] + x["h"] - x["a"] + x["es"] - x["eb"], atol=e)
            s = E * (a["soc_min"] + a["soc_max"]) / 2 + np.cumsum(.25 * (eta * (x["c"] + dn) - (x["d"] + up) / eta))
            s[-1] += .25 * (x["fp"] - x["fm"])[-1]
            assert np.allclose(s, x["s"], atol=1e-3)
            assert (x["s"] - a["soc_min"] * E + x["r"] >= (f * moteur.H_FCR + u * moteur.H_AFRR) / eta - e).all()
            assert k["cycles"] <= a["cycles_max_jour"] + e
            assert np.isfinite(rev).all()


def test_toujours_soluble(client):
    """Le réajustement par pas ne bute pas sur un arrondi, quels que soient l'actif et le scénario."""
    for a in (Actif(), Actif(cycles_max_jour=1), Actif(energie_mwh=40, export_mw=6, import_mw=4), Actif(energie_mwh=10, pv_mwc=5)):
        a = a.model_dump()
        for j in jours(4, a["pv_mwc"]):
            for s in [None, *etudes.tirages(3), etudes._niveau(.1)]:
                for mode in ("central", "prudent"):
                    x, rev, _ = moteur.simuler_jour(a, H, moteur.scenario(j, s) if s else j, mode)
                    assert np.isfinite(rev).all() and x["s"].min() >= a["soc_min"] * a["energie_mwh"] - 1e-3


def test_offres_refusees(client):
    """Une réserve payée sous le prix demandé est perdue ; à seuil nul, tout est retenu."""
    a = Actif().model_dump(); j = dict(jours(1)[0])
    j["reel"] = dict(j["reel"], fcr=j["prevu"]["fcr"] * .4, up=j["prevu"]["up"] * .4, dn=j["prevu"]["dn"] * .4)
    x, rev, _ = moteur.simuler_jour(a, dict(H, seuil_offre=.5), j)
    y, _, _ = moteur.simuler_jour(a, dict(H, seuil_offre=0), j)
    assert x["f"].max() < 1e-6 and x["u"].max() < 1e-6 and x["n"].max() < 1e-6 and abs(rev[2:4]).sum() < 1e-6
    assert y["f"].max() + y["u"].max() + y["n"].max() > 1


def test_saturation_des_reserves(client):
    """La part obtenue réduit les réserves vendues d'autant ; à zéro il ne reste que l'énergie."""
    a = Actif().model_dump(); j = dict(jours(1)[0])
    total = lambda x: x["f"].sum() + x["u"].sum() + x["n"].sum()
    x, y, z = [moteur.simuler_jour(a, dict(H, acces_reserves=k, seuil_offre=0), j) for k in (1, .3, 0)]
    assert 0 < total(y[0]) < total(x[0]) and total(z[0]) < 1e-6
    assert y[0]["f"].max() <= .3 * H["part_max_fcr"] * a["puissance_mw"] + 1e-6
    e, _, _ = moteur.simuler_jour(dict(a, marches=["DA", "ID"]), H, j)
    assert abs(e["g"] - z[0]["g"]).max() < 1e-4
    assert x[1].sum() > y[1].sum() > z[1].sum()


def test_plafond_des_achats(client, monkeypatch):
    """En moyenne, une batterie du parc ne vend pas plus de réserve que RTE n'en achète par MW installé."""
    d = marche.dates("FR")[-2]; ts = [int(t) for t in marche._charger("FR")[0][d]["ts"]]
    class Rep:
        def raise_for_status(self): pass
        def json(self): return [dict(datemiseenservice_date=None, kw=1e6), dict(datemiseenservice_date=f"{d}T00:00:00+00:00", kw=1.5e6), dict(datemiseenservice_date="2999-01-01", kw=9e9)]
    monkeypatch.setattr(marche.requests, "get", lambda *a, **k: Rep())
    assert marche.synchroniser_registre() > 0 and marche.synchroniser_registre() == 0
    for s, v in (("q_fcr", 250), ("q_up", 500), ("q_dn", 125)):
        marche.ecrire("FR", s, ts, [v] * len(ts), "essai")
    hier, j = marche.preparer("FR", [d - dt.timedelta(days=1), d], H)
    assert hier["plafonds"]["up"] == pytest.approx([.7] * 6)                       # 1 000 MW la veille, volume habituel
    assert [j["plafonds"][k][0] for k in ("fcr", "up", "dn")] == pytest.approx([.1, .2, .05])
    j = dict(j, reel=dict(j["reel"], fcr=np.full(96, 90.), up=np.full(96, 90.), dn=np.full(96, 90.))); j["prevu"] = dict(j["prevu"], **{k: j["reel"][k] for k in ("fcr", "up", "dn")})
    a = Actif().model_dump(); f = lambda n: [moteur.simuler_jour(a, dict(H, limite_reserves=n), j)[0][k].max() / a["puissance_mw"] for k in "fun"]
    assert f("parc") == pytest.approx([.1, .2, .05], abs=1e-6)
    assert f("mesuree") == pytest.approx([.1, .2 * marche.PART_BATTERIES["up"], .05 * marche.PART_BATTERIES["dn"]], abs=1e-6)
    assert f("aucune")[1] > .2 and marche.preparer("FR", [d], H)[0]["plafonds"] is not None
    r = etudes.repere("FR", 2, 10.0, H, 2, 2)["niveaux"]
    assert [x["niveau"] for x in r] == list(etudes.LIMITES) and r[0]["reserves"] >= r[1]["reserves"] > r[2]["reserves"] > 0


def test_reserves_sans_prix_exclues(client):
    """Hors de France, une réserve ne compte que si ses prix sont importés, sauf demande contraire."""
    js, _ = marche._charger("FR"); ts = [int(t) for x in js.values() for t in x["ts"]]
    marche.ecrire("BE", "da", ts, [float(p) for x in js.values() for p in x["da"]], "essai")
    d = marche.dates("BE")[-1:]; a = Actif(zone="BE").model_dump()
    rev = lambda **k: moteur.simuler_jour(a, dict(H, **k), marche.preparer("BE", d, H)[0])[1].sum(1)
    assert abs(rev()[2:5]).sum() < 1e-6 and rev()[0] > 0 and rev(limite_reserves="aucune")[2:4].sum() > 0
    marche.ecrire("BE", "fcr", ts, [30.0] * len(ts), "Import")
    assert rev()[2] > 0 and abs(rev()[3:5]).sum() < 1e-6 and etudes.repere("BE", 2, 10.0, H, 2, 2)["niveaux"] == []


def test_parc_reel(client, monkeypatch):
    """Un parc qui charge en heures creuses et décharge en pointe est lu, stocké et comparé."""
    d = marche.dates("FR")[-9:]; js, _ = marche._charger("FR")
    ts = [int(t) for x in d for t in js[x]["ts"]]
    pts = [dict(date_heure=dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat(), stockage_batterie=-100 if dt.datetime.fromtimestamp(t, marche.TZ).hour == 4 else 0,
                destockage_batterie=80 if dt.datetime.fromtimestamp(t, marche.TZ).hour == 19 else 0) for t in ts]
    class Rep:
        def raise_for_status(self): pass
        def json(self): return pts
    monkeypatch.setattr(marche.requests, "get", lambda *a, **k: Rep())
    assert marche.synchroniser_parc() == 2 * len(ts)
    js, _ = marche._charger("FR")
    assert js[d[0]]["bat_c"].max() == 100 and js[d[0]]["bat_d"].min() == 0
    for s in ("act_up", "act_dn", "tau_up", "tau_dn"):
        if s not in js[d[0]]:
            marche.ecrire("FR", s, ts, [100.0 if "act" in s else 0.0] * len(ts), "essai")
    r = etudes.parc_reel(H)
    assert r["jours"] >= 7 and r["parc"]["rendement"] == pytest.approx(.8) and r["parc"]["profil"][4] == -1 and r["parc"]["profil"][19] == pytest.approx(.8)


def test_activations_extremes(client):
    """Une activation à 100 % toute la journée reste soluble et coûte des écarts, sans marché intraday pour se couvrir."""
    a = Actif(marches=["DA", "aFRR"], energie_mwh=10).model_dump()
    j = dict(jours(1)[0]); T = len(j["ts"])
    for up, dn in ((1.0, 0.0), (0.0, 1.0)):
        j["reel"] = dict(j["reel"], tau_up=np.full(T, up), tau_dn=np.full(T, dn))
        x, rev, _ = moteur.simuler_jour(a, H, j)
        assert np.isfinite(rev).all() and x["s"].min() >= 0 and (x["wu"] + x["wn"] + x["r"] + x["es"] + x["eb"]).sum() > 0


def test_plan_sans_fuite(client):
    """Changer les prix et activations du jour J ne change pas le plan de J."""
    js, prev = marche._charger("FR"); d = marche.dates("FR")[-3]
    avant, garde = jours(3)[0], dict(js[d])
    assert avant["date"] == d
    try:
        js[d].update(fcr=np.full(96, 500.), up=np.full(96, 500.), dn=np.full(96, 500.), tau_up=np.ones(96), act_up=np.full(96, 900.))
        apres = jours(3)[0]
    finally:
        js[d].clear(); js[d].update(garde)
    assert (apres["reel"]["fcr"] == 500).all()
    for k in ("da", "fcr", "up", "dn", "tau_up", "tau_dn", "act_up", "act_dn"):
        assert np.allclose(avant["prevu"][k], apres["prevu"][k]), k


def test_intraday_sans_fuite(client):
    """Les décisions des 4 premières heures ne dépendent pas de ce qui arrive ensuite."""
    a = Actif().model_dump(); j = jours(1)[0]; r = j["reel"]
    casse = lambda v, x: np.r_[v[:16], np.full(len(v) - 16, x)]
    k = dict(j, reel=dict(r, tau_up=casse(r["tau_up"], .9), act_up=casse(r["act_up"], 700.), act_dn=casse(r["act_dn"], -300.)))
    x, y = (moteur.simuler_jour(a, H, z)[0] for z in (j, k))
    for v in ("c", "d", "h", "a", "g"):
        assert np.allclose(x[v][:16], y[v][:16], atol=1e-5), v


def test_ordre_des_cas(client):
    a = Actif(cout_usage=0).model_dump()
    for j in jours(8):
        plaf, cen, pru = (moteur.simuler_jour(a, H, j, m)[1].sum() for m in ("plafond", "central", "prudent"))
        assert plaf >= cen - 1e-3 and plaf >= pru - 1e-3


def test_arbitrage_calcul_a_la_main(client):
    """Prix à 0 puis 100 : 1 MW, 1 MWh, rendement 1, une demi-charge à acheter puis à revendre."""
    a = Actif(puissance_mw=1, energie_mwh=1, rendement=1, soc_min=0, soc_max=1, disponibilite=1, marches=["DA"],
              frais_mwh=0, tarif_soutirage=0, cout_usage=0, cycles_max_jour=6).model_dump()
    j = dict(jours(1)[0]); da = np.r_[np.zeros(48), np.full(48, 100.)]
    j["reel"] = dict(j["reel"], da=da); j["blocs"] = [i // 16 for i in range(96)]; j["pv"] = np.zeros(96)
    # achat de 0,5 MWh à 0 €, vente de 1 MWh à 100 €, rachat de 0,5 MWh à 100 € pour revenir à mi-charge
    assert moteur.simuler_jour(a, H, j, "plafond")[1].sum() == pytest.approx(50, abs=1e-3)


def test_jour_de_changement_d_heure(client):
    j = marche.preparer("FR", [dt.date(2026, 10, 25)], H)[0]
    assert len(j["ts"]) == 100 and np.isfinite(moteur.simuler_jour(Actif().model_dump(), H, j)[1]).all()


def test_prevision_sans_fuite(client):
    """Changer le jour J ne doit pas changer la prévision de J."""
    from voltalon.prevision import marcher
    js, prev = marche._charger("FR"); d = sorted(prev)[20]
    k = {x: dict(v) for x, v in js.items()}; k[d]["da"] = k[d]["da"] + 500
    assert np.allclose(marcher(k)[d], prev[d])


def test_finance():
    assert finance.tri([-100, 110]) == pytest.approx(.1)
    assert finance.tri([100, 10]) is None and finance.retour([-100, 40, 40, 40]) == 2.5
    a = Actif().model_dump(); f = Finance().model_dump()
    b = [dict(k=k, energie=1.2e6 - 2e5 * k, reserve=5e5 * k, pv=0, couts=-5e4, cycles=450) for k in (.1, .5, 1.0, 1.5)]
    r = finance.flux_actif(a, f, b)
    assert finance.van(r["projet"], r["tri"]) == pytest.approx(0, abs=1)
    capital = r["capex"] * f["part_dette"]
    paye = [-l["service_dette"] for l in r["flux"]]
    assert finance.van([0] + paye, f["taux_dette"]) == pytest.approx(capital, rel=1e-6)
    assert finance.flux_actif(a, f, b, 1.2)["van"] > r["van"]


def test_scenarios_long_terme():
    f = Finance().model_dump()
    niv, ener = finance.trajectoire(f, 10)
    assert niv[0] == 1 and niv[6] == niv[9] == pytest.approx(.25) and (np.diff(niv) <= 0).all() and ener[-1] == 1
    a = Actif().model_dump()
    b = [dict(k=k, energie=1.2e6 - 2e5 * k, reserve=1e6 * k, pv=0, couts=-5e4, cycles=450) for k in (.1, .5, 1.0, 1.5)]
    v = {s: finance.flux_actif(a, dict(f, scenario=s), b)["van"] for s in finance.SCENARIOS}
    assert v["rapide"] < v["central"] < v["lent"]
    assert finance.a_niveau(b, .75)["reserve"] == pytest.approx(7.5e5)


def test_taux_de_realisation():
    a = Actif().model_dump(); f = Finance().model_dump()
    b = [dict(k=k, energie=1.2e6, reserve=1e6 * k, pv=0, couts=0, cycles=450) for k in (.1, 1.0, 1.5)]
    x, y = (finance.flux_actif(a, dict(f, taux_realisation=t), b)["flux"][0] for t in (.8, 1.0))
    assert x["energie"] == pytest.approx(.8 * y["energie"]) and x["reserve"] == pytest.approx(.8 * y["reserve"])


def test_tolling_loyer_fixe_sans_risque():
    o = Offre(nom="F", type="fixe", fixe_eur_mw_an=90000, duree_ans=10).model_dump()
    r = {x["nom"]: x for x in finance.tolling([o], [5e4, 1e5, 2e5], .08, [.97 ** i for i in range(10)], 10, .97, .08)}
    assert r["F"]["p10"] == r["F"]["p90"] == pytest.approx(90000) and r["F"]["part_garantie"] == pytest.approx(1)


def test_audit_se_referme(client):
    base = dict(actif=Actif().model_dump())
    reg = client.post("/api/audit/exemple", json=base); assert reg.status_code == 200, reg.text
    r = client.post("/api/audit", json=dict(base, registre=reg.json()["registre"])).json()
    c = r["cascade"]
    assert sum(x["valeur"] for x in c[:-1]) == pytest.approx(c[-1]["valeur"], abs=.01) and 0 < r["taux"] < 1
    assert sum(map(sum, r["carte"])) == pytest.approx(r["realise"] - r["repere"], abs=.01)


def test_api_etudes(client):
    b = dict(actif=Actif().model_dump())
    d = [str(x) for x in marche.dates("FR")]
    for url, q in [("dispatch", dict(date=d[-1])), ("rejeu", dict(debut=d[-5], fin=d[-1])), ("valorisation", {}),
                   ("dimensionnement", dict(durees=[1, 2])), ("tolling", dict(offres=[dict(nom="x", type="plancher", fixe_eur_mw_an=5e4, part_proprietaire=.5)]))]:
        r = client.post(f"/api/{url}", json=dict(b, **q)); assert r.status_code == 200, (url, r.text)
    r = client.get("/api/marche?zone=FR"); assert r.status_code == 200 and r.json()["qualite"]["jours"] > 10
    assert client.get("/api/marche?zone=BE").status_code == 422
    assert client.post("/api/rejeu", json=dict(b, debut="2020-01-01", fin="2020-01-05")).status_code == 422
    assert client.post("/api/valorisation", json=dict(actif=dict(puissance_mw=-1))).status_code == 422


def test_import_remplace_le_modele(client):
    d = marche.dates("FR")[-1]
    csv = "horodatage;valeur\n" + "\n".join(f"{d}T{h:02d}:00;{20 + h},5" for h in range(0, 24, 4))
    r = client.post("/api/donnees/importer", json=dict(zone="FR", serie="fcr", csv=csv)); assert r.json()["points"] == 96, r.text
    j = marche.preparer("FR", [d], H)[0]
    assert "fcr" not in j["modeles"] and j["reel"]["fcr"][0] == 20.5
    assert client.post("/api/donnees/importer", json=dict(zone="FR", serie="fcr", csv="a;b\n1;2")).status_code == 422


def _rte(d, n=96, prix=1.5, trou=None):
    t0 = dt.datetime(d.year, d.month, d.day, tzinfo=marche.TZ).timestamp()
    v = []
    for i in range(n):
        t = dt.datetime.fromtimestamp(t0 + 900 * i, marche.TZ).isoformat()
        for r, s, k in (("FCR", "UP_DOWN", 1), ("AFRR", "UP", 2), ("AFRR", "DOWN", 3), ("MFRR", "UP", 99)):
            v.append(dict(startDate=t, reserveType=r, direction=s, temporality="DAILY", price=None if (r, i) == ("AFRR", trou) else prix * k, quantity=600))
        v.append(dict(startDate=t, reserveType="FCR", direction="UP_DOWN", temporality="YEARLY", price=999))
    return dict(timeStep=15, values=v)


def test_prix_rte(client, monkeypatch):
    """Unité, tri des produits, trou laissé au modèle, import protégé, demandes limitées aux jours absents."""
    d1, d2, d3 = marche.dates("FR")[-5:-2]
    pas, s = marche.lire_rte(_rte(d1))
    assert set(s) == {"fcr", "up", "dn", "q_fcr", "q_up", "q_dn"} and s["q_up"][0][1] == 600 and s["fcr"][0][1] == 6 and s["dn"][0][1] == 18 and len(s["up"]) == 96
    client.post("/api/donnees/importer", json=dict(zone="FR", serie="fcr", csv=f"horodatage;valeur\n{d3}T00:00;50\n{d3}T00:15;50"))
    for d, trou in ((d1, None), (d2, 40), (d3, None)):
        pas, s = marche.lire_rte(_rte(d, trou=trou))
        for k, pts in s.items():
            marche.ecrire("FR", k, *zip(*pts), "RTE", pas_max=pas * 60)
    a, b, c = marche.preparer("FR", [d1, d2, d3], H)
    assert a["modeles"] == ["id", "act_up", "act_dn"] and (a["reel"]["up"] == 12).all()
    assert {"up", "dn"} <= set(b["modeles"]) and "fcr" not in b["modeles"]
    assert list(c["reel"]["fcr"][:3]) == [50, 50, 6] and (b["veille"]["up"] == 12).all()

    appels, auj = [], dt.datetime.now(marche.TZ).date()
    class R:
        def __init__(self, q): self.q = q
        def raise_for_status(self): pass
        def json(self):
            a, b = (dt.datetime.fromisoformat(self.q[k].replace("Z", "+00:00")).astimezone(marche.TZ).date() for k in ("startDate", "endDate"))
            v = [x for k in range((b - a).days) for x in _rte(a + dt.timedelta(days=k))["values"]]
            c = [dict(timestamp=x["startDate"], upwardAfrrActivatedVolumeInFr=95, downwardAfrrActivatedVolumeInFr=0,
                      upwardWeightedAveragePriceAfrrActivatedForFr=200, downwardWeightedAveragePriceAfrrActivatedForFr=None)
                 for x in v if x["reserveType"] == "MFRR"]
            return dict(timeStep=15, values=v, chartValues=c)
    monkeypatch.setattr(marche.requests, "get", lambda u, params, timeout: appels.append(params) or R(params))
    marche.synchroniser_reserves(jours=3, pause=0)
    assert len(appels) == 2                      # une demande par flux
    marche.synchroniser_reserves(jours=3, pause=0)
    assert len(appels) == 3                      # seules les activations de la veille sont redemandées
    pas, s = marche.lire_activations(R(appels[-1]).json())
    assert s["tau_up"][0][1] == pytest.approx(.1) and s["act_up"][0][1] == 200 and s["tau_dn"][0][1] == 0


def test_actifs_classeur_mcp(client):
    i = client.post("/api/actifs", json=dict(actif=dict(nom="Test"))).json()["id"]
    assert client.get("/api/actifs").json()[0]["actif"]["nom"] == "Test"
    assert client.delete(f"/api/actifs/{i}").json()["supprimes"] == 1
    z = zipfile.ZipFile(io.BytesIO(client.post("/api/classeur", json=dict(feuilles=[["A/B", [["x", 1.5], ["<é>", None]]]])).content))
    assert "&lt;é&gt;" in z.read("xl/worksheets/sheet1.xml").decode()
    m = lambda meth, p={}: client.post("/mcp", json=dict(jsonrpc="2.0", id=1, method=meth, params=p)).json()
    assert len(m("tools/list")["result"]["tools"]) == 4
    r = m("tools/call", dict(name="valoriser_actif", arguments={})); assert r["result"]["isError"] is False, r
    assert m("tools/call", dict(name="valoriser_actif", arguments=dict(actif=dict(puissance_mw=-1))))["result"]["isError"] is True
