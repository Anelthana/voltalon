"""Données de marché : day-ahead (Energy-Charts), FCR et capacité aFRR françaises (RTE), le reste importé ou modélisé."""
from __future__ import annotations
import csv, datetime as dt, io, os, sqlite3, threading, time, zlib
from pathlib import Path
from zoneinfo import ZoneInfo
import numpy as np
import requests
from .modeles import ZONES

BASE = Path(os.environ.get("VOLTALON_DATA", Path(__file__).resolve().parent.parent / "data"))
TZ = ZoneInfo("Europe/Paris")
API = "https://api.energy-charts.info/price"
API_RTE = "https://www.services-rte.com/api/public/racoon/procuredReserves"   # interface publique, non documentée
API_RTE_ENERGIE = "https://www.services-rte.com/api/public/mars"
OFFRE_AFRR_MW = 950.0   # offres d'énergie aFRR en France : moyenne de 13 jours relevés de nov. 2025 à déc. 2026
RESERVES = {("FCR", "UP_DOWN"): "fcr", ("AFRR", "UP"): "up", ("AFRR", "DOWN"): "dn"}
VOLUMES = {"fcr": "q_fcr", "up": "q_up", "dn": "q_dn"}
ACHATS_MW = {"fcr": 700.0, "up": 700.0, "dn": 720.0}   # janvier 2026, pour les jours dont le volume n'est pas publié
# aFRR livrée par MW de batterie visible dans éCO2mix, en part du plafond moyen (nov.-déc. 2026, validation/france.py). FCR inconnue.
PART_BATTERIES = {"fcr": 1.0, "up": 0.86, "dn": 0.59}
DEBUT_AFRR = dt.date(2026, 1, 1)   # premier jour de publication continue de l'aFRR
SERIES = {"da": "Prix day-ahead (€/MWh)", "id": "Prix intraday (€/MWh)", "fcr": "Capacité FCR (€/MW/h)",
          "up": "Capacité aFRR hausse (€/MW/h)", "dn": "Capacité aFRR baisse (€/MW/h)",
          "act_up": "Énergie aFRR hausse (€/MWh)", "act_dn": "Énergie aFRR baisse (€/MWh)",
          "tau_up": "Part activée aFRR hausse (0 à 1)", "tau_dn": "Part activée aFRR baisse (0 à 1)",
          "bat_c": "Charge du parc de batteries (MW)", "bat_d": "Décharge du parc de batteries (MW)",
          "q_fcr": "FCR achetée par RTE (MW)", "q_up": "aFRR hausse achetée par RTE (MW)", "q_dn": "aFRR baisse achetée par RTE (MW)",
          "parc": "Puissance du parc de batteries (MW)"}
API_ECO2MIX = "https://odre.opendatasoft.com/api/explore/v2.1/catalog/datasets/eco2mix-national-tr/exports/json"
API_REGISTRE = "https://odre.opendatasoft.com/api/explore/v2.1/catalog/datasets/registre-national-installation-production-stockage-electricite-agrege/exports/json"
version = 0
_cache: dict = {}
_verrou = threading.RLock()


def db():
    BASE.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(BASE / "voltalon.db", timeout=30)
    c.execute("CREATE TABLE IF NOT EXISTS prix(zone TEXT, serie TEXT, ts INTEGER, valeur REAL, source TEXT,"
              " PRIMARY KEY(zone, serie, ts)) WITHOUT ROWID")
    c.execute("CREATE TABLE IF NOT EXISTS actifs(id INTEGER PRIMARY KEY, json TEXT NOT NULL)")
    return c


def ecrire(zone, serie, ts, val, source, pas_max=None):
    """Range une série au quart d'heure ; un pas plus long est répété. Un import n'est jamais écrasé par un chargement."""
    global version
    pts = sorted((int(t), float(v)) for t, v in zip(ts, val) if v is not None and np.isfinite(v))
    if not pts:
        return 0
    lignes, pas = [], 900
    pas_max = pas_max or (14400 if serie in ("fcr", "up", "dn") else 3600)
    for i, (t, v) in enumerate(pts):
        if i + 1 < len(pts):
            pas = min(max(pts[i + 1][0] - t, 900), pas_max)
        lignes += [(zone, serie, t + k, v, source) for k in range(0, pas, 900)]
    c = db()
    with c:
        c.executemany("INSERT INTO prix VALUES(?,?,?,?,?) ON CONFLICT(zone, serie, ts) DO UPDATE SET valeur=excluded.valeur,"
                      " source=excluded.source WHERE excluded.source='Import' OR prix.source<>'Import'", lignes)
    c.close()
    with _verrou:
        version += 1
        _cache.clear()
    return len(lignes)


def synchroniser(zone, jours=420, pause=1.5):
    """Complète l'historique DA ; ne redemande que ce qui manque à la fin."""
    if zone not in ZONES:
        raise ValueError("Zone inconnue")
    fin = dt.datetime.now(TZ).date() + dt.timedelta(days=1)
    deb = fin - dt.timedelta(days=jours)
    c = db()
    mn, mx = c.execute("SELECT min(ts), max(ts) FROM prix WHERE zone=? AND serie='da'", (zone,)).fetchone()
    c.close()
    if mx and dt.datetime.fromtimestamp(mn, TZ).date() <= deb + dt.timedelta(days=2):
        deb = max(deb, dt.datetime.fromtimestamp(mx, TZ).date())
    n = 0
    while deb <= fin:
        f = min(deb + dt.timedelta(days=180), fin)
        for essai in range(6):
            r = requests.get(API, params=dict(bzn=zone, start=str(deb), end=str(f)), timeout=60)
            if r.status_code != 429:
                break
            time.sleep(min(float(r.headers.get("Retry-After") or 5 * (essai + 1)), 30))
        if r.status_code == 404 and n:
            break
        r.raise_for_status()
        j = r.json()
        n += ecrire(zone, "da", j["unix_seconds"], j["price"], "Energy-Charts")
        deb = f + dt.timedelta(days=1)
        time.sleep(pause)
    return n


def lire_rte(j):
    """Réponse RTE -> {série: [(ts, €/MW/h ou MW achetés)]}. RTE publie les prix en € par MW et par pas de temps."""
    pas, out = int(j["timeStep"]), {}
    for x in j["values"]:
        s = RESERVES.get((x["reserveType"], x["direction"]))
        if s and x["temporality"] == "DAILY" and x["price"] is not None:
            t = int(dt.datetime.fromisoformat(x["startDate"]).timestamp())
            out.setdefault(s, []).append((t, float(x["price"]) * 60 / pas))
            if x.get("quantity") is not None:
                out.setdefault(VOLUMES[s], []).append((t, float(x["quantity"])))
    return pas, out


def lire_activations(j):
    """Réponse RTE -> part des offres françaises activée et prix moyen de l'énergie aFRR, par quart d'heure."""
    out = {k: [] for k in ("tau_up", "act_up", "tau_dn", "act_dn")}
    for x in j["chartValues"]:
        t = int(dt.datetime.fromisoformat(x["timestamp"].replace("Z", "+00:00")).timestamp())
        for sens, k in (("upward", "up"), ("downward", "dn")):
            v, p = x[f"{sens}AfrrActivatedVolumeInFr"], x[f"{sens}WeightedAveragePriceAfrrActivatedForFr"]
            if v is None or (p is None and float(v) > 0):
                continue
            out["tau_" + k].append((t, min(max(float(v), 0) / OFFRE_AFRR_MW, 1.0)))
            out["act_" + k].append((t, float(p or 0)))
    return 15, {k: v for k, v in out.items() if v}


def _tranches(url, lire, manque, pause):
    n = 0
    while manque:
        a = manque[0]
        b = max(d for d in manque if d < a + dt.timedelta(days=30)) + dt.timedelta(days=1)
        manque = [d for d in manque if d >= b]
        u = lambda d: dt.datetime(d.year, d.month, d.day, tzinfo=TZ).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        r = requests.get(url, params=dict(startDate=u(a), endDate=u(b)), timeout=90)
        r.raise_for_status()
        pas, series = lire(r.json())
        for s, pts in series.items():
            n += ecrire("FR", s, *zip(*pts), "RTE", pas_max=pas * 60)
        time.sleep(pause)
    return n


def synchroniser_reserves(jours=420, pause=0.5):
    """Complète FCR, capacité et énergie aFRR françaises ; ne demande que les périodes où il manque un jour."""
    auj = dt.datetime.now(TZ).date()
    c = db()
    vus = {s: {dt.datetime.fromtimestamp(t, TZ).date() for t, in c.execute(
        "SELECT ts FROM prix WHERE zone='FR' AND serie=?", (s,))} for s in ("fcr", "up", "dn", "act_up", "act_dn", *VOLUMES.values())}
    c.close()
    tous = [auj + dt.timedelta(days=1 - k) for k in range(jours, -1, -1)]
    complet = lambda d, *k: all(d in vus[s] and d in vus[VOLUMES[s]] for s in k)
    res = [d for d in tous if not complet(d, "fcr") or (d >= DEBUT_AFRR and not complet(d, "up", "dn"))]
    # la veille est redemandée : RTE complète ses activations avec un peu de retard
    act = [d for d in tous if d < auj and (d >= auj - dt.timedelta(days=1) or not (d in vus["act_up"] and d in vus["act_dn"]))]
    return _tranches(API_RTE, lire_rte, res, pause) + _tranches(API_RTE_ENERGIE, lire_activations, act, pause)


def synchroniser_parc():
    """Charge et décharge de toutes les batteries françaises (éCO2mix). Ce flux ne garde qu'environ deux mois :
    chaque lancement complète l'historique local."""
    c = db()
    fin = c.execute("SELECT max(ts) FROM prix WHERE zone='FR' AND serie='bat_d'").fetchone()[0]
    c.close()
    depuis = dt.datetime.fromtimestamp(max(fin or 0, time.time() - 100 * 86400) - 2 * 86400, dt.timezone.utc)
    r = requests.get(API_ECO2MIX, params=dict(select="date_heure,stockage_batterie,destockage_batterie",
                                              where=f"date_heure >= '{depuis:%Y-%m-%dT%H:%M:%SZ}' and destockage_batterie is not null"), timeout=90)
    r.raise_for_status()
    v = [(int(dt.datetime.fromisoformat(x["date_heure"]).timestamp()), abs(float(x["stockage_batterie"] or 0)), abs(float(x["destockage_batterie"])))
         for x in r.json()]
    if not v:
        return 0
    ts, ch, de = zip(*sorted(v))
    return ecrire("FR", "bat_c", ts, ch, "RTE éCO2mix") + ecrire("FR", "bat_d", ts, de, "RTE éCO2mix")


def synchroniser_registre(jours=420):
    """Puissance totale des batteries en service en métropole continentale, jour par jour (registre national)."""
    auj = dt.datetime.now(TZ).date()
    minuit = lambda d: int(dt.datetime(d.year, d.month, d.day, tzinfo=TZ).timestamp())
    c = db()
    fin = c.execute("SELECT max(ts) FROM prix WHERE zone='FR' AND serie='parc'").fetchone()[0]
    c.close()
    if (fin or 0) >= minuit(auj + dt.timedelta(days=1)):
        return 0
    r = requests.get(API_REGISTRE, params=dict(select="datemiseenservice_date,sum(puismaxinstallee) as kw", group_by="datemiseenservice_date",
                     where="codetechnologie='BATTE' and regime='En service' and not codedepartement in ('2A','2B','971','972','973','974','976')"), timeout=90)
    r.raise_for_status()
    L = [((x["datemiseenservice_date"] or "")[:10], float(x["kw"] or 0) / 1000) for x in r.json()]
    ds = [auj + dt.timedelta(days=1 - k) for k in range(jours + 1, -1, -1)]
    v = [sum(mw for m, mw in L if m <= str(d)) for d in ds]
    return ecrire("FR", "parc", [minuit(d) for d in ds], v, "ODRÉ, registre national", pas_max=90000) if L and min(v) > 0 else 0


COLONNES_EN = {"timestamp": "horodatage", "value": "valeur", "product": "produit", "revenue_eur": "revenu_eur"}


def lire_csv(texte):
    """CSV à en-tête (français ou anglais), séparateur ; ou , et décimale . ou ,"""
    tete = texte.lstrip("\ufeff").splitlines()
    if not tete:
        raise ValueError("Fichier vide")
    sep = ";" if ";" in tete[0] else ","
    lignes = list(csv.DictReader(io.StringIO("\n".join(tete)), delimiter=sep))
    if not lignes:
        raise ValueError("Aucune ligne de données")
    nom = lambda k: COLONNES_EN.get(k, k)
    return [{nom((k or "").strip().lower()): (v or "").strip() for k, v in l.items() if isinstance(v, (str, type(None)))}
            for l in lignes]


def horodatage(s):
    d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=TZ)


def nombre(s):
    return float(s.replace("\u202f", "").replace(" ", "").replace(",", "."))


def importer(zone, serie, texte):
    if serie not in SERIES or zone not in ZONES:
        raise ValueError("Série ou zone inconnue")
    ts, val = [], []
    for i, l in enumerate(lire_csv(texte), 2):
        try:
            t = int(horodatage(l["horodatage"]).timestamp())
            if t % 900:
                raise ValueError("horodatage hors quart d'heure")
            ts.append(t); val.append(nombre(l["valeur"]))
        except KeyError:
            raise ValueError("Colonnes attendues : horodatage ; valeur")
        except ValueError as e:
            raise ValueError(f"Ligne {i} : {e}")
    return ecrire(zone, serie, ts, val, "Import")


def couverture():
    c = db()
    r = c.execute("SELECT zone, serie, min(ts), max(ts), count(*), group_concat(DISTINCT source) FROM prix GROUP BY zone, serie").fetchall()
    c.close()
    j = lambda t: str(dt.datetime.fromtimestamp(t, TZ).date())
    return [dict(zone=z, serie=s, debut=j(a), fin=j(b), points=n, source=src) for z, s, a, b, n, src in r]


def _charger(zone):
    """{date: {ts, da, ...}} pour les jours complets, plus les prévisions."""
    with _verrou:
        if zone in _cache:
            return _cache[zone]
        c = db()
        brut = {}
        for s in SERIES:
            l = c.execute("SELECT ts, valeur FROM prix WHERE zone=? AND serie=? ORDER BY ts", (zone, s)).fetchall()
            brut[s] = dict(l)
        c.close()
        jours, ts = {}, brut["da"]
        if ts:
            d = dt.datetime.fromtimestamp(min(ts), TZ).date()
            fin = dt.datetime.fromtimestamp(max(ts), TZ).date()
            while d <= fin:
                t0 = int(dt.datetime(d.year, d.month, d.day, tzinfo=TZ).timestamp())
                e = d + dt.timedelta(days=1)
                t = range(t0, int(dt.datetime(e.year, e.month, e.day, tzinfo=TZ).timestamp()), 900)
                if all(x in ts for x in t):
                    j = {"ts": np.array(t), "da": np.array([ts[x] for x in t])}
                    for s in SERIES:
                        if s != "da" and brut[s] and all(x in brut[s] for x in t):
                            j[s] = np.array([brut[s][x] for x in t])
                    jours[d] = j
                d = e
        from .prevision import marcher
        _cache[zone] = (jours, marcher(jours))
        return _cache[zone]


def _vers(x, T):
    return x if len(x) == T else x[np.minimum((np.arange(T) * len(x) / T).astype(int), len(x) - 1)]


def profil_pv(d, heures, rng):
    """Production PV pour 1 MWc : géométrie solaire à 46° N et nébulosité tirée au sort (modélisé)."""
    n = d.timetuple().tm_yday
    decl, lat = np.radians(23.45 * np.sin(2 * np.pi * (284 + n) / 365)), np.radians(46)
    ang = np.radians(15 * (heures - 13))
    el = np.sin(lat) * np.sin(decl) + np.cos(lat) * np.cos(decl) * np.cos(ang)
    return np.clip(el, 0, None) ** 1.15 * 0.88 * rng.beta(4, 2)


def _plan(jours, d, base, blocs, da):
    """Ce qu'un opérateur peut attendre la veille : moyenne par bloc des 7 derniers jours connus, sinon le modèle."""
    from .prevision import _96
    T, q = len(da), np.minimum(np.arange(96) // 16, 5)
    passe = [jours[x] for k in range(1, 8) if (x := d - dt.timedelta(days=k)) in jours]
    par_bloc = lambda x: np.bincount(q, weights=x, minlength=6) / 16
    p = {"da": da, "id": da}
    for k in ("fcr", "up", "dn"):
        v = [par_bloc(_96(j[k])) for j in passe if k in j]
        p[k] = np.mean(v, 0)[blocs] if v else base[k]
    for k, sens in (("up", 1), ("dn", -1)):
        v = [(_96(_utile(j["tau_" + k], j["act_" + k], j["da"], sens)), _96(j["act_" + k] - j["da"])) for j in passe
             if "tau_" + k in j and "act_" + k in j]
        if v:
            t = np.mean([par_bloc(x) for x, _ in v], 0)
            poids = sum(x.sum() for x, _ in v)
            prime = sum((x * e).sum() for x, e in v) / poids if poids > 0 else 0.0
            p["tau_" + k], p["act_" + k] = t[blocs], da + prime
        else:
            p["tau_" + k], p["act_" + k] = base["tau_" + k], da + base["act_" + k] - base["da"]
    return p


def _utile(tau, prix, da, sens):
    """Une offre d'énergie calée sur le prix day-ahead n'est activée que si le prix d'activation la rémunère."""
    return np.where(sens * (prix - da) >= 0, tau, 0.0)


def _plafonds(j, blocs, zone):
    """Part de sa puissance qu'une batterie peut vendre dans chaque réserve, par bloc. En France, RTE n'achète pas plus en moyenne.
    Ailleurs, une réserve sans prix réel importé ne rapporte rien."""
    if zone != "FR":
        return {k: np.full(max(blocs) + 1, float(k in j)) for k in VOLUMES}
    if "parc" not in j:
        return None
    n = np.bincount(blocs)
    return {k: np.bincount(blocs, weights=j.get(q, np.full(len(blocs), ACHATS_MW[k])) / j["parc"]) / n for k, q in VOLUMES.items()}


def preparer(zone, dates, h, pv_mwc=0.0):
    """Assemble les entrées du moteur. `modeles` liste les séries non observées."""
    jours, prev = _charger(zone)
    out = []
    for d in dates:
        j, v = jours[d], jours.get(d - dt.timedelta(days=1))
        if v is None or d not in prev:
            continue
        T, da = len(j["da"]), j["da"]
        heures = np.array([dt.datetime.fromtimestamp(int(t), TZ).hour for t in j["ts"]])
        blocs = heures // 4
        graine = zlib.crc32(f"{zone}{d}".encode())
        rng = np.random.default_rng(graine)
        ar = np.zeros(T); e = rng.normal(0, 1, T)
        for t in range(1, T):
            ar[t] = 0.9 * ar[t - 1] + 0.436 * e[t]
        res = lambda base, forme: (base * np.asarray(forme) * rng.lognormal(-0.045, 0.3, 6))[blocs]
        mod = {"id": da + h["volatilite_id"] * max(da.std(), 5) * ar,
               "fcr": res(h["fcr_eur_mw_h"], [1.15, 1, .95, .9, 1, 1]),
               "up": res(h["afrr_hausse_eur_mw_h"], [.7, 1.1, .9, .85, 1.5, .95]),
               "dn": res(h["afrr_baisse_eur_mw_h"], [1.3, .9, 1.1, 1.3, .6, .8]),
               "act_up": da + h["prime_activation"], "act_dn": da - h["prime_activation"],
               "tau_up": np.full(T, h["taux_activation"]), "tau_dn": np.full(T, h["taux_activation"])}
        pv = pv_mwc * profil_pv(d, heures + np.arange(T) % 4 / 4, rng)
        reel = {"da": da, **{k: j.get(k, x) for k, x in mod.items()}}
        for k, sens in (("up", 1), ("dn", -1)):
            if "tau_" + k in j and "act_" + k in j:
                reel["tau_" + k] = _utile(j["tau_" + k], j["act_" + k], da, sens)
            else:
                reel["tau_" + k], reel["act_" + k] = mod["tau_" + k], mod["act_" + k]
        plan = _plan(jours, d, {**mod, "da": da}, blocs, _vers(prev[d], T))
        hier = dict(_plan(jours, d, {**mod, "da": da}, blocs, _vers(v["da"], T)),
                    **{k: _vers(v[k], T) for k in ("fcr", "up", "dn") if k in v})
        ecart, vue = reel["id"] - da, h["clairvoyance_id"]
        out.append(dict(date=d, ts=j["ts"], blocs=[int(b) for b in blocs], graine=graine, pv=pv, reel=reel, prevu=plan, veille=hier, plafonds=_plafonds(j, blocs, zone),
                        id_vu=da + vue * ecart + (1 - vue) * ecart.std() * rng.normal(0, 1, T),
                        modeles=[k for k in ("id", "fcr", "up", "dn") if k not in j]
                        + [k for k, t in (("act_up", "tau_up"), ("act_dn", "tau_dn")) if k not in j or t not in j]))
    return out


def dates(zone, debut=None, fin=None):
    """Jours simulables : prix complets, veille connue et prévision disponible."""
    jours, prev = _charger(zone)
    return [d for d in sorted(prev) if d in jours and d - dt.timedelta(days=1) in jours
            and (debut is None or d >= debut) and (fin is None or d <= fin)]
