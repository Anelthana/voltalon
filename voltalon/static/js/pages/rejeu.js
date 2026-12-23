/* Rejeu de l'actif : ce que la batterie choisie aurait gagné sur une période, puis une journée en détail. */
import { envoyer } from "../api.js";
import { bloc, h } from "../dom.js";
import { actif, etat, etude } from "../etat.js";
import { euros, eurosCourts, jourCourt, nombre, pourcent } from "../format.js";
import { avisPrixModelises, boutonPrincipal, calculer, champ, filtres, liste } from "../formulaires.js";
import { barresEmpilees, courbes, PRODUITS } from "../graphes.js";
import { LOCALE, Tr, tr } from "../langue.js";
import { seriesParProduit } from "../series.js";
import { chiffres, enTete, figure, tableau } from "../tableau.js";

const CAS = { plafond: "Plafond", central: "Central", prudent: "Prudent" };
const BLOCS = ["0-4 h", "4-8 h", "8-12 h", "12-16 h", "16-20 h", "20-24 h"];
const DEMI_LARGEUR = 520;
const JOURS_AVEC_PLAFOND = 63; /* au-delà, les traits du plafond se touchent */

function resume({ cas, capture }) {
  const { central, plafond, prudent } = cas;
  return chiffres([
    ["Central", eurosCourts(central.total), eurosCourts(central.eur_mw_an) + tr("/MW/an")],
    ["Plafond", eurosCourts(plafond.total), "tous les prix connus d'avance"],
    ["Prudent", eurosCourts(prudent.total), "prix de la veille, sans intraday"],
    ["Part captée", pourcent(capture, 0), "central / plafond"],
    ["Cycles par jour", nombre(central.cycles_jour, 2)],
  ]);
}

function revenuParJour({ quotidien, jours }) {
  const plafond = { nom: "Plafond", couleur: "--gris", valeurs: quotidien.map((x) => x.plafond) };
  return figure(
    "Revenu par jour et par marché",
    Tr`Cas central, ${jours} jours`,
    barresEmpilees(
      quotidien.map((x) => x.date),
      seriesParProduit(quotidien),
      { etiquette: jourCourt, traits: quotidien.length < JOURS_AVEC_PLAFOND ? [plafond] : [] },
    ),
    ["Date", ...PRODUITS, "Plafond", "Prudent"],
    quotidien.map((x) => [x.date, ...PRODUITS.map((produit) => x[produit]), x.plafond, x.prudent]),
  );
}

const revenuParBloc = ({ blocs }) =>
  figure(
    "Revenu par bloc horaire",
    "Cas central, total de la période",
    barresEmpilees(BLOCS, seriesParProduit(blocs), { hauteur: 320, largeur: DEMI_LARGEUR }),
    ["Bloc", ...PRODUITS],
    blocs.map((x, i) => [BLOCS[i], ...PRODUITS.map((produit) => x[produit])]),
  );

function troisCas({ cas }) {
  const resultats = Object.keys(CAS).map((nom) => cas[nom]);
  const lignes = PRODUITS.map((produit) => [produit, ...resultats.map(({ produits }) => euros(produits[produit]))]);
  lignes.push(["Total", ...resultats.map(({ total }) => euros(total))]);
  return bloc(h("h3", {}, "Les trois cas"), tableau(["Marché", ...Object.values(CAS)], lignes));
}

const heureLocale = (secondes) =>
  new Date(secondes * 1000).toLocaleTimeString(LOCALE, {
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "Europe/Paris",
  });

function graphiquePrix(journee, heures) {
  const { date, total, cycles, prix, intraday, prevu, modeles } = journee;
  const nomIntraday = `Intraday${modeles.includes("id") ? tr(" (modélisé)") : ""}`;
  const series = [
    { nom: "Day-ahead réel", couleur: "--DA", valeurs: prix },
    { nom: nomIntraday, couleur: "--ID", valeurs: intraday },
    { nom: "Day-ahead prévu", couleur: "--gris", valeurs: prevu, tirets: true },
  ];
  return figure(
    Tr`Prix du ${jourCourt(date)}`,
    Tr`Revenu du jour : ${eurosCourts(total)}, ${nombre(cycles, 2)} cycle`,
    courbes(heures, series, { unite: "€/MWh", enMarches: true }),
    ["Heure", "DA", "ID", "DA prévu"],
    heures.map((heure, i) => [heure, prix[i], intraday[i], prevu[i]]),
  );
}

function graphiquePuissance({ charge, decharge, active }, heures) {
  const programme = decharge.map((x, i) => x - charge[i]);
  const series = [
    { nom: "Programme", couleur: "--serie", valeurs: programme },
    { nom: "Activation aFRR", couleur: "--aFRRe", valeurs: active },
  ];
  return figure(
    "Puissance de la batterie",
    "Positif en décharge, négatif en charge",
    barresEmpilees(heures, series, {
      unite: "MW",
      hauteur: 280,
      largeur: DEMI_LARGEUR,
      format: (x) => `${nombre(x, 2)} MW`,
    }),
    ["Heure", "Programme MW", "Activation aFRR MW"],
    heures.map((heure, i) => [heure, programme[i], active[i]]),
  );
}

const graphiqueCharge = ({ soc }, heures) =>
  figure(
    "État de charge",
    "En % de l'énergie nominale",
    courbes(heures, [{ nom: "SoC", couleur: "--serie", valeurs: soc }], {
      unite: "%",
      min: 0,
      max: 100,
      hauteur: 280,
      largeur: DEMI_LARGEUR,
    }),
    ["Heure", "SoC %"],
    heures.map((heure, i) => [heure, soc[i]]),
  );

function graphiqueReserves({ fcr, hausse, baisse }, heures) {
  const series = [
    { nom: "FCR", couleur: "--FCR", valeurs: fcr },
    { nom: "aFRR hausse", couleur: "--aFRRc", valeurs: hausse },
    { nom: "aFRR baisse", couleur: "--aFRRe", valeurs: baisse },
  ];
  return figure(
    "Puissance réservée",
    "FCR et aFRR, par bloc de 4 heures",
    courbes(heures, series, { unite: "MW", min: 0, enMarches: true, hauteur: 200 }),
    ["Heure", "FCR", "aFRR hausse", "aFRR baisse"],
    heures.map((heure, i) => [heure, fcr[i], hausse[i], baisse[i]]),
  );
}

async function detailDuJour(date, mode) {
  const journee = await envoyer("/api/dispatch", { ...etude(), date, mode });
  const heures = journee.ts.map(heureLocale);
  return [
    graphiquePrix(journee, heures),
    h("div", { class: "deux" }, graphiquePuissance(journee, heures), graphiqueCharge(journee, heures)),
    graphiqueReserves(journee, heures),
  ];
}

/* Dernier jour de prix connu, et trente jours avant. */
function periodeParDefaut() {
  const { zone } = actif();
  const prix = etat.serveur.couverture.find((x) => x.zone === zone && x.serie === "da");
  const fin = prix?.fin || new Date().toISOString().slice(0, 10);
  const debut = new Date(fin);
  debut.setDate(debut.getDate() - 30);
  return [debut.toISOString().slice(0, 10), fin];
}

function afficher(page) {
  const zoneResultat = h("div");
  const zoneJour = h("div");
  const [debut, fin] = periodeParDefaut().map((value) => h("input", { type: "date", value }));
  const bouton = boutonPrincipal("Rejouer", () => lancer());
  let mode = "central";
  let jour;

  const montrerJour = () => calculer(zoneJour, () => detailDuJour(jour, mode));

  function choixDuJour(quotidien) {
    const calendrier = h("input", {
      type: "date",
      value: jour,
      min: quotidien[0].date,
      max: quotidien.at(-1).date,
      onchange(evenement) {
        if (!evenement.target.value) return;
        jour = evenement.target.value;
        montrerJour();
      },
    });
    const choixCas = liste(Object.entries(CAS), mode, (valeur) => {
      mode = valeur;
      montrerJour();
    });
    return filtres(champ("Journée détaillée", calendrier), champ("Cas", choixCas));
  }

  async function resultat() {
    const rejeu = await envoyer("/api/rejeu", { ...etude(), debut: debut.value, fin: fin.value });
    jour = rejeu.quotidien.at(-1).date;
    setTimeout(montrerJour);
    return [
      resume(rejeu),
      avisPrixModelises(rejeu.part_modelisee),
      revenuParJour(rejeu),
      h("div", { class: "deux" }, revenuParBloc(rejeu), troisCas(rejeu)),
      choixDuJour(rejeu.quotidien),
      zoneJour,
    ];
  }
  const lancer = () => calculer(zoneResultat, resultat, { bouton });

  page.append(
    ...enTete(
      "Rejeu de l'actif",
      "Le marché est rejoué quart d'heure par quart d'heure avec les limites physiques et contractuelles de l'actif choisi.",
    ),
    filtres(champ("Du", debut), champ("Au", fin), bouton),
    zoneResultat,
  );
  lancer();
}

export default { titre: "Rejeu de l'actif", groupe: "Exploiter", afficher };
