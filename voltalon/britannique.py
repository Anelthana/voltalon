"""Grande-Bretagne : revenu simulé d'une batterie, comparé à de vraies batteries dans validation/.

Deux modes, en £ :
- projet : batterie sans historique. Réserves limitées à la part obtenue par les batteries de même type les 7 jours précédents ;
  achat-revente multiplié par un taux de capture ; prime d'équilibrage par MWh utile, proportionnelle à l'agitation des prix.
- existante : batterie connue. Ses propres réserves des 7 jours précédents, payées aux prix du jour ; énergie à l'échelle de ses résultats passés.

Les coefficients et la liste des batteries (britannique.json) viennent de validation/grande_bretagne.py.
"""
from __future__ import annotations
import datetime as dt, json, threading, time
from pathlib import Path
from zoneinfo import ZoneInfo
import numpy as np
import requests
from . import marche
from .modeles import Actif, Hypotheses
from .prevision import marcher

ELEXON = "https://data.elexon.co.uk/bmrs/api/v1"
NESO, ENCHERES = "https://api.neso.energy/api/3/action/datastore_search_sql", "a63ab354-7e68-44c2-ad96-c6f920c30e85"
LONDRES, UTC, UN = ZoneInfo("Europe/London"), dt.timezone.utc, dt.timedelta(1)
FREQUENCE = ("DC", "DM", "DR")                       # réserves de fréquence, blocs de 4 h ; les autres, demi-heures
PRODUITS = ["DCL", "DCH", "DML", "DMH", "DRL", "DRH", "PQR", "NQR", "PSR", "NSR", "PBR", "NBR"]
HEURES_DC = .25                                      # 15 minutes d'énergie derrière chaque MW de Dynamic Containment
DUREE_LONGUE = 1.4                                   # heures utiles : au-delà, une batterie se comporte comme une « 2 heures »
FENETRE = 7                                          # jours passés regardés pour les réserves
REACTION, REACTION_MAX = .15, 3                      # les offres augmentent un peu quand les prix montent
N0, RETARD, JOURS_MIN = 10, 7, 8                     # prudence sur l'échelle d'une batterie ; délai et minimum de jours pour l'apprendre
_utile = lambda a: (a["soc_max"] - a["soc_min"]) * a["rendement"] ** .5
_instant = lambda t: dt.datetime.fromisoformat(t.replace("Z", "+00:00"))
_utc = lambda t: dt.datetime.fromisoformat(t).replace(tzinfo=UTC)
_verrou = threading.Lock()


def reglages():
    return json.loads((Path(__file__).parent / "britannique.json").read_text("utf-8"))


# --- modèle : fonctions sans accès réseau, utilisées aussi par la validation ----------------------------------------

def longue(utile_h):
    return int(utile_h >= DUREE_LONGUE)


def prix_par_jour(brut, jours):
    """Prix de marché par demi-heure de la journée de Londres ; un trou prend la moyenne du jour."""
    ix, P = {d: i for i, d in enumerate(jours)}, np.full((len(jours), 48), np.nan)
    for t, x in brut:
        l = _instant(t).astimezone(LONDRES)
        if l.date() in ix:
            P[ix[l.date()], l.hour * 2 + l.minute // 30] = x
    return np.where(np.isnan(P), np.nanmean(P, 1, keepdims=True), P)


def entrees(brut, prix_reserves, cibles, debut, fin):
    """Entrées du moteur, par jour EFA (23 h à 23 h, six blocs de 4 h comme les réserves britanniques).

    FCR = Dynamic Moderation (30 min d'énergie, comme la FCR) ; aFRR = Dynamic Containment (15 min), sans activation."""
    p, r = {int(_instant(t).timestamp()): x for t, x in brut}, {}
    for x in prix_reserves:
        if x["p"][:2] in FREQUENCE:
            r.setdefault(int(_utc(x["a"]).timestamp()), {})[x["p"]] = float(x["c"])
    J, d, blocs = {}, debut + UN, np.arange(96) // 16
    while d <= fin:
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
    for d in cibles:
        passe = [J[x]["r"] for k in range(1, 8) if "r" in J.get(x := d - k * UN, {})]
        if "r" in J.get(d, {}) and d in prev and passe and d - UN in J:
            moy = {k: np.mean([x[k] for x in passe], 0) for k in passe[0]}
            out.append(dict(date=d, blocs=blocs.tolist(), graine=0, pv=z, reel=serie(J[d]["da"], J[d]["r"]), prevu=serie(prev[d], moy),
                            veille=serie(J[d - UN]["da"], moy), id_vu=prev[d]))
    return out


def parts(volumes, jours, mw):
    """Part de la puissance placée en Dynamic Moderation et en Dynamic Containment, moyenne des jours précédents.

    volumes : [(produit, MW, début UTC)] ; mw : puissance totale des batteries comptées."""
    V, out = {}, {}
    for p, q, a in volumes:
        if p[:2] in ("DM", "DC"):
            d = (_utc(a) + dt.timedelta(hours=2)).astimezone(LONDRES).date()
            V.setdefault(d, dict(DM=0.0, DC=0.0))[p[:2]] += q * 4 / 24 / 2      # moyenne sur le jour et sur les deux sens
    for d in jours:
        passe = [V[x] for k in range(1, FENETRE + 1) if (x := d - k * UN) in V]
        out[d] = tuple(min(1.0, float(np.mean([v[k] for v in passe])) / mw) if passe else 0.0 for k in ("DM", "DC"))
    return out


def taches(actif, J, P):
    """Une tâche du moteur par jour, avec les parts de réserve de ce jour."""
    h = dict(Hypotheses().model_dump(), heures_afrr=HEURES_DC, seuil_offre=.5)
    return [(actif, dict(h, part_max_fcr=P[j["date"]][0], part_max_afrr=P[j["date"]][1]), [j], "central", None) for j in J]


def separer(sortie, mw):
    """Sortie du moteur [jour, produit] -> (réserves, achat-revente), en £ par MW."""
    res = sortie[:, 2:4].sum(1)
    return res / mw, (sortie.sum(1) - res) / mw


def grille(rangees, debut, n, clef):
    """[produit, jour, demi-heure] à partir de lignes (produit, valeur, début UTC). clef : "somme" (MW) ou "prix"."""
    G = np.zeros((len(PRODUITS), n, 48))
    for p, x, a in rangees:
        if p not in PRODUITS:
            continue
        k = PRODUITS.index(p)
        for i in range(8 if p[:2] in FREQUENCE else 1):
            l = (_utc(a) + i * dt.timedelta(minutes=30)).astimezone(LONDRES)
            d, s = (l.date() - debut).days, l.hour * 2 + l.minute // 30
            if 0 <= d < n:
                G[k, d, s] = x if clef == "prix" else G[k, d, s] + x
    return G


def habitudes(V, C, k, mw):
    """Réserves d'une batterie le jour k, en £ par MW : sa puissance moyenne des jours précédents, aux prix du jour."""
    a = max(0, k - FENETRE)
    v, moyen = V[:, a:k].mean(1), np.maximum(C[:, a:k].mean((1, 2)), .5)[:, None]
    f = np.minimum(np.clip(np.maximum(C[:, k], 0) / moyen, 1, None) ** REACTION, REACTION_MAX)
    return float((np.minimum(v * f, mw) * C[:, k]).sum() / 2 / mw)


def caler(X, E, mw):
    """Énergie des batteries existantes. X : [trait, batterie, jour], E : revenu réel hors réserves [batterie, jour], £ par MW.

    Rend les coefficients communs et l'échelle de chaque batterie, ramenée vers 1 quand il y a peu de jours."""
    from scipy.optimize import nnls
    m = np.einsum("i,fij->fj", mw, X) / mw.sum()
    b = nnls(m.T, mw @ E / mw.sum())[0]
    n = E.shape[1]
    return b, 1 + (E.sum(1) / np.maximum(np.tensordot(b, X, 1).sum(1), 1e-9) - 1) * n / (n + N0)


# --- données publiques, gardées dans data/britannique ----------------------------------------------------------------

def _get(url, params):
    for k in range(4):
        try:
            r = requests.get(url, params=params, timeout=90)
            if r.status_code == 200:
                return r.json()
        except requests.RequestException:
            pass
        time.sleep(3 * 2 ** k)
    raise ValueError("Les données britanniques sont injoignables. Réessaie dans quelques minutes.")


def _garde(nom, fini, f):
    """Une période terminée n'est téléchargée qu'une fois ; une période en cours, toutes les 3 heures."""
    p = marche.BASE / "britannique" / f"{nom}.json"
    if p.exists() and (fini or time.time() - p.stat().st_mtime < 10800):
        return json.loads(p.read_text("utf-8"))
    x = f()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.with_suffix(".tmp").write_text(json.dumps(x), "utf-8")
    p.with_suffix(".tmp").replace(p)
    return x


def _sql(q):
    r = _get(NESO, {"sql": q})["result"]["records"]
    time.sleep(1)                                    # NESO demande d'espacer les requêtes
    return r


def _semaines(debut, fin):
    a = debut - dt.timedelta(debut.weekday())
    while a <= fin:
        yield a, a + 6 * UN
        a += 7 * UN


def charger_prix(debut, fin):
    out, auj = [], dt.datetime.now(LONDRES).date()
    for a, b in _semaines(debut, fin):
        fini = b < auj - UN
        out += _garde(f"prix_{a}" + ("" if fini else "_en_cours"), fini, lambda: [(x["startTime"], x["price"]) for x in _get(
            f"{ELEXON}/balancing/pricing/market-index", [("from", f"{a}T00:00Z"), ("to", f"{b + UN}T00:00Z"), ("dataProviders", "APXMIDP")])["data"]
            if x["volume"] > 0])
    return out


def _encheres(nom, champs, condition, debut, fin):
    """Résultats d'enchères par semaine : une requête chacune, bien sous la limite de 32 000 lignes."""
    out, auj = [], dt.datetime.now(LONDRES).date()
    for a, b in _semaines(debut, fin):
        fini = b < auj - UN
        x, y = (dt.datetime.combine(d, dt.time()) - dt.timedelta(hours=2) for d in (a, b + UN))
        out += _garde(f"{nom}_{a}" + ("" if fini else "_en_cours"), fini, lambda: _sql(
            f"""SELECT {champs} from "{ENCHERES}" where {condition} "deliveryStart">='{x.isoformat()}' and "deliveryStart"<'{y.isoformat()}'"""
            + (' group by "auctionProduct","deliveryStart"' if "sum(" in champs else "")))
    return out


def charger_prix_reserves(debut, fin):
    return _encheres("reserves", 'distinct "auctionProduct" p,"clearingPrice" c,"deliveryStart" a',
                     f""""auctionProduct" in ({",".join(f"'{p}'" for p in PRODUITS)}) and""", debut, fin)


def charger_volumes(nom, unites, debut, fin):
    """MW retenus aux enchères pour un groupe de batteries, additionnés par produit et par début de livraison."""
    l = _encheres(f"volumes_{nom}", '"auctionProduct" p,"deliveryStart" a,sum("executedQuantity") q',
                  f""""auctionUnit" in ({",".join(f"'{u}'" for u in unites)}) and""", debut, fin)
    return [(x["p"], float(x["q"]), x["a"]) for x in l]


# --- étude ----------------------------------------------------------------------------------------------------------

def etude(batterie=None, duree=2.0, rendement=.85, n_jours=90):
    """Revenu simulé des n derniers jours. batterie : identifiant d'une batterie existante, ou rien pour un projet."""
    from . import etudes
    g = reglages()
    fiche = next((b for b in g["batteries"] if b["id"] == batterie), None)
    if batterie and not fiche:
        raise ValueError("Batterie inconnue")
    a = Actif(rendement=rendement if not fiche else .85, tarif_soutirage=0, cout_usage=8).model_dump()   # réglages du modèle figé
    utile = fiche["utile_h"] if fiche else duree * _utile(a)
    a = dict(a, energie_mwh=a["puissance_mw"] * utile / _utile(a))
    c, mw = longue(utile), a["puissance_mw"]
    groupe = [b for b in g["batteries"] if longue(b["utile_h"]) == c]
    fin = dt.datetime.now(LONDRES).date() - UN
    cibles = [fin - k * UN for k in range(n_jours - 1, -1, -1)]
    debut, tot = cibles[0] - 77 * UN, cibles[0] - (FENETRE + 1) * UN      # 77 jours : de quoi entraîner la prévision
    with _verrou:                                    # un seul téléchargement à la fois
        brut = charger_prix(debut, fin)
        pr = charger_prix_reserves(tot, fin)
        vol = charger_volumes("longues" if c else "courtes", [u for b in groupe for u in b["unites"]], tot, fin)
        propre = charger_volumes(fiche["id"], fiche["unites"], tot, fin) if fiche else None
    J = entrees(brut, pr, cibles, debut, fin)
    if not J:
        raise ValueError("Pas encore assez de données britanniques pour cette période.")
    jours = [j["date"] for j in J]
    R = etudes.executer(taches(a, J, parts(vol, jours, sum(b["mw"] for b in groupe))))
    res, arb = separer(np.concatenate([x[0] for x in R]).sum(2), mw)
    agit = prix_par_jour(brut, jours).std(1)
    if fiche:
        n = (fin - tot).days + 1
        V, C = grille(propre, tot, n, "somme"), grille([(x["p"], float(x["c"]), x["a"]) for x in pr], tot, n, "prix")
        res = np.array([habitudes(V, C, (d - tot).days, fiche["mw"]) for d in jours])
        ene = (g["existante"]["arbitrage"] * arb + g["existante"]["agitation"] * utile * agit) * fiche["echelle"]
    else:
        ene = g["projet"]["capture"] * arb + g["projet"]["prime"] * utile * agit
    mois = sorted({f"{d:%Y-%m}" for d in jours})
    m = np.array([f"{d:%Y-%m}" for d in jours])
    an = lambda x, q=slice(None): float(x[q].mean() * 365)
    return dict(mode="existante" if fiche else "projet", debut=str(jours[0]), fin=str(jours[-1]), jours=len(jours), utile_h=float(utile),
                longue=bool(c), nom=fiche["nom"] if fiche else None, mw=fiche["mw"] if fiche else None,
                total=an(res + ene), reserves=an(res), energie=an(ene),
                mois=[dict(mois=k, jours=int((m == k).sum()), reserves=an(res, m == k), energie=an(ene, m == k)) for k in mois],
                quotidien=[dict(date=str(d), reserves=float(r), energie=float(e)) for d, r, e in zip(jours, res, ene)],
                precision=g["precision"]["existante" if fiche else "projet"])
