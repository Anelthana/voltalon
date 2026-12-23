/* Grande-Bretagne : revenu mesuré d'une vraie batterie, un jour donné. */
import { envoyer } from "../api.js";
import { note, paragraphe } from "../dom.js";
import { livres, milliers, moisCourt, nombre } from "../format.js";
import { barresEmpilees, cascade, courbes } from "../graphes.js";
import { Tr } from "../langue.js";
import { chiffres, figure } from "../tableau.js";

const CAPACITE = "capacite";
const POSTES = {
  marche: { nom: "Marché", couleur: "--DA" },
  equilibrage: { nom: "Équilibrage", couleur: "--ID" },
  ecarts: { nom: "Écarts", couleur: "--aFRRe" },
  frequence: { nom: "Réserves de fréquence", couleur: "--FCR" },
  autres_reserves: { nom: "Autres réserves", couleur: "--aFRRc" },
  [CAPACITE]: { nom: "Marché de capacité", couleur: "--Couts" },
};
const nomDuPoste = (poste) => POSTES[poste].nom;

function resume({ batterie, parc, capacite, total, dechargee_mwh }) {
  const toutCompris = total + (capacite || 0);
  const pour = livres(toutCompris * batterie.mw);
  const sansCompteur = dechargee_mwh == null;
  return chiffres([
    ["Revenu de la journée", livres(toutCompris), Tr`par MW, soit ${pour} pour ${nombre(batterie.mw)} MW`],
    [
      "Hors marché de capacité",
      livres(total),
      Tr`par MW, contre ${livres(parc.total)} en moyenne pour les batteries actives`,
    ],
    ["Rang ce jour-là", nombre(parc.rang), Tr`sur ${parc.batteries} batteries actives, hors marché de capacité`],
    [
      "Énergie déchargée",
      sansCompteur ? "–" : `${nombre(dechargee_mwh)} MWh`,
      sansCompteur ? "compteur pas encore publié" : "mesurée au compteur",
    ],
  ]);
}

function avertissements({ definitif, compteur, capacite }) {
  const provisoire = compteur
    ? "Chiffre provisoire : Elexon peut encore le corriger un peu, jusqu'à 45 jours après la journée."
    : "Chiffre provisoire : le compteur de cette batterie n'est pas encore publié pour ce jour (environ 8 jours d'attente). Les écarts comptent pour zéro en attendant.";
  return [
    !definitif && note(provisoire),
    capacite == null &&
      note("Marché de capacité non compté : aucun contrat public n'a pu être rattaché à cette batterie."),
  ];
}

function origineDuRevenu({ postes: montants, parc, capacite, total }, postes) {
  const etapes = postes.map((poste) => ({ nom: nomDuPoste(poste), valeur: montants[poste] }));
  const lignes = postes.map((poste) => [nomDuPoste(poste), montants[poste], parc.postes[poste]]);
  lignes.push(["Total hors marché de capacité", total, parc.total]);
  let toutCompris = total;
  if (capacite != null) {
    toutCompris += capacite;
    etapes.push({ nom: nomDuPoste(CAPACITE), valeur: capacite });
    lignes.push([nomDuPoste(CAPACITE), capacite, null], ["Total", toutCompris, null]);
  }
  return figure(
    "D'où vient ce revenu",
    "En £ par MW sur la journée",
    cascade([...etapes, { nom: "Total", valeur: toutCompris, type: "total" }], {
      format: livres,
      formatBulle: (x) => livres(x, 2),
      titre: "Revenu par source",
    }),
    ["Source", "Cette batterie", "Moyenne des batteries"],
    lignes,
  );
}

function programmeEtCompteur({ demi_heures, compteur }) {
  const series = [
    {
      nom: "Programme déclaré",
      couleur: "--gris",
      valeurs: demi_heures.map((x) => x.programme_mw),
      tirets: true,
    },
  ];
  if (compteur) {
    series.push({ nom: "Compteur", couleur: "--serie", valeurs: demi_heures.map((x) => x.compteur_mw) });
  }
  return figure(
    "Ce que la batterie a fait",
    "Puissance en MW, positive en décharge",
    courbes(
      demi_heures.map((x) => x.heure),
      series,
      { unite: "MW", enMarches: true },
    ),
    ["Heure", "Programme MW", "Compteur MW", "Prix de la veille", "Revenu"],
    demi_heures.map((x) => [x.heure, x.programme_mw, x.compteur_mw, x.veille, x.revenu]),
  );
}

function prixDeLaVeille({ demi_heures, prix_veille }) {
  if (!prix_veille) return null;
  const serie = { nom: "Prix de la veille", couleur: "--DA", valeurs: demi_heures.map((x) => x.veille) };
  return figure(
    "Prix de la veille",
    "En £/MWh",
    courbes(
      demi_heures.map((x) => x.heure),
      [serie],
      { unite: "£/MWh", enMarches: true, hauteur: 180 },
    ),
    ["Heure", "Prix de la veille"],
    demi_heures.map((x) => [x.heure, x.veille]),
  );
}

/* L'historique donne, par mois, un montant par poste, dans l'ordre de postes. */
function moisParMois(fiche, postes, avecCapacite) {
  const historique = Object.entries(fiche?.historique || {}).sort();
  if (!historique.length) return null;
  const colonnes = avecCapacite ? [...postes, CAPACITE] : postes;
  const mois = historique.map(([nom, montants]) => ({
    nom,
    montants: avecCapacite ? [...montants, fiche.capacite[nom] ?? 0] : montants,
  }));
  const series = colonnes.map((poste, i) => ({
    ...POSTES[poste],
    valeurs: mois.map(({ montants }) => milliers(montants[i])),
  }));
  return figure(
    "Mois par mois",
    "En k£/MW/an, mois complets mesurés de la même façon",
    barresEmpilees(
      mois.map(({ nom }) => nom),
      series,
      { etiquette: moisCourt, unite: "k£/MW/an", format: (x) => nombre(x, 1) },
    ),
    ["Mois", ...colonnes.map(nomDuPoste), "Total"],
    mois.map(({ nom, montants }) => [nom, ...montants, montants.reduce((total, x) => total + x, 0)]),
  );
}

export async function mesurer({ id, jour, fiche, postes }) {
  const mesure = await envoyer("/api/britannique/mesure", { batterie: id, date: jour });
  return [
    resume(mesure),
    ...avertissements(mesure),
    origineDuRevenu(mesure, postes),
    programmeEtCompteur(mesure),
    prixDeLaVeille(mesure),
    moisParMois(fiche, postes, mesure.capacite != null),
    paragraphe(
      "Rien n'est simulé ici. Le programme déclaré est payé au prix du marché, puis s'ajoutent les paiements d'équilibrage, les écarts au compteur et les réserves gagnées aux enchères. C'est la méthode des indices du secteur. Le marché de capacité est un contrat annuel, réparti par jour comme les paiements officiels. Ne sont pas comptés, faute de chiffres publics : les coûts de réseau et les contrats privés. Une réserve négative est possible : la batterie paie pour un service qui la recharge.",
    ),
    paragraphe(mesure.source),
    paragraphe(mesure.source_capacite),
  ];
}
