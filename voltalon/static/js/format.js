/* Mise en forme des nombres et des dates, selon la langue. Une valeur absente donne un tiret. */
import { ANGLAIS, LOCALE, tr } from "./langue.js";

const ABSENT = "–";

export function nombre(x, decimales = 0) {
  if (x == null || !Number.isFinite(x)) return ABSENT;
  return x.toLocaleString(LOCALE, { minimumFractionDigits: decimales, maximumFractionDigits: decimales });
}

export function pourcent(x, decimales = 1) {
  return x == null ? ABSENT : nombre(x * 100, decimales) + (ANGLAIS ? "%" : " %");
}

/* Montant avec sa devise : 1 234 €, ou -€1,234 en anglais. */
function montant(x, devise, decimales) {
  if (x == null) return ABSENT;
  if (ANGLAIS) return (x < 0 ? "-" : "") + devise + nombre(Math.abs(x), decimales);
  return `${nombre(x, decimales)} ${devise}`;
}

export const euros = (x) => montant(x, "€", 0);
export const livres = (x, decimales = 0) => montant(x, "£", decimales);

/* Euros abrégés à partir de 10 000 : 12 k€, 1,25 M€. */
export function eurosCourts(x) {
  if (x == null) return ABSENT;
  const taille = Math.abs(x);
  const [diviseur, prefixe, decimales] = taille >= 1e6 ? [1e6, "M", 2] : taille >= 1e4 ? [1e3, "k", 0] : [1, "", 0];
  if (ANGLAIS) return (x < 0 ? "-€" : "€") + nombre(taille / diviseur, decimales) + prefixe;
  return `${nombre(x / diviseur, decimales)} ${prefixe}€`;
}

/* Graduation d'un axe : 12 k, 1,5 M. */
export function graduation(x) {
  const taille = Math.abs(x);
  const espace = ANGLAIS ? "" : " ";
  if (taille >= 1e6) return `${nombre(x / 1e6, 1)}${espace}M`;
  if (taille >= 1e4) return `${nombre(x / 1e3)}${espace}k`;
  return nombre(x, taille < 10 && x % 1 ? 1 : 0);
}

/* 2026-11-18 donne 18 nov. */
export function jourCourt(date) {
  return new Date(`${date}T12:00`).toLocaleDateString(LOCALE, { day: "numeric", month: "short" });
}

/* 2026-11 donne nov. 26 */
export function moisCourt(mois) {
  return new Date(`${mois}-15`).toLocaleDateString(LOCALE, { month: "short", year: "2-digit" });
}

export const milliers = (x) => x / 1000;
export const parAn = (n) => tr("An ") + n;
