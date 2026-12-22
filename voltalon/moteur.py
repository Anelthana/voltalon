"""Dispatch d'une batterie par programmation linéaire, un jour de marché à la fois.

Deux étapes, comme un opérateur :
1. la veille, positions day-ahead et réserves choisies sur un plan (prix et activations prévus) ;
2. le jour même, positions figées, activations aFRR réelles subies, réajustement en intraday par pas de 4 h,
   sans connaître la suite de la journée.
Le tout est réglé aux prix réels.

- plafond  : un seul problème avec prix et activations réels. Borne supérieure par construction.
- central  : plan sur prévisions qui n'utilisent que le passé ; intraday vu imparfaitement.
- prudent  : plan sur les prix de la veille, sans intraday.

Des écarts (déséquilibre, activation non livrée, réservoir insuffisant, fin de journée hors mi-charge) restent possibles, à un prix dissuasif.
"""
from __future__ import annotations
from functools import lru_cache
import numpy as np
import scipy.sparse as sp
from scipy.optimize import linprog
from .marche import PART_BATTERIES

DT = 0.25
H_FCR, H_AFRR = 0.5, 1.0        # heures d'énergie à garder derrière chaque MW réservé
MARGE_ECART = 60.0              # €/MWh perdus sur un déséquilibre
PENALITE_RESERVOIR = 50.0       # € par MWh manquant et par heure
PROD = ["DA", "ID", "FCR", "aFRR capacité", "aFRR énergie", "PV", "Coûts"]
# charge, décharge, PV, SoC, position DA, vente ID, achat ID, écart +, écart -, aFRR non livrée (hausse, baisse), réservoir manquant,
# énergie rachetée ou cédée pour finir la journée à mi-charge
VARS = ["c", "d", "v", "s", "g", "h", "a", "es", "eb", "wu", "wn", "r", "fp", "fm"]
NV = len(VARS)


class ErreurDispatch(RuntimeError):
    pass


@lru_cache(maxsize=64)
def _fixes(blocs: tuple, eta: float, h_afrr: float = H_AFRR):
    """Contraintes, et place des coefficients qui dépendent des activations."""
    T, B = len(blocs), max(blocs) + 1
    I = sp.identity(T, format="csr")
    M = sp.csr_matrix((np.ones(T), (np.arange(T), blocs)), shape=(T, B))
    def lignes(n=T, **k):
        res = [k.get(v, sp.csr_matrix((n, T))) for v in VARS] + [k.get(z, sp.csr_matrix((n, B))) for z in ("F", "U", "N")]
        return sp.hstack(res, format="csr")
    bilan = lignes(c=-I, d=I, v=I, g=-I, h=-I, a=I, es=-I, eb=I)
    deb = [t for t in range(1, T) if blocs[t] != blocs[t - 1]]     # le SoC en début de bloc couvre aussi le nouveau bloc
    k = len(deb)
    S = sp.csr_matrix((np.ones(k), (range(k), [t - 1 for t in deb])), shape=(k, T))
    Rk = sp.csr_matrix((np.ones(k), (range(k), deb)), shape=(k, T))
    N = sp.csr_matrix((np.ones(k), (range(k), [blocs[t] for t in deb])), shape=(k, B))
    Aub = sp.vstack([
        lignes(c=-I, d=I, F=M, U=M), lignes(c=I, d=-I, F=M, N=M),                       # onduleur
        lignes(c=-I, d=I, v=I, F=M, U=M), lignes(c=I, d=-I, v=-I, F=M, N=M),            # raccordement
        lignes(s=-I, r=-I, F=H_FCR / eta * M, U=h_afrr / eta * M), lignes(s=I, r=-I, F=H_FCR * eta * M, N=h_afrr * eta * M),
        lignes(k, s=-S, r=-Rk, F=H_FCR / eta * N, U=h_afrr / eta * N),
        lignes(k, s=S, r=-Rk, F=H_FCR * eta * N, N=h_afrr * eta * N)], format="csr")
    # Matrices complètes, avec des taux d'activation égaux à 1 : seules ces cases changent d'un jour à l'autre.
    D = sp.diags([np.ones(T), -np.ones(T - 1)], [0, -1], format="csr")
    soc = lignes(c=-eta * DT * I, d=DT / eta * I, s=D, wu=-DT / eta * I, wn=eta * DT * I, fp=-DT * I, fm=DT * I, U=DT / eta * M, N=-eta * DT * M)
    un1 = np.ones((1, T)) * DT / eta
    cyc = lignes(1, d=sp.csr_matrix(un1), wu=sp.csr_matrix(-un1), U=sp.csr_matrix(un1 @ M))
    eq = sp.vstack([soc, bilan], format="csc")
    ub = sp.vstack([Aub, lignes(wu=I, U=-M), lignes(wn=I, N=-M), cyc], format="csc")
    n0, bl = Aub.shape[0], np.asarray(blocs)
    def cases(m, ligne, col):
        """Rang, dans m.data, des coefficients (ligne[i], col[i])."""
        rang = {(r, c): i for i, (r, c) in enumerate(zip(m.indices.tolist(), np.repeat(np.arange(m.shape[1]), np.diff(m.indptr)).tolist()))}
        return np.array([rang[x] for x in zip(ligne.tolist(), col.tolist())])
    t, U, N = np.arange(T), NV * T + B + bl, NV * T + 2 * B + bl
    pos = dict(eu=cases(eq, t, U), en=cases(eq, t, N), uu=cases(ub, n0 + t, U), un=cases(ub, n0 + T + t, N),
               cy=cases(ub, np.full(B, n0 + 2 * T), NV * T + B + np.arange(B)))
    return eq, ub, pos, T, B, k


def _resoudre(a, h, blocs, prix, pv, part_id, ecarts, fige=None, passe=None):
    """fige : positions prises la veille. passe : (n, solution) dont les n premiers quarts d'heure sont déjà joués."""
    eta = a["rendement"] ** 0.5
    eq, ub, pos, T, B, k = _fixes(tuple(blocs), eta, h.get("heures_afrr", H_AFRR))
    au, an = prix["tau_up"], prix["tau_dn"]
    Aeq, A = eq.copy(), ub.copy()
    Aeq.data[pos["eu"]], Aeq.data[pos["en"]] = DT / eta * au, -eta * DT * an
    A.data[pos["uu"]], A.data[pos["un"]] = -au, -an
    A.data[pos["cy"]] = np.bincount(blocs, weights=au, minlength=B) * DT / eta
    P, E = a["puissance_mw"], a["energie_mwh"]
    X = a.get("export_mw") or P
    Y = P if a.get("import_mw") is None else a["import_mw"]
    lo, hi, s0 = E * a["soc_min"], E * a["soc_max"], E * (a["soc_min"] + a["soc_max"]) / 2
    beq = np.zeros(2 * T); beq[0] = s0
    un, z = np.ones(T), np.zeros(T)
    bub = np.r_[P * un, P * un, X * un, Y * un, -lo * un, hi * un, np.full(k, -lo), np.full(k, hi), z, z, a["cycles_max_jour"] * E]
    somme = lambda x: np.bincount(blocs, weights=x, minlength=B) * DT
    p = _prix_ecarts(prix)
    cout = np.r_[(a["frais_mwh"] + a["tarif_soutirage"]) * un, (a["frais_mwh"] + a["cout_usage"]) * un, z, z, -prix["da"],
                 a["frais_mwh"] - prix["id"], a["frais_mwh"] + prix["id"], -p["es"], p["eb"], p["wu"], -p["wn"],
                 PENALITE_RESERVOIR * un, p["eb"] / eta, -p["es"] * eta] * DT
    cout = np.r_[cout, -somme(prix["fcr"]), -somme(prix["up"]) - somme(au * (prix["act_up"] - a["cout_usage"])),
                 -somme(prix["dn"]) + somme(an * prix["act_dn"])]
    m = a["marches"]
    lq = part_id * P if "ID" in m else 0.0
    lim = h.get("plafonds") or {}
    borne = lambda k, part, ouvert: P * np.minimum(part, lim.get(k, np.ones(B))) * h["acces_reserves"] if ouvert else np.zeros(B)
    f = borne("fcr", h["part_max_fcr"], "FCR" in m)
    u, n = (borne(k, h["part_max_afrr"], "aFRR" in m) for k in ("up", "dn"))
    inf = 10 * (P + X + Y) if ecarts else 0.0
    fin = np.r_[z[1:], inf]
    bas = np.r_[z, z, z, lo * un, -Y * un, np.zeros((NV - 5) * T), np.zeros(3 * B)]
    haut = np.r_[P * un, P * un, pv, hi * un, X * un, lq * un, lq * un, np.full(4 * T, inf), (E if ecarts else 0) * un, fin, fin,
                 f, u, n]
    bas[4 * T - 1] = haut[4 * T - 1] = s0          # retour au SoC initial en fin de journée
    if "DA" not in m:
        bas[4 * T:5 * T] = haut[4 * T:5 * T] = 0
    if fige is not None:
        if "g" in fige:
            bas[4 * T:5 * T] = haut[4 * T:5 * T] = fige["g"]
        bas[NV * T:] = haut[NV * T:] = np.r_[fige["f"], fige["u"], fige["n"]]
    if passe is not None:
        n, x0 = passe
        for i, v in enumerate(VARS):
            if v in ("c", "d", "v", "h", "a", "wu", "wn"):
                bas[i * T:i * T + n] = haut[i * T:i * T + n] = np.maximum(x0[v][:n], 0)
            elif v == "s":
                bas[i * T:i * T + n] -= 1e-5; haut[i * T:i * T + n] += 1e-5
    res = linprog(cout, A_ub=A, b_ub=bub + (1e-7 if passe is None else 1e-5), A_eq=Aeq, b_eq=beq,
                  bounds=np.c_[bas, haut], method="highs")
    if res.status != 0:
        raise ErreurDispatch(f"Dispatch sans solution : {res.message}")
    x = res.x
    return dict(zip(VARS, x[:NV * T].reshape(NV, T)), f=x[NV * T:NV * T + B], u=x[NV * T + B:NV * T + 2 * B], n=x[NV * T + 2 * B:])


def _prix_ecarts(p):
    """Un surplus se vend sous le marché, un manque s'achète au-dessus ; idem pour une activation non livrée."""
    bas, haut = np.minimum(p["da"], p["id"]), np.maximum(p["da"], p["id"])
    return dict(es=bas - MARGE_ECART, eb=haut + MARGE_ECART,
                wu=np.maximum(haut, p["act_up"]) + MARGE_ECART, wn=np.minimum(bas, p["act_dn"]) - MARGE_ECART)


def _regler(a, blocs, prix, x):
    """Valorise un programme aux prix réels. Le coût d'usure guide l'optimiseur mais n'est pas un flux d'argent."""
    b, p = np.asarray(blocs), _prix_ecarts(prix)
    f, u, n = x["f"][b], x["u"][b], x["n"][b]
    return np.array([
        (x["g"] - x["v"]) * prix["da"],
        (x["h"] - x["a"]) * prix["id"],
        f * prix["fcr"],
        u * prix["up"] + n * prix["dn"],
        prix["tau_up"] * u * prix["act_up"] - prix["tau_dn"] * n * prix["act_dn"],
        x["v"] * prix["da"],
        -(a["frais_mwh"] * (x["c"] + x["d"] + x["h"] + x["a"]) + a["tarif_soutirage"] * x["c"])
        + x["es"] * p["es"] - x["eb"] * p["eb"] - x["wu"] * p["wu"] + x["wn"] * p["wn"] - x["r"] * PENALITE_RESERVOIR
        - x["fp"] * p["eb"] / a["rendement"] ** 0.5 + x["fm"] * p["es"] * a["rendement"] ** 0.5]) * DT


def _encheres(a, h, jour, plan, attendu):
    """Une offre de réserve n'est retenue que si le marché paie au moins le prix demandé. Les résultats tombent avant
    l'enchère day-ahead : la puissance refusée est alors re-planifiée sur l'énergie, toujours sur des prix prévus."""
    b, B = np.asarray(jour["blocs"]), len(plan["f"])
    moy = lambda x: np.bincount(b, weights=x, minlength=B) / np.maximum(np.bincount(b, minlength=B), 1)
    gagne = {v: moy(jour["reel"][k]) >= h["seuil_offre"] * moy(attendu[k]) - 1e-9 for v, k in (("f", "fcr"), ("u", "up"), ("n", "dn"))}
    if all((ok | (plan[v] < 1e-6)).all() for v, ok in gagne.items()):
        return plan
    return _resoudre(a, h, jour["blocs"], attendu, jour["pv"], 0.0, False, fige={v: plan[v] * ok for v, ok in gagne.items()})


def _glissant(a, h, jour, plan, attendu, part_id, pas=16):
    """Rejoue la journée par pas : prix intraday et activations connus pour le pas en cours, prévus au-delà.

    Pas de 4 h : à 1 h le revenu baisse encore de 1,5 % pour quatre fois plus de calcul (51 jours de 2026)."""
    reel, prevu, T, x = jour["reel"], dict(attendu, id=jour["id_vu"]), len(jour["blocs"]), None
    for t in range(0, T, pas):
        su = {k: np.r_[reel[k][:t + pas], prevu[k][t + pas:]] for k in ("id", "tau_up", "tau_dn", "act_up", "act_dn")}
        x = _resoudre(a, h, jour["blocs"], dict(reel, **su), jour["pv"], part_id, True, fige=plan, passe=(t, x) if t else None)
    return x


def simuler_jour(a, h, jour, mode="central"):
    """jour : blocs, reel (prix et activations), prevu et veille (plans complets), id_vu, pv."""
    blocs, reel, pv = jour["blocs"], jour["reel"], jour["pv"]
    niveau, lim = h.get("limite_reserves", "aucune"), jour.get("plafonds")
    if lim and niveau != "aucune":
        h = dict(h, plafonds={k: v * (PART_BATTERIES[k] if niveau == "mesuree" else 1) for k, v in lim.items()})
    if mode == "plafond":
        x = _resoudre(a, h, blocs, reel, pv, h["liquidite_id"], True)
    else:
        attendu = jour["prevu" if mode == "central" else "veille"]
        plan = _resoudre(a, h, blocs, attendu, pv, 0.0, False)
        plan = _encheres(a, h, jour, plan, attendu)
        x = _glissant(a, h, jour, plan, attendu, h["liquidite_id"] if mode == "central" else 0.0)
    rev = _regler(a, blocs, reel, x) * a["disponibilite"]
    b = np.asarray(blocs)
    dech = (x["d"] + reel["tau_up"] * x["u"][b] - x["wu"]).sum() * DT * a["disponibilite"]
    return x, rev, dict(decharge_mwh=dech, cycles=dech / a["rendement"] ** 0.5 / a["energie_mwh"],
                        pv_mwh=x["v"].sum() * DT, ecrete_mwh=(pv - x["v"]).sum() * DT)


def scenario(jour, s):
    """Déforme un jour : amplitude des écarts, niveau des réserves, erreur de prévision."""
    r, rng = jour["reel"], np.random.default_rng([s["graine"], jour["graine"]])
    m, T = r["da"].mean(), len(r["da"])
    etire = lambda p: m + s["k_ecart"] * (p - m)
    bruit = np.repeat(rng.normal(0, s["bruit"], T // 4 + 1), 4)[:T]
    def deforme(p, b=0.0):
        da = etire(p["da"]) + b
        return dict(p, da=da, id=etire(p["id"]) + b, act_up=da + p["act_up"] - p["da"], act_dn=da + p["act_dn"] - p["da"],
                    **{k: p[k] * s["k_reserve"] for k in ("fcr", "up", "dn")})
    return dict(jour, reel=deforme(r), prevu=deforme(jour["prevu"], bruit), veille=deforme(jour["veille"]), id_vu=etire(jour["id_vu"]))


def lot(args):
    """Tâche d'un processus : une liste de jours -> revenus [jour, produit, bloc] et indicateurs."""
    a, h, jours, mode, s = args
    out, ind = np.zeros((len(jours), len(PROD), 6)), []
    for i, j in enumerate(jours):
        _, rev, k = simuler_jour(a, h, scenario(j, s) if s else j, mode)
        b = np.asarray(j["blocs"])
        for p in range(len(PROD)):
            out[i, p] = np.bincount(b, weights=rev[p], minlength=6)
        ind.append((k["decharge_mwh"], k["cycles"], k["pv_mwh"], k["ecrete_mwh"]))
    return out, np.array(ind).reshape(len(jours), 4)


def programmes(args):
    """Charge et décharge physiques (MW, activations aFRR comprises) du cas central, jour par jour."""
    a, h, jours = args
    out = []
    for j in jours:
        x, _, _ = simuler_jour(a, h, j)
        b, r = np.asarray(j["blocs"]), j["reel"]
        out.append(dict(date=j["date"], decharge=x["d"] + r["tau_up"] * x["u"][b] - x["wu"], charge=x["c"] + r["tau_dn"] * x["n"][b] - x["wn"]))
    return out
