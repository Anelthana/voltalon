/* Grande-Bretagne : revenu simulé d'une batterie qui n'existe pas encore. */
import { envoyer } from "../api.js";
import { note, paragraphe } from "../dom.js";
import { jourCourt, livres, milliers, moisCourt, nombre, pourcent } from "../format.js";
import { barresEmpilees } from "../graphes.js";
import { Tr } from "../langue.js";
import { chiffres, figure } from "../tableau.js";

const series = (lignes, echelle = (x) => x) => [
  { nom: "Réserves", couleur: "--FCR", valeurs: lignes.map((x) => echelle(x.reserves)) },
  { nom: "Énergie et équilibrage", couleur: "--DA", valeurs: lignes.map((x) => echelle(x.energie)) },
];

function resume({ total, reserves, energie, utile_h, jours, debut, fin }) {
  return chiffres([
    ["Revenu simulé", livres(total), Tr`par MW et par an, ${jours} jours du ${jourCourt(debut)} au ${jourCourt(fin)}`],
    ["Réserves", livres(reserves), "fréquence et réserves rapides"],
    ["Énergie et équilibrage", livres(energie), "achat-revente et appels du réseau"],
    ["Énergie utile", `${nombre(utile_h, 1)} h`, "après pertes et marges"],
  ]);
}

function fiabilite({ jours, batteries, reel_sur_simule, intervalle_95, par_batterie_10_50_90 }) {
  const sansSigne = (x) => nombre(Math.abs(x) * 100);
  const [bas, haut] = intervalle_95;
  const [faible, , forte] = par_batterie_10_50_90;
  return note(
    Tr`Testé sur ${jours} jours d'hiver jamais utilisés pour le régler : ${batteries} vraies batteries ont gagné ${pourcent(reel_sur_simule, 0)} du revenu simulé (intervalle à 95 % : ${sansSigne(bas)} à ${pourcent(haut, 0)}). Une batterie seule peut s'en écarter beaucoup : de ${sansSigne(faible)} à ${pourcent(forte, 0)} pour huit batteries sur dix.`,
  );
}

const parMois = ({ mois }) =>
  figure(
    "Revenu mensuel annualisé",
    "En k£/MW/an. Les prix changent beaucoup d'un mois à l'autre : une période courte ne dit pas ce que vaut une année.",
    barresEmpilees(
      mois.map((x) => x.mois),
      series(mois, milliers),
      { etiquette: moisCourt, unite: "k£/MW/an", format: (x) => nombre(x, 1) },
    ),
    ["Mois", "Jours", "Réserves", "Énergie et équilibrage"],
    mois.map((x) => [x.mois, x.jours, x.reserves, x.energie]),
  );

const parJour = ({ quotidien }) =>
  figure(
    "Jour par jour",
    "En £ par MW et par jour",
    barresEmpilees(
      quotidien.map((x) => x.date),
      series(quotidien),
      { etiquette: jourCourt, unite: "£/MW", format: livres },
    ),
    ["Date", "Réserves", "Énergie et équilibrage"],
    quotidien.map((x) => [x.date, x.reserves, x.energie]),
  );

export async function simuler({ duree, jours }) {
  const etude = await envoyer("/api/britannique", { duree, jours });
  return [
    resume(etude),
    fiabilite(etude.precision),
    parMois(etude),
    parJour(etude),
    paragraphe(
      "Les réserves sont celles que les vraies batteries de même durée ont obtenues chaque jour. L'énergie est une part du meilleur achat-revente possible aux prix de la veille, plus une somme fixe par heure de stockage, réglées sur 101 batteries.",
    ),
    paragraphe(etude.source),
  ];
}
