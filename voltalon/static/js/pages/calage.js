/* Comparaison publique : Voltalon face aux chiffres publiés par d'autres. */
import { envoyer } from "../api.js";
import { bloc, h, legendeSous, lienExterne } from "../dom.js";
import { hypotheses } from "../etat.js";
import { eurosCourts, milliers, moisCourt, nombre, pourcent } from "../format.js";
import { calculer } from "../formulaires.js";
import { courbes } from "../graphes.js";
import { tr } from "../langue.js";
import { enTete, figure, tableau } from "../tableau.js";

const REALISATION = 0.8;

function comparaisonMensuelle(source, mois) {
  const publies = new Map(source.points.map((point) => [point.mois, milliers(point.publie)]));
  const series = [
    { nom: "Voltalon, central", couleur: "--serie", valeurs: mois.map((x) => milliers(x.voltalon)) },
    { nom: source.nom, couleur: "--ID", valeurs: mois.map((x) => publies.get(x.mois) ?? null), points: true },
  ];
  const detail = source.points.map(({ mois: m, publie, voltalon }) => [
    moisCourt(m),
    eurosCourts(publie),
    eurosCourts(voltalon),
    eurosCourts(voltalon * REALISATION),
    pourcent((voltalon * REALISATION) / publie - 1, 0),
  ]);
  return [
    figure(
      source.nom,
      "Revenu mensuel annualisé, en k€/MW/an",
      courbes(
        mois.map((x) => x.mois),
        series,
        { etiquette: moisCourt, unite: "k€/MW/an", min: 0, format: (x) => nombre(x) },
      ),
      ["Mois", "Publié", "Voltalon", "Écart"],
      source.points.map((point) => [point.mois, point.publie, point.voltalon, pourcent(point.ecart, 0)]),
    ),
    bloc(
      tableau(["Mois", "Publié", "Voltalon", "Voltalon × 0,80", "Écart après × 0,80"], detail),
      legendeSous(`${tr(source.note)} `, lienExterne(source.url)),
    ),
  ];
}

function comparaisonAnnuelle(source) {
  const { produits, regles_produits, voltalon_produits } = source;
  const colonnes = [
    "Marché",
    "Publié",
    tr("Voltalon, règles de Modo × ") + nombre(source.realisation, 2),
    "Voltalon, réglages actuels",
  ];
  const lignes = Object.keys(produits).map((produit) => [
    produit,
    eurosCourts(produits[produit]),
    eurosCourts(regles_produits[produit]),
    eurosCourts(voltalon_produits[produit]),
  ]);
  const frais = [regles_produits, voltalon_produits].map((valeurs) => eurosCourts(valeurs.Coûts));
  const totaux = [source.total, source.regles, source.voltalon].map(eurosCourts);
  return bloc(
    h("h3", {}, source.nom),
    tableau(colonnes, [...lignes, ["Frais et pénalités d'écart", "exclus", ...frais], ["Total", ...totaux]]),
    legendeSous(`${tr(source.note)} `, lienExterne(source.url), " · ", lienExterne(source.methode, "Règles")),
  );
}

async function resultat() {
  const { mois, mensuel, annuel } = await envoyer("/api/calage", hypotheses());
  const comparables = mensuel.filter(({ points }) => points.length);
  return [...comparables.map((source) => comparaisonMensuelle(source, mois)), ...annuel.map(comparaisonAnnuelle)];
}

function afficher(page) {
  const zoneResultat = h("div");
  page.append(
    ...enTete(
      "Comparaison publique",
      "Voltalon face aux chiffres publiés par d'autres pour une batterie de 2 heures en France. Leurs hypothèses ne sont pas toutes connues : un écart ne dit pas qui a raison.",
    ),
    zoneResultat,
  );
  calculer(zoneResultat, resultat, {
    attente: "Simulation de tous les mois observés, environ 40 secondes la première fois",
  });
}

export default { titre: "Comparaison publique", groupe: "Suivre", afficher };
