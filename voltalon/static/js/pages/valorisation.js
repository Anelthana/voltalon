/* Valorisation : flux sur la durée de vie, rentabilité et risques de l'actif choisi. */
import { envoyer } from "../api.js";
import { bloc, h, legendeSous } from "../dom.js";
import { etude, finance } from "../etat.js";
import { eurosCourts, milliers, nombre, parAn, pourcent } from "../format.js";
import { avisPrixModelises, calculer, formulaireFinance, SCENARIOS } from "../formulaires.js";
import { barresEmpilees, courbes, tornade } from "../graphes.js";
import { Tr, tr } from "../langue.js";
import { chiffres, enTete, figure, tableau } from "../tableau.js";

const COLONNES_FLUX = {
  energie: "Énergie",
  reserve: "Réserves",
  pv: "PV",
  commission: "Commission",
  opex: "OPEX",
  ebitda: "EBITDA",
  impot: "Impôt",
  investissement: "Augmentation",
  flux_projet: "Flux projet",
  service_dette: "Dette",
  flux_fonds_propres: "Flux fonds propres",
};
const COULEURS_SCENARIOS = ["--DA", "--ID", "--FCR", "--gris"];

function resume({ central, proba_van_positive }) {
  const { tri, van, tri_fonds_propres, retour, capex } = central;
  return chiffres([
    ["TRI projet", pourcent(tri), "après impôt"],
    ["VAN", eurosCourts(van), Tr`à ${pourcent(finance().taux_actualisation)}`],
    ["TRI fonds propres", pourcent(tri_fonds_propres)],
    ["Retour", retour == null ? "au-delà" : nombre(retour, 1) + tr(" ans")],
    ["CAPEX", eurosCourts(capex)],
    ["VAN positive", pourcent(proba_van_positive, 0), "des scénarios"],
  ]);
}

function troisNiveaux({ cas, revenu_mw, revenus }) {
  const resultats = Object.values(cas);
  const ligne = (libelle, cle, format) => [libelle, ...resultats.map((x) => format(x[cle]))];
  return bloc(
    h("h3", {}, "Trois niveaux de revenu"),
    tableau(
      ["", ...Object.keys(cas)],
      [
        ligne("TRI projet", "tri", (x) => pourcent(x)),
        ligne("VAN", "van", eurosCourts),
        ligne("TRI fonds propres", "tri_fonds_propres", (x) => pourcent(x)),
        ligne("Retour, ans", "retour", (x) => nombre(x, 1)),
        ligne("DSCR minimum", "dscr_min", (x) => nombre(x, 2)),
      ],
    ),
    legendeSous(
      Tr`Revenu de l'an 1 : ${eurosCourts(revenu_mw)}/MW, calculé sur ${revenus.jours} jours entre le ${revenus.debut} et le ${revenus.fin}. C'est le revenu simulé ; la rentabilité n'en retient que ${pourcent(finance().taux_realisation, 0)}, réglable dans les hypothèses. Les années suivantes suivent le scénario et la dégradation choisis : ce n'est pas une prévision de prix.`,
    ),
  );
}

function tresorerie({ capex, flux }) {
  const cumul = [-capex];
  for (const { flux_projet } of flux) cumul.push(cumul.at(-1) + flux_projet);
  const annees = cumul.map((_, annee) => annee);
  return figure(
    "Trésorerie cumulée",
    "Projet, avant dette",
    courbes(annees, [{ nom: "Cumul", couleur: "--serie", valeurs: cumul }], {
      etiquette: parAn,
      unite: "€",
      format: eurosCourts,
      largeur: 520,
    }),
    ["Année", "Cumul €"],
    cumul.map((montant, annee) => [annee, montant]),
  );
}

function revenuParScenario({ central, scenarios }) {
  const annees = central.flux.map(({ annee }) => annee);
  const series = Object.entries(SCENARIOS).map(([cle, nom], i) => ({
    nom,
    couleur: COULEURS_SCENARIOS[i],
    valeurs: scenarios[cle].revenus.map(milliers),
    tirets: cle === "uniforme",
  }));
  return figure(
    "Revenu net par MW selon le scénario",
    "Les réserves baissent quand les batteries se multiplient ; le dispatch est ré-optimisé à chaque niveau",
    courbes(annees, series, { etiquette: parAn, unite: "k€/MW", min: 0, format: (x) => nombre(x) }),
    ["Année", ...Object.values(SCENARIOS)],
    annees.map((annee, i) => [annee, ...Object.keys(SCENARIOS).map((cle) => scenarios[cle].revenus[i])]),
  );
}

function rentabiliteParScenario({ scenarios, recent }) {
  const retenu = finance().scenario;
  const ligne = (nom, { tri, van, retour, dscr_min }) => [
    nom,
    pourcent(tri),
    eurosCourts(van),
    nombre(retour, 1),
    nombre(dscr_min, 2),
  ];
  const lignes = Object.entries(SCENARIOS).map(([cle, nom]) =>
    ligne(tr(nom) + (cle === retenu ? tr(" (retenu)") : ""), scenarios[cle]),
  );
  let explication = tr(
    "Les vitesses de saturation et les planchers (20 à 40 % du niveau de départ) sont des hypothèses de Voltalon.",
  );
  if (recent) {
    lignes.push(ligne("Réserves figées au niveau des 60 derniers jours", recent));
    explication += Tr` Les 60 derniers jours, les réserves ont valu ${pourcent(recent.niveau, 0)} de leur moyenne sur un an.`;
  }
  return bloc(
    h("h3", {}, "Rentabilité selon le scénario"),
    tableau(["Scénario", "TRI projet", "VAN", "Retour, ans", "DSCR minimum"], lignes),
    legendeSous(explication),
  );
}

function revenusParAnnee({ flux }) {
  const serie = (nom, couleur, cle) => ({ nom, couleur, valeurs: flux.map((x) => x[cle]) });
  const series = [
    serie("Énergie, coûts déduits", "--DA", "energie"),
    serie("Réserves", "--ID", "reserve"),
    serie("PV", "--PV", "pv"),
  ];
  return figure(
    "Revenus nets par année",
    "Énergie et réserves après dégradation et érosion",
    barresEmpilees(
      flux.map(({ annee }) => annee),
      series.filter(({ valeurs }) => valeurs.some(Boolean)),
      { etiquette: parAn },
    ),
    ["Année", "SoH", ...Object.values(COLONNES_FLUX)],
    flux.map((x) => [x.annee, x.soh, ...Object.keys(COLONNES_FLUX).map((cle) => x[cle])]),
  );
}

function compteDetaille({ flux }) {
  const lignes = flux.map((x) => [
    String(x.annee),
    pourcent(x.soh, 0),
    ...Object.keys(COLONNES_FLUX).map((cle) => nombre(milliers(x[cle]))),
  ]);
  return h(
    "details",
    { class: "bloc" },
    h("summary", {}, "Compte détaillé, en k€"),
    tableau(["Année", "SoH", ...Object.values(COLONNES_FLUX)], lignes),
  );
}

async function resultat() {
  const valeur = await envoyer("/api/valorisation", { ...etude(), finance: finance() });
  const { central, sensibilites } = valeur;
  return [
    resume(valeur),
    avisPrixModelises(valeur.revenus.part_modelisee),
    h("div", { class: "deux" }, troisNiveaux(valeur), tresorerie(central)),
    revenuParScenario(valeur),
    rentabiliteParScenario(valeur),
    figure(
      "Ce qui fait bouger la VAN",
      "Variation par rapport au cas central",
      tornade(sensibilites),
      ["Facteur", "Défavorable", "Favorable"],
      sensibilites.map(({ facteur, bas, haut }) => [facteur, bas, haut]),
    ),
    revenusParAnnee(central),
    compteDetaille(central),
  ];
}

function afficher(page) {
  const zoneResultat = h("div");
  const lancer = () => calculer(zoneResultat, resultat, { bouton });
  const [formulaire, bouton] = formulaireFinance(lancer);
  page.append(
    ...enTete("Valorisation", "Flux sur la durée de vie, rentabilité et risques de l'actif choisi."),
    formulaire,
    zoneResultat,
  );
  lancer();
}

export default { titre: "Valorisation", groupe: "Investir", afficher };
