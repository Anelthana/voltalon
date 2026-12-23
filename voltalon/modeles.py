"""Paramètres d'entrée, validés par pydantic."""

from __future__ import annotations

from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

ZONES = {
    "FR": "France",
    "DE-LU": "Allemagne-Luxembourg",
    "BE": "Belgique",
    "NL": "Pays-Bas",
    "ES": "Espagne",
    "IT-North": "Italie Nord",
    "CH": "Suisse",
    "AT": "Autriche",
    "PL": "Pologne",
}
Zone = Literal["FR", "DE-LU", "BE", "NL", "ES", "IT-North", "CH", "AT", "PL"]
PRODUITS = ["DA", "ID", "FCR", "aFRR capacité", "aFRR énergie", "PV", "Coûts"]


class Actif(BaseModel):
    nom: str = Field("Batterie de référence", min_length=1, max_length=80)
    zone: Zone = "FR"
    puissance_mw: float = Field(10, gt=0, le=2000)
    energie_mwh: float = Field(20, gt=0, le=20000)
    rendement: float = Field(
        0.77, gt=0.4, le=1, description="Rendement aller-retour AC, auxiliaires compris ; mesuré sur le parc français"
    )
    soc_min: float = Field(0.05, ge=0, lt=1)
    soc_max: float = Field(0.95, gt=0, le=1)
    cycles_max_jour: float = Field(1.5, gt=0, le=6)
    disponibilite: float = Field(0.97, gt=0, le=1)
    export_mw: float | None = Field(None, gt=0, description="Limite d'injection, défaut = puissance")
    import_mw: float | None = Field(None, ge=0, description="Limite de soutirage, défaut = puissance")
    pv_mwc: float = Field(0, ge=0, le=5000)
    marches: list[Literal["DA", "ID", "FCR", "aFRR"]] = ["DA", "ID", "FCR", "aFRR"]
    frais_mwh: float = Field(0.5, ge=0, description="Frais de transaction, €/MWh")
    tarif_soutirage: float = Field(4, ge=0, description="Part variable réseau, €/MWh soutiré")
    cout_usage: float = Field(
        15,
        ge=0,
        description="Gain minimal pour décharger, €/MWh. 15 redonne les cycles des vraies batteries "
        "(validation/france.py) ; l'usure seule vaut environ 8",
    )

    @model_validator(mode="after")
    def _bornes(self) -> Self:
        if self.soc_max - self.soc_min < 0.1:
            raise ValueError("La plage de SoC utile doit couvrir au moins 10 % de l'énergie")
        return self


class Hypotheses(BaseModel):
    """Marchés sans source ouverte : valeurs modélisées, à remplacer par import."""

    fcr_eur_mw_h: float = Field(8, ge=0)
    afrr_hausse_eur_mw_h: float = Field(11, ge=0)
    afrr_baisse_eur_mw_h: float = Field(8, ge=0)
    taux_activation: float = Field(0.08, ge=0, le=0.6)
    prime_activation: float = Field(35, ge=0, description="Écart au prix DA lors d'une activation, €/MWh")
    part_max_fcr: float = Field(0.3, ge=0, le=1, description="Part de la puissance retenue en FCR")
    part_max_afrr: float = Field(0.5, ge=0, le=1, description="Part de la puissance retenue en aFRR")
    acces_reserves: float = Field(
        1,
        ge=0,
        le=1,
        description="Part des réserves visées que la batterie obtient ; moins de 1 quand le marché sature",
    )
    limite_reserves: Literal["aucune", "parc", "mesuree"] = Field(
        "parc",
        description="parc : achats de RTE rapportés à la puissance de toutes les batteries, "
        "soit le maximum possible en moyenne ; mesuree : aFRR réduite à ce que semblent livrer "
        "les batteries du réseau de transport ; aucune : pas de plafond. Hors de France, "
        "une réserve sans prix importé est exclue, sauf avec aucune",
    )
    seuil_offre: float = Field(
        0.25,
        ge=0,
        le=1,
        description="Prix demandé pour une réserve, en part du prix attendu ; refusée si le marché "
        "paie moins. 0,25 redonne l'aFRR livrée par les vraies batteries",
    )
    volatilite_id: float = Field(0.25, ge=0, le=2, description="Écart ID/DA, en part de l'écart-type du jour")
    clairvoyance_id: float = Field(0.5, ge=0, le=1, description="Part de l'écart ID/DA que l'opérateur anticipe")
    liquidite_id: float = Field(0.5, ge=0, le=1, description="Part de la puissance négociable en intraday")


class Finance(BaseModel):
    capex_kwh: float = Field(230, ge=0)
    capex_kw: float = Field(160, ge=0)
    capex_pv_kwc: float = Field(650, ge=0)
    opex_kw_an: float = Field(12, ge=0)
    duree_ans: int = Field(15, ge=1, le=40)
    taux_actualisation: float = Field(0.08, ge=0, le=0.5)
    inflation_opex: float = Field(0.02, ge=-0.05, le=0.2)
    scenario: Literal["rapide", "central", "lent", "uniforme"] = "central"
    niveau_reserves: float = Field(
        1, ge=0, le=1.5, description="Prix des réserves en an 1, en part des 12 derniers mois"
    )
    erosion_revenus: float = Field(0.03, ge=-0.1, le=0.5, description="Baisse annuelle, scénario uniforme seulement")
    degradation_calendaire: float = Field(0.012, ge=0, le=0.2)
    degradation_1000_cycles: float = Field(0.035, ge=0, le=0.5)
    annee_augmentation: int = Field(0, ge=0, le=40, description="0 = pas d'augmentation")
    cout_augmentation_kwh: float = Field(130, ge=0)
    taux_realisation: float = Field(
        0.8,
        gt=0,
        le=1.2,
        description="Part du revenu simulé réellement obtenue ; 0,80 est le coefficient publié par Modo",
    )
    commission_optimiseur: float = Field(0.15, ge=0, le=0.6)
    part_dette: float = Field(0.6, ge=0, le=0.95)
    taux_dette: float = Field(0.05, ge=0, le=0.3)
    duree_dette: int = Field(10, ge=1, le=30)
    impot: float = Field(0.25, ge=0, le=0.6)


class Offre(BaseModel):
    nom: str = Field(min_length=1, max_length=80)
    type: Literal["fixe", "plancher", "partage"]
    fixe_eur_mw_an: float = Field(0, ge=0)
    part_proprietaire: float = Field(1, ge=0, le=1, description="Part au-dessus du plancher, ou part totale")
    duree_ans: int = Field(7, ge=1, le=30)
    indexation: float = Field(0, ge=-0.1, le=0.2)
    dispo_garantie: float = Field(0.97, gt=0, le=1)
    penalite: float = Field(1, ge=0, le=5, description="% de loyer perdu par % de disponibilité manquante")
