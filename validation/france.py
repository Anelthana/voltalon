"""Quelle part de l'aFRR française les batteries livrent-elles ? Personne ne la publie ; ce script l'estime.

Quand RTE active l'aFRR, les batteries qui la fournissent changent de puissance au même moment. On relie donc, au quart d'heure,
la puissance nette de toutes les batteries (éCO2mix) aux volumes activés (RTE), en variations, en retirant le profil habituel de
la journée et l'effet du prix. éCO2mix donne une valeur instantanée et RTE une moyenne : la réponse s'étale sur deux quarts d'heure,
on additionne les deux.

Relancer : python validation/france.py   (environ une minute ; complète les données françaises du logiciel)
"""
import json, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from voltalon import marche

RETARDS = (-1, 0, 1, 2)      # -1 est un témoin : une batterie ne réagit pas à une activation future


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
    res = dict(debut=str(D[0]), fin=str(D[-1]), jours=n, part_hausse_baisse=r3(p), intervalle_95=ic([part(net[i], up[i], dn[i], prix[i]) for i in tirage]),
               par_retard=dict(retards=RETARDS, hausse_baisse=[r3(x) for x in reponse(net, up, dn, prix)]), variations_30_min=r3(part(net, up, dn, prix, pas=2)),
               premiere_moitie=r3(part(*(x[m < n // 2] for x in (net, up, dn, prix)))), seconde_moitie=r3(part(*(x[m >= n // 2] for x in (net, up, dn, prix)))),
               activations_d_un_autre_jour=ic([part(net, up[i], dn[i], prix) for i in (rng.permutation(n) for _ in range(500))]), part_connue=temoin,
               achats_mw={k: round(float(np.mean(v))) for k, v in vol.items()}, parc_mw=round(parc))
    (Path(__file__).parent / "resultats_france.json").write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", "utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
