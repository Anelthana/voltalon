"""Études bâties sur le moteur : rejeu, repère, valorisation, dimensionnement, audit."""
from __future__ import annotations
import atexit, datetime as dt, hashlib, json, multiprocessing, os, threading
from collections import OrderedDict
from concurrent.futures import ProcessPoolExecutor
import numpy as np
from . import finance as fin, marche, moteur
from .moteur import PROD

N_PROC = max(1, min(6, (os.cpu_count() or 2) - 2))
_pool, _verrou, _memo = None, threading.Lock(), OrderedDict()
VERSION_CALCUL = 6   # à augmenter quand le moteur change
LIMITES = ("aucune", "parc", "mesuree")   # réserves obtenues, de la plus optimiste à la plus basse
MODES = ("plafond", "central", "prudent")


def _bassin():
    global _pool
    with _verrou:
        if _pool is None:
            # "spawn" partout : sous Linux, dupliquer un serveur à plusieurs fils peut le bloquer
            _pool = ProcessPoolExecutor(N_PROC, mp_context=multiprocessing.get_context("spawn"))
            atexit.register(_pool.shutdown, wait=False, cancel_futures=True)
        return _pool


def memo(fn):
    """Garde les 64 derniers résultats ; toute nouvelle donnée de marché change la clé."""
    def f(*a):
        k = hashlib.sha1(json.dumps([fn.__name__, marche.version, a], sort_keys=True, default=str).encode()).hexdigest()
        if k not in _memo:
            _memo[k] = fn(*a)
            while len(_memo) > 64:
                _memo.popitem(last=False)
        return _memo[k]
    return f


def executer(taches):
    """taches : (actif, hyp, jours, mode, scénario). Petits lots sur place, le reste en parallèle."""
    if sum(len(t[2]) for t in taches) <= 12:
        return [moteur.lot(t) for t in taches]
    part, plan = [], []
    for i, (a, h, j, m, s) in enumerate(taches):
        for k in range(0, len(j), 16):
            part.append((a, h, j[k:k + 16], m, s)); plan.append(i)
    res = [[] for _ in taches]
    for i, r in zip(plan, _bassin().map(moteur.lot, part)):
        res[i].append(r)
    return [(np.concatenate([x[0] for x in r]), np.concatenate([x[1] for x in r])) for r in res]


def tirages(n, graine=7):
    """Scénarios autour du central, par quantiles stratifiés pour stabiliser P10 et P90."""
    from scipy.stats import norm
    rng = np.random.default_rng(graine)
    q = lambda: norm.ppf((rng.permutation(n) + 0.5) / n)
    e, r, b = q(), q(), np.abs(q())
    return [dict(graine=i, k_ecart=float(np.exp(.18 * e[i])), k_reserve=float(np.exp(.3 * r[i])), bruit=float(8 * b[i]))
            for i in range(n)]


def _jours(a, h, debut=None, fin=None):
    d = marche.dates(a["zone"], debut, fin)
    if not d:
        raise ValueError(f"Pas de données pour {marche.ZONES[a['zone']]} sur cette période. "
                         "Charge les prix dans la page Données.")
    return d


def echantillon(a, h, n=73):
    """n jours répartis régulièrement sur les 365 derniers jours simulables."""
    d = _jours(a, h)[-365:]
    return [d[i] for i in sorted({int(x) for x in np.linspace(0, len(d) - 1, min(n, len(d)))})], len(d)


def part_modelisee(jours, tot):
    """Part du revenu brut positif issue de prix modélisés, au prorata des jours, et marchés concernés."""
    lien = {"ID": ["id"], "FCR": ["fcr"], "aFRR capacité": ["up", "dn"], "aFRR énergie": ["act_up", "act_dn"]}
    pos = sum(max(tot[p], 0) for p in PROD if p != "Coûts") or 1
    m = {p: float(max(tot[p], 0) * np.mean([any(s in j["modeles"] for s in l) for j in jours]) / pos) for p, l in lien.items()}
    return dict(part=sum(m.values()), marches=[p for p in sorted(m, key=m.get, reverse=True) if m[p] > .005])


@memo
def rejeu(a, h, debut, fin_):
    d = _jours(a, h, dt.date.fromisoformat(debut), dt.date.fromisoformat(fin_))
    if len(d) > 400:
        raise ValueError("Période limitée à 400 jours")
    J = marche.preparer(a["zone"], d, h, a["pv_mwc"])
    R = executer([(a, h, J, m, None) for m in MODES])
    n, P = len(J), a["puissance_mw"]
    cas = {}
    for m, (o, i) in zip(MODES, R):
        tot = {p: float(o[:, k].sum()) for k, p in enumerate(PROD)}
        cas[m] = dict(produits=tot, total=float(o.sum()), eur_mw_an=float(o.sum() / n * 365 / P),
                      cycles_jour=float(i[:, 1].mean()), decharge_mwh=float(i[:, 0].sum()),
                      pv_mwh=float(i[:, 2].sum()), ecrete_mwh=float(i[:, 3].sum()))
    c = R[1][0]
    return dict(debut=str(d[0]), fin=str(d[-1]), jours=n, cas=cas, part_modelisee=part_modelisee(J, cas["central"]["produits"]),
                capture=cas["central"]["total"] / cas["plafond"]["total"] if cas["plafond"]["total"] > 0 else None,
                quotidien=[dict(date=str(j["date"]), **{p: float(c[k, q].sum()) for q, p in enumerate(PROD)},
                                plafond=float(R[0][0][k].sum()), prudent=float(R[2][0][k].sum())) for k, j in enumerate(J)],
                blocs=[{p: float(c[:, q, b].sum()) for q, p in enumerate(PROD)} for b in range(6)])


@memo
def dispatch(a, h, date, mode):
    d = dt.date.fromisoformat(date)
    J = marche.preparer(a["zone"], _jours(a, h, d, d), h, a["pv_mwc"])
    j = J[0]
    x, rev, k = moteur.simuler_jour(a, h, j, mode)
    b = np.array(j["blocs"])
    l = lambda v: [round(float(q), 4) for q in v]
    return dict(date=date, mode=mode, modeles=j["modeles"], ts=[int(t) for t in j["ts"]], prix=l(j["reel"]["da"]), prevu=l(j["prevu"]["da"]),
                intraday=l(j["reel"]["id"]), charge=l(x["c"]), decharge=l(x["d"]), soc=l(x["s"] / a["energie_mwh"] * 100),
                fcr=l(x["f"][b]), hausse=l(x["u"][b]), baisse=l(x["n"][b]), pv=l(x["v"]),
                active=l(j["reel"]["tau_up"] * x["u"][b] - x["wu"] - j["reel"]["tau_dn"] * x["n"][b] + x["wn"]),
                produits={p: float(rev[i].sum()) for i, p in enumerate(PROD)}, total=float(rev.sum()), **k)


def sur_disque(fn):
    """Garde le résultat entre deux lancements ; la clé dépend des données présentes pour la zone."""
    def f(zone, *a):
        cle = hashlib.sha1(json.dumps([VERSION_CALCUL, fn.__name__, zone, a, [c for c in marche.couverture() if c["zone"] == zone]],
                                      sort_keys=True).encode()).hexdigest()
        ch = marche.BASE / "cache" / f"{cle}.json"
        if ch.exists():
            return json.loads(ch.read_text("utf-8"))
        r = fn(zone, *a)
        ch.parent.mkdir(parents=True, exist_ok=True)
        tmp = ch.with_suffix(f".{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(r), "utf-8")
        tmp.replace(ch)
        return r
    f.__name__ = fn.__name__
    return f


@memo
@sur_disque
def repere(zone, duree, puissance, h, n_scen=12, n_jours=8):
    """Indice mensuel €/MW/an d'une batterie type. Central : tous les jours. P10-P90 : jours échantillonnés."""
    from .modeles import Actif
    a = Actif(zone=zone, puissance_mw=puissance, energie_mwh=puissance * duree).model_dump()
    d = _jours(a, h)
    mois = sorted({x.strftime("%Y-%m") for x in d})[-13:]
    S, taches, lots = tirages(n_scen), [], []
    for m in mois:
        dm = [x for x in d if x.strftime("%Y-%m") == m]
        J = marche.preparer(zone, dm, h)
        e = [J[i] for i in sorted({int(i) for i in np.linspace(0, len(J) - 1, min(n_jours, len(J)))})]
        lots.append(J)
        taches += [(a, h, J, "central", None), (a, h, J, "plafond", None), (a, h, e, "central", None)]
        taches += [(a, h, e, "central", s) for s in S]
    E = [j for J in lots for j in J][::5] if lots[-1][-1]["plafonds"] else []     # l'effet des réserves obtenues, un jour sur cinq
    taches += [(a, dict(h, limite_reserves=l), E, "central", None) for l in LIMITES if E]
    R, k, out = executer(taches), 3 + n_scen, []
    an = lambda o: o.sum() / len(o) * 365 / puissance
    for i, m in enumerate(mois):
        r = [x[0] for x in R[i * k:(i + 1) * k]]
        c, ref = an(r[0]), an(r[2])
        q = [an(x) / ref if ref > 0 else 1 for x in r[3:]]
        out.append(dict(mois=m, jours=len(lots[i]), central=float(c), plafond=float(an(r[1])),
                        p10=float(min(c * np.quantile(q, .1), c)), p90=float(max(c * np.quantile(q, .9), c)),
                        **{p: float(r[0][:, z].sum() / len(r[0]) * 365 / puissance) for z, p in enumerate(PROD)}))
    tot = {p: sum(l[p] * l["jours"] for l in out) for p in PROD}
    niv = [dict(niveau=l, total=float(an(o)), reserves=float(an(o[:, 2:5])), energie=float(an(o) - an(o[:, 2:5]))) for l, (o, _) in zip(LIMITES, R[k * len(mois):])]
    return dict(zone=zone, duree=duree, puissance=puissance, mois=out, niveaux=niv,
                part_modelisee=part_modelisee([j for J in lots for j in J], tot))


NIVEAUX = (.1, .3, .6, 1.0, 1.5)   # niveaux de prix des réserves pour lesquels le dispatch est ré-optimisé
_niveau = lambda k: None if k == 1 else dict(graine=0, k_ecart=1.0, k_reserve=k, bruit=0.0)


def _base(a, o, i, k=1.0):
    s = o.sum(2).mean(0) * 365
    g = dict(zip(PROD, map(float, s)))
    return dict(k=k, energie=g["DA"] + g["ID"] + g["aFRR énergie"], reserve=g["FCR"] + g["aFRR capacité"], pv=g["PV"],
                couts=g["Coûts"], cycles=float(i[:, 1].mean() * 365), produits=g, total=float(s.sum()))


@memo
def revenus_an1(a, h, n_scen=24):
    """Central sur 73 jours de l'année écoulée, à plusieurs niveaux de réserves ; distribution sur 24 d'entre eux."""
    ds, dispo = echantillon(a, h)
    J = marche.preparer(a["zone"], ds, h, a["pv_mwc"])
    e = J[::3]
    R = executer([(a, h, J, "central", _niveau(k)) for k in NIVEAUX] + [(a, h, e, "central", None)]
                 + [(a, h, e, "central", s) for s in tirages(n_scen)])
    n = len(NIVEAUX)
    grille = [_base(a, *r, k) for k, r in zip(NIVEAUX, R)]
    base, ref = grille[NIVEAUX.index(1.0)], R[n][0].sum()
    k = [float(r[0].sum() / ref) if ref > 0 else 1.0 for r in R[n + 1:]]
    return dict(base=base, grille=grille, ratios=k, jours=len(J), profondeur=dispo, debut=str(ds[0]), fin=str(ds[-1]),
                part_modelisee=part_modelisee(J, base["produits"]))


def niveau_recent(zone, n=60):
    """Prix observés des réserves sur les n derniers jours, rapportés à ceux des 365 derniers. None sans prix réels."""
    jours, _ = marche._charger(zone)
    v = [j["fcr"].mean() + j["up"].mean() + j["dn"].mean() for _, j in sorted(jours.items()) if all(k in j for k in ("fcr", "up", "dn"))][-365:]
    return float(np.mean(v[-n:]) / np.mean(v)) if len(v) >= 3 * n and np.mean(v) > 0 else None


_total = lambda b: b["energie"] + b["reserve"] + b["pv"] + b["couts"]


@memo
def valorisation(a, h, f):
    r = revenus_an1(a, h)
    b = r["grille"]
    c = fin.flux_actif(a, f, b)
    v = [fin.flux_actif(a, f, b, k) for k in r["ratios"]]
    q = lambda p: float(np.quantile(r["ratios"], p))
    cles = ("van", "tri", "tri_fonds_propres", "retour", "dscr_min")
    cas = {n: {k: x[k] for k in cles}
           for n, x in [("P10", fin.flux_actif(a, f, b, q(.1))), ("Central", c), ("P90", fin.flux_actif(a, f, b, q(.9)))]}
    scen = {}
    for n in (*fin.SCENARIOS, "uniforme"):
        x = fin.flux_actif(a, dict(f, scenario=n), b)
        scen[n] = dict({k: x[k] for k in cles}, revenus=[(l["energie"] + l["reserve"] + l["pv"]) / a["puissance_mw"] for l in x["flux"]])
    recent = niveau_recent(a["zone"])
    if recent:
        x = fin.flux_actif(a, dict(f, scenario="uniforme", erosion_revenus=0.0, niveau_reserves=recent), b)
        recent = dict({k: x[k] for k in cles}, niveau=recent)
    return dict(central=c, cas=cas, scenarios=scen, recent=recent, proba_van_positive=float(np.mean([x["van"] > 0 for x in v])),
                sensibilites=fin.sensibilites(a, f, b), revenu_mw=r["base"]["total"] / a["puissance_mw"],
                grille=[dict(k=g["k"], revenu_mw=g["total"] / a["puissance_mw"]) for g in b],
                revenus={k: r[k] for k in ("base", "jours", "profondeur", "debut", "fin", "part_modelisee")})


@memo
def dimensionner(a, h, f, durees, n_jours=73):
    """Compare des durées de stockage à puissance constante, dispatch ré-optimisé à trois niveaux de réserves."""
    ds, _ = echantillon(a, h, n_jours)
    J, niv = marche.preparer(a["zone"], ds, h, a["pv_mwc"]), (.1, .4, 1.0)
    A = [dict(a, energie_mwh=a["puissance_mw"] * d) for d in durees]
    R, out = executer([(x, h, J, "central", _niveau(k)) for x in A for k in niv]), []
    for z, (d, x) in enumerate(zip(durees, A)):
        g = [_base(x, *r, k) for k, r in zip(niv, R[3 * z:3 * z + 3])]
        b, r = g[-1], fin.flux_actif(x, f, g)
        out.append(dict(duree=d, energie_mwh=x["energie_mwh"], revenu_mw=b["total"] / a["puissance_mw"], cycles_an=b["cycles"],
                        van_mw=r["van"] / a["puissance_mw"], produits={p: v / a["puissance_mw"] for p, v in b["produits"].items()},
                        **{k: r[k] for k in ("capex", "van", "tri", "tri_fonds_propres", "retour")}))
    return dict(options=out, meilleure=max(out, key=lambda x: x["van"])["duree"], jours=len(J))


def _reel(jours, series=("fcr", "up", "dn", "act_up", "act_dn")):
    """Au plus un jour sur dix avec une réserve modélisée (RTE a quelques trous)."""
    return sum(any(s in j["modeles"] for s in series) for j in jours) <= len(jours) / 10


@memo
def calage(h):
    """Repère français 2 h face aux chiffres publiés par d'autres, sur les seuls mois où les réserves sont observées."""
    ref = json.loads((marche.Path(__file__).parent / "references.json").read_text("utf-8"))
    from .modeles import Actif
    a = Actif().model_dump()
    J = marche.preparer("FR", [d for d in _jours(a, h)], h)
    mois = OrderedDict()
    for j in J:
        mois.setdefault(j["date"].strftime("%Y-%m"), []).append(j)
    mois = {m: l for m, l in mois.items() if len(l) >= 26 and _reel(l)}
    if not mois:
        raise ValueError("Il manque les prix de réserve français. Charge la France dans la page Données.")
    R = executer([(a, h, l, "central", None) for l in mois.values()])
    P = a["puissance_mw"]
    val = {m: float(o.sum() / len(o) * 365 / P) for m, (o, _) in zip(mois, R)}
    out = []
    for s in ref["mensuel"]:
        pts = [dict(mois=m, publie=v, voltalon=val[m], ecart=val[m] / v - 1) for m, v in s["valeurs"].items() if m in val]
        out.append(dict({k: s[k] for k in ("nom", "url", "note")}, points=pts))
    an = []
    for s in ref["annuel"]:
        l = [o for m, (o, _) in zip(mois, R) if s["debut"] <= m <= s["fin"]]
        if l:
            c = np.concatenate(l)
            t = {p: float(v) for p, v in zip(PROD, c.sum((0, 2)) / len(c) * 365 / P)}
            a2, h2 = dict(a, **s["actif"]), dict(h, **s["hypotheses"])
            l2 = [jj for m, jj in mois.items() if s["debut"] <= m <= s["fin"]]
            o2 = np.concatenate([o for o, _ in executer([(a2, h2, jj, "central", None) for jj in l2])])
            t2 = {p: float(v) * s["realisation"] for p, v in zip(PROD, o2.sum((0, 2)) / len(o2) * 365 / P)}
            an.append(dict({k: s[k] for k in ("nom", "url", "methode", "note", "total", "produits", "realisation")}, mois=len(l), voltalon=sum(t.values()),
                           voltalon_produits=t, regles=sum(t2.values()), regles_produits=t2))
    return dict(mois=[dict(mois=m, voltalon=v) for m, v in val.items()], mensuel=out, annuel=an)


@memo
def parc_reel(h):
    """Le comportement mesuré de toutes les batteries françaises, face à Voltalon sur les mêmes jours et la même durée de stockage.

    La puissance raccordée visible dans éCO2mix n'est pas connue : prix de charge et de décharge, rendement et profil n'en
    dépendent pas ; les cycles, si."""
    from .modeles import Actif
    ref = json.loads((marche.Path(__file__).parent / "references.json").read_text("utf-8"))["parc"]
    a = Actif(energie_mwh=10 * ref["energie_mwh"] / ref["puissance_mw"]).model_dump()
    jours, _ = marche._charger("FR")
    ds = [d for d in marche.dates("FR") if "bat_c" in jours[d] and "bat_d" in jours[d] and "act_up" in jours[d]]
    if len(ds) < 7:
        raise ValueError("Il faut au moins 7 jours de mesures du parc français. Actualise la France dans la page Données.")
    J, q = marche.preparer("FR", ds, h, a["pv_mwc"]), marche._vers
    k = min(8, len(J))
    paq = [J[i::k] for i in range(k)]
    prog = {str(x["date"]): x for l in _bassin().map(moteur.programmes, [(a, h, l) for l in paq]) for x in l}
    p = np.array([q(j["reel"]["da"], 96) for j in J])
    mes = [np.array([q(jours[j["date"]][s], 96) for j in J]) for s in ("bat_c", "bat_d")]
    sim = [np.array([q(prog[str(j["date"])][s], 96) for j in J]) for s in ("charge", "decharge")]

    def bilan(c, d, puissance, energie):
        n = (d - c).mean(0).reshape(24, 4).mean(1)
        return dict(prix_charge=float((c * p).sum() / c.sum()), prix_decharge=float((d * p).sum() / d.sum()), rendement=float(d.sum() / c.sum()),
                    cycles=float(d.sum() / 4 / len(J) / energie), valeur=float(((d - c) * p).sum() / 4 / len(J) * 365 / puissance),
                    profil=[float(x) for x in n / np.abs(n).max()])
    x, y = bilan(*mes, ref["puissance_mw"], ref["energie_mwh"]), bilan(*sim, a["puissance_mw"], a["energie_mwh"])
    return dict(jours=len(J), debut=str(ds[0]), fin=str(ds[-1]), prix_moyen=float(p.mean()), parc=x, voltalon=y, ref=ref,
                correlation=float(np.corrcoef(x["profil"], y["profil"])[0, 1]))


ALIAS = {"da": "DA", "id": "ID", "fcr": "FCR", "afrr_capacite": "aFRR capacité", "afrr_energie": "aFRR énergie",
         "pv": "PV", "couts": "Coûts", "indispo": "indispo"}
ALIAS_EN = {"afrr_capacity": "aFRR capacité", "afrr_energy": "aFRR énergie", "costs": "Coûts", "outage": "indispo"}


def lire_registre(texte):
    out = []
    for i, l in enumerate(marche.lire_csv(texte), 2):
        try:
            p = {**ALIAS, **ALIAS_EN}[l["produit"].lower()]
            t = marche.horodatage(l["horodatage"]).astimezone(marche.TZ)
            out.append((t.date(), t.hour // 4, p, marche.nombre(l.get("volume_mwh") or "0"), marche.nombre(l.get("revenu_eur") or "0")))
        except KeyError as e:
            raise ValueError(f"Ligne {i} : colonne ou produit inconnu ({e}). Produits : {', '.join(ALIAS)}")
        except ValueError as e:
            raise ValueError(f"Ligne {i} : {e}")
    return out


@memo
def audit(a, h, texte):
    """Écart entre le réalisé et ce que l'actif pouvait obtenir : indisponibilité d'abord, puis marché par marché."""
    L = lire_registre(texte)
    ds = _jours(a, h, min(l[0] for l in L), max(l[0] for l in L))
    if len(ds) > 200:
        raise ValueError("Registre limité à 200 jours")
    idx = {d: i for i, d in enumerate(ds)}
    J = marche.preparer(a["zone"], ds, h, a["pv_mwc"])
    plein = dict(a, disponibilite=1.0)
    (o, ind), (pl, _) = executer([(plein, h, J, "central", None), (plein, h, J, "plafond", None)])
    reel, arret, vol, ignores = np.zeros_like(o), np.zeros((len(ds), 6)), 0.0, 0
    for d, b, p, v, r in L:
        if d not in idx:
            ignores += 1
        elif p == "indispo":
            arret[idx[d], b] += v / (4 * a["puissance_mw"])
        else:
            reel[idx[d], PROD.index(p), b] += r
            vol += max(v, 0) if p in ("DA", "ID", "aFRR énergie") else 0
    arret = np.clip(arret, 0, 1)
    perte = np.maximum(o.sum(1), 0) * arret
    atteignable = o * (1 - arret[:, None, :])
    B, T, n = float(o.sum()), float(reel.sum()), len(ds)
    residu = reel - atteignable
    ajust = float((o.sum(1) * arret).sum() - perte.sum())        # blocs à revenu négatif évités pendant un arrêt
    ec = {p: float(residu[:, k].sum()) for k, p in enumerate(PROD) if abs(o[:, k]).sum() + abs(reel[:, k]).sum() > 0}
    k_an = 365 / n
    texte_action = {
        "DA": "Revoir la stratégie d'offres day-ahead : prévision de prix et heures de charge et décharge.",
        "ID": "Augmenter le réajustement intraday : positions laissées au prix day-ahead.",
        "FCR": "Vérifier les offres FCR : volumes proposés, prix d'offre et blocs perdus.",
        "aFRR capacité": "Vérifier les offres de capacité aFRR : volume réservé et prix d'offre par bloc.",
        "aFRR énergie": "Contrôler le suivi des activations aFRR et le prix d'énergie proposé.",
        "PV": "Contrôler l'écrêtement et l'arbitrage entre injection PV et stockage.",
        "Coûts": "Rapprocher les frais de transaction et de réseau facturés du contrat."}
    actions = [dict(sujet=p, action=texte_action[p], gain_an=-v * k_an) for p, v in ec.items() if v < 0]
    if perte.sum() > 0:
        actions.append(dict(sujet="Disponibilité", gain_an=float(perte.sum()) * k_an,
                            action="Analyser les arrêts et les déplacer hors des blocs les mieux payés."))
    jb = np.zeros((7, 6))
    for i, d in enumerate(ds):
        jb[d.weekday()] += residu[i].sum(0) - perte[i]
    return dict(debut=str(ds[0]), fin=str(ds[-1]), jours=n, lignes=len(L), ignores=ignores, repere=B, plafond=float(pl.sum()), realise=T,
                taux=T / B if B > 0 else None, eur_mw_an=dict(repere=B * k_an / a["puissance_mw"], realise=T * k_an / a["puissance_mw"]),
                disponibilite=float(1 - arret.mean()), volume_mwh=vol,
                cascade=[dict(nom="Repère central", valeur=B, type="total"), dict(nom="Indisponibilité", valeur=-float(perte.sum()) - ajust, type="ecart")]
                + [dict(nom=p, valeur=v, type="ecart") for p, v in ec.items()] + [dict(nom="Réalisé", valeur=T, type="total")],
                produits=[dict(produit=p, repere=float(o[:, k].sum()), realise=float(reel[:, k].sum()), ecart=ec[p])
                          for k, p in enumerate(PROD) if p in ec],
                semaine=[dict(jour=str(d), repere=float(o[i].sum()), realise=float(reel[i].sum())) for i, d in enumerate(ds)],
                carte=jb.tolist(), actions=sorted(actions, key=lambda x: -x["gain_an"]),
                part_modelisee=part_modelisee(J, {p: float(o[:, k].sum()) for k, p in enumerate(PROD)}))


def registre_exemple(a, h, n=56):
    """Registre fictif : opérateur prudent, réserves mal valorisées et deux arrêts."""
    ds = _jours(a, h)[-n - 1:-1]
    J = marche.preparer(a["zone"], ds, h, a["pv_mwc"])
    plein, rng = dict(a, disponibilite=1.0), np.random.default_rng(3)
    o, _ = executer([(plein, h, J, "prudent", None)])[0]
    qual = dict(zip(PROD, [.9, 0, .95, .8, .75, 1, 1.05]))
    cle = {v: k for k, v in ALIAS.items()}
    L = ["horodatage;produit;volume_mwh;revenu_eur"]
    for i, d in enumerate(ds):
        for b in range(6):
            q = 1.0 if (i in (12, 13) or (i == 37 and b > 2)) else 0.0
            t = f"{d}T{b * 4:02d}:00"
            if q:
                L.append(f"{t};indispo;{4 * a['puissance_mw']:.1f};0")
                continue
            for k, p in enumerate(PROD):
                v = o[i, k, b] * qual[p] * rng.normal(1, .06)
                if abs(v) > .005:
                    L.append(f"{t};{cle[p]};;{v:.2f}")
    return "\n".join(L) + "\n"


@memo
def comparer_offres(a, h, f, offres, horizon):
    r = revenus_an1(a, h)
    niv, ener = fin.trajectoire(f, horizon)
    t = [fin.a_niveau(r["grille"], k) for k in niv]
    p = [(x["energie"] + x["couts"] + x["pv"]) * e + x["reserve"] for x, e in zip(t, ener)]
    m = [k * p[0] * f["taux_realisation"] / a["puissance_mw"] for k in r["ratios"]]
    return dict(offres=fin.tolling(offres, m, f["taux_actualisation"], [x / p[0] for x in p], horizon, a["disponibilite"],
                                   f["commission_optimiseur"]), horizon=horizon, part_modelisee=r["part_modelisee"])


@memo
def marche_resume(zone):
    jours, prev = marche._charger(zone)
    if not jours:
        raise ValueError("Pas de données pour ce pays. Lance le chargement des prix.")
    from .prevision import _96, qualite
    ds = sorted(jours)[-366:]
    M = np.array([_96(jours[d]["da"]) for d in ds])
    tri_ = np.sort(M, axis=1)
    ec = lambda k: tri_[:, -4 * k:].mean(1) - tri_[:, :4 * k].mean(1)
    e1, e2, e4 = ec(1), ec(2), ec(4)
    mois = sorted({d.strftime("%Y-%m") for d in ds})
    idx = [[i for i, d in enumerate(ds) if d.strftime("%Y-%m") == m] for m in mois]
    dem = max(prev) if prev else None
    return dict(zone=zone, quotidien=[dict(date=str(d), moyen=float(M[i].mean()), e1=float(e1[i]), e2=float(e2[i]), e4=float(e4[i]),
                                           negatives=float((M[i] < 0).sum() / 4)) for i, d in enumerate(ds)],
                mois=mois, carte=[[float(x) for x in M[i].reshape(len(i), 24, 4).mean((0, 2))] for i in idx],
                prevision=None if not dem else dict(date=str(dem), valeurs=[float(x) for x in prev[dem]],
                                                    veille=[float(x) for x in _96(jours[max(jours)]["da"])]),
                qualite=qualite(jours, prev))
