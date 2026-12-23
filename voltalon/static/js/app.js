/* Point d'entrée : menu, changement de page et suivi de la mise à jour des prix. */
import { cacherBulle, h, parId } from "./dom.js";
import { actualiserServeur, charger, choisirActif, etat, rafraichir } from "./etat.js";
import { ANGLAIS, changerLangue, LANGUE, tr } from "./langue.js";
import actif from "./pages/actif.js";
import api from "./pages/api.js";
import audit from "./pages/audit.js";
import britannique from "./pages/britannique.js";
import calage from "./pages/calage.js";
import donnees from "./pages/donnees.js";
import marche from "./pages/marche.js";
import parc from "./pages/parc.js";
import rejeu from "./pages/rejeu.js";
import repere from "./pages/repere.js";
import taille from "./pages/taille.js";
import tolling from "./pages/tolling.js";
import valorisation from "./pages/valorisation.js";

/* L'ordre est celui du menu ; la clé est l'adresse de la page (#repere). */
const PAGES = {
  repere,
  calage,
  parc,
  britannique,
  marche,
  rejeu,
  audit,
  valorisation,
  taille,
  tolling,
  actif,
  donnees,
  api,
};
const GROUPES = ["Suivre", "Exploiter", "Investir", "Régler"];
const DELAI_SUIVI_MS = 2500;

function dessinerMenu() {
  for (const groupe of GROUPES) {
    const pages = Object.entries(PAGES).filter(([, page]) => page.groupe === groupe);
    const liens = pages.map(([cle, { titre }]) => h("a", { href: `#${cle}` }, titre));
    parId("nav").append(h("h2", {}, groupe), ...liens);
  }
}

function ouvrirPage() {
  const demandee = location.hash.slice(1);
  const cle = Object.hasOwn(PAGES, demandee) ? demandee : "repere";
  for (const lien of document.querySelectorAll("nav a")) {
    if (lien.getAttribute("href") === `#${cle}`) lien.setAttribute("aria-current", "page");
    else lien.removeAttribute("aria-current");
  }
  document.title = `${tr(PAGES[cle].titre)} · Voltalon`;
  cacherBulle();
  const conteneur = parId("page");
  conteneur.replaceChildren();
  PAGES[cle].afficher(conteneur);
  scrollTo(0, 0);
}

/* Suit la mise à jour des prix lancée au démarrage, puis propose de recalculer, sans effacer une saisie en cours. */
async function suivreMiseAJour(dejaVue = false) {
  const message = parId("maj");
  try {
    await actualiserServeur();
  } catch {
    return;
  }
  const chargements = Object.values(etat.serveur.synchronisation);
  if (chargements.some((x) => x.etat === "en cours")) {
    message.replaceChildren(tr("Mise à jour des prix…"));
    setTimeout(() => suivreMiseAJour(true), DELAI_SUIVI_MS);
    return;
  }
  const contenu = [];
  if (dejaVue && chargements.some((x) => x.nouveau)) {
    const recalculer = () => {
      message.replaceChildren();
      rafraichir();
    };
    contenu.push(h("button", { class: "mini", onclick: recalculer }, "Nouveaux prix : recalculer"));
  }
  const echec = chargements.find((x) => x.etat === "erreur");
  if (echec) contenu.push(` ${tr(echec.detail)}`);
  message.replaceChildren(...contenu);
}

function preparerCadre() {
  document.documentElement.lang = LANGUE;
  for (const element of document.querySelectorAll("[data-tr]")) element.textContent = tr(element.textContent);
  const bouton = parId("langue");
  bouton.textContent = ANGLAIS ? "Français" : "English";
  bouton.lang = ANGLAIS ? "fr" : "en";
  bouton.addEventListener("click", changerLangue);
  dessinerMenu();
  parId("choix").addEventListener("change", (evenement) => {
    choisirActif(+evenement.target.value);
    rafraichir();
  });
}

async function demarrer() {
  preparerCadre();
  try {
    await charger();
    addEventListener("hashchange", ouvrirPage);
    ouvrirPage();
    suivreMiseAJour();
  } catch (erreur) {
    parId("page").replaceChildren(h("p", { class: "erreur" }, erreur.message));
  }
}

demarrer();
