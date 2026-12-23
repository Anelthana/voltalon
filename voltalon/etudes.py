"""Études de base : jours simulables, rejeu d'une période, détail d'un jour, repère mensuel, résumé du marché."""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence

import numpy as np

from . import marche, moteur
from .execution import executer, memo, sur_disque, tirages
from .modeles import PRODUITS, ZONES, Actif
from .moteur import Tache
from .prevision import qualite, sur_96
from .typage import Jour, Parametres, Resultat, Vecteur

LIMITES = ("aucune", "parc", "mesuree")  # réserves obtenues, de la plus optimiste à la plus basse
MODES = ("plafond", "central", "prudent")
JOURS_REJEU_MAX = 400
SERIES_DU_PRODUIT = {
    "ID": ["id"],
    "FCR": ["fcr"],
    "aFRR capacité": ["up", "dn"],
    "aFRR énergie": ["act_up", "act_dn"],
}


# --- outils communs aux études ----------------------------------------------------------------------------------


def jours_simulables(actif: Parametres, debut: dt.date | None = None, fin: dt.date | None = None) -> list[dt.date]:
    dates = marche.dates(actif["zone"], debut, fin)
    if not dates:
        raise ValueError(
            f"Pas de données pour {ZONES[actif['zone']]} sur cette période. Charge les prix dans la page Données."
        )
    return dates


def _repartis(nombre: int, longueur: int) -> list[int]:
    """Au plus `nombre` rangs répartis régulièrement dans une liste."""
    return sorted({int(x) for x in np.linspace(0, longueur - 1, min(nombre, longueur))})


def echantillon(actif: Parametres, nombre: int = 73) -> tuple[list[dt.date], int]:
    """Jours répartis régulièrement sur les 365 derniers jours simulables, et nombre de jours disponibles."""
    dates = jours_simulables(actif)[-365:]
    return [dates[i] for i in _repartis(nombre, len(dates))], len(dates)


def par_produit(revenus: Vecteur) -> dict[str, float]:
    """Total de chaque produit. revenus : [jour, produit, bloc]."""
    return {produit: float(revenus[:, p].sum()) for p, produit in enumerate(PRODUITS)}


def part_modelisee(jours: Sequence[Jour], totaux: dict[str, float]) -> Resultat:
    """Part du revenu brut positif issue de prix modélisés, au prorata des jours, et marchés concernés."""
    positif = sum(max(totaux[p], 0) for p in PRODUITS if p != "Coûts") or 1
    parts = {
        produit: float(
            max(totaux[produit], 0)
            * np.mean([any(serie in jour["modeles"] for serie in series) for jour in jours])
            / positif
        )
        for produit, series in SERIES_DU_PRODUIT.items()
    }
    classes = sorted(parts, key=lambda produit: parts[produit], reverse=True)
    return {"part": sum(parts.values()), "marches": [p for p in classes if parts[p] > 0.005]}


# --- rejeu et détail d'un jour ----------------------------------------------------------------------------------


@memo
def rejeu(actif: Parametres, hyp: Parametres, debut: str, fin: str) -> Resultat:
    """Revenus d'une période passée, dans les trois cas."""
    dates = jours_simulables(actif, dt.date.fromisoformat(debut), dt.date.fromisoformat(fin))
    if len(dates) > JOURS_REJEU_MAX:
        raise ValueError("Période limitée à 400 jours")
    jours = marche.preparer(actif["zone"], dates, hyp, actif["pv_mwc"])
    resultats = executer([(actif, hyp, jours, mode, None) for mode in MODES])
    resume: dict[str, Resultat] = {}
    for mode, (revenus, indicateurs) in zip(MODES, resultats, strict=True):
        resume[mode] = {
            "produits": par_produit(revenus),
            "total": float(revenus.sum()),
            "eur_mw_an": float(revenus.sum() / len(jours) * 365 / actif["puissance_mw"]),
            "cycles_jour": float(indicateurs[:, 1].mean()),
            "decharge_mwh": float(indicateurs[:, 0].sum()),
            "pv_mwh": float(indicateurs[:, 2].sum()),
            "ecrete_mwh": float(indicateurs[:, 3].sum()),
        }
    plafond, central, prudent = (revenus for revenus, _ in resultats)
    total_plafond = resume["plafond"]["total"]
    return {
        "debut": str(dates[0]),
        "fin": str(dates[-1]),
        "jours": len(jours),
        "cas": resume,
        "part_modelisee": part_modelisee(jours, par_produit(central)),
        "capture": resume["central"]["total"] / total_plafond if total_plafond > 0 else None,
        "quotidien": [
            {
                "date": str(jour["date"]),
                **{produit: float(central[i, p].sum()) for p, produit in enumerate(PRODUITS)},
                "plafond": float(plafond[i].sum()),
                "prudent": float(prudent[i].sum()),
            }
            for i, jour in enumerate(jours)
        ],
        "blocs": [{produit: float(central[:, p, b].sum()) for p, produit in enumerate(PRODUITS)} for b in range(6)],
    }


@memo
def dispatch(actif: Parametres, hyp: Parametres, date: str, mode: str) -> Resultat:
    """Programme détaillé d'un jour, au quart d'heure."""
    voulu = dt.date.fromisoformat(date)
    jour = marche.preparer(actif["zone"], jours_simulables(actif, voulu, voulu), hyp, actif["pv_mwc"])[0]
    programme, revenus, indicateurs = moteur.simuler_jour(actif, hyp, jour, mode)
    reel, bloc = jour["reel"], np.array(jour["blocs"])
    fcr, hausse, baisse = (programme[reserve][bloc] for reserve in moteur.RESERVES)
    active = (
        reel["tau_up"] * hausse
        - programme["non_livre_hausse"]
        - reel["tau_dn"] * baisse
        + programme["non_livre_baisse"]
    )

    def liste(valeurs: Vecteur) -> list[float]:
        return [round(float(x), 4) for x in valeurs]

    return {
        "date": date,
        "mode": mode,
        "modeles": jour["modeles"],
        "ts": [int(t) for t in jour["ts"]],
        "prix": liste(reel["da"]),
        "prevu": liste(jour["prevu"]["da"]),
        "intraday": liste(reel["id"]),
        "charge": liste(programme["charge"]),
        "decharge": liste(programme["decharge"]),
        "soc": liste(programme["soc"] / actif["energie_mwh"] * 100),
        "fcr": liste(fcr),
        "hausse": liste(hausse),
        "baisse": liste(baisse),
        "pv": liste(programme["pv"]),
        "active": liste(active),
        "produits": {produit: float(revenus[p].sum()) for p, produit in enumerate(PRODUITS)},
        "total": float(revenus.sum()),
        **indicateurs,
    }


# --- repère mensuel ---------------------------------------------------------------------------------------------


@memo
@sur_disque
def repere(
    zone: str, duree: float, puissance: float, hyp: Parametres, nb_tirages: int = 12, jours_tires: int = 8
) -> Resultat:
    """Indice mensuel €/MW/an d'une batterie type. Central : tous les jours. P10-P90 : jours échantillonnés."""
    actif = Actif.model_validate(
        {"zone": zone, "puissance_mw": puissance, "energie_mwh": puissance * duree}
    ).model_dump()
    dates = jours_simulables(actif)
    noms_des_mois = sorted({d.strftime("%Y-%m") for d in dates})[-13:]
    scenarios = tirages(nb_tirages)
    taches: list[Tache] = []
    mois: list[list[Jour]] = []
    for nom in noms_des_mois:
        jours = marche.preparer(zone, [d for d in dates if d.strftime("%Y-%m") == nom], hyp)
        choisis = [jours[i] for i in _repartis(jours_tires, len(jours))]
        mois.append(jours)
        taches += [
            (actif, hyp, jours, "central", None),
            (actif, hyp, jours, "plafond", None),
            (actif, hyp, choisis, "central", None),
        ]
        taches += [(actif, hyp, choisis, "central", tirage) for tirage in scenarios]
    tous = [jour for jours in mois for jour in jours]
    # L'effet des réserves obtenues est mesuré un jour sur cinq.
    un_sur_cinq = tous[::5] if zone == "FR" and mois[-1][-1]["plafonds"] else []
    limites = LIMITES if un_sur_cinq else ()
    taches += [(actif, hyp | {"limite_reserves": limite}, un_sur_cinq, "central", None) for limite in limites]
    revenus = [r for r, _ in executer(taches)]

    def par_mw_an(valeurs: Vecteur) -> float:
        return float(valeurs.sum() / len(valeurs) * 365 / puissance)

    taches_par_mois = 3 + nb_tirages
    lignes: list[Resultat] = []
    for i, nom in enumerate(noms_des_mois):
        du_mois = revenus[i * taches_par_mois : (i + 1) * taches_par_mois]
        central, reference = par_mw_an(du_mois[0]), par_mw_an(du_mois[2])
        ratios = [par_mw_an(r) / reference if reference > 0 else 1 for r in du_mois[3:]]
        lignes.append(
            {
                "mois": nom,
                "jours": len(mois[i]),
                "central": central,
                "plafond": par_mw_an(du_mois[1]),
                "p10": float(min(central * np.quantile(ratios, 0.1), central)),
                "p90": float(max(central * np.quantile(ratios, 0.9), central)),
                **{
                    produit: float(du_mois[0][:, p].sum() / len(du_mois[0]) * 365 / puissance)
                    for p, produit in enumerate(PRODUITS)
                },
            }
        )
    totaux = {produit: sum(ligne[produit] * ligne["jours"] for ligne in lignes) for produit in PRODUITS}
    niveaux = []
    for limite, r in zip(limites, revenus[taches_par_mois * len(noms_des_mois) :], strict=True):
        total, reserves = par_mw_an(r), par_mw_an(r[:, 2:5])
        niveaux.append({"niveau": limite, "total": total, "reserves": reserves, "energie": total - reserves})
    return {
        "zone": zone,
        "duree": duree,
        "puissance": puissance,
        "mois": lignes,
        "niveaux": niveaux,
        "part_modelisee": part_modelisee(tous, totaux),
    }


# --- résumé du marché -------------------------------------------------------------------------------------------


@memo
def marche_resume(zone: str) -> Resultat:
    """Prix day-ahead de l'année écoulée : écarts exploitables, profil par mois, prévision et sa qualité."""
    jours, previsions = marche.charger(zone)
    if not jours:
        raise ValueError("Pas de données pour ce pays. Lance le chargement des prix.")
    dates = sorted(jours)[-366:]
    prix = np.array([sur_96(jours[d]["da"]) for d in dates])
    tries = np.sort(prix, axis=1)

    def ecart(heures: int) -> Vecteur:
        """Écart entre les heures les plus chères et les moins chères de chaque jour."""
        quarts = 4 * heures
        return tries[:, -quarts:].mean(1) - tries[:, :quarts].mean(1)

    ecarts = {f"e{heures}": ecart(heures) for heures in (1, 2, 4)}
    mois = sorted({d.strftime("%Y-%m") for d in dates})
    rangs_du_mois = [[i for i, d in enumerate(dates) if d.strftime("%Y-%m") == m] for m in mois]
    demain = max(previsions) if previsions else None
    return {
        "zone": zone,
        "quotidien": [
            {
                "date": str(d),
                "moyen": float(prix[i].mean()),
                **{nom: float(valeurs[i]) for nom, valeurs in ecarts.items()},
                "negatives": float((prix[i] < 0).sum() / 4),
            }
            for i, d in enumerate(dates)
        ],
        "mois": mois,
        "carte": [[float(x) for x in prix[rangs].reshape(len(rangs), 24, 4).mean((0, 2))] for rangs in rangs_du_mois],
        "prevision": demain
        and {
            "date": str(demain),
            "valeurs": [float(x) for x in previsions[demain]],
            "veille": [float(x) for x in sur_96(jours[max(jours)]["da"])],
        },
        "qualite": qualite(jours, previsions),
    }
