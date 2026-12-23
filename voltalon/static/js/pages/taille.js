/* Dimensionnement : plusieurs durées de stockage à puissance égale. */
import { envoyer } from "../api.js";
import { h } from "../dom.js";
import { etude, finance } from "../etat.js";
import { eurosCourts, milliers, nombre, pourcent } from "../format.js";
import { calculer, champ, filtres, formulaireFinance } from "../formulaires.js";
import { barresEmpilees, COULEURS, PRODUITS } from "../graphes.js";
import { Tr, tr } from "../langue.js";
import { chiffres, enTete, figure } from "../tableau.js";

const enHeures = (x) => `${nombre(x, x % 1 ? 1 : 0)} h`;

/* La saisie 1; 1,5; 2 donne [1, 1.5, 2]. */
function lireDurees(saisie) {
  const durees = saisie
    .split(";")
    .map((morceau) => +morceau.trim().replace(",", "."))
    .filter((duree) => duree > 0);
  if (!durees.length) throw Error("Indique au moins une durée, par exemple 1; 2; 4.");
  return durees;
}

function resume({ options, meilleure }) {
  const choix = options.find(({ duree }) => duree === meilleure);
  const precision = choix.van > 0 ? "parmi les durées testées" : "toutes les VAN sont négatives";
  return chiffres([
    ["Meilleure VAN", enHeures(choix.duree), precision],
    ["VAN", eurosCourts(choix.van)],
    ["TRI projet", pourcent(choix.tri)],
    ["Revenu an 1", `${eurosCourts(choix.revenu_mw)}/MW`],
  ]);
}

function revenuParDuree(options) {
  const present = (produit) => options.some(({ produits }) => Math.abs(produits[produit]) > 0.5);
  const series = PRODUITS.filter(present).map((produit) => ({
    nom: produit,
    couleur: COULEURS[produit],
    valeurs: options.map(({ produits }) => milliers(produits[produit])),
  }));
  return figure(
    "Revenu de l'an 1 selon la durée",
    "En k€/MW, par marché",
    barresEmpilees(
      options.map(({ duree }) => duree),
      series,
      { etiquette: enHeures, unite: "k€/MW", format: (x) => nombre(x, 1) },
    ),
    ["Durée", ...PRODUITS],
    options.map(({ duree, produits }) => [duree, ...PRODUITS.map((produit) => produits[produit])]),
  );
}

function vanParDuree({ options, jours }) {
  const serie = { nom: "VAN", couleur: "--serie", valeurs: options.map(({ van_mw }) => milliers(van_mw)) };
  return figure(
    "VAN par MW selon la durée",
    Tr`${jours} jours simulés par option`,
    barresEmpilees(
      options.map(({ duree }) => duree),
      [serie],
      { etiquette: enHeures, unite: "k€/MW", hauteur: 240, format: (x) => nombre(x) },
    ),
    ["Durée", "MWh", "CAPEX", "Revenu €/MW", "Cycles/an", "TRI", "VAN", "Retour"],
    options.map((x) => [
      x.duree,
      x.energie_mwh,
      x.capex,
      x.revenu_mw,
      x.cycles_an,
      x.tri == null ? null : pourcent(x.tri),
      x.van,
      x.retour,
    ]),
  );
}

function afficher(page) {
  const zoneResultat = h("div");
  const saisie = h("input", { value: tr("1; 1,5; 2; 3; 4"), "aria-describedby": "aide-duree" });

  async function resultat() {
    const requete = { ...etude(), finance: finance(), durees: lireDurees(saisie.value) };
    const comparaison = await envoyer("/api/dimensionnement", requete);
    return [resume(comparaison), revenuParDuree(comparaison.options), vanParDuree(comparaison)];
  }
  const lancer = () => calculer(zoneResultat, resultat, { bouton });
  const [formulaire, bouton] = formulaireFinance(lancer);

  page.append(
    ...enTete("Dimensionnement", "Compare plusieurs durées de stockage à puissance égale, avec les mêmes hypothèses."),
    filtres(champ("Durées à tester, en heures", saisie)),
    formulaire,
    zoneResultat,
  );
  lancer();
}

export default { titre: "Dimensionnement", groupe: "Investir", afficher };
