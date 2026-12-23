/* Offres de tolling : des contrats différents, ramenés au même revenu annuel par MW. */
import { envoyer, memoire } from "../api.js";
import { bloc, h } from "../dom.js";
import { etude, finance } from "../etat.js";
import { eurosCourts, pourcent } from "../format.js";
import { avisPrixModelises, boutonPrincipal, calculer, champ, champLie, filtres, liste } from "../formulaires.js";
import { intervalles } from "../graphes.js";
import { Tr, tr } from "../langue.js";
import { chiffres, enTete, figure, tableau } from "../tableau.js";

const TYPES = [
  ["fixe", "Loyer fixe"],
  ["plancher", "Plancher et partage"],
  ["partage", "Partage seul"],
];
const CHAMPS = [
  ["fixe_eur_mw_an", "Loyer ou plancher, €/MW/an"],
  ["part_proprietaire", "Part du propriétaire, %", 100],
  ["duree_ans", "Durée, ans"],
  ["indexation", "Indexation, %/an", 100],
  ["dispo_garantie", "Disponibilité garantie, %", 100],
  ["penalite", "Pénalité, % par point"],
];
const HORIZONS = [7, 10, 15, 20];
const OFFRE_TYPE = {
  type: "fixe",
  fixe_eur_mw_an: 90000,
  part_proprietaire: 1,
  duree_ans: 7,
  indexation: 0,
  dispo_garantie: 0.97,
  penalite: 1,
};
const OFFRES_DE_DEPART = [
  { ...OFFRE_TYPE, nom: "Offre A, loyer fixe", fixe_eur_mw_an: 95000 },
  {
    ...OFFRE_TYPE,
    nom: "Offre B, plancher et partage",
    type: "plancher",
    fixe_eur_mw_an: 70000,
    part_proprietaire: 0.6,
    indexation: 0.01,
  },
];

function resume(offres) {
  const [meilleure] = offres;
  const [plusSure] = [...offres].sort((a, b) => b.p10 - a.p10);
  return chiffres([
    ["Meilleur revenu médian", meilleure.nom, eurosCourts(meilleure.p50) + tr("/MW/an")],
    ["Meilleur cas bas", plusSure.nom, Tr`P10 : ${eurosCourts(plusSure.p10)}/MW/an`],
  ]);
}

function comparaison(offres, horizon) {
  const lignes = offres.map((x) => [
    x.nom,
    ...[x.p10, x.p50, x.p90, x.ecart_marche].map(eurosCourts),
    pourcent(x.part_garantie, 0),
  ]);
  return [
    figure(
      "Revenu équivalent du propriétaire",
      Tr`En €/MW/an sur ${horizon} ans : contrat, puis vente au marché. Barre de P10 à P90, point au P50.`,
      intervalles(offres),
      ["Offre", "P10", "P50", "P90", "Écart au marché", "Part garantie", "VAN P50 €/MW"],
      offres.map((x) => [x.nom, x.p10, x.p50, x.p90, x.ecart_marche, pourcent(x.part_garantie, 0), x.van_p50]),
    ),
    bloc(tableau(["Offre", "P10", "P50", "P90", "Écart au marché", "Part garantie"], lignes)),
  ];
}

function afficher(page) {
  const zoneResultat = h("div");
  const zoneOffres = h("div");
  const offres = memoire.lire("offres", structuredClone(OFFRES_DE_DEPART));
  let horizon = 10;

  function formulaireOffre(offre) {
    const nom = h("input", {
      value: tr(offre.nom),
      maxLength: 80,
      oninput: (evenement) => {
        offre.nom = evenement.target.value;
      },
    });
    const type = liste(TYPES, offre.type, (valeur) => {
      offre.type = valeur;
    });
    const retirer = () => {
      offres.splice(offres.indexOf(offre), 1);
      dessinerOffres();
    };
    return h(
      "fieldset",
      { class: "bloc" },
      h(
        "div",
        { class: "grille" },
        champ("Nom", nom),
        champ("Type", type),
        CHAMPS.map((description) => champLie(offre, description)),
        h("button", { type: "button", onclick: retirer }, "Retirer"),
      ),
    );
  }
  const dessinerOffres = () => zoneOffres.replaceChildren(...offres.map(formulaireOffre));
  const ajouter = () => {
    offres.push({ nom: Tr`Offre ${offres.length + 1}`, ...OFFRE_TYPE });
    dessinerOffres();
  };

  async function resultat() {
    if (!offres.length) throw Error("Ajoute au moins une offre.");
    memoire.ecrire("offres", offres);
    const reponse = await envoyer("/api/tolling", { ...etude(), finance: finance(), offres, horizon });
    return [resume(reponse.offres), avisPrixModelises(reponse.part_modelisee), ...comparaison(reponse.offres, horizon)];
  }
  const lancer = () => calculer(zoneResultat, resultat, { bouton });
  const bouton = boutonPrincipal("Comparer", () => lancer());
  const choixHorizon = liste(
    HORIZONS.map((annees) => [annees, annees + tr(" ans")]),
    horizon,
    (valeur) => {
      horizon = +valeur;
    },
  );

  page.append(
    ...enTete(
      "Offres de tolling",
      "Ramène des contrats différents à une même mesure : le revenu annuel équivalent du propriétaire, par MW.",
    ),
    zoneOffres,
    filtres(h("button", { onclick: ajouter }, "Ajouter une offre"), champ("Horizon commun", choixHorizon), bouton),
    zoneResultat,
  );
  dessinerOffres();
  lancer();
}

export default { titre: "Offres de tolling", groupe: "Investir", afficher };
