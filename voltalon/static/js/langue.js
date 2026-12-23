/* Langue de l'interface. Les textes sont écrits en français dans le code ; en.js donne leur version anglaise. */
import { EN } from "./en.js";

const CLE = "voltalon.langue";

function langueChoisie() {
  let choix = null;
  try {
    choix = localStorage.getItem(CLE);
  } catch {
    /* stockage refusé par le navigateur : on garde sa langue */
  }
  if (choix === "fr" || choix === "en") return choix;
  return (navigator.language || "en").toLowerCase().startsWith("fr") ? "fr" : "en";
}

export const LANGUE = langueChoisie();
export const ANGLAIS = LANGUE === "en";
export const LOCALE = ANGLAIS ? "en-GB" : "fr-FR";

/* Messages du serveur qui contiennent une valeur. */
const MOTIFS = [
  [
    /^Pas de données pour (.+) sur cette période\. /,
    (zone) => `No data for ${tr(zone)} in this period. Load the prices on the Data page.`,
  ],
  [
    /^Ligne (\d+) : colonne ou produit inconnu \((.*)\)\./,
    (ligne, nom) =>
      `Line ${ligne}: unknown column or product (${nom}). Products: da, id, fcr, afrr_capacity, afrr_energy, pv, costs, outage`,
  ],
  [/^Ligne (\d+) : ([\s\S]*)$/, (ligne, message) => `Line ${ligne}: ${tr(message)}`],
  [/^Value error, ([\s\S]*)$/, (message) => tr(message)],
  [/^Dispatch sans solution : ([\s\S]*)$/, (message) => `No feasible dispatch: ${message}`],
  [/^([^;]+) ; ([\s\S]+(?:injoignable|inattendue) .*)$/, (premier, suite) => `${tr(premier)}; ${tr(suite)}`],
  [/^([^;]+) injoignable \((.+)\)$/, (source, erreur) => `${source} unreachable (${erreur})`],
  [/^([^;]+) : réponse inattendue \((.+)\)$/, (source, erreur) => `${source}: unexpected response (${erreur})`],
];

/* Traduit un texte ; ce qui n'est pas un texte, ou n'a pas de traduction, revient tel quel. */
export function tr(texte) {
  if (!ANGLAIS || typeof texte !== "string") return texte;
  if (Object.hasOwn(EN, texte)) return EN[texte];
  for (const [motif, traduire] of MOTIFS) {
    const trouve = motif.exec(texte);
    if (trouve) return traduire(...trouve.slice(1));
  }
  return texte;
}

/* Phrase à trous : Tr`${n} jours` cherche la traduction de {0} jours. */
export function Tr(morceaux, ...valeurs) {
  const cle = morceaux.reduce((debut, suite, i) => `${debut}{${i - 1}}${suite}`);
  return tr(cle).replace(/\{(\d)\}/g, (_, i) => tr(valeurs[i]));
}

export function changerLangue() {
  localStorage.setItem(CLE, ANGLAIS ? "fr" : "en");
  location.reload();
}
