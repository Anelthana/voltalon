"""Voltalon face au revenu de vraies batteries britanniques.

    python validation/grande_bretagne.py

Télécharge les mesures publiques d'Elexon et de NESO (environ 40 minutes la première fois, gardées dans data/validation-gb),
reconstitue le revenu de chaque batterie, simule les mêmes jours et écrit validation/resultats.json et voltalon/britannique.json.

Revenu réel reconstitué =
    programme déclaré (PN) x prix de marché (MID)
  + paiements d'équilibrage
  + écart entre compteur et programme, volumes acceptés compris, au prix de déséquilibre
  + réserves gagnées aux enchères de NESO x prix d'adjudication.
Quand Elexon publie un paiement sans son volume, l'écart de cette demi-heure est mis à zéro.

Trois modèles : « standard » (celui des autres pays), « projet » et « existante » (voltalon/britannique.py).
Quatre groupes de jours : seul « calage » a servi à régler le mode projet ; « scelles » n'a servi à régler aucun modèle.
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
from voltalon import britannique as gb, moteur          # noqa: E402
from voltalon.modeles import Actif, Hypotheses          # noqa: E402

D = RACINE / "data" / "validation-gb"
ELEXON, NESO, ENCHERES, LONDRES, UTC, UN, FREQUENCE = gb.ELEXON, gb.NESO, gb.ENCHERES, gb.LONDRES, gb.UTC, gb.UN, gb.FREQUENCE
DEBUT, FIN, HISTORIQUE = dt.date(2026, 4, 1), dt.date(2026, 12, 14), dt.date(2026, 1, 15)
SELECTION = dt.date(2026, 11, 30)                                     # les batteries sont choisies sur avril à novembre
N, N_SEL = (FIN - DEBUT).days + 1, (SELECTION - DEBUT).days + 1
_j = lambda i: DEBUT + dt.timedelta(i)
SCELLES = """04-09 04-11 04-29 05-03 05-05 05-07 05-09 05-31 06-04 06-08 06-12 06-20 06-28 07-06
    07-08 07-14 07-18 07-24 07-30 08-01 08-11 08-15 08-17 08-27 08-29 09-02 09-06 09-08
    09-12 09-14 09-20 10-12 10-18 10-22 10-24 10-26 10-28 11-15 11-23 11-27"""        # 40 jours tirés au hasard parmi les jours jamais utilisés
GROUPES = dict(calage=[_j(i) for i in range(1, N_SEL, 4)],
               automne=[_j(i) for i in range(3, N_SEL, 4) if _j(i).month >= 8],
               decembre=[_j(i) for i in range(N_SEL, N)],
               scelles=[dt.date.fromisoformat(f"2026-{x}") for x in SCELLES.split()])
ECHANTILLON = sorted(sum(GROUPES.values(), []))
# Réglages du mode projet, figés le 22 décembre 2026 sur le groupe « calage » avant d'ouvrir les autres jours :
# prime d'équilibrage par MWh utile et par £ d'écart-type des prix, et part de l'achat-revente simulé vraiment obtenue.
PROJET = dict(prime=1.1889926309005168, capture=0.7452456123361724)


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
    return _garde(f"prix_{FIN}", f)


def compteurs(ids, debut, fin):
    def f(k):
        a, i, l = k         # à l'heure d'été, l'interface oublie la première heure du premier jour et s'arrête au début du dernier : un jour de plus de chaque côté
        b = min(a + 6 * UN, fin)
        _garde(f"releve_{a}_{i}", lambda: [(x["bmUnit"], x["settlementDate"], x["settlementPeriod"], x["quantity"]) for x in _get(
            f"{ELEXON}/datasets/B1610/stream", [("settlementDateFrom", a - UN), ("settlementDateTo", b + UN)] + _bmu(l)) if str(a) <= x["settlementDate"] <= str(b)])
    _parallele(f, [(debut + 7 * j * UN, i, l) for j in range(((fin - debut).days + 7) // 7) for i, l in enumerate(_paquets(ids, 40))], "Compteurs")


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
    return _garde(f"prix_reserves_{FIN}", lambda: _sql(f"""SELECT distinct "auctionProduct" p,"clearingPrice" c,"deliveryStart" a from "{ENCHERES}"
        where "auctionProduct" in ('DCL','DCH','DML','DMH','DRL','DRH') and "deliveryStart"<'{FIN + UN}'"""))


def reserves(m):
    """Réserves gagnées par les batteries le mois m, par pages espacées pour ménager NESO."""
    def f():
        out, dernier = [], 0
        a, b = (dt.datetime.combine(x, dt.time()) - dt.timedelta(hours=2) for x in (dt.date(2026, m, 1), min(dt.date(2026 + m // 12, m % 12 + 1, 1), FIN + UN)))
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

ABSENT = {}        # part des demi-heures sans relevé, par batterie et par jour


def batteries(u):
    """Batteries dont le compteur est complet et qui bougent au moins neuf jours sur dix."""
    M = {}
    for f in D.glob("releve_*.json"):
        for b, d, s, q in json.loads(f.read_text("utf-8")):
            if s <= 48:
                M.setdefault(b, np.full((N, 48), np.nan))[(dt.date.fromisoformat(d) - DEBUT).days, s - 1] = q
    par_id, out = {x["elexonBmUnit"]: x for x in u.values()}, []
    for b, m in sorted(M.items()):
        ABSENT[b] = np.isnan(m).mean(1)
        P, plein, m = float(par_id[b]["generationCapacity"] or 0), 1 - np.isnan(m[:N_SEL]).mean(), np.nan_to_num(m)
        tout, m = m, m[:N_SEL]
        if P < 5 or m.max() <= 0 or m.min() >= 0:
            continue
        c = np.r_[0, np.cumsum(m)]        # plus longue décharge nette en 48 h : l'énergie utile, faute de fiche technique publique
        utile = np.quantile([(c[k:k + 97] - np.minimum.accumulate(c[k:k + 97])).max() for k in range(0, (N_SEL - 1) * 48, 48)], .98)
        out.append(dict(id=b, nom=(par_id[b]["bmUnitName"] or b).strip(), mw=P, utile_h=float(utile / P), rendement=float(m[m > 0].sum() / -m[m < 0].sum()),
                        garde=bool(plein > .98 and (abs(m).sum(1) > .05 * P).mean() > .9), m=tout))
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


# --- simulations -----------------------------------------------------------------------------------------------------

DUREES = (.5, .75, 1, 1.25, 1.5, 2, 2.25, 2.5, 3)                     # heures nominales simulées, entre lesquelles on interpole
COURTES, LONGUES = (.5, 1, 1.6), (1.6, 2.2, 2.8)
SATURATION = dict(standard=1, saturation_30=.3, saturation_10=.1)


def _lot(t):
    return moteur.lot(t)[0].sum(2) / t[0]["puissance_mw"]


def _actif(e):
    a = Actif(rendement=.85, tarif_soutirage=0, cout_usage=8).model_dump()
    return dict(a, energie_mwh=a["puissance_mw"] * e)


def _interpole(R, noeuds, d):
    i = int(np.clip(np.searchsorted(noeuds, d) - 1, 0, len(noeuds) - 2))
    w = np.clip((d - noeuds[i]) / (noeuds[i + 1] - noeuds[i]), 0, 1)
    return R[i] * (1 - w) + R[i + 1] * w


def simuler(J, bat, volumes):
    """standard : {cas: [batterie, jour, produit]} ; britannique : (réserves, achat-revente) avec la part de réserve de chaque type de batterie."""
    h, d = dict(Hypotheses().model_dump(), heures_afrr=gb.HEURES_DC, seuil_offre=.5), np.array([b["utile_h"] for b in bat]) / gb._utile(_actif(1))
    jours, c = [j["date"] for j in J], np.array([gb.longue(b["utile_h"]) for b in bat])
    P = [gb.parts(volumes[k], jours, sum(b["mw"] for b, x in zip(bat, c) if x == k)) for k in (0, 1)]
    paquets = _paquets(J, 32)
    T = [(_actif(e), dict(h, acces_reserves=s), l, "central", None) for s in SATURATION.values() for e in DUREES for l in paquets]
    n = len(T)
    T += [t for k, noeuds in enumerate((COURTES, LONGUES)) for e in noeuds for t in gb.taches(_actif(e), J, P[k])]
    with ProcessPoolExecutor(5) as ex:
        R = list(ex.map(_lot, T, chunksize=4))
    S = np.array([np.concatenate(R[i:i + len(paquets)]) for i in range(0, n, len(paquets))]).reshape(len(SATURATION), len(DUREES), len(J), -1)
    B = np.concatenate(R[n:]).reshape(2, 3, len(J), -1)
    standard = {k: np.array([_interpole(s, DUREES, x) for x in d]) for k, s in zip(SATURATION, S)}
    x = np.array([_interpole(B[k], (COURTES, LONGUES)[k], e) for k, e in zip(c, d)])
    res = x[:, :, 2:4].sum(2)
    return standard, res, x.sum(2) - res


# --- comparaison ----------------------------------------------------------------------------------------------------

r3 = lambda x: round(float(x), 3)


def note(mw, reel, res_reel, sim, res_sim):
    """Total et réserves en £/MW/an, puis erreurs : relatives au revenu réel moyen, pondérées par la puissance."""
    an = lambda x: round(float(mw @ x.mean(1) / mw.sum() * 365))
    a, b, x, y = mw @ reel, mw @ sim, reel.mean(1), sim.mean(1)
    q = np.random.default_rng(0).integers(0, len(a), (4000, len(a)))
    tir = a[q].sum(1) / b[q].sum(1)
    return dict(total=an(sim), reserves=an(res_sim), energie_et_equilibrage=an(sim - res_sim), reel_sur_simule=r3(a.sum() / b.sum()),
                intervalle_95=[r3(z) for z in np.quantile(tir, [.025, .975])], erreur_par_jour=r3(((a - b) ** 2).mean() ** .5 / a.mean()),
                erreur_par_batterie=r3((mw @ (x - y) ** 2 / mw.sum()) ** .5 / (mw @ x / mw.sum())),
                par_batterie_10_50_90=[r3(z) for z in np.quantile(x / y, [.1, .5, .9])],
                correlation_entre_jours=r3(np.corrcoef(a, b)[0, 1]), correlation_entre_batteries=r3(np.corrcoef(x, y)[0, 1]))


def main():
    D.mkdir(parents=True, exist_ok=True)
    u, brut = unites(), prix_marche()
    compteurs(sorted({x["elexonBmUnit"] for x in u.values()}), DEBUT, SELECTION)
    toutes = batteries(u)
    ids = [b["id"] for b in toutes if b["garde"]]
    compteurs(ids, SELECTION + UN, FIN)
    bat = [b for b in batteries(u) if b["id"] in set(ids)]
    equilibrage(ids)
    absent = np.mean([ABSENT[b] for b in ids], 0)
    J = [j for j in gb.entrees(brut, prix_reserves(), ECHANTILLON, HISTORIQUE, FIN) if absent[(j["date"] - DEBUT).days] < .02]
    jours = [j["date"] for j in J]
    prix = np.full((N, 48), np.nan)
    prix[[(d - DEBUT).days for d in jours]] = gb.prix_par_jour(brut, jours)
    postes, autre = reel(bat, u, np.nan_to_num(prix), jours)
    mw, utile = (np.array([b[k] for b in bat]) for k in ("mw", "utile_h"))
    total, reserves_reel = sum(postes.values()), postes["reserve_frequence"] + postes["autres_reserves"]
    energie = total - reserves_reel

    # réserves : volumes par type de batterie, et par batterie
    ix, ng, lignes = {b["id"]: i for i, b in enumerate(bat)}, {k: v["elexonBmUnit"] for k, v in u.items()}, [[] for _ in bat]
    for m in range(DEBUT.month, FIN.month + 1):
        for x, p, q, c, a in reserves(m):
            if ng.get(x) in ix:
                lignes[ix[ng[x]]].append((p, q, a, c))
    volumes = [[(p, q, a) for i, l in enumerate(lignes) if gb.longue(utile[i]) == k for p, q, a, _ in l] for k in (0, 1)]
    C = gb.grille([(p, c, a) for m in range(DEBUT.month, FIN.month + 1) for _, p, q, c, a in reserves(m)], DEBUT, N, "prix")
    V = [gb.grille([x[:3] for x in l], DEBUT, N, "somme") for l in lignes]
    standard, res, arb = simuler(J, bat, volumes)
    agit = utile[:, None] * np.nanstd(prix[[(d - DEBUT).days for d in jours]], 1)
    projet = res + PROJET["capture"] * arb + PROJET["prime"] * agit

    # batteries existantes : chaque jour est prévu avec les seuls jours antérieurs d'au moins une semaine
    X, groupe = np.array([arb, agit]), np.array([next(g for g, l in GROUPES.items() if d in l) for d in jours])
    AVANT = dict(calage=("calage",), automne=("calage",), decembre=("calage", "automne"), scelles=("calage", "automne"))
    hab = np.array([[gb.habitudes(v, C, (d - DEBUT).days, w) if (d - DEBUT).days >= 2 else 0 for d in jours] for v, w in zip(V, mw)])
    exist = np.full(total.shape, np.nan)
    for t, d in enumerate(jours):
        p = [k for k, x in enumerate(jours) if groupe[k] in AVANT[groupe[t]] and (d - x).days >= gb.RETARD]
        if len(p) >= gb.JOURS_MIN:
            b, s = gb.caler(X[:, :, p], energie[:, p], mw)
            exist[:, t] = hab[:, t] + np.tensordot(b, X[:, :, t], 1) * s

    SERVI = dict(calage=["projet", "existante"], automne=["existante"], decembre=["existante"], scelles=[])
    def comparer(q):
        an = lambda x: round(float(mw @ x[:, q].mean(1) / mw.sum() * 365))
        r = dict(jours=int(q.sum()), reel=dict(total=an(total), reserves=an(reserves_reel), energie_et_equilibrage=an(energie)),
                 standard=note(mw, total[:, q], reserves_reel[:, q], standard["standard"].sum(2)[:, q], standard["standard"][:, :, 2:4].sum(2)[:, q]),
                 projet=note(mw, total[:, q], reserves_reel[:, q], projet[:, q], res[:, q]))
        z = q & ~np.isnan(exist[0])
        if z.any():
            r["existante"] = dict(jours=int(z.sum()), reel=round(float(mw @ total[:, z].mean(1) / mw.sum() * 365)),
                                  **note(mw, total[:, z], reserves_reel[:, z], exist[:, z], hab[:, z]))
        return r
    G = {g: dict(comparer(groupe == g), a_servi_a_regler=SERVI[g]) for g in GROUPES}
    par_type = lambda s, q: {n: round(float(mw[s] @ x[s][:, q].mean(1) / mw[s].sum() * 365)) for n, x in dict(
        reel=total, reel_reserves=reserves_reel, projet=projet, projet_reserves=res, standard=standard["standard"].sum(2),
        standard_reserves=standard["standard"][:, :, 2:4].sum(2), **{k: v.sum(2) for k, v in standard.items() if k != "standard"}).items()}
    q = groupe == "calage"
    dech = np.array([np.clip(b["m"][:N_SEL], 0, None).sum() for b in bat])
    out = dict(periode=[str(jours[0]), str(jours[-1])], batteries=len(bat), batteries_avec_compteur=len(toutes), mw=round(float(mw.sum())),
               unite="£/MW/an, moyenne pondérée par la puissance", rendement_mesure=r3(dech.sum() / sum(x / b["rendement"] for x, b in zip(dech, bat))),
               reel_sur_standard_autre_methode=r3((mw @ autre[:, q]).sum() / (mw @ standard["standard"].sum(2)[:, q]).sum()),
               groupes=G, hors_calage={k: v for k, v in comparer(groupe != "calage").items() if k != "existante"},
               calage_environ_1h=dict(batteries=int((utile < gb.DUREE_LONGUE).sum()), **par_type(utile < gb.DUREE_LONGUE, q)),
               calage_environ_2h=dict(batteries=int((utile >= gb.DUREE_LONGUE).sum()), **par_type(utile >= gb.DUREE_LONGUE, q)))
    ecrire = lambda p, x, **k: p.write_text(json.dumps(x, ensure_ascii=False, **k) + "\n", "utf-8", newline="\n")
    ecrire(Path(__file__).parent / "resultats.json", out, indent=1)

    # réglages livrés avec le logiciel : même calcul, sur tous les jours disponibles
    b, s = gb.caler(X, energie, mw)
    noms = {}
    for k, v in ng.items():
        noms.setdefault(v, []).append(k)
    clefs = ("jours", "reel_sur_simule", "intervalle_95", "erreur_par_jour", "erreur_par_batterie", "par_batterie_10_50_90")
    ecrire(RACINE / "voltalon" / "britannique.json", dict(
        source="Contains BMRS data © Elexon Limited copyright and database right 2026. Supported by National Energy SO Open Data.",
        projet=PROJET, existante=dict(arbitrage=float(b[0]), agitation=float(b[1])),
        precision=dict(projet={k: (out["hors_calage"]["projet"] | dict(jours=out["hors_calage"]["jours"]))[k] for k in clefs}, existante={k: G["scelles"]["existante"][k] for k in clefs}),
        batteries=[dict(id=x["id"], nom=x["nom"], unites=sorted(noms[x["id"]]), mw=x["mw"], utile_h=round(x["utile_h"], 3), echelle=r3(e))
                   for x, e in sorted(zip(bat, s), key=lambda z: z[0]["nom"].lower())]), indent=0)
    print(json.dumps(out, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
