"""Le dispatch : contraintes physiques, réserves, absence de fuite d'information."""

import datetime as dt

import numpy as np
import pytest

from voltalon import etudes, execution, marche, moteur
from voltalon.modeles import Actif, Hypotheses

HYP = Hypotheses().model_dump()
RESERVES = moteur.RESERVES
SERIES_RESERVES = ("fcr", "up", "dn")


def derniers_jours(nombre=6, pv=0.0):
    return marche.preparer("FR", marche.dates("FR")[-nombre:], HYP, pv)


def reserves_vendues(programme):
    return sum(programme[reserve].sum() for reserve in RESERVES)


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"pv_mwc": 20, "export_mw": 8, "import_mw": 0},
        {"marches": ["DA"]},
        {"marches": ["FCR", "aFRR"]},
        {"energie_mwh": 80, "cycles_max_jour": 0.7},
    ],
)
@pytest.mark.parametrize("mode", etudes.MODES)
def test_contraintes_physiques(client, params, mode):
    actif = Actif(**params).model_dump()
    puissance, energie, eta = actif["puissance_mw"], actif["energie_mwh"], actif["rendement"] ** 0.5
    export_max = actif["export_mw"] or puissance
    import_max = puissance if actif["import_mw"] is None else actif["import_mw"]
    soc_min, soc_max = actif["soc_min"] * energie, actif["soc_max"] * energie
    marge = 1e-4
    for jour in derniers_jours(3, actif["pv_mwc"]):
        x, revenus, indicateurs = moteur.simuler_jour(actif, HYP, jour, mode)
        fcr, hausse, baisse = (x[reserve][np.array(jour["blocs"])] for reserve in RESERVES)
        livre_hausse = jour["reel"]["tau_up"] * hausse - x["non_livre_hausse"]
        livre_baisse = jour["reel"]["tau_dn"] * baisse - x["non_livre_baisse"]
        assert livre_hausse.min() >= -marge
        assert livre_baisse.min() >= -marge
        assert x["soc"].min() >= soc_min - marge
        assert x["soc"].max() <= soc_max + marge
        # onduleur, puis raccordement, réserves comprises
        batterie = x["decharge"] - x["charge"]
        assert (batterie + fcr + hausse).max() <= puissance + marge
        assert (-batterie + fcr + baisse).max() <= puissance + marge
        site = batterie + x["pv"]
        assert (site + fcr + hausse).max() <= export_max + marge
        assert (fcr + baisse - site).max() <= import_max + marge
        # le physique correspond aux positions de marché, aux écarts près
        positions = x["position_da"] + x["vente_id"] - x["achat_id"] + x["surplus"] - x["manque"]
        assert np.allclose(site, positions, atol=marge)
        # le SoC suit les flux
        flux = 0.25 * (eta * (x["charge"] + livre_baisse) - (x["decharge"] + livre_hausse) / eta)
        soc = (soc_min + soc_max) / 2 + np.cumsum(flux)
        soc[-1] += 0.25 * (x["rachat_final"] - x["cession_finale"])[-1]
        assert np.allclose(soc, x["soc"], atol=1e-3)
        # l'énergie promise derrière les réserves est là
        promise = (fcr * moteur.H_FCR + hausse * moteur.H_AFRR) / eta
        assert (x["soc"] - soc_min + x["reservoir"] >= promise - marge).all()
        assert indicateurs["cycles"] <= actif["cycles_max_jour"] + marge
        assert np.isfinite(revenus).all()


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"cycles_max_jour": 1},
        {"energie_mwh": 40, "export_mw": 6, "import_mw": 4},
        {"energie_mwh": 10, "pv_mwc": 5},
    ],
)
def test_toujours_soluble(client, params):
    """Le réajustement par pas ne bute pas sur un arrondi, quels que soient l'actif et le scénario."""
    actif = Actif(**params).model_dump()
    for jour in derniers_jours(4, actif["pv_mwc"]):
        for tirage in [None, *execution.tirages(3), execution.niveau(0.1)]:
            joue = moteur.scenario(jour, tirage) if tirage else jour
            for mode in ("central", "prudent"):
                programme, revenus, _ = moteur.simuler_jour(actif, HYP, joue, mode)
                assert np.isfinite(revenus).all()
                assert programme["soc"].min() >= actif["soc_min"] * actif["energie_mwh"] - 1e-3


def test_offres_refusees(client):
    """Une réserve payée sous le prix demandé est perdue ; à seuil nul, tout est retenu."""
    actif, jour = Actif().model_dump(), derniers_jours(1)[0]
    bas = {serie: jour["prevu"][serie] * 0.4 for serie in SERIES_RESERVES}
    jour = jour | {"reel": jour["reel"] | bas}
    refuse, revenus, _ = moteur.simuler_jour(actif, HYP | {"seuil_offre": 0.5}, jour)
    retenu, _, _ = moteur.simuler_jour(actif, HYP | {"seuil_offre": 0}, jour)
    assert max(refuse[reserve].max() for reserve in RESERVES) < 1e-6
    assert abs(revenus[2:4]).sum() < 1e-6
    assert sum(retenu[reserve].max() for reserve in RESERVES) > 1


def test_saturation_des_reserves(client):
    """La part obtenue réduit les réserves vendues d'autant ; à zéro il ne reste que l'énergie."""
    actif, jour = Actif().model_dump(), derniers_jours(1)[0]
    (tout, r_tout, _), (tiers, r_tiers, _), (rien, r_rien, _) = (
        moteur.simuler_jour(actif, HYP | {"acces_reserves": part, "seuil_offre": 0}, jour) for part in (1, 0.3, 0)
    )
    assert 0 < reserves_vendues(tiers) < reserves_vendues(tout)
    assert reserves_vendues(rien) < 1e-6
    assert tiers["fcr"].max() <= 0.3 * HYP["part_max_fcr"] * actif["puissance_mw"] + 1e-6
    energie_seule, _, _ = moteur.simuler_jour(actif | {"marches": ["DA", "ID"]}, HYP, jour)
    assert abs(energie_seule["position_da"] - rien["position_da"]).max() < 1e-4
    assert r_tout.sum() > r_tiers.sum() > r_rien.sum()


def test_plafond_des_achats(client, reponse_http):
    """En moyenne, une batterie du parc ne vend pas plus de réserve que RTE n'en achète par MW installé."""
    date = marche.dates("FR")[-2]
    instants = [int(t) for t in marche.charger("FR")[0][date]["ts"]]
    reponse_http(
        [
            {"datemiseenservice_date": None, "kw": 1e6},
            {"datemiseenservice_date": f"{date}T00:00:00+00:00", "kw": 1.5e6},
            {"datemiseenservice_date": "2999-01-01", "kw": 9e9},
        ]
    )
    assert marche.synchroniser_registre() > 0
    assert marche.synchroniser_registre() == 0
    for serie, mw in (("q_fcr", 250), ("q_up", 500), ("q_dn", 125)):
        marche.ecrire("FR", serie, instants, [mw] * len(instants), "essai")
    hier, jour = marche.preparer("FR", [date - dt.timedelta(days=1), date], HYP)
    assert hier["plafonds"]["up"] == pytest.approx([0.7] * 6)  # 1 000 MW la veille, volume habituel
    assert [jour["plafonds"][serie][0] for serie in SERIES_RESERVES] == pytest.approx([0.1, 0.2, 0.05])

    cher = {serie: np.full(96, 90.0) for serie in SERIES_RESERVES}
    jour = jour | {"reel": jour["reel"] | cher, "prevu": jour["prevu"] | cher}
    actif, part = Actif().model_dump(), marche.PART_BATTERIES

    def parts_vendues(limite):
        programme, _, _ = moteur.simuler_jour(actif, HYP | {"limite_reserves": limite}, jour)
        return [programme[reserve].max() / actif["puissance_mw"] for reserve in RESERVES]

    assert parts_vendues("parc") == pytest.approx([0.1, 0.2, 0.05], abs=1e-6)
    assert parts_vendues("mesuree") == pytest.approx([0.1, 0.2 * part["up"], 0.05 * part["dn"]], abs=1e-6)
    assert parts_vendues("aucune")[1] > 0.2
    assert marche.preparer("FR", [date], HYP)[0]["plafonds"] is not None
    niveaux = etudes.repere("FR", 2, 10.0, HYP, 2, 2)["niveaux"]
    assert [n["niveau"] for n in niveaux] == list(etudes.LIMITES)
    aucune, parc, mesuree = (n["reserves"] for n in niveaux)
    assert aucune >= parc > mesuree > 0


def test_reserves_sans_prix_exclues(client):
    """Hors de France, une réserve ne compte que si ses prix sont importés, sauf demande contraire."""
    jours, _ = marche.charger("FR")
    instants = [int(t) for jour in jours.values() for t in jour["ts"]]
    marche.ecrire("BE", "da", instants, [float(p) for jour in jours.values() for p in jour["da"]], "essai")
    date, actif = marche.dates("BE")[-1:], Actif(zone="BE").model_dump()

    def revenus(**hypotheses):
        jour = marche.preparer("BE", date, HYP)[0]
        return moteur.simuler_jour(actif, HYP | hypotheses, jour)[1].sum(1)

    assert abs(revenus()[2:5]).sum() < 1e-6
    assert revenus()[0] > 0
    assert revenus(limite_reserves="aucune")[2:4].sum() > 0
    marche.ecrire("BE", "fcr", instants, [30.0] * len(instants), "Import")
    assert revenus()[2] > 0
    assert abs(revenus()[3:5]).sum() < 1e-6
    assert etudes.repere("BE", 2, 10.0, HYP, 2, 2)["niveaux"] == []


@pytest.mark.parametrize("hausse, baisse", [(1.0, 0.0), (0.0, 1.0)])
def test_activations_extremes(client, hausse, baisse):
    """Une activation à 100 % toute la journée reste soluble et coûte des écarts, sans intraday pour se couvrir."""
    actif = Actif(marches=["DA", "aFRR"], energie_mwh=10).model_dump()
    jour = derniers_jours(1)[0]
    taux = {"tau_up": np.full(len(jour["ts"]), hausse), "tau_dn": np.full(len(jour["ts"]), baisse)}
    x, revenus, _ = moteur.simuler_jour(actif, HYP, jour | {"reel": jour["reel"] | taux})
    assert np.isfinite(revenus).all()
    assert x["soc"].min() >= 0
    ecarts = ("non_livre_hausse", "non_livre_baisse", "reservoir", "surplus", "manque")
    assert sum(x[ecart] for ecart in ecarts).sum() > 0


def test_plan_sans_fuite(client):
    """Changer les prix et activations du jour J ne change pas le plan de J."""
    jours, _ = marche.charger("FR")
    date = marche.dates("FR")[-3]
    avant, intact = derniers_jours(3)[0], dict(jours[date])
    assert avant["date"] == date
    try:
        jours[date].update({serie: np.full(96, 500.0) for serie in SERIES_RESERVES})
        jours[date].update(tau_up=np.ones(96), act_up=np.full(96, 900.0))
        apres = derniers_jours(3)[0]
    finally:
        jours[date].clear()
        jours[date].update(intact)
    assert (apres["reel"]["fcr"] == 500).all()
    for serie in ("da", "fcr", "up", "dn", "tau_up", "tau_dn", "act_up", "act_dn"):
        assert np.allclose(avant["prevu"][serie], apres["prevu"][serie]), serie


def test_intraday_sans_fuite(client):
    """Les décisions des 4 premières heures ne dépendent pas de ce qui arrive ensuite."""
    actif, jour = Actif().model_dump(), derniers_jours(1)[0]
    reel = jour["reel"]

    def change_apres_4_h(serie, valeur):
        return np.r_[reel[serie][:16], np.full(len(reel[serie]) - 16, valeur)]

    suite = {serie: change_apres_4_h(serie, v) for serie, v in (("tau_up", 0.9), ("act_up", 700.0), ("act_dn", -300.0))}
    x, y = (moteur.simuler_jour(actif, HYP, j)[0] for j in (jour, jour | {"reel": reel | suite}))
    for variable in ("charge", "decharge", "vente_id", "achat_id", "position_da"):
        assert np.allclose(x[variable][:16], y[variable][:16], atol=1e-5), variable


def test_ordre_des_cas(client):
    actif = Actif(cout_usage=0).model_dump()
    for jour in derniers_jours(8):
        plafond, central, prudent = (moteur.simuler_jour(actif, HYP, jour, mode)[1].sum() for mode in etudes.MODES)
        assert plafond >= max(central, prudent) - 1e-3


def test_arbitrage_calcul_a_la_main(client):
    """Prix à 0 puis 100 : 1 MW, 1 MWh, rendement 1, une demi-charge à acheter puis à revendre."""
    actif = Actif(
        puissance_mw=1,
        energie_mwh=1,
        rendement=1,
        soc_min=0,
        soc_max=1,
        disponibilite=1,
        marches=["DA"],
        frais_mwh=0,
        tarif_soutirage=0,
        cout_usage=0,
        cycles_max_jour=6,
    ).model_dump()
    jour = derniers_jours(1)[0]
    prix = np.r_[np.zeros(48), np.full(48, 100.0)]
    jour = jour | {"reel": jour["reel"] | {"da": prix}, "blocs": [i // 16 for i in range(96)], "pv": np.zeros(96)}
    # achat de 0,5 MWh à 0 €, vente de 1 MWh à 100 €, rachat de 0,5 MWh à 100 € pour revenir à mi-charge
    assert moteur.simuler_jour(actif, HYP, jour, "plafond")[1].sum() == pytest.approx(50, abs=1e-3)


def test_jour_de_changement_d_heure(client):
    jour = marche.preparer("FR", [dt.date(2026, 10, 25)], HYP)[0]
    assert len(jour["ts"]) == 100
    assert np.isfinite(moteur.simuler_jour(Actif().model_dump(), HYP, jour)[1]).all()
