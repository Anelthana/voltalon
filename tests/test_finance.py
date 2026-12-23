"""Calculs financiers, sans dispatch."""

import numpy as np
import pytest

from voltalon import finance
from voltalon.modeles import Actif, Finance, Offre

ACTIF, FINANCE = Actif().model_dump(), Finance().model_dump()


def grille(niveaux=(0.1, 0.5, 1.0, 1.5), report=2e5, reserve=1e6, couts=-5e4):
    """Quand les réserves baissent, l'énergie augmente de `report` par point de niveau."""
    return [
        {"k": k, "energie": 1.2e6 - report * k, "reserve": reserve * k, "pv": 0, "couts": couts, "cycles": 450}
        for k in niveaux
    ]


def test_indicateurs():
    assert finance.tri([-100, 110]) == pytest.approx(0.1)
    assert finance.tri([100, 10]) is None
    assert finance.retour([-100, 40, 40, 40]) == 2.5
    assert finance.retour([-100, 10]) is None


def test_flux_d_un_projet():
    """Le TRI annule la VAN, et le service de la dette rembourse exactement le capital."""
    revenus = grille(reserve=5e5)
    resultat = finance.flux_actif(ACTIF, FINANCE, revenus)
    assert finance.van(resultat["projet"], resultat["tri"]) == pytest.approx(0, abs=1)
    service = [-ligne["service_dette"] for ligne in resultat["flux"]]
    capital = resultat["capex"] * FINANCE["part_dette"]
    assert finance.van([0, *service], FINANCE["taux_dette"]) == pytest.approx(capital, rel=1e-6)
    assert finance.flux_actif(ACTIF, FINANCE, revenus, 1.2)["van"] > resultat["van"]


def test_scenarios_long_terme():
    niveaux, facteurs_energie = finance.trajectoire(FINANCE, 10)
    assert niveaux[0] == 1
    assert niveaux[6] == niveaux[9] == pytest.approx(0.25)
    assert (np.diff(niveaux) <= 0).all()
    assert facteurs_energie[-1] == 1
    van = {s: finance.flux_actif(ACTIF, FINANCE | {"scenario": s}, grille())["van"] for s in finance.SCENARIOS}
    assert van["rapide"] < van["central"] < van["lent"]
    assert finance.a_niveau(grille(), 0.75)["reserve"] == pytest.approx(7.5e5)


def test_taux_de_realisation():
    revenus = grille((0.1, 1.0, 1.5), report=0, couts=0)
    partiel, entier = (
        finance.flux_actif(ACTIF, FINANCE | {"taux_realisation": taux}, revenus)["flux"][0] for taux in (0.8, 1.0)
    )
    for famille in ("energie", "reserve"):
        assert partiel[famille] == pytest.approx(0.8 * entier[famille])


def test_tolling_loyer_fixe_sans_risque():
    offre = Offre(nom="F", type="fixe", fixe_eur_mw_an=90000, duree_ans=10).model_dump()
    profil = [0.97**i for i in range(10)]
    offres = {o["nom"]: o for o in finance.tolling([offre], [5e4, 1e5, 2e5], 0.08, profil, 10, 0.97, 0.08)}
    fixe = offres["F"]
    assert fixe["p10"] == fixe["p90"] == pytest.approx(90000)
    assert fixe["part_garantie"] == pytest.approx(1)
