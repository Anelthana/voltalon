/* Création d'éléments HTML et SVG, et bulle d'information au survol. */
import { tr } from "./langue.js";

const SVG = "http://www.w3.org/2000/svg";
const ATTRIBUTS_TRADUITS = new Set(["aria-label", "placeholder"]);
const TOUJOURS_ATTRIBUTS = new Set(["list", "form"]);

export const parId = (id) => document.getElementById(id);

/* h("p", { class: "note" }, "Texte") crée <p class="note">. Les textes sont traduits ; null et false sont ignorés. */
export function h(balise, attributs = {}, ...enfants) {
  const noeud = document.createElement(balise);
  for (const [nom, valeur] of Object.entries(attributs)) {
    if (valeur == null || valeur === false) continue;
    if (nom.startsWith("on")) noeud.addEventListener(nom.slice(2), valeur);
    else if (ATTRIBUTS_TRADUITS.has(nom)) noeud.setAttribute(nom, tr(valeur));
    else if (nom in noeud && !TOUJOURS_ATTRIBUTS.has(nom)) noeud[nom] = valeur;
    else noeud.setAttribute(nom, valeur === true ? "" : valeur);
  }
  const visibles = enfants.flat().filter((enfant) => enfant != null && enfant !== false);
  noeud.append(...visibles.map(tr));
  return noeud;
}

export function svg(balise, attributs = {}, ...enfants) {
  const noeud = document.createElementNS(SVG, balise);
  for (const [nom, valeur] of Object.entries(attributs)) {
    if (valeur != null) noeud.setAttribute(nom, nom === "aria-label" ? tr(valeur) : valeur);
  }
  noeud.append(...enfants);
  return noeud;
}

export function texteSvg(attributs, contenu) {
  const noeud = svg("text", attributs);
  noeud.textContent = tr(contenu);
  return noeud;
}

export const couleurCss = (variable) => `var(${variable})`;

export const paragraphe = (...contenu) => h("p", { class: "intro" }, ...contenu);
export const legendeSous = (...contenu) => h("p", { class: "intro", style: "margin:12px 0 0" }, ...contenu);
export const note = (...contenu) => h("p", { class: "note" }, ...contenu);
export const bloc = (...contenu) => h("section", { class: "bloc" }, ...contenu);
export const lienExterne = (url, texte = "Source") => h("a", { href: url, target: "_blank", rel: "noopener" }, texte);
export const messageErreur = (erreur) => h("p", { class: "erreur", role: "alert" }, erreur.message);

export function cacherBulle() {
  parId("bulle").hidden = true;
}

function montrerBulle(evenement, titre, lignes) {
  const bulle = parId("bulle");
  bulle.replaceChildren(
    h("b", {}, titre),
    ...lignes.map(([nom, valeur]) =>
      h("span", {}, h("em", { style: "font-style:normal" }, nom), h("strong", {}, valeur)),
    ),
  );
  bulle.hidden = false;
  const { width, height } = bulle.getBoundingClientRect();
  const place = (souris, taille, limite) => `${Math.max(6, Math.min(souris + 14, limite - taille - 8))}px`;
  bulle.style.left = place(evenement.clientX, width, innerWidth);
  bulle.style.top = place(evenement.clientY, height, innerHeight);
}

/* contenu(evenement) rend [titre, [[nom, valeur], ...]] */
export function survol(noeud, contenu) {
  noeud.addEventListener("pointermove", (evenement) => montrerBulle(evenement, ...contenu(evenement)));
  noeud.addEventListener("pointerleave", cacherBulle);
  return noeud;
}
