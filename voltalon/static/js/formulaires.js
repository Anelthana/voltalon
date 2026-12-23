/* Champs de formulaire, lancement d'un calcul et hypothèses financières. */
import { memoire } from "./api.js";
import { h, note } from "./dom.js";
import { finance } from "./etat.js";
import { pourcent } from "./format.js";
import { Tr, tr } from "./langue.js";

/* Description d'un champ numérique : [clé, libellé, facteur d'affichage, pas]. Un facteur de 100 affiche des %. */
const CHAMPS_FINANCE = [
  ["capex_kwh", "CAPEX énergie, €/kWh"],
  ["capex_kw", "CAPEX puissance, €/kW"],
  ["capex_pv_kwc", "CAPEX solaire, €/kWc"],
  ["opex_kw_an", "OPEX, €/kW/an"],
  ["duree_ans", "Durée, ans", 1, 1],
  ["taux_actualisation", "Taux d'actualisation, %", 100],
  ["niveau_reserves", "Prix des réserves en an 1, % des 12 derniers mois", 100],
  ["erosion_revenus", "Érosion uniforme, %/an (scénario uniforme)", 100],
  ["inflation_opex", "Inflation OPEX, %/an", 100],
  ["degradation_calendaire", "Vieillissement, %/an", 100],
  ["degradation_1000_cycles", "Usure, % par 1 000 cycles", 100],
  ["annee_augmentation", "Année d'augmentation (0 = non)", 1, 1],
  ["cout_augmentation_kwh", "Coût d'augmentation, €/kWh"],
  ["taux_realisation", "Part du revenu simulé vraiment obtenue, %", 100],
  ["commission_optimiseur", "Commission optimiseur, %", 100],
  ["part_dette", "Part de dette, %", 100],
  ["taux_dette", "Taux de la dette, %", 100],
  ["duree_dette", "Durée de la dette, ans", 1, 1],
  ["impot", "Impôt, %", 100],
];

export const SCENARIOS = {
  central: "Saturation en 6 ans",
  rapide: "Saturation en 3 ans",
  lent: "Saturation en 12 ans",
  uniforme: "Érosion uniforme",
};

export const PLAFONDS_RESERVES = { aucune: "Aucun plafond", parc: "Achats de RTE", mesuree: "Part mesurée" };

export const champ = (libelle, controle) => h("label", { class: "champ" }, h("span", {}, libelle), controle);
export const filtres = (...contenu) => h("div", { class: "filtres" }, ...contenu);
export const boutonPrincipal = (libelle, onclick) => h("button", { class: "fort", onclick }, libelle);

const option = (valeur, libelle, choisie) => h("option", { value: valeur, selected: choisie }, libelle);

/* Liste déroulante. options : [[valeur, libellé], ...] */
export function liste(options, valeur, auChangement) {
  return h(
    "select",
    { onchange: (evenement) => auChangement?.(evenement.target.value) },
    options.map(([cle, libelle]) => option(cle, libelle, String(cle) === String(valeur))),
  );
}

/* Liste déroulante d'un formulaire, retrouvée par son nom. */
export function listeNommee(nom, choix, valeur) {
  return h(
    "select",
    { name: nom },
    Object.entries(choix).map(([cle, libelle]) => option(cle, libelle, cle === valeur)),
  );
}

const arrondi = (x) => +x.toFixed(4);
const precis = (x) => +x.toPrecision(12);

/* Champ relié à objet[cle], mis à jour à chaque frappe. */
export function champLie(objet, [cle, libelle, facteur = 1]) {
  const oninput = (evenement) => {
    objet[cle] = precis(+evenement.target.value / facteur);
  };
  return champ(libelle, h("input", { type: "number", step: "any", value: arrondi(objet[cle] * facteur), oninput }));
}

export function champNombre(objet, [cle, libelle, facteur = 1, pas = "any"]) {
  const value = objet[cle] == null ? "" : arrondi(objet[cle] * facteur);
  return champ(libelle, h("input", { type: "number", step: pas, name: cle, value }));
}

/* Valeurs saisies, ramenées à leur unité de calcul ; un champ vide donne null. */
export function lireNombres(formulaire, champs) {
  const valeurs = champs.map(([cle, , facteur = 1]) => {
    const saisie = formulaire.elements[cle].value;
    return [cle, saisie === "" ? null : precis(+saisie / facteur)];
  });
  return Object.fromEntries(valeurs);
}

const dernierCalcul = new WeakMap();

/* Lance un calcul et remplace le contenu de zone par son résultat ; une réponse dépassée est ignorée. */
export async function calculer(zone, calcul, { bouton, attente = "Calcul en cours" } = {}) {
  const numero = Symbol("calcul");
  const encoreUtile = () => dernierCalcul.get(zone) === numero;
  dernierCalcul.set(zone, numero);
  zone.replaceChildren(h("p", { class: "attente", role: "status" }, attente));
  if (bouton) bouton.disabled = true;
  try {
    const resultat = await calcul();
    if (encoreUtile()) zone.replaceChildren(...[resultat].flat(3).filter(Boolean));
  } catch (erreur) {
    const message = h("p", { class: "erreur", role: "alert", style: "white-space:pre-line" }, erreur.message);
    if (encoreUtile()) zone.replaceChildren(message);
  } finally {
    if (bouton) bouton.disabled = false;
  }
}

/* Formulaire des hypothèses financières : [formulaire, bouton]. auCalcul est appelé une fois les valeurs gardées. */
export function formulaireFinance(auCalcul) {
  const actuelles = finance();
  const bouton = boutonPrincipal("Calculer");
  const grille = h(
    "div",
    { class: "grille", style: "margin-top:14px" },
    champ("Scénario long terme", listeNommee("scenario", SCENARIOS, actuelles.scenario)),
    CHAMPS_FINANCE.map((description) => champNombre(actuelles, description)),
  );
  const onsubmit = (evenement) => {
    evenement.preventDefault();
    const scenario = formulaire.elements.scenario.value;
    memoire.ecrire("fin", { ...lireNombres(formulaire, CHAMPS_FINANCE), scenario });
    auCalcul();
  };
  const formulaire = h(
    "form",
    { onsubmit },
    h("details", { class: "bloc" }, h("summary", {}, "Hypothèses financières"), grille),
    h("p", {}, bouton),
  );
  return [formulaire, bouton];
}

/* Avertissement quand une part visible du revenu vient de prix modélisés. */
export function avisPrixModelises({ part, marches }) {
  if (part <= 0.005) return null;
  const concernes = marches.map(tr).join(", ") || "plusieurs marchés";
  return note(
    Tr`${pourcent(part, 0)} du revenu affiché repose sur des prix modélisés (${concernes}). Pour les remplacer, importe tes séries dans la page Données.`,
  );
}
