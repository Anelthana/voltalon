"""Flux de trésorerie, indicateurs d'investissement et comparaison d'offres de tolling."""
from __future__ import annotations
import numpy as np
from scipy.optimize import brentq


# Trajectoires à long terme : années avant que les réserves atteignent leur plancher, plancher (part du niveau
# de départ), évolution annuelle des revenus d'énergie. Ce sont des hypothèses de Voltalon, pas des prévisions publiées.
SCENARIOS = {"rapide": dict(annees=3, plancher=.2, energie=-.02), "central": dict(annees=6, plancher=.25, energie=0.0),
             "lent": dict(annees=12, plancher=.4, energie=.01)}
CHAMPS = ("energie", "reserve", "pv", "couts", "cycles")


def trajectoire(f, n):
    """Pour chaque année : niveau des prix de réserve et facteur appliqué aux revenus d'énergie."""
    ans = np.arange(n)
    if f["scenario"] == "uniforme":
        e = (1 - f["erosion_revenus"]) ** ans
        return e * f["niveau_reserves"], e
    s = SCENARIOS[f["scenario"]]
    return f["niveau_reserves"] * (1 - (1 - s["plancher"]) * np.minimum(ans / s["annees"], 1)), (1 + s["energie"]) ** ans


def a_niveau(grille, k):
    """Revenus de l'actif quand les réserves valent k fois leur niveau actuel. La grille vient de dispatchs
    ré-optimisés : quand les réserves baissent, la batterie se reporte sur l'arbitrage."""
    x = [g["k"] for g in grille]
    return {c: float(np.interp(k, x, [g[c] for g in grille])) for c in CHAMPS}


def van(flux, taux):
    return float(sum(f / (1 + taux) ** i for i, f in enumerate(flux)))


def tri(flux):
    """None quand les flux ne changent pas de signe ou qu'aucun taux entre -90 % et 1000 % ne convient."""
    if not (min(flux) < 0 < max(flux)):
        return None
    f = lambda r: van(flux, r)
    return float(brentq(f, -0.9, 10)) if f(-0.9) * f(10) < 0 else None


def retour(flux):
    c = 0.0
    for i, f in enumerate(flux):
        if i and c < 0 <= c + f:
            return round(i - 1 + -c / f, 2)
        c += f
    return None


def annuite(capital, taux, n):
    return capital / n if taux == 0 else capital * taux / (1 - (1 + taux) ** -n)


def flux_actif(a, f, grille, k_revenu=1.0, k_reserve=1.0):
    """grille : revenus annuels (€) et cycles pour plusieurs niveaux de prix des réserves, triés par niveau k."""
    P, E, n = a["puissance_mw"], a["energie_mwh"], f["duree_ans"]
    capex = E * 1000 * f["capex_kwh"] + P * 1000 * f["capex_kw"] + a["pv_mwc"] * 1000 * f["capex_pv_kwc"]
    dette = capex * f["part_dette"]
    nd = min(f["duree_dette"], n)
    serv = annuite(dette, f["taux_dette"], nd) if dette else 0.0
    soh, reste, amort_aug, lignes = 1.0, dette, 0.0, []
    niv, ener = trajectoire(f, n)
    for y in range(1, n + 1):
        invest = 0.0
        if y == f["annee_augmentation"]:
            invest = (1 - soh) * E * 1000 * f["cout_augmentation_kwh"]
            soh, amort_aug = 1.0, invest / (n - y + 1)
        base, ero = a_niveau(grille, niv[y - 1] * k_reserve), ener[y - 1] * k_revenu * f["taux_realisation"]
        # L'énergie suit le SoH ; les réserves, vendues en puissance, n'en perdent que la moitié.
        energie = (base["energie"] + base["couts"]) * soh * ero
        reserve = base["reserve"] * (1 + soh) / 2 * k_revenu * f["taux_realisation"]
        pv = base["pv"] * 0.995 ** (y - 1) * ero
        brut = energie + reserve + pv
        com = max(brut, 0) * f["commission_optimiseur"]
        opex = P * 1000 * f["opex_kw_an"] * (1 + f["inflation_opex"]) ** (y - 1)
        ebitda = brut - com - opex
        inter = reste * f["taux_dette"] if y <= nd else 0.0
        remb = serv - inter if y <= nd else 0.0
        amo = capex / n + (amort_aug if y >= f["annee_augmentation"] > 0 else 0)
        imp_p = max(ebitda - amo, 0) * f["impot"]
        imp_e = max(ebitda - amo - inter, 0) * f["impot"]
        lignes.append(dict(annee=y, soh=soh, niveau_reserves=float(niv[y - 1] * k_reserve), energie=energie, reserve=reserve, pv=pv, commission=-com, opex=-opex,
                           ebitda=ebitda, investissement=-invest, impot=-imp_p, flux_projet=ebitda - imp_p - invest,
                           service_dette=-(serv if y <= nd else 0), flux_fonds_propres=ebitda - imp_e - invest - (serv if y <= nd else 0),
                           dscr=(ebitda - imp_e) / serv if (y <= nd and serv) else None))
        reste -= remb
        soh = max(soh - f["degradation_calendaire"] - f["degradation_1000_cycles"] * base["cycles"] * soh / 1000, 0.3)
    projet = [-capex] + [l["flux_projet"] for l in lignes]
    fp = [-(capex - dette)] + [l["flux_fonds_propres"] for l in lignes]
    ds = [l["dscr"] for l in lignes if l["dscr"] is not None]
    return dict(capex=capex, van=van(projet, f["taux_actualisation"]), tri=tri(projet), tri_fonds_propres=tri(fp),
                retour=retour(projet), dscr_min=min(ds) if ds else None, flux=lignes, projet=projet)


def sensibilites(a, f, base):
    autres = {"rapide": "lent", "central": "lent", "lent": "central", "uniforme": "lent"}
    ref = flux_actif(a, f, base)["van"]
    cas = [("Revenus ±20 %", dict(k=.8), dict(k=1.2)),
           ("Prix des réserves ±50 %", dict(r=.5), dict(r=1.5)),
           ("CAPEX ±20 %", dict(capex=1.2), dict(capex=.8)),
           ("Taux d'actualisation ±2 pts", dict(taux_actualisation=f["taux_actualisation"] + .02),
            dict(taux_actualisation=max(f["taux_actualisation"] - .02, 0))),
           ("Saturation : rapide ou lente", dict(scenario="rapide"), dict(scenario=autres[f["scenario"]])),
           ("OPEX ±20 %", dict(opex_kw_an=f["opex_kw_an"] * 1.2), dict(opex_kw_an=f["opex_kw_an"] * .8)),
           ("Dégradation ±30 %", dict(deg=1.3), dict(deg=.7))]
    def v(d):
        d = dict(d); g = dict(f); k = d.pop("k", 1.0); c = d.pop("capex", 1.0); z = d.pop("deg", 1.0); r = d.pop("r", 1.0)
        for q in ("capex_kwh", "capex_kw", "capex_pv_kwc"): g[q] *= c
        for q in ("degradation_calendaire", "degradation_1000_cycles"): g[q] *= z
        g.update(d)
        return flux_actif(a, g, base, k, r)["van"] - ref
    r = [dict(facteur=n, bas=v(b), haut=v(h)) for n, b, h in cas]
    return sorted(r, key=lambda x: -max(abs(x["bas"]), abs(x["haut"])))


def tolling(offres, marchand, taux, profil, horizon, disponibilite, commission):
    """Ramène chaque offre au même horizon : contrat, puis vente au marché jusqu'au terme.

    marchand : tirages du revenu marchand an 1, €/MW/an, coûts et disponibilité déduits.
    profil : évolution annuelle du revenu marchand, 1 en an 1.
    """
    m = np.asarray(marchand, float)
    ans = np.arange(horizon)
    marche = m[:, None] * np.asarray(profil, float)[:horizon]
    act = (1 + taux) ** -(ans + 1.0)
    annu = act.sum()
    def bilan(nom, typ, R, duree):
        eq = R @ act / annu
        return dict(nom=nom, type=typ, duree_ans=duree, p10=float(np.quantile(eq, .1)), p50=float(np.quantile(eq, .5)),
                    p90=float(np.quantile(eq, .9)), van_p50=float(np.quantile(R @ act, .5)),
                    annuel=[float(x) for x in np.quantile(R, .5, axis=0)],
                    part_garantie=0.0)
    res = [bilan("Vente au marché", "marché", marche * (1 - commission), 0)]
    for o in offres:
        manque = max(o["dispo_garantie"] - disponibilite, 0) * 100
        fixe = o["fixe_eur_mw_an"] * (1 + o["indexation"]) ** ans * max(1 - manque * o["penalite"] / 100, 0)
        if o["type"] == "fixe":
            c, gar = np.broadcast_to(fixe, marche.shape), fixe
        elif o["type"] == "plancher":
            c, gar = fixe + o["part_proprietaire"] * np.maximum(marche - fixe, 0), fixe
        else:
            c, gar = o["part_proprietaire"] * marche, 0 * fixe
        dans = ans < o["duree_ans"]
        R = np.where(dans, c, marche * (1 - commission))
        b = bilan(o["nom"], o["type"], R, o["duree_ans"])
        b["part_garantie"] = float((gar * dans) @ act / max(np.quantile(R @ act, .5), 1e-9))
        res.append(b)
    ref = res[0]["p50"]
    for b in res:
        b["ecart_marche"] = b["p50"] - ref
    return sorted(res, key=lambda b: -b["p50"])
