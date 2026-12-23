"""Dispatch d'une batterie par programmation linéaire, un jour de marché à la fois.

Deux étapes, comme un opérateur :
1. la veille, positions day-ahead et réserves choisies sur un plan (prix et activations prévus) ;
2. le jour même, positions figées, activations aFRR réelles subies, réajustement en intraday par pas de 4 h,
   sans connaître la suite de la journée.
Le tout est réglé aux prix réels.

- plafond  : un seul problème avec prix et activations réels. Borne supérieure par construction.
- central  : plan sur prévisions qui n'utilisent que le passé ; intraday vu imparfaitement.
- prudent  : plan sur les prix de la veille, sans intraday.

Des écarts (déséquilibre, activation non livrée, réservoir insuffisant, fin de journée hors mi-charge) restent
possibles, à un prix dissuasif.
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
from typing import Any, NamedTuple

import numpy as np
import scipy.sparse as sp
from scipy.optimize import linprog

from .marche import PART_BATTERIES
from .modeles import PRODUITS
from .typage import Jour, Parametres, Prix, Resultat, Tirage, Vecteur

DT = 0.25  # durée d'un pas, en heures
H_FCR, H_AFRR = 0.5, 1.0  # heures d'énergie à garder derrière chaque MW réservé
MARGE_ECART = 60.0  # €/MWh perdus sur un déséquilibre
PENALITE_RESERVOIR = 50.0  # € par MWh manquant et par heure
PAS_INTRADAY = 16  # réajustement toutes les 4 h, en quarts d'heure

# Variables du problème, une valeur par quart d'heure.
VARIABLES = [
    "charge",
    "decharge",
    "pv",
    "soc",
    "position_da",
    "vente_id",
    "achat_id",
    "surplus",  # déséquilibre positif
    "manque",  # déséquilibre négatif
    "non_livre_hausse",  # activation aFRR non livrée
    "non_livre_baisse",
    "reservoir",  # énergie manquante derrière les réserves
    "rachat_final",  # énergie rachetée ou cédée pour finir la journée à mi-charge
    "cession_finale",
]
RESERVES = ["fcr", "hausse", "baisse"]  # MW réservés, une valeur par bloc de 4 h
NB_VARIABLES = len(VARIABLES)
DEJA_JOUEES = ("charge", "decharge", "pv", "vente_id", "achat_id", "non_livre_hausse", "non_livre_baisse")

Programme = dict[str, Vecteur]  # une solution : VARIABLES et RESERVES


class ErreurDispatch(RuntimeError):
    """Le problème d'un jour n'a pas de solution."""


class Contraintes(NamedTuple):
    """Matrices du problème, et place dans leurs données des coefficients qui dépendent des activations."""

    egalites: Any
    inegalites: Any
    places: dict[str, Vecteur]
    nb_quarts: int
    nb_blocs: int
    nb_debuts: int


def _places(matrice: Any, lignes: Vecteur, colonnes: Vecteur) -> Vecteur:
    """Rang, dans matrice.data, des coefficients (lignes[i], colonnes[i])."""
    toutes_colonnes = np.repeat(np.arange(matrice.shape[1]), np.diff(matrice.indptr)).tolist()
    rang = {case: i for i, case in enumerate(zip(matrice.indices.tolist(), toutes_colonnes, strict=True))}
    return np.array([rang[case] for case in zip(lignes.tolist(), colonnes.tolist(), strict=True)])


@lru_cache(maxsize=64)
def _contraintes(blocs: tuple[int, ...], eta: float, h_afrr: float = H_AFRR) -> Contraintes:
    """Partie du problème qui ne change pas d'un jour à l'autre. eta : rendement d'un sens."""
    nb_quarts, nb_blocs = len(blocs), max(blocs) + 1
    un = sp.identity(nb_quarts, format="csr")
    bloc = sp.csr_matrix((np.ones(nb_quarts), (np.arange(nb_quarts), blocs)), shape=(nb_quarts, nb_blocs))

    def lignes(nombre: int = nb_quarts, **coefficients: Any) -> Any:
        """Lignes de contraintes ; une variable absente a un coefficient nul."""
        par_quart = [coefficients.get(nom, sp.csr_matrix((nombre, nb_quarts))) for nom in VARIABLES]
        par_bloc = [coefficients.get(nom, sp.csr_matrix((nombre, nb_blocs))) for nom in RESERVES]
        return sp.hstack(par_quart + par_bloc, format="csr")

    # Le SoC en début de bloc doit aussi couvrir les réserves du nouveau bloc.
    debuts = [t for t in range(1, nb_quarts) if blocs[t] != blocs[t - 1]]
    nb_debuts = len(debuts)

    def selection(colonnes: list[int], largeur: int) -> Any:
        return sp.csr_matrix((np.ones(nb_debuts), (range(nb_debuts), colonnes)), shape=(nb_debuts, largeur))

    juste_avant = selection([t - 1 for t in debuts], nb_quarts)
    au_debut = selection(debuts, nb_quarts)
    nouveau_bloc = selection([blocs[t] for t in debuts], nb_blocs)
    fixes = sp.vstack(
        [
            # onduleur
            lignes(charge=-un, decharge=un, fcr=bloc, hausse=bloc),
            lignes(charge=un, decharge=-un, fcr=bloc, baisse=bloc),
            # raccordement
            lignes(charge=-un, decharge=un, pv=un, fcr=bloc, hausse=bloc),
            lignes(charge=un, decharge=-un, pv=-un, fcr=bloc, baisse=bloc),
            # énergie gardée derrière les réserves
            lignes(soc=-un, reservoir=-un, fcr=H_FCR / eta * bloc, hausse=h_afrr / eta * bloc),
            lignes(soc=un, reservoir=-un, fcr=H_FCR * eta * bloc, baisse=h_afrr * eta * bloc),
            lignes(
                nb_debuts,
                soc=-juste_avant,
                reservoir=-au_debut,
                fcr=H_FCR / eta * nouveau_bloc,
                hausse=h_afrr / eta * nouveau_bloc,
            ),
            lignes(
                nb_debuts,
                soc=juste_avant,
                reservoir=-au_debut,
                fcr=H_FCR * eta * nouveau_bloc,
                baisse=h_afrr * eta * nouveau_bloc,
            ),
        ],
        format="csr",
    )
    # Matrices complètes, avec des taux d'activation égaux à 1 : seules ces cases changent d'un jour à l'autre.
    variation = sp.diags([[1.0] * nb_quarts, [-1.0] * (nb_quarts - 1)], [0, -1], format="csr")
    evolution_soc = lignes(
        charge=-eta * DT * un,
        decharge=DT / eta * un,
        soc=variation,
        non_livre_hausse=-DT / eta * un,
        non_livre_baisse=eta * DT * un,
        rachat_final=-DT * un,
        cession_finale=DT * un,
        hausse=DT / eta * bloc,
        baisse=-eta * DT * bloc,
    )
    bilan = lignes(
        charge=-un,
        decharge=un,
        pv=un,
        position_da=-un,
        vente_id=-un,
        achat_id=un,
        surplus=-un,
        manque=un,
    )
    dechargee = np.ones((1, nb_quarts)) * DT / eta
    cycles = lignes(
        1,
        decharge=sp.csr_matrix(dechargee),
        non_livre_hausse=sp.csr_matrix(-dechargee),
        hausse=sp.csr_matrix(dechargee @ bloc),
    )
    egalites = sp.vstack([evolution_soc, bilan], format="csc")
    livrable = [lignes(non_livre_hausse=un, hausse=-bloc), lignes(non_livre_baisse=un, baisse=-bloc)]
    inegalites = sp.vstack([fixes, *livrable, cycles], format="csc")

    quarts, debut_livrable = np.arange(nb_quarts), fixes.shape[0]
    premiere_hausse = NB_VARIABLES * nb_quarts + nb_blocs
    hausse = premiere_hausse + np.asarray(blocs)
    baisse = hausse + nb_blocs
    places = {
        "soc_hausse": _places(egalites, quarts, hausse),
        "soc_baisse": _places(egalites, quarts, baisse),
        "livrable_hausse": _places(inegalites, debut_livrable + quarts, hausse),
        "livrable_baisse": _places(inegalites, debut_livrable + nb_quarts + quarts, baisse),
        "cycles": _places(
            inegalites,
            np.full(nb_blocs, debut_livrable + 2 * nb_quarts),
            premiere_hausse + np.arange(nb_blocs),
        ),
    }
    return Contraintes(egalites, inegalites, places, nb_quarts, nb_blocs, nb_debuts)


def _couts(actif: Parametres, prix: Prix, blocs: Sequence[int], nb_blocs: int) -> Vecteur:
    """Coût de chaque variable pour l'optimiseur, en €. Un revenu est un coût négatif."""
    eta = actif["rendement"] ** 0.5
    uns, zeros = np.ones(len(blocs)), np.zeros(len(blocs))
    ecarts, frais, usage = _prix_ecarts(prix), actif["frais_mwh"], actif["cout_usage"]

    def somme(valeurs: Vecteur) -> Vecteur:
        return np.bincount(blocs, weights=valeurs, minlength=nb_blocs) * DT

    par_quart = np.r_[
        (frais + actif["tarif_soutirage"]) * uns,
        (frais + usage) * uns,
        zeros,
        zeros,
        -prix["da"],
        frais - prix["id"],
        frais + prix["id"],
        -ecarts["surplus"],
        ecarts["manque"],
        ecarts["non_livre_hausse"],
        -ecarts["non_livre_baisse"],
        PENALITE_RESERVOIR * uns,
        ecarts["manque"] / eta,
        -ecarts["surplus"] * eta,
    ]
    return np.r_[
        par_quart * DT,
        -somme(prix["fcr"]),
        -somme(prix["up"]) - somme(prix["tau_up"] * (prix["act_up"] - usage)),
        -somme(prix["dn"]) + somme(prix["tau_dn"] * prix["act_dn"]),
    ]


def _max_reserves(actif: Parametres, hyp: Parametres, nb_blocs: int) -> Vecteur:
    """MW que la batterie peut vendre dans chaque réserve, bloc par bloc : FCR, puis aFRR hausse et baisse."""
    plafonds = hyp.get("plafonds") or {}

    def maximum(cle: str, marche: str, part: float) -> Vecteur:
        if marche not in actif["marches"]:
            return np.zeros(nb_blocs)
        return actif["puissance_mw"] * np.minimum(part, plafonds.get(cle, np.ones(nb_blocs))) * hyp["acces_reserves"]

    return np.r_[
        maximum("fcr", "FCR", hyp["part_max_fcr"]),
        maximum("up", "aFRR", hyp["part_max_afrr"]),
        maximum("dn", "aFRR", hyp["part_max_afrr"]),
    ]


def _resoudre(
    actif: Parametres,
    hyp: Parametres,
    blocs: Sequence[int],
    prix: Prix,
    pv: Vecteur,
    part_id: float,
    ecarts: bool,
    fige: Programme | None = None,
    passe: tuple[int, Programme] | None = None,
) -> Programme:
    """Meilleur programme de la journée pour ces prix.

    part_id : part de la puissance négociable en intraday. ecarts : autorise les déséquilibres, à prix dissuasif.
    fige : positions prises la veille. passe : (n, solution) dont les n premiers quarts d'heure sont déjà joués."""
    eta = actif["rendement"] ** 0.5
    modele = _contraintes(tuple(blocs), eta, hyp.get("heures_afrr", H_AFRR))
    places, nb_quarts, nb_blocs = modele.places, modele.nb_quarts, modele.nb_blocs
    taux_hausse, taux_baisse = prix["tau_up"], prix["tau_dn"]
    egalites, inegalites = modele.egalites.copy(), modele.inegalites.copy()
    egalites.data[places["soc_hausse"]] = DT / eta * taux_hausse
    egalites.data[places["soc_baisse"]] = -eta * DT * taux_baisse
    inegalites.data[places["livrable_hausse"]] = -taux_hausse
    inegalites.data[places["livrable_baisse"]] = -taux_baisse
    inegalites.data[places["cycles"]] = np.bincount(blocs, weights=taux_hausse, minlength=nb_blocs) * DT / eta

    puissance, energie = actif["puissance_mw"], actif["energie_mwh"]
    export_max = actif.get("export_mw") or puissance
    import_max = puissance if actif.get("import_mw") is None else actif["import_mw"]
    soc_min, soc_max = energie * actif["soc_min"], energie * actif["soc_max"]
    soc_initial = energie * (actif["soc_min"] + actif["soc_max"]) / 2
    uns, zeros = np.ones(nb_quarts), np.zeros(nb_quarts)
    second_egalites = np.zeros(2 * nb_quarts)
    second_egalites[0] = soc_initial
    second_inegalites = np.r_[
        puissance * uns,
        puissance * uns,
        export_max * uns,
        import_max * uns,
        -soc_min * uns,
        soc_max * uns,
        np.full(modele.nb_debuts, -soc_min),
        np.full(modele.nb_debuts, soc_max),
        zeros,
        zeros,
        actif["cycles_max_jour"] * energie,
    ]

    # Bornes des variables, dans l'ordre de VARIABLES puis de RESERVES.
    id_max = part_id * puissance if "ID" in actif["marches"] else 0.0
    ecart_max = 10 * (puissance + export_max + import_max) if ecarts else 0.0
    dernier_quart = np.r_[zeros[1:], ecart_max]
    bas = np.r_[
        zeros,
        zeros,
        zeros,
        soc_min * uns,
        -import_max * uns,
        np.zeros((NB_VARIABLES - 5) * nb_quarts),
        np.zeros(3 * nb_blocs),
    ]
    haut = np.r_[
        puissance * uns,
        puissance * uns,
        pv,
        soc_max * uns,
        export_max * uns,
        id_max * uns,
        id_max * uns,
        np.full(4 * nb_quarts, ecart_max),
        (energie if ecarts else 0) * uns,
        dernier_quart,
        dernier_quart,
        _max_reserves(actif, hyp, nb_blocs),
    ]

    def cases(nom: str) -> slice:
        debut = VARIABLES.index(nom) * nb_quarts
        return slice(debut, debut + nb_quarts)

    fin_soc = cases("soc").stop - 1
    bas[fin_soc] = haut[fin_soc] = soc_initial  # retour au SoC initial en fin de journée
    if "DA" not in actif["marches"]:
        bas[cases("position_da")] = haut[cases("position_da")] = 0
    if fige is not None:
        if "position_da" in fige:
            bas[cases("position_da")] = haut[cases("position_da")] = fige["position_da"]
        reserves = slice(NB_VARIABLES * nb_quarts, None)
        bas[reserves] = haut[reserves] = np.r_[fige["fcr"], fige["hausse"], fige["baisse"]]
    if passe is not None:
        nb_joues, joue = passe
        for nom in DEJA_JOUEES:
            debut = cases(nom).start
            deja = slice(debut, debut + nb_joues)
            bas[deja] = haut[deja] = np.maximum(joue[nom][:nb_joues], 0)
        debut = cases("soc").start
        bas[debut : debut + nb_joues] -= 1e-5
        haut[debut : debut + nb_joues] += 1e-5

    solution = linprog(
        _couts(actif, prix, blocs, nb_blocs),
        A_ub=inegalites,
        b_ub=second_inegalites + (1e-7 if passe is None else 1e-5),
        A_eq=egalites,
        b_eq=second_egalites,
        bounds=np.c_[bas, haut],
        method="highs",
    )
    if solution.status != 0 or solution.x is None:
        raise ErreurDispatch(f"Dispatch sans solution : {solution.message}")
    par_quart = solution.x[: NB_VARIABLES * nb_quarts].reshape(NB_VARIABLES, nb_quarts)
    par_bloc = solution.x[NB_VARIABLES * nb_quarts :].reshape(len(RESERVES), nb_blocs)
    return dict(zip(VARIABLES, par_quart, strict=True)) | dict(zip(RESERVES, par_bloc, strict=True))


def _prix_ecarts(prix: Prix) -> Prix:
    """Un surplus se vend sous le marché, un manque s'achète au-dessus ; idem pour une activation non livrée."""
    bas, haut = np.minimum(prix["da"], prix["id"]), np.maximum(prix["da"], prix["id"])
    return {
        "surplus": bas - MARGE_ECART,
        "manque": haut + MARGE_ECART,
        "non_livre_hausse": np.maximum(haut, prix["act_up"]) + MARGE_ECART,
        "non_livre_baisse": np.minimum(bas, prix["act_dn"]) - MARGE_ECART,
    }


def _regler(actif: Parametres, blocs: Sequence[int], prix: Prix, programme: Programme) -> Vecteur:
    """Valorise un programme aux prix réels : [produit, quart d'heure], en €.

    Le coût d'usure guide l'optimiseur mais n'est pas un flux d'argent."""
    bloc, ecarts, eta = np.asarray(blocs), _prix_ecarts(prix), actif["rendement"] ** 0.5
    x = programme
    fcr, hausse, baisse = (x[reserve][bloc] for reserve in RESERVES)
    echanges = x["charge"] + x["decharge"] + x["vente_id"] + x["achat_id"]
    couts = (
        -(actif["frais_mwh"] * echanges + actif["tarif_soutirage"] * x["charge"])
        + x["surplus"] * ecarts["surplus"]
        - x["manque"] * ecarts["manque"]
        - x["non_livre_hausse"] * ecarts["non_livre_hausse"]
        + x["non_livre_baisse"] * ecarts["non_livre_baisse"]
        - x["reservoir"] * PENALITE_RESERVOIR
        - x["rachat_final"] * ecarts["manque"] / eta
        + x["cession_finale"] * ecarts["surplus"] * eta
    )
    par_produit = [
        (x["position_da"] - x["pv"]) * prix["da"],
        (x["vente_id"] - x["achat_id"]) * prix["id"],
        fcr * prix["fcr"],
        hausse * prix["up"] + baisse * prix["dn"],
        prix["tau_up"] * hausse * prix["act_up"] - prix["tau_dn"] * baisse * prix["act_dn"],
        x["pv"] * prix["da"],
        couts,
    ]
    return np.array(par_produit) * DT


def _encheres(actif: Parametres, hyp: Parametres, jour: Jour, plan: Programme, attendu: Prix) -> Programme:
    """Une offre de réserve n'est retenue que si le marché paie au moins le prix demandé. Les résultats tombent avant
    l'enchère day-ahead : la puissance refusée est alors re-planifiée sur l'énergie, toujours sur des prix prévus."""
    blocs, nb_blocs = np.asarray(jour["blocs"]), len(plan["fcr"])
    effectif = np.maximum(np.bincount(blocs, minlength=nb_blocs), 1)

    def moyenne(valeurs: Vecteur) -> Vecteur:
        return np.bincount(blocs, weights=valeurs, minlength=nb_blocs) / effectif

    gagne = {
        reserve: moyenne(jour["reel"][serie]) >= hyp["seuil_offre"] * moyenne(attendu[serie]) - 1e-9
        for reserve, serie in zip(RESERVES, ("fcr", "up", "dn"), strict=True)
    }
    if all((ok | (plan[reserve] < 1e-6)).all() for reserve, ok in gagne.items()):
        return plan
    retenu = {reserve: plan[reserve] * ok for reserve, ok in gagne.items()}
    return _resoudre(actif, hyp, jour["blocs"], attendu, jour["pv"], 0.0, False, fige=retenu)


def _glissant(
    actif: Parametres, hyp: Parametres, jour: Jour, plan: Programme, attendu: Prix, part_id: float
) -> Programme:
    """Rejoue la journée par pas : prix intraday et activations connus pour le pas en cours, prévus au-delà.

    Pas de 4 h : à 1 h le revenu baisse encore de 1,5 % pour quatre fois plus de calcul (51 jours de 2026)."""
    reel, prevu = jour["reel"], attendu | {"id": jour["id_vu"]}
    programme: Programme = {}
    for debut in range(0, len(jour["blocs"]), PAS_INTRADAY):
        fin = debut + PAS_INTRADAY
        connu = {
            serie: np.r_[reel[serie][:fin], prevu[serie][fin:]]
            for serie in ("id", "tau_up", "tau_dn", "act_up", "act_dn")
        }
        passe = (debut, programme) if debut else None
        programme = _resoudre(
            actif, hyp, jour["blocs"], reel | connu, jour["pv"], part_id, True, fige=plan, passe=passe
        )
    return programme


def _puissances(programme: Programme, jour: Jour) -> tuple[Vecteur, Vecteur]:
    """Charge et décharge physiques en MW, activations aFRR comprises."""
    bloc, reel = np.asarray(jour["blocs"]), jour["reel"]
    hausse, baisse = programme["hausse"][bloc], programme["baisse"][bloc]
    charge = programme["charge"] + reel["tau_dn"] * baisse - programme["non_livre_baisse"]
    decharge = programme["decharge"] + reel["tau_up"] * hausse - programme["non_livre_hausse"]
    return charge, decharge


def simuler_jour(
    actif: Parametres, hyp: Parametres, jour: Jour, mode: str = "central"
) -> tuple[Programme, Vecteur, Resultat]:
    """Programme de la journée, revenus [produit, quart d'heure] en € et indicateurs. mode : voir le haut du fichier."""
    blocs, reel, pv = jour["blocs"], jour["reel"], jour["pv"]
    niveau, plafonds = hyp.get("limite_reserves", "aucune"), jour.get("plafonds")
    if plafonds and niveau != "aucune":
        parts = PART_BATTERIES if niveau == "mesuree" else dict.fromkeys(PART_BATTERIES, 1)
        hyp = hyp | {"plafonds": {serie: valeurs * parts[serie] for serie, valeurs in plafonds.items()}}
    if mode == "plafond":
        programme = _resoudre(actif, hyp, blocs, reel, pv, hyp["liquidite_id"], True)
    else:
        attendu = jour["prevu"] if mode == "central" else jour["veille"]
        plan = _resoudre(actif, hyp, blocs, attendu, pv, 0.0, False)
        plan = _encheres(actif, hyp, jour, plan, attendu)
        programme = _glissant(actif, hyp, jour, plan, attendu, hyp["liquidite_id"] if mode == "central" else 0.0)
    revenus = _regler(actif, blocs, reel, programme) * actif["disponibilite"]
    dechargee = _puissances(programme, jour)[1].sum() * DT * actif["disponibilite"]
    return (
        programme,
        revenus,
        {
            "decharge_mwh": dechargee,
            "cycles": dechargee / actif["rendement"] ** 0.5 / actif["energie_mwh"],
            "pv_mwh": programme["pv"].sum() * DT,
            "ecrete_mwh": (pv - programme["pv"]).sum() * DT,
        },
    )


def scenario(jour: Jour, tirage: Tirage) -> Jour:
    """Déforme un jour : amplitude des écarts, niveau des réserves, erreur de prévision."""
    prix_reels, rng = jour["reel"]["da"], np.random.default_rng([tirage["graine"], jour["graine"]])
    moyenne, nb_quarts = prix_reels.mean(), len(prix_reels)
    erreur = np.repeat(rng.normal(0, tirage["bruit"], nb_quarts // 4 + 1), 4)[:nb_quarts]

    def etirer(prix: Vecteur) -> Vecteur:
        return moyenne + tirage["k_ecart"] * (prix - moyenne)

    def deformer(prix: Prix, decalage: Vecteur | float = 0.0) -> Prix:
        da = etirer(prix["da"]) + decalage
        return prix | {
            "da": da,
            "id": etirer(prix["id"]) + decalage,
            "act_up": da + prix["act_up"] - prix["da"],
            "act_dn": da + prix["act_dn"] - prix["da"],
            **{serie: prix[serie] * tirage["k_reserve"] for serie in ("fcr", "up", "dn")},
        }

    return {
        **jour,
        "reel": deformer(jour["reel"]),
        "prevu": deformer(jour["prevu"], erreur),
        "veille": deformer(jour["veille"]),
        "id_vu": etirer(jour["id_vu"]),
    }


Tache = tuple[Parametres, Parametres, list[Jour], str, Tirage | None]  # actif, hypothèses, jours, mode, scénario


def lot(tache: Tache) -> tuple[Vecteur, Vecteur]:
    """Travail d'un processus : revenus [jour, produit, bloc] et indicateurs [jour, 4] d'une liste de jours."""
    actif, hyp, jours, mode, tirage = tache
    revenus, indicateurs = np.zeros((len(jours), len(PRODUITS), 6)), []
    for i, jour in enumerate(jours):
        _, par_quart, mesures = simuler_jour(actif, hyp, scenario(jour, tirage) if tirage else jour, mode)
        for p in range(len(PRODUITS)):
            revenus[i, p] = np.bincount(jour["blocs"], weights=par_quart[p], minlength=6)
        indicateurs.append([mesures[cle] for cle in ("decharge_mwh", "cycles", "pv_mwh", "ecrete_mwh")])
    return revenus, np.array(indicateurs).reshape(len(jours), 4)


def programmes(tache: tuple[Parametres, Parametres, list[Jour]]) -> list[Resultat]:
    """Charge et décharge physiques (MW, activations aFRR comprises) du cas central, jour par jour."""
    actif, hyp, jours = tache
    resultats = []
    for jour in jours:
        charge, decharge = _puissances(simuler_jour(actif, hyp, jour)[0], jour)
        resultats.append({"date": jour["date"], "decharge": decharge, "charge": charge})
    return resultats
