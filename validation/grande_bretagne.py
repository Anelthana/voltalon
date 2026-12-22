"""Voltalon face au revenu de vraies batteries britanniques.

    python validation/grande_bretagne.py

Télécharge les mesures publiques d'Elexon et de NESO (environ 15 minutes la première fois, gardées dans data/validation-gb),
reconstitue le revenu de chaque batterie, simule les mêmes jours avec Voltalon et écrit validation/resultats.json.

Revenu réel reconstitué =
    programme déclaré (PN) x prix de marché (MID)
  + paiements d'équilibrage
  + écart entre compteur et programme, volumes acceptés compris, au prix de déséquilibre
  + réserves gagnées aux enchères de NESO x prix d'adjudication.
Quand Elexon publie un paiement sans son volume, l'écart de cette demi-heure est mis à zéro.
"""
from __future__ import annotations
import datetime as dt
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path
from zoneinfo import ZoneInfo
import numpy as np
import requests

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
from voltalon import moteur                             # noqa: E402
from voltalon.modeles import Actif, Hypotheses          # noqa: E402
from voltalon.prevision import marcher                  # noqa: E402

D = RACINE / "data" / "validation-gb"
ELEXON = "https://data.elexon.co.uk/bmrs/api/v1"
NESO, ENCHERES = "https://api.neso.energy/api/3/action/datastore_search_sql", "a63ab354-7e68-44c2-ad96-c6f920c30e85"
LONDRES, UTC = ZoneInfo("Europe/London"), dt.timezone.utc
DEBUT, FIN, HISTORIQUE = dt.date(2026, 4, 1), dt.date(2026, 11, 30), dt.date(2026, 1, 15)
N = (FIN - DEBUT).days + 1
ECHANTILLON = [DEBUT + dt.timedelta(i) for i in range(1, N, 4)]       # un jour sur quatre
FREQUENCE = ("DC", "DM", "DR")                                        # réserves de fréquence, blocs de 4 h ; les autres, demi-heures
UN = dt.timedelta(1)


def _get(url, params=None):
    for k in range(6):
        try:
            r = requests.get(url, params=params, timeout=90)
            if r.status_code == 200:
                return r.json()
            if r.status_code in (400, 403, 404):
                raise SystemExit(f"{r.status_code} {url} {r.text[:200]}")
        except requests.RequestException:
            pass
        time.sleep(3 * 2 ** k)
    raise SystemExit(f"Pas de réponse : {url}")


def _garde(nom, f):
    """Le résultat de f, téléchargé une seule fois."""
    p = D / f"{nom}.json"
    if not p.exists():
        x = f()
        p.with_suffix(".tmp").write_text(json.dumps(x), "utf-8")
        p.with_suffix(".tmp").replace(p)
    return json.loads(p.read_text("utf-8"))


_sql = lambda q: _get(NESO, {"sql": q})["result"]["records"]
_paquets = lambda l, n: [l[i:i + n] for i in range(0, len(l), n)]
_instant = lambda t: dt.datetime.fromisoformat(t.replace("Z", "+00:00"))
_bmu = lambda l: [("bmUnit", u) for u in l]


def _case(t):
    """Instant -> (jour, demi-heure), à l'heure de Londres."""
    x = t.astimezone(LONDRES)
    return (x.date() - DEBUT).days, x.hour * 2 + x.minute // 30


def _parallele(f, taches, titre):
    t = time.time()
    with ThreadPoolExecutor(3) as ex:
        list(ex.map(f, taches))
    print(f"{titre} : {len(taches)} fichiers, {time.time() - t:.0f} s", flush=True)


# --- téléchargement -------------------------------------------------------------------------------------------------

def unites():
    """{nom chez NESO: unité Elexon} pour les batteries présentes aux enchères et équipées d'un compteur publié."""
    u = {x["nationalGridBmUnit"]: x for x in _garde("unites", lambda: _get(f"{ELEXON}/reference/bmunits/all")) if x.get("nationalGridBmUnit")}
    b = _garde("batteries", lambda: _sql(f"""SELECT distinct "auctionUnit" u from "{ENCHERES}" where "technologyType"='Batteries'"""))
    return {x["u"]: u[x["u"]] for x in b if x["u"] in u and (u[x["u"]]["elexonBmUnit"] or "")[:2] in ("E_", "T_", "2_")}


def prix_marche():
    def f():
        out, a = [], HISTORIQUE
        while a <= FIN:
            b = min(a + 6 * UN, FIN)
            out += [(x["startTime"], x["price"]) for x in _get(f"{ELEXON}/balancing/pricing/market-index", [
                ("from", f"{a}T00:00Z"), ("to", f"{b + UN}T00:00Z"), ("dataProviders", "APXMIDP")])["data"] if x["volume"] > 0]
            a = b + UN
        return out
    return _garde("prix", f)


def compteurs(ids):
    def f(k):
        a, i, l = k         # l'interface s'arrête au tout début du dernier jour demandé, d'où un jour de plus
        b = min(a + 6 * UN, FIN)
        _garde(f"compteur_{a}_{i}", lambda: [(x["bmUnit"], x["settlementDate"], x["settlementPeriod"], x["quantity"]) for x in _get(
            f"{ELEXON}/datasets/B1610/stream", [("settlementDateFrom", a), ("settlementDateTo", b + UN)] + _bmu(l)) if x["settlementDate"] <= str(b)])
    _parallele(f, [(DEBUT + 7 * j * UN, i, l) for j in range((N + 6) // 7) for i, l in enumerate(_paquets(ids, 40))], "Compteurs")


def equilibrage(ids):
    def f(k):
        d, q = k
        if q == "ecart":
            _garde(f"ecart_{d}", lambda: [(x["settlementPeriod"], x["systemSellPrice"]) for x in _get(f"{ELEXON}/balancing/settlement/system-prices/{d}")["data"]])
        elif q == "programme":
            a = dt.datetime.combine(d, dt.time()) - dt.timedelta(hours=2)
            h = [("from", f"{a:%Y-%m-%dT%H:%MZ}"), ("to", f"{a + dt.timedelta(hours=26):%Y-%m-%dT%H:%MZ}")]
            _garde(f"programme_{d}", lambda: [(x["bmUnit"], x["settlementPeriod"], x["timeFrom"], x["timeTo"], x["levelFrom"], x["levelTo"])
                                              for l in _paquets(ids, 50) for x in _get(f"{ELEXON}/datasets/PN/stream", h + _bmu(l)) if x["settlementDate"] == str(d)])
        else:
            champ = {"cashflows": "totalCashflow", "volumes": "totalVolumeAccepted"}[q[0]]
            _garde(f"{q[0]}_{q[1]}_{d}", lambda: [(x["bmUnit"], x["settlementPeriod"], x[champ]) for l in _paquets(ids, 50) for x in _get(
                f"{ELEXON}/balancing/settlement/indicative/{q[0]}/all/{q[1]}/{d}", _bmu(l))["data"] if x[champ] and x.get("dataType", "Original") == "Original"])
    _parallele(f, [(d, q) for d in ECHANTILLON for q in ("ecart", "programme", *((x, s) for x in ("cashflows", "volumes") for s in ("bid", "offer")))], "Équilibrage")


def prix_reserves():
    return _garde("prix_reserves", lambda: _sql(f"""SELECT distinct "auctionProduct" p,"clearingPrice" c,"deliveryStart" a from "{ENCHERES}"
        where "auctionProduct" in ('DCL','DCH','DML','DMH','DRL','DRH') and "deliveryStart"<'{FIN + UN}'"""))


def reserves(m):
    """Réserves gagnées par les batteries le mois m, par pages espacées pour ménager NESO."""
    def f():
        out, dernier = [], 0
        a, b = dt.datetime(2026, m, 1) - dt.timedelta(hours=2), dt.datetime(2026, m + 1, 1) - dt.timedelta(hours=2)
        while True:
            l = _sql(f"""SELECT "_id" i,"auctionUnit" u,"auctionProduct" p,"executedQuantity" q,"clearingPrice" c,"deliveryStart" a from "{ENCHERES}" where
                "technologyType"='Batteries' and "deliveryStart">='{a.isoformat()}' and "deliveryStart"<'{b.isoformat()}' and "_id">{dernier} order by "_id" limit 32000""")
            out += [(x["u"], x["p"], float(x["q"]), float(x["c"]), x["a"]) for x in l]
            if len(l) < 32000:
                return out
            dernier = max(int(x["i"]) for x in l)
            time.sleep(4)
    return _garde(f"reserves_{m}", f)


# --- réel -----------------------------------------------------------------------------------------------------------

def batteries(u):
    """Batteries dont le compteur est complet et qui bougent au moins neuf jours sur dix."""
    M = {}
    for f in D.glob("compteur_*.json"):
        for b, d, s, q in json.loads(f.read_text("utf-8")):
            if s <= 48:
                M.setdefault(b, np.full((N, 48), np.nan))[(dt.date.fromisoformat(d) - DEBUT).days, s - 1] = q
    par_id, out = {x["elexonBmUnit"]: x for x in u.values()}, []
    for b, m in sorted(M.items()):
        P, plein, m = float(par_id[b]["generationCapacity"] or 0), 1 - np.isnan(m).mean(), np.nan_to_num(m)
        if P < 5 or m.max() <= 0 or m.min() >= 0:
            continue
        c = np.r_[0, np.cumsum(m)]        # plus longue décharge nette en 48 h : l'énergie utile, faute de fiche technique publique
        utile = np.quantile([(c[k:k + 97] - np.minimum.accumulate(c[k:k + 97])).max() for k in range(0, (N - 1) * 48, 48)], .98)
        out.append(dict(id=b, nom=par_id[b]["bmUnitName"], mw=P, utile_h=float(utile / P), rendement=float(m[m > 0].sum() / -m[m < 0].sum()),
                        garde=bool(plein > .98 and (abs(m).sum(1) > .05 * P).mean() > .9), m=m))
    return out


def reel(bat, u, prix, jours):
    """Revenu par poste [batterie, jour], en £ par MW."""
    ix, ng = {b["id"]: i for i, b in enumerate(bat)}, {k: v["elexonBmUnit"] for k, v in u.items()}
    Z = lambda: np.zeros((len(bat), N, 48))
    A, Q, PN, FR, AR, SSP = Z(), Z(), Z(), Z(), Z(), np.zeros((N, 48))
    M = np.array([b["m"] for b in bat])
    for d in jours:
        i = (d - DEBUT).days
        lire = lambda n: json.loads((D / f"{n}_{d}.json").read_text("utf-8"))
        for s, p in lire("ecart"):
            if s <= 48:
                SSP[i, s - 1] = p
        for b, s, t0, t1, x, y in lire("programme"):
            if b in ix and s <= 48:
                PN[ix[b], i, s - 1] += (x + y) / 2 * (_instant(t1) - _instant(t0)).total_seconds() / 3600
        for q, W in (("cashflows", Q), ("volumes", A)):
            for sens in ("bid", "offer"):
                for b, s, x in lire(f"{q}_{sens}"):
                    if b in ix and s <= 48:
                        W[ix[b], i, s - 1] += x
    for m in range(DEBUT.month, FIN.month + 1):
        for x, p, q, c, a in reserves(m):
            if ng.get(x) in ix:
                freq, t = p[:2] in FREQUENCE, dt.datetime.fromisoformat(a).replace(tzinfo=UTC)
                for k in range(8 if freq else 1):
                    i, s = _case(t + dt.timedelta(minutes=30 * k))
                    if 0 <= i < N:
                        (FR if freq else AR)[ix[ng[x]], i, s] += q * c / 2
    sans_volume = (Q != 0) & (abs(A) < 1e-6)
    E, j = np.where(sans_volume, 0, M - PN - A), [(d - DEBUT).days for d in jours]
    mw = np.array([b["mw"] for b in bat])[:, None]
    som = lambda X: X[:, j].sum(2) / mw
    postes = dict(energie=som(PN * prix), ecart=som(E * SSP), equilibrage=som(Q), reserve_frequence=som(FR), autres_reserves=som(AR))
    # Contrôle : la même chose, avec tout l'écart au prix de marché plutôt qu'au prix de déséquilibre.
    autre = som((M - np.where(sans_volume, M - PN, A)) * prix + Q) + postes["reserve_frequence"] + postes["autres_reserves"]
    return postes, autre


# --- Voltalon -------------------------------------------------------------------------------------------------------

def jours_voltalon(prix):
    """Entrées du moteur, par jour EFA (23 h à 23 h, six blocs de 4 h comme les réserves britanniques).

    FCR = Dynamic Moderation (30 min d'énergie, comme la FCR) ; aFRR = Dynamic Containment (15 min), sans activation."""
    p, r = {int(_instant(t).timestamp()): x for t, x in prix}, {}
    for x in prix_reserves():
        r.setdefault(int(dt.datetime.fromisoformat(x["a"]).replace(tzinfo=UTC).timestamp()), {})[x["p"]] = float(x["c"])
    J, d, blocs = {}, HISTORIQUE + UN, np.arange(96) // 16
    while d <= FIN:
        a, b = (int(dt.datetime.combine(x, dt.time(23), LONDRES).timestamp()) for x in (d - UN, d))
        h = [p.get(t) for t in range(a, b, 1800)]
        if len(h) == 48 and h.count(None) <= 2:
            ok = np.array([x is not None for x in h])
            J[d] = {"da": np.repeat(np.interp(np.arange(48), np.flatnonzero(ok), [x for x in h if x is not None]), 2)}
            l = [r.get(a + 14400 * k, {}) for k in range(6)]
            if all(len(x) == 6 for x in l):
                J[d]["r"] = {k: np.array([x[k] for x in l]) for k in l[0]}
        d += UN
    prev, out, z = marcher(J), [], np.zeros(96)
    serie = lambda da, R: dict(da=da, id=da, fcr=(R["DML"] + R["DMH"])[blocs], up=R["DCL"][blocs], dn=R["DCH"][blocs],
                               act_up=da, act_dn=da, tau_up=z, tau_dn=z)
    for d in ECHANTILLON:
        passe = [J[x]["r"] for k in range(1, 8) if "r" in J.get(x := d - k * UN, {})]
        if "r" in J.get(d, {}) and d in prev and passe and d - UN in J:
            moy = {k: np.mean([x[k] for x in passe], 0) for k in passe[0]}
            out.append(dict(date=d, blocs=blocs.tolist(), graine=0, pv=z, reel=serie(J[d]["da"], J[d]["r"]), prevu=serie(prev[d], moy),
                            veille=serie(J[d - UN]["da"], moy), id_vu=prev[d]))
    return out


def _tache(x):
    moteur.H_AFRR = .25         # 15 minutes d'énergie derrière chaque MW de Dynamic Containment
    a, h, J, mode = x
    return moteur.lot((a, h, J, mode, None))[0].sum(2) / a["puissance_mw"]


DUREES = (.5, .75, 1, 1.25, 1.5, 2, 2.25, 2.5, 3)
TOUT, ENERGIE = ["DA", "ID", "FCR", "aFRR"], ["DA", "ID"]
CAS = {"central": ("central", TOUT, 1), "plafond": ("plafond", TOUT, 1), "energie_seule": ("central", ENERGIE, 1),
       "saturation_30": ("central", TOUT, .3), "saturation_10": ("central", TOUT, .1)}


def simuler(J, durees):
    """{cas: revenu [batterie, jour, produit]}, interpolé entre des durées de stockage types."""
    T = [(Actif(energie_mwh=10 * e, marches=m, tarif_soutirage=0).model_dump(), dict(Hypotheses().model_dump(), acces_reserves=k), J, mode)
         for mode, m, k in CAS.values() for e in DUREES]
    with ProcessPoolExecutor(5) as ex:
        R = np.array(list(ex.map(_tache, T))).reshape(len(CAS), len(DUREES), len(J), -1)
    out = {}
    for n, g in zip(CAS, R):
        i = np.clip(np.searchsorted(DUREES, durees) - 1, 0, len(DUREES) - 2)
        b = np.array(DUREES)
        w = np.clip((durees - b[i]) / (b[i + 1] - b[i]), 0, 1)[:, None, None]
        out[n] = g[i] * (1 - w) + g[i + 1] * w
    return out


def main():
    D.mkdir(parents=True, exist_ok=True)
    u, brut = unites(), prix_marche()
    ids = sorted({x["elexonBmUnit"] for x in u.values()})
    compteurs(ids)
    toutes = batteries(u)
    bat = [b for b in toutes if b["garde"]]
    equilibrage([b["id"] for b in bat])
    prix = np.full((N, 48), np.nan)
    for t, x in brut:
        i, s = _case(_instant(t))
        if 0 <= i < N:
            prix[i, s] = x
    prix = np.where(np.isnan(prix), np.nanmean(prix, 1, keepdims=True), prix)
    J = jours_voltalon(brut)
    jours = [j["date"] for j in J]
    postes, autre = reel(bat, u, prix, jours)
    a, mw = Actif(), np.array([b["mw"] for b in bat])
    durees = np.array([b["utile_h"] for b in bat]) / ((a.soc_max - a.soc_min) * a.rendement ** .5)     # même énergie utile que mesurée
    sim, total = simuler(J, durees), sum(postes.values())
    an = 365 / len(jours)
    res = [moteur.PROD.index(p) for p in ("FCR", "aFRR capacité")]
    ratio = lambda x, y: float((x.sum(1) @ mw) / (y.sum(1) @ mw))
    c, rng = sim["central"].sum(2), np.random.default_rng(0)
    tir = [ratio(total[:, q], c[:, q]) for q in rng.integers(0, len(jours), (2000, len(jours)))]
    par_bat = total.sum(1) / c.sum(1)
    r3 = lambda x: round(float(x), 3)

    def groupe(s):
        m = lambda x: round(float(x.sum(1)[s] @ mw[s] / mw[s].sum() * an))
        return dict(batteries=int(s.sum()), reel=dict(total=m(total), energie_et_equilibrage=m(postes["energie"] + postes["ecart"] + postes["equilibrage"]),
                                                      reserves=m(postes["reserve_frequence"] + postes["autres_reserves"])),
                    voltalon={n: dict(total=m(x.sum(2)), reserves=m(x[:, :, res].sum(2))) for n, x in sim.items()})
    dech = np.array([np.clip(b["m"], 0, None).sum() for b in bat])
    out = dict(periode=[str(jours[0]), str(jours[-1])], jours=len(jours), batteries=len(bat), batteries_avec_compteur=len(toutes), mw=round(float(mw.sum())),
               unite="£/MW/an, moyenne pondérée par la puissance", rendement_mesure=r3(dech.sum() / sum(x / b["rendement"] for x, b in zip(dech, bat))),
               rendement_voltalon=a.rendement, reel_sur_central=r3(ratio(total, c)), intervalle_95=[r3(x) for x in np.quantile(tir, [.025, .975])],
               reel_sur_central_autre_methode=r3(ratio(autre, c)), par_batterie_10_50_90=[r3(x) for x in np.quantile(par_bat, [.1, .5, .9])],
               correlation_entre_batteries=r3(np.corrcoef(total.sum(1), c.sum(1))[0, 1]), correlation_entre_jours=r3(np.corrcoef(mw @ total, mw @ c)[0, 1]),
               toutes=groupe(durees > 0), environ_1h=groupe(durees < 1.4), environ_2h=groupe(durees >= 1.4))
    (Path(__file__).parent / "resultats.json").write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", "utf-8", newline="\n")
    print(json.dumps(out, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
