/* Audit de performance : revenus réels d'une batterie, face à ce qu'elle pouvait obtenir. */
import { envoyer } from "../api.js";
import { bloc, h, note, paragraphe } from "../dom.js";
import { etude } from "../etat.js";
import { eurosCourts, jourCourt, pourcent } from "../format.js";
import { avisPrixModelises, boutonPrincipal, calculer, champ } from "../formulaires.js";
import { carteDeChaleur, cascade, courbes } from "../graphes.js";
import { ANGLAIS, Tr, tr } from "../langue.js";
import { chiffres, enTete, figure, tableau, telechargerClasseur } from "../tableau.js";

const JOURS = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"];
const BLOCS = ["0-4 h", "4-8 h", "8-12 h", "12-16 h", "16-20 h", "20-24 h"];
const EXEMPLE_DE_FORMAT =
  "horodatage;produit;volume_mwh;revenu_eur\n2026-11-01T00:00;da;5;412.50\n2026-11-01T04:00;indispo;40;0";
const PRODUITS_ANGLAIS = {
  afrr_capacite: "afrr_capacity",
  afrr_energie: "afrr_energy",
  couts: "costs",
  indispo: "outage",
};

/* En anglais, le registre d'exemple prend les noms anglais, que le serveur accepte aussi. */
function traduireRegistre(csv) {
  if (!ANGLAIS) return csv;
  return csv
    .replace("horodatage;produit;volume_mwh;revenu_eur", "timestamp;product;volume_mwh;revenue_eur")
    .replace(/;(afrr_capacite|afrr_energie|couts|indispo);/g, (_, produit) => `;${PRODUITS_ANGLAIS[produit]};`);
}

function cumuler(valeurs) {
  let total = 0;
  return valeurs.map((x) => {
    total += x;
    return total;
  });
}

function resume({ taux, jours, eur_mw_an, realise, repere, disponibilite }) {
  const surLaPeriode = (montant) => eurosCourts(montant) + tr(" sur la période");
  const parMw = (montant) => eurosCourts(montant) + tr("/MW/an");
  return chiffres([
    ["Réalisé / repère", pourcent(taux, 0), Tr`${jours} jours`],
    ["Réalisé", parMw(eur_mw_an.realise), surLaPeriode(realise)],
    ["Repère", parMw(eur_mw_an.repere), surLaPeriode(repere)],
    ["Disponibilité", pourcent(disponibilite)],
    ["Écart annualisé", eurosCourts(((repere - realise) * 365) / jours), "à récupérer au mieux"],
  ]);
}

function exporterTout({ cascade: etapes, produits, semaine, actions }) {
  return telechargerClasseur("audit-voltalon", [
    ["Synthèse", etapes.map((x) => [x.nom, x.valeur])],
    [
      "Marchés",
      [["Marché", "Repère", "Réalisé", "Écart"], ...produits.map((x) => [x.produit, x.repere, x.realise, x.ecart])],
    ],
    ["Jours", [["Jour", "Repère", "Réalisé"], ...semaine.map((x) => [x.jour, x.repere, x.realise])]],
    ["Actions", [["Sujet", "Action", "Gain €/an"], ...actions.map((x) => [x.sujet, x.action, x.gain_an])]],
  ]);
}

function listeDesActions(audit) {
  const lignes = audit.actions.map(({ sujet, action, gain_an }, i) => [
    i + 1,
    sujet,
    h("span", {}, action),
    eurosCourts(gain_an) + tr("/an"),
  ]);
  const outils = h(
    "div",
    { class: "outils" },
    h("button", { class: "mini", onclick: () => print() }, "Imprimer ou PDF"),
    h("button", { class: "mini", onclick: () => exporterTout(audit) }, "Classeur complet"),
  );
  return bloc(
    h("div", { class: "tete" }, h("h3", {}, "Actions, par gain possible"), outils),
    paragraphe(
      "Gain possible si l'écart au repère central était comblé. Les écarts entre marchés se compensent en partie : une réserve non vendue laisse de la puissance pour l'arbitrage.",
    ),
    tableau(["N°", "Sujet", "Action", "Gain possible"], lignes, 3),
  );
}

function revenuCumule({ semaine }) {
  const repere = cumuler(semaine.map((x) => x.repere));
  const realise = cumuler(semaine.map((x) => x.realise));
  const jours = semaine.map((x) => x.jour);
  const series = [
    { nom: "Repère", couleur: "--gris", valeurs: repere, tirets: true },
    { nom: "Réalisé", couleur: "--serie", valeurs: realise },
  ];
  return figure(
    "Revenu cumulé",
    "Repère central et réalisé",
    courbes(jours, series, { etiquette: jourCourt, unite: "€", format: eurosCourts }),
    ["Jour", "Repère cumulé", "Réalisé cumulé"],
    jours.map((jour, i) => [jour, repere[i], realise[i]]),
  );
}

function rapport(audit, fictif) {
  return [
    fictif && note("Registre fictif, généré par Voltalon pour la démonstration."),
    resume(audit),
    avisPrixModelises(audit.part_modelisee),
    audit.ignores > 0 && note(Tr`${audit.ignores} lignes ignorées : prix de marché absents pour ces jours.`),
    figure(
      "Du repère au réalisé",
      "Chaque barre explique une part de l'écart",
      cascade(audit.cascade),
      ["Étape", "€"],
      audit.cascade.map((x) => [x.nom, x.valeur]),
    ),
    listeDesActions(audit),
    revenuCumule(audit),
    figure(
      "Quand l'écart se creuse",
      "Écart au repère par jour et par bloc, indisponibilité comprise",
      carteDeChaleur(JOURS, BLOCS, audit.carte, { divergente: true }),
      ["Jour", ...BLOCS],
      JOURS.map((jour, i) => [jour, ...audit.carte[i]]),
    ),
  ];
}

function afficher(page) {
  const zoneResultat = h("div");
  const registre = h("textarea", { rows: 8, "aria-label": "Registre CSV", placeholder: EXEMPLE_DE_FORMAT });
  let fictif = false;
  registre.addEventListener("input", () => {
    fictif = false;
  });

  async function resultat() {
    if (!registre.value.trim()) throw Error("Ajoute un registre, ou charge l'exemple.");
    const estFictif = fictif; /* le registre peut changer pendant le calcul */
    return rapport(await envoyer("/api/audit", { ...etude(), registre: registre.value }), estFictif);
  }
  const bouton = boutonPrincipal("Auditer", () => calculer(zoneResultat, resultat, { bouton }));

  async function ouvrirFichier(evenement) {
    const [fichier] = evenement.target.files;
    if (!fichier) return;
    registre.value = await fichier.text();
    fictif = false;
  }
  async function chargerExemple(evenement) {
    const declencheur = evenement.target;
    declencheur.disabled = true;
    try {
      const exemple = await envoyer("/api/audit/exemple", etude());
      registre.value = traduireRegistre(exemple.registre);
      fictif = true;
    } catch (erreur) {
      alert(erreur.message);
    }
    declencheur.disabled = false;
  }

  page.append(
    ...enTete(
      "Audit de performance",
      "Compare les revenus réels d'une batterie à ce que ce même actif pouvait obtenir, puis explique l'écart.",
    ),
    bloc(
      h("h3", {}, "Registre des revenus"),
      paragraphe(
        "CSV avec les colonnes horodatage, produit, volume_mwh et revenu_eur. Produits : da, id, fcr, afrr_capacite, afrr_energie, pv, couts, indispo. Pour un arrêt, volume_mwh indique l'énergie indisponible (MW × heures).",
      ),
      registre,
      h(
        "div",
        { class: "filtres", style: "margin:12px 0 0" },
        bouton,
        champ("Fichier CSV", h("input", { type: "file", accept: ".csv,text/csv", onchange: ouvrirFichier })),
        h("button", { onclick: chargerExemple }, "Charger un exemple fictif"),
      ),
    ),
    zoneResultat,
  );
}

export default { titre: "Audit de performance", groupe: "Exploiter", afficher };
