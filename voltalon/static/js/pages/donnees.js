/* Données : origine de chaque prix, imports et hypothèses des marchés non observés. */
import { envoyer, memoire } from "../api.js";
import { bloc, h, note, paragraphe } from "../dom.js";
import { actif, actualiserServeur, etat, hypotheses, rafraichir } from "../etat.js";
import { nombre } from "../format.js";
import {
  boutonPrincipal,
  calculer,
  champ,
  champNombre,
  filtres,
  lireNombres,
  liste,
  listeNommee,
  PLAFONDS_RESERVES,
} from "../formulaires.js";
import { Tr, tr } from "../langue.js";
import { enTete, tableau } from "../tableau.js";

const EN_COURS = "en cours";
const DELAI_SUIVI_MS = 1500;
const NOMS_SERIES = {
  fcr: "FCR",
  up: "aFRR hausse",
  dn: "aFRR baisse",
  act_up: "Énergie aFRR hausse",
  act_dn: "Énergie aFRR baisse",
  tau_up: "Part activée hausse",
  tau_dn: "Part activée baisse",
  bat_c: "Charge du parc",
  bat_d: "Décharge du parc",
  q_fcr: "FCR achetée",
  q_up: "aFRR hausse achetée",
  q_dn: "aFRR baisse achetée",
  parc: "Puissance du parc",
  id: "Intraday",
  da: "Day-ahead",
};
const CHAMPS_HYPOTHESES = [
  ["fcr_eur_mw_h", "FCR, €/MW/h"],
  ["afrr_hausse_eur_mw_h", "aFRR hausse, €/MW/h"],
  ["afrr_baisse_eur_mw_h", "aFRR baisse, €/MW/h"],
  ["taux_activation", "Taux d'activation aFRR, %", 100],
  ["prime_activation", "Écart d'activation au DA, €/MWh"],
  ["part_max_fcr", "Puissance max. en FCR, %", 100],
  ["part_max_afrr", "Puissance max. en aFRR, %", 100],
  ["acces_reserves", "Réserves obtenues (saturation), %", 100],
  ["seuil_offre", "Prix demandé en réserve, % du prix attendu", 100],
  ["volatilite_id", "Volatilité ID/DA, %", 100],
  ["liquidite_id", "Puissance négociable en ID, %", 100],
  ["clairvoyance_id", "Écart ID/DA anticipé, %", 100],
];

function libelleChargement(chargement, dejaCharge) {
  if (chargement?.etat === EN_COURS) return "Chargement…";
  return dejaCharge ? "Actualiser" : "Charger les prix";
}

/* Une ligne pour le prix day-ahead du pays, avec son bouton, puis une ligne par autre série connue. */
function lignesDuPays([zone, nom], auChargement) {
  const series = etat.serveur.couverture.filter((x) => x.zone === zone);
  const prix = series.find(({ serie }) => serie === "da");
  const chargement = etat.serveur.synchronisation[zone];
  const erreur = chargement?.etat === "erreur" ? h("span", { style: "color:var(--erreur)" }, chargement.detail) : null;
  const bouton = h(
    "button",
    { class: "mini", disabled: chargement?.etat === EN_COURS, onclick: () => auChargement(zone) },
    libelleChargement(chargement, Boolean(prix)),
  );
  const autres = series
    .filter(({ serie }) => serie !== "da")
    .map((x) => ["", NOMS_SERIES[x.serie], x.source, x.debut, x.fin, nombre(x.points), ""]);
  const origine = erreur || prix?.source || "non chargé";
  return [[nom, "Day-ahead", origine, prix?.debut, prix?.fin, prix ? nombre(prix.points) : null, bouton], ...autres];
}

/* Tableau des prix disponibles, relu tant qu'un chargement est en cours : { zone, suivre }. */
function prixDisponibles() {
  const zone = h("div");
  let minuterie;

  function dessiner() {
    const lignes = Object.entries(etat.serveur.zones).flatMap((pays) => lignesDuPays(pays, demander));
    zone.replaceChildren(tableau(["Pays", "Série", "Origine", "Du", "Au", "Points", ""], lignes, 3));
  }
  async function suivre() {
    clearTimeout(minuterie);
    await actualiserServeur();
    if (!zone.isConnected) return;
    dessiner();
    const enCours = Object.values(etat.serveur.synchronisation).some((x) => x.etat === EN_COURS);
    if (enCours) minuterie = setTimeout(suivre, DELAI_SUIVI_MS);
  }
  async function demander(pays) {
    await envoyer("/api/donnees/synchroniser", { zone: pays });
    suivre();
  }
  dessiner();
  return { zone, suivre };
}

function blocImport(apresImport) {
  const resultat = h("div", { role: "status" });
  const fichier = h("input", { type: "file", accept: ".csv,text/csv" });
  let { zone } = actif();
  let serie = "fcr";

  async function importer() {
    const [choisi] = fichier.files;
    if (!choisi) throw Error("Choisis un fichier CSV.");
    const { points } = await envoyer("/api/donnees/importer", { zone, serie, csv: await choisi.text() });
    await apresImport();
    return note(Tr`${nombre(points)} quarts d'heure importés.`);
  }
  const bouton = boutonPrincipal("Importer", () =>
    calculer(resultat, importer, { bouton, attente: "Import en cours" }),
  );
  const choixPays = liste(Object.entries(etat.serveur.zones), zone, (valeur) => {
    zone = valeur;
  });
  const choixSerie = liste(Object.entries(etat.serveur.series), serie, (valeur) => {
    serie = valeur;
  });
  return bloc(
    h("h3", {}, "Importer une série"),
    paragraphe(
      "CSV avec les colonnes horodatage (ISO, heure de Paris par défaut) et valeur. Une journée complète remplace les prix modélisés de ce jour. Tes imports passent avant les prix chargés automatiquement.",
    ),
    filtres(champ("Pays", choixPays), champ("Série", choixSerie), champ("Fichier", fichier), bouton),
    resultat,
  );
}

function blocHypotheses() {
  const statut = h("p", { role: "status" });
  const actuelles = hypotheses();
  const onsubmit = (evenement) => {
    evenement.preventDefault();
    const limite_reserves = formulaire.elements.limite_reserves.value;
    memoire.ecrire("hyp", { ...lireNombres(formulaire, CHAMPS_HYPOTHESES), limite_reserves });
    statut.textContent = tr("Hypothèses enregistrées. Elles s'appliquent aux prochains calculs.");
  };
  const revenirAuDepart = () => {
    memoire.ecrire("hyp", {});
    rafraichir();
  };
  const plafond = listeNommee("limite_reserves", PLAFONDS_RESERVES, actuelles.limite_reserves);
  const formulaire = h(
    "form",
    { onsubmit },
    h(
      "div",
      { class: "grille" },
      champ("Plafond des réserves", plafond),
      CHAMPS_HYPOTHESES.map((description) => champNombre(actuelles, description)),
    ),
    h(
      "p",
      { class: "filtres", style: "margin:14px 0 0" },
      h("button", { class: "fort" }, "Enregistrer"),
      h("button", { type: "button", onclick: revenirAuDepart }, "Valeurs de départ"),
    ),
  );
  return bloc(
    h("h3", {}, "Hypothèses des marchés modélisés"),
    paragraphe(
      "Elles servent seulement là où aucun prix réel n'est disponible : intraday et capacité aFRR française avant 2026. Hors de France, les réserves sans prix importé sont exclues, sauf si tu choisis « Aucun plafond ». Ce sont des ordres de grandeur, pas des prix observés. Les limites de puissance, la part des réserves obtenue et le prix demandé s'appliquent partout.",
    ),
    formulaire,
    statut,
  );
}

function afficher(page) {
  const prix = prixDisponibles();
  page.append(
    ...enTete("Données", "Origine de chaque prix, imports et hypothèses des marchés non observés."),
    bloc(
      h("h3", {}, "Prix disponibles"),
      paragraphe(
        "Day-ahead : Energy-Charts (Fraunhofer ISE), licence CC BY 4.0, données Bundesnetzagentur | SMARD.de. Batteries françaises : RTE, éCO2mix, Licence Ouverte 2.0. FCR, capacité et énergie aFRR en France : RTE, portail Services, capacités converties en €/MW/h ; l'aFRR est publiée en continu depuis janvier 2026. Les prix se mettent à jour à chaque lancement.",
      ),
      prix.zone,
    ),
    blocImport(prix.suivre),
    blocHypotheses(),
  );
  prix.suivre();
}

export default { titre: "Données", groupe: "Régler", afficher };
