/* Repère de marché : revenu mensuel d'une batterie type. */
import { envoyer, memoire } from "../api.js";
import { bloc, h, legendeSous } from "../dom.js";
import { actif, etat, hypotheses } from "../etat.js";
import { eurosCourts, milliers, moisCourt, nombre, pourcent } from "../format.js";
import { avisPrixModelises, calculer, champ, filtres, liste, PLAFONDS_RESERVES } from "../formulaires.js";
import { barresEmpilees, courbes, PRODUITS } from "../graphes.js";
import { Tr, tr } from "../langue.js";
import { seriesParProduit } from "../series.js";
import { chiffres, enTete, figure, tableau } from "../tableau.js";

const UNITE = "k€/MW/an";
const DUREES = [
  [1, "1 heure"],
  [2, "2 heures"],
  [4, "4 heures"],
];

/* Moyenne pondérée par le nombre de jours, sur les mois presque complets. */
function moyenneAnnuelle(moisComplets) {
  const jours = moisComplets.reduce((total, x) => total + x.jours, 0);
  return moisComplets.reduce((total, x) => total + x.central * x.jours, 0) / jours;
}

function resume(mois) {
  const dernier = mois.at(-1);
  const complets = mois.filter(({ jours }) => jours >= 28);
  const moyenne = complets.length ? eurosCourts(moyenneAnnuelle(complets)) + tr("/MW/an") : "–";
  const [p10, p90] = [dernier.p10, dernier.p90].map((x) => nombre(milliers(x)));
  return chiffres([
    [`${moisCourt(dernier.mois)}, central`, eurosCourts(dernier.central) + tr("/MW/an"), Tr`${dernier.jours} jours`],
    ["Fourchette P10 à P90", Tr`${p10} à ${p90} k€`, "par MW et par an"],
    ["Mois complets, moyenne", moyenne, Tr`${complets.length} mois`],
    ["Part du plafond captée", pourcent(dernier.central / dernier.plafond, 0), "face à une prévision parfaite"],
  ]);
}

function graphiqueRevenu(mois) {
  const serie = (cle) => mois.map((x) => milliers(x[cle]));
  const series = [
    { nom: "Central", couleur: "--serie", valeurs: serie("central") },
    { nom: "Plafond", couleur: "--gris", valeurs: serie("plafond"), tirets: true },
  ];
  return figure(
    "Revenu mensuel annualisé",
    "Cas central et fourchette de scénarios. Le plafond suppose les prix observés connus d'avance ; le P90 peut le dépasser car il suppose aussi des prix plus élevés.",
    courbes(
      mois.map((x) => x.mois),
      series,
      {
        etiquette: moisCourt,
        unite: UNITE,
        min: 0,
        bande: { bas: serie("p10"), haut: serie("p90"), couleur: "--serie" },
        format: (x) => nombre(x),
      },
    ),
    ["Mois", "Jours", "P10", "Central", "P90", "Plafond"],
    mois.map((x) => [x.mois, x.jours, x.p10, x.central, x.p90, x.plafond]),
  );
}

function graphiqueMarches(mois) {
  return figure(
    "D'où vient le revenu",
    "Cas central par marché, en k€/MW/an",
    barresEmpilees(
      mois.map((x) => x.mois),
      seriesParProduit(mois, 0.001),
      { etiquette: moisCourt, unite: UNITE, format: (x) => nombre(x, 1) },
    ),
    ["Mois", ...PRODUITS],
    mois.map((x) => [x.mois, ...PRODUITS.map((produit) => x[produit])]),
  );
}

function tableauReserves(niveaux) {
  if (!niveaux.length) return null;
  const retenu = hypotheses().limite_reserves;
  const lignes = niveaux.map(({ niveau, total, reserves, energie }) => [
    tr(PLAFONDS_RESERVES[niveau]) + (niveau === retenu ? tr(" (retenu)") : ""),
    eurosCourts(total),
    eurosCourts(reserves),
    eurosCourts(energie),
  ]);
  return bloc(
    h("h3", {}, "Et si la batterie obtient moins de réserves ?"),
    tableau(["Réserves obtenues", "Total", "Réserves", "Énergie et frais"], lignes),
    legendeSous(
      "En €/MW/an, un jour sur cinq. Aucun plafond : la batterie obtient tout ce qu'elle vise. Achats de RTE : ce que RTE achète, partagé entre toutes les batteries, donc le maximum possible en moyenne. Part mesurée : l'aFRR est réduite à ce que semblent livrer les batteries du réseau de transport. Une bonne batterie peut faire mieux que la moyenne.",
    ),
  );
}

function afficher(page) {
  const zoneResultat = h("div");
  let pays = memoire.lire("zone", actif().zone);
  let duree = 2;

  async function resultat() {
    const requete = { zone: pays, duree, hypotheses: hypotheses() };
    const { mois, niveaux, part_modelisee } = await envoyer("/api/repere", requete);
    return [
      resume(mois),
      avisPrixModelises(part_modelisee),
      graphiqueRevenu(mois),
      graphiqueMarches(mois),
      tableauReserves(niveaux),
    ];
  }
  const lancer = () =>
    calculer(zoneResultat, resultat, {
      attente: "Simulation des 13 derniers mois, environ 20 secondes la première fois",
    });

  const choixPays = liste(Object.entries(etat.serveur.zones), pays, (valeur) => {
    pays = valeur;
    memoire.ecrire("zone", valeur);
    lancer();
  });
  const choixDuree = liste(DUREES, duree, (valeur) => {
    duree = +valeur;
    lancer();
  });
  page.append(
    ...enTete(
      "Repère de marché",
      "Ce qu'une batterie type de 10 MW aurait gagné chaque mois en décidant sur des prix prévus, puis réglée aux prix réels.",
    ),
    filtres(champ("Pays", choixPays), champ("Durée de stockage", choixDuree)),
    zoneResultat,
  );
  lancer();
}

export default { titre: "Repère de marché", groupe: "Suivre", afficher };
