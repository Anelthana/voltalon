/* Prix et prévision : prix day-ahead publiés, écarts utiles à une batterie et prévision du lendemain. */
import { lire, memoire } from "../api.js";
import { bloc, h, paragraphe } from "../dom.js";
import { actif, etat } from "../etat.js";
import { jourCourt, moisCourt, nombre } from "../format.js";
import { calculer, champ, filtres, liste } from "../formulaires.js";
import { carteDeChaleur, courbes } from "../graphes.js";
import { Tr } from "../langue.js";
import { chiffres, enTete, figure, tableau } from "../tableau.js";

const HEURES = Array.from({ length: 24 }, (_, heure) => `${heure} h`);
const QUARTS = Array.from({ length: 96 }, (_, quart) => quart);
const deuxChiffres = (x) => String(x).padStart(2, "0");
const heureDuQuart = (quart) => `${deuxChiffres(Math.floor(quart / 4))}:${deuxChiffres((quart % 4) * 15)}`;

function resume({ quotidien, qualite }) {
  const recents = quotidien.slice(-30);
  const moyenne = (cle) => recents.reduce((total, x) => total + x[cle], 0) / recents.length;
  const heuresNegatives = quotidien.reduce((total, x) => total + x.negatives, 0);
  const cases = [
    ["Prix moyen, 30 jours", `${nombre(moyenne("moyen"), 1)} €/MWh`],
    ["Écart 2 h, 30 jours", `${nombre(moyenne("e2"), 1)} €/MWh`, "2 h les plus chères moins 2 h les moins chères"],
    ["Heures négatives, 12 mois", `${nombre(heuresNegatives)} h`],
  ];
  if (qualite) {
    const veille = Tr`veille répétée : ${nombre(qualite.veille.mae, 1)}`;
    cases.push(["Erreur de prévision", `${nombre(qualite.modele.mae, 1)} €/MWh`, veille]);
  }
  return chiffres(cases);
}

function graphiquePrevision(prevision) {
  if (!prevision) return null;
  const { date, valeurs, veille } = prevision;
  const series = [
    { nom: "Prévision", couleur: "--serie", valeurs },
    { nom: "Dernier jour publié", couleur: "--gris", valeurs: veille, tirets: true },
  ];
  return figure(
    Tr`Prévision du ${jourCourt(date)}`,
    "Prix day-ahead prévu, comparé à la dernière journée publiée",
    courbes(QUARTS, series, { etiquette: heureDuQuart, unite: "€/MWh", enMarches: true }),
    ["Heure", "Prévision", "Dernier jour"],
    valeurs.map((x, i) => [heureDuQuart(i), x, veille[i]]),
  );
}

function graphiqueEcarts({ quotidien }) {
  const serie = (nom, couleur, cle) => ({ nom, couleur, valeurs: quotidien.map((x) => x[cle]) });
  const series = [
    serie("Écart 1 h", "--DA", "e1"),
    serie("Écart 2 h", "--ID", "e2"),
    serie("Écart 4 h", "--FCR", "e4"),
  ];
  return figure(
    "Écarts de prix journaliers",
    "Moyenne des heures les plus chères moins celle des moins chères",
    courbes(
      quotidien.map((x) => x.date),
      series,
      { etiquette: jourCourt, unite: "€/MWh", min: 0 },
    ),
    ["Date", "Prix moyen", "Écart 1 h", "Écart 2 h", "Écart 4 h", "Heures négatives"],
    quotidien.map((x) => [x.date, x.moyen, x.e1, x.e2, x.e4, x.negatives]),
  );
}

const cartePrix = ({ mois, carte }) =>
  figure(
    "Prix moyen par heure et par mois",
    "En €/MWh",
    carteDeChaleur(mois.map(moisCourt), HEURES, carte, { format: (x) => nombre(x), unite: "€/MWh" }),
    ["Mois", ...HEURES],
    mois.map((nom, i) => [nom, ...carte[i]]),
  );

function qualitePrevision(qualite) {
  if (!qualite) return null;
  const { jours, debut, fin, modele, veille, semaine } = qualite;
  const ligne = (nom, { mae, rmse, rang }) => [nom, nombre(mae, 1), nombre(rmse, 1), nombre(rang, 3)];
  return bloc(
    h("h3", {}, "Qualité de la prévision"),
    paragraphe(
      Tr`${jours} jours hors échantillon, du ${jourCourt(debut)} au ${jourCourt(fin)}. La corrélation de rang mesure si les heures chères et creuses sont bien classées, ce qui compte le plus pour une batterie.`,
    ),
    tableau(
      ["Méthode", "Erreur absolue moyenne", "RMSE", "Corrélation de rang"],
      [ligne("Modèle Voltalon", modele), ligne("Veille répétée", veille), ligne("Même jour, semaine passée", semaine)],
    ),
  );
}

function afficher(page) {
  const zoneResultat = h("div");
  let pays = memoire.lire("zone", actif().zone);

  async function resultat() {
    const marche = await lire(`/api/marche?zone=${pays}`);
    return [
      resume(marche),
      graphiquePrevision(marche.prevision),
      graphiqueEcarts(marche),
      cartePrix(marche),
      qualitePrevision(marche.qualite),
    ];
  }
  const lancer = () => calculer(zoneResultat, resultat);
  const choixPays = liste(Object.entries(etat.serveur.zones), pays, (valeur) => {
    pays = valeur;
    memoire.ecrire("zone", valeur);
    lancer();
  });
  page.append(
    ...enTete(
      "Prix et prévision",
      "Prix day-ahead publiés, volatilité utile à une batterie et prévision du lendemain.",
    ),
    filtres(champ("Pays", choixPays)),
    zoneResultat,
  );
  lancer();
}

export default { titre: "Prix et prévision", groupe: "Suivre", afficher };
