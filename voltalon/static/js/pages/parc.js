/* Batteries réelles : comportement mesuré du parc français, face à Voltalon. */
import { envoyer } from "../api.js";
import { bloc, h, legendeSous, lienExterne } from "../dom.js";
import { hypotheses } from "../etat.js";
import { eurosCourts, jourCourt, nombre, pourcent } from "../format.js";
import { calculer } from "../formulaires.js";
import { courbes } from "../graphes.js";
import { Tr, tr } from "../langue.js";
import { chiffres, enTete, figure, tableau } from "../tableau.js";

const HEURES = Array.from({ length: 24 }, (_, heure) => `${heure} h`);
const prix = (x) => `${nombre(x, 1)} €/MWh`;
const enPourcent = (profil) => profil.map((x) => x * 100);

function resume({ parc, voltalon, correlation }) {
  const simule = (valeur) => tr("Voltalon : ") + valeur;
  return chiffres([
    ["Prix de charge, parc réel", prix(parc.prix_charge), simule(prix(voltalon.prix_charge))],
    ["Prix de décharge, parc réel", prix(parc.prix_decharge), simule(prix(voltalon.prix_decharge))],
    ["Ressemblance du profil", nombre(correlation, 2), "corrélation heure par heure, 1 = identique"],
    ["Cycles par jour, parc réel", nombre(parc.cycles, 2), simule(nombre(voltalon.cycles, 2))],
  ]);
}

function journeeMoyenne({ parc, voltalon, jours, debut, fin }) {
  const mesure = enPourcent(parc.profil);
  const simule = enPourcent(voltalon.profil);
  const series = [
    { nom: "Parc français mesuré", couleur: "--ID", valeurs: mesure },
    { nom: "Voltalon, central", couleur: "--serie", valeurs: simule },
  ];
  return figure(
    "Journée moyenne",
    Tr`${jours} jours, du ${jourCourt(debut)} au ${jourCourt(fin)} : puissance nette, en part du maximum de chacun ; positif en décharge`,
    courbes(HEURES, series, { unite: "% du maximum", format: (x) => nombre(x) }),
    ["Heure", "Parc %", "Voltalon %"],
    HEURES.map((heure, i) => [heure, mesure[i], simule[i]]),
  );
}

function mesures({ parc, voltalon, ref }) {
  const ligne = (libelle, cle, format) => [libelle, format(parc[cle]), format(voltalon[cle])];
  return bloc(
    h("h3", {}, "Mesures"),
    tableau(
      ["Mesure", "Parc français", "Voltalon"],
      [
        ligne("Prix moyen de charge", "prix_charge", prix),
        ligne("Prix moyen de décharge", "prix_decharge", prix),
        ligne("Énergie rendue / énergie prise", "rendement", (x) => pourcent(x, 0)),
        ligne("Cycles par jour", "cycles", (x) => nombre(x, 2)),
        ligne("Valeur de l'énergie au prix day-ahead, par MW et par an", "valeur", eurosCourts),
      ],
    ),
    legendeSous(
      Tr`Les prix, le profil et le rendement ne dépendent pas de la taille du parc. éCO2mix ne montre presque que les batteries du réseau de transport : les cycles et la valeur sont rapportés à celles-là, ${nombre(ref.puissance_mw)} MW et ${nombre(ref.energie_mwh)} MWh (${ref.date}). Le revenu réel des batteries n'est pas publié, donc cette page valide le comportement, pas le revenu. `,
      lienExterne(ref.url, "Source de la taille du parc"),
    ),
  );
}

async function resultat() {
  const etude = await envoyer("/api/parc", hypotheses());
  return [resume(etude), journeeMoyenne(etude), mesures(etude)];
}

function afficher(page) {
  const zoneResultat = h("div");
  page.append(
    ...enTete(
      "Batteries réelles",
      "Ce que font vraiment les batteries françaises, mesuré par RTE, face à ce que Voltalon aurait fait les mêmes jours avec la même durée de stockage.",
    ),
    zoneResultat,
  );
  calculer(zoneResultat, resultat, { attente: "Simulation des jours mesurés" });
}

export default { titre: "Batteries réelles", groupe: "Suivre", afficher };
