"""Quelle part de l'aFRR française les batteries livrent-elles ? Personne ne la publie ; ce script l'estime.

Quand RTE active l'aFRR, les batteries qui la fournissent changent de puissance au même moment. On relie donc, au quart d'heure,
la puissance nette de toutes les batteries (éCO2mix) aux volumes activés (RTE), en variations, en retirant le profil habituel de
la journée et l'effet du prix. éCO2mix donne une valeur instantanée et RTE une moyenne : la réponse s'étale sur deux quarts d'heure,
on additionne les deux.

éCO2mix ne voit presque que les batteries raccordées au réseau de transport : la réponse est donc rapportée à leur puissance, puis
comparée au plafond moyen (achats de RTE / puissance de tout le parc). Le script mesure aussi les cycles réels, qui règlent `cout_usage`.

Relancer : python validation/france.py   (environ une minute ; complète les données françaises du logiciel)
"""
import json, sys
from pathlib import Path
import numpy as np
import requests
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from voltalon import etudes, marche
from voltalon.modeles import Actif, Hypotheses

RETARDS = (-1, 0, 1, 2)      # -1 est un témoin : une batterie ne réagit pas à une activation future


REGIONS = "https://odre.opendatasoft.com/api/explore/v2.1/catalog/datasets/eco2mix-regional-tr/exports/json"


def visible(debut):
    """Batteries du réseau de transport, dans les régions où éCO2mix montre une décharge : MW, MWh, et détail par région."""
    lire = lambda u, **q: (lambda r: (r.raise_for_status(), r.json())[1])(requests.get(u, params=q, timeout=100))
    flux = lire(REGIONS, select="code_insee_region,destockage_batterie",
                where=f"date_heure >= '{debut}T00:00:00Z' and destockage_batterie is not null")
    F = {}
    for x in flux:
        F[x["code_insee_region"]] = max(F.get(x["code_insee_region"], 0.0), abs(float(x["destockage_batterie"])))
    reg = lire(marche.API_REGISTRE, select="coderegion,region,gestionnaire,puismaxinstallee,energiestockable", where="codetechnologie='BATTE' and regime='En service'")
    out = {}
    for x in reg:
        e = out.setdefault(x["region"], dict(transport_mw=0.0, transport_mwh=0.0, distribution_mw=0.0, eco2mix_max_mw=F.get(x["coderegion"], 0.0)))
        mw = float(x["puismaxinstallee"] or 0) / 1000
        if x["gestionnaire"] == "RTE":
            e["transport_mw"] += mw; e["transport_mwh"] += float(x["energiestockable"] or 0) / 1000 if mw else 0
        else:
            e["distribution_mw"] += mw
    vus = [e for e in out.values() if e["eco2mix_max_mw"] > 0]
    return sum(e["transport_mw"] for e in vus), sum(e["transport_mwh"] for e in vus), {k: {a: round(b, 1) for a, b in e.items()} for k, e in sorted(out.items())}


def donnees():
    jours, _ = marche._charger("FR")
    cles = ("bat_c", "bat_d", "tau_up", "tau_dn", "da")
    D = [d for d in sorted(jours) if all(k in jours[d] for k in cles) and len(jours[d]["ts"]) == 96]
    c, d, u, n, p = (np.array([jours[x][k] for x in D]) for k in cles)
    return D, d - c, u * marche.OFFRE_AFRR_MW, n * marche.OFFRE_AFRR_MW, p


def reponse(net, up, dn, prix, pas=1):
    """MW du parc par MW activé, à la hausse et à la baisse, pour chaque retard."""
    t = np.arange(max(RETARDS) + pas, 96 + min(RETARDS))
    var = lambda x, l=0: x[:, t - l] - x[:, t - l - pas]
    c = lambda x: (x - x.mean(0)).ravel()
    X = np.c_[tuple(c(var(up, l)) for l in RETARDS) + tuple(-c(var(dn, l)) for l in RETARDS) + (c(var(prix)),)]
    b = np.linalg.lstsq(X, c(var(net)), rcond=None)[0]
    return b[:len(RETARDS)], b[len(RETARDS):2 * len(RETARDS)]


def part(*a, **k):
    return np.array([sum(r[RETARDS.index(l)] for l in (0, 1)) for r in reponse(*a, **k)])


def rendement_registre():
    """Énergie injectée / soutirée sur un an, pour les rares sites du registre qui publient les deux."""
    r = requests.get(marche.API_REGISTRE, params=dict(select="energieannuelleglissanteinjectee as i,energieannuelleglissantesoutiree as s",
                     where="codetechnologie='BATTE' and energieannuelleglissantesoutiree > 0 and energieannuelleglissanteinjectee > 0 and datemiseenservice_date < date'2025-07-01'"), timeout=90)
    r.raise_for_status()
    i, s = (np.array([float(x[k]) for x in r.json()]) for k in "is")
    return dict(sites=len(i), pondere=round(float(i.sum() / s.sum()), 3), median=round(float(np.median(i / s)), 3))


def energie(D, net, up, dn, prix, mw, mwh, tirage):
    """Valeur de l'énergie, k€/MW/an. Réel reconstitué : aFRR livrée au prix de RTE, tout le reste au prix day-ahead."""
    h = Hypotheses().model_dump()
    J = marche.preparer("FR", D, h)
    ok = [D.index(j["date"]) for j in J]
    net, up, dn, prix = (x[ok] for x in (net, up, dn, prix))
    pu, pn = (np.array([marche._charger("FR")[0][D[i]][k] for i in ok]) for k in ("act_up", "act_dn"))
    lisse = lambda x: np.c_[x[:, :1], (x[:, 1:] + x[:, :-1]) / 2]
    def reel(i):
        a, b = part(net[i], up[i], dn[i], prix[i])
        v = lambda x: float(x.sum() / 4 / len(i) * 365 / mw / 1e3)
        return v((net[i] - a * lisse(up[i]) + b * lisse(dn[i])) * prix[i]), v(a * up[i] * pu[i] - b * dn[i] * pn[i])
    n = len(ok)
    i = [t[t < n] for t in tirage]
    B = np.array([reel(t) for t in i])
    o = etudes.executer([(Actif(energie_mwh=10 * mwh / mw).model_dump(), h, J, "central", None)])[0][0].sum(2) * 36.5 / 1e3
    s, r1 = o[:, 0] + o[:, 1], lambda x: [round(float(v), 1) for v in x]
    q = lambda x: r1(np.quantile(x, [.025, .975]))
    return dict(unite="k€/MW/an", reel=dict(zip(("marche", "afrr"), r1(reel(np.arange(n))))), reel_somme_95=q(B.sum(1)),
                simule=dict(marche=round(float(s.mean()), 1), afrr=round(float(o[:, 4].mean()), 1)),
                ecart_somme_95=q(B.sum(1) - [(s + o[:, 4])[t].mean() for t in i]))


def main():
    marche.synchroniser("FR"); marche.synchroniser_reserves(); marche.synchroniser_parc(); marche.synchroniser_registre()
    D, net, up, dn, prix = donnees()
    if len(D) < 30:
        sys.exit(f"{len(D)} jours complets seulement : éCO2mix ne garde que deux mois, relance le logiciel régulièrement.")
    n, rng, r3 = len(D), np.random.default_rng(1), lambda x: np.round(x, 3).tolist()
    tirage = [rng.integers(0, n, n) for _ in range(500)]
    ic = lambda l: r3(np.quantile(l, [.025, .975], axis=0).T)
    m = np.arange(n)
    temoin = []
    for v in (.1, .3, .6):          # parc d'un autre jour, plus une réponse connue : la méthode doit la retrouver
        moy = lambda x: np.c_[x[:, :1], (x[:, 1:] + x[:, :-1]) / 2]
        temoin.append(dict(injectee=v, retrouvee=r3(np.mean([part(net[rng.permutation(n)] + v * (moy(up) - moy(dn)), up, dn, prix) for _ in range(20)], 0))))
    vol = {k: [] for k in marche.VOLUMES.values()}
    jours, _ = marche._charger("FR")
    for d in D:
        for k in vol:
            if k in jours[d]:
                vol[k].append(jours[d][k].mean())
    parc = float(np.mean([jours[d]["parc"].mean() for d in D if "parc" in jours[d]]))
    p = part(net, up, dn, prix)
    mw, mwh, regions = visible(D[0])
    decharge = np.mean([jours[d]["bat_d"].mean() for d in D])
    plafond = np.array([np.mean(vol["q_up"]), np.mean(vol["q_dn"])]) / parc
    par_mw = p * np.array([np.mean(vol["q_up"]), np.mean(vol["q_dn"])]) / mw
    res = dict(debut=str(D[0]), fin=str(D[-1]), jours=n, part_hausse_baisse=r3(p), intervalle_95=ic([part(net[i], up[i], dn[i], prix[i]) for i in tirage]),
               par_retard=dict(retards=RETARDS, hausse_baisse=[r3(x) for x in reponse(net, up, dn, prix)]), variations_30_min=r3(part(net, up, dn, prix, pas=2)),
               premiere_moitie=r3(part(*(x[m < n // 2] for x in (net, up, dn, prix)))), seconde_moitie=r3(part(*(x[m >= n // 2] for x in (net, up, dn, prix)))),
               activations_d_un_autre_jour=ic([part(net, up[i], dn[i], prix) for i in (rng.permutation(n) for _ in range(500))]), part_connue=temoin,
               achats_mw={k: round(float(np.mean(v))) for k, v in vol.items()}, parc_mw=round(parc),
               visible_mw=round(mw), visible_mwh=round(mwh), cycles_par_jour=round(float(decharge * 24 / mwh), 3), plafond_par_mw=r3(plafond), afrr_par_mw_visible=r3(par_mw),
               part_du_plafond=r3(par_mw / plafond), regions=regions,
               rendement_mesure=round(float(sum(jours[d]["bat_d"].sum() for d in D) / sum(jours[d]["bat_c"].sum() for d in D)), 3), rendement_registre=rendement_registre(),
               energie=energie(D, net, up, dn, prix, mw, mwh, tirage))
    (Path(__file__).parent / "resultats_france.json").write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", "utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
