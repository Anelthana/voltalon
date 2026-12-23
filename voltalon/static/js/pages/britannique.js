/* Grande-Bretagne : choix entre le revenu mesuré d'une vraie batterie et le revenu simulé d'un projet. */
import { lire } from "../api.js";
import { h, messageErreur } from "../dom.js";
import { nombre } from "../format.js";
import { calculer, champ, filtres, liste } from "../formulaires.js";
import { enTete } from "../tableau.js";
import { mesurer } from "./britannique-mesure.js";
import { simuler } from "./britannique-projet.js";

const JOUR_MS = 86_400_000;
const PREMIER_JOUR = "2025-04-01";
const DELAI_COMPTEUR = 9; /* jours avant que le compteur soit publié */
const BATTERIE_DE_DEPART = "T_BLHLB-3";
const ATTENTE = {
  mesure: "Chargement de la journée. Un jour jamais ouvert prend environ 20 secondes.",
  projet: "Calcul en cours. La première fois, le chargement des données publiques prend une à deux minutes.",
};

const ilYA = (jours) => new Date(Date.now() - jours * JOUR_MS).toISOString().slice(0, 10);

function afficher(page) {
  const zoneResultat = h("div");
  let batteries = [];
  let postes = [];

  const mode = liste(
    [
      ["mesure", "Vraie batterie, revenu mesuré"],
      ["projet", "Projet, revenu simulé"],
    ],
    "mesure",
    lancer,
  );
  const batterie = h("select", { onchange: lancer });
  const jour = h("input", {
    type: "date",
    value: ilYA(DELAI_COMPTEUR),
    min: PREMIER_JOUR,
    max: ilYA(1),
    onchange: (evenement) => evenement.target.value && lancer(),
  });
  const duree = liste(
    [
      [1, "1 heure"],
      [2, "2 heures"],
      [3, "3 heures"],
    ],
    2,
    lancer,
  );
  const periode = liste(
    [
      [30, "30 jours"],
      [90, "90 jours"],
      [180, "180 jours"],
    ],
    90,
    lancer,
  );
  const champsMesure = [champ("Batterie", batterie), champ("Jour", jour)];
  const champsProjet = [champ("Durée de stockage", duree), champ("Période", periode)];

  function lancer() {
    const enMesure = mode.value === "mesure";
    for (const element of champsMesure) element.hidden = !enMesure;
    for (const element of champsProjet) element.hidden = enMesure;
    const mesure = () => {
      const fiche = batteries.find(({ id }) => id === batterie.value);
      return mesurer({ id: batterie.value, jour: jour.value, fiche, postes });
    };
    const projet = () => simuler({ duree: +duree.value, jours: +periode.value });
    calculer(zoneResultat, enMesure ? mesure : projet, { attente: ATTENTE[mode.value] });
  }

  page.append(
    ...enTete(
      "Grande-Bretagne",
      "Ce qu'une vraie batterie a gagné un jour précis, mesuré à partir de données publiques. Ou ce que gagnerait un projet, simulé. Ces chiffres ne valent pas pour la France.",
    ),
    filtres(champ("Voir", mode), ...champsMesure, ...champsProjet),
    zoneResultat,
  );
  zoneResultat.append(h("p", { class: "attente", role: "status" }, "Calcul en cours"));

  async function chargerBatteries() {
    ({ batteries, postes } = await lire("/api/britannique/batteries"));
    const options = batteries.map(({ id, nom, exploitant, mw }) =>
      h("option", { value: id, selected: id === BATTERIE_DE_DEPART }, `${nom}, ${exploitant} (${nombre(mw)} MW)`),
    );
    batterie.append(...options);
    lancer();
  }
  chargerBatteries().catch((erreur) => zoneResultat.replaceChildren(messageErreur(erreur)));
}

export default { titre: "Grande-Bretagne", groupe: "Suivre", afficher };
