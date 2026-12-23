/* État partagé par les pages : réponse de /api/etat, actifs enregistrés et actif choisi. */
import { lire, memoire } from "./api.js";
import { h, parId } from "./dom.js";
import { nombre } from "./format.js";
import { Tr, tr } from "./langue.js";

export const etat = { serveur: null, actifs: [], choisi: null };

export const actif = () => etat.choisi?.actif || etat.serveur.defauts.actif;
export const hypotheses = () => ({ ...etat.serveur.defauts.hypotheses, ...memoire.lire("hyp", {}) });
export const finance = () => ({ ...etat.serveur.defauts.finance, ...memoire.lire("fin", {}) });
export const etude = () => ({ actif: actif(), hypotheses: hypotheses() });

/* Demande à app.js de redessiner la page ouverte. */
export const rafraichir = () => dispatchEvent(new Event("hashchange"));

export async function actualiserServeur() {
  etat.serveur = await lire("/api/etat");
}

export async function charger() {
  [etat.serveur, etat.actifs] = await Promise.all([lire("/api/etat"), lire("/api/actifs")]);
  const garde = memoire.lire("actif", null);
  etat.choisi = etat.actifs.find(({ id }) => id === garde) || etat.actifs[0] || null;
  afficherEntete();
}

export function choisirActif(id) {
  etat.choisi = etat.actifs.find((x) => x.id === id) || null;
  memoire.ecrire("actif", etat.choisi?.id ?? null);
  afficherEntete();
}

function afficherEntete() {
  const { nom, zone, puissance_mw, energie_mwh, pv_mwc } = actif();
  const options = etat.actifs.map((x) => h("option", { value: x.id, selected: x.id === etat.choisi?.id }, x.actif.nom));
  if (!options.length) options.push(h("option", { value: "" }, tr(nom) + tr(" (modèle)")));
  parId("choix").replaceChildren(...options);
  const taille = (x) => nombre(x, x % 1 ? 1 : 0);
  const solaire = pv_mwc ? Tr`, ${nombre(pv_mwc)} MWc solaire` : "";
  parId("fiche").textContent =
    Tr`${taille(puissance_mw)} MW / ${taille(energie_mwh)} MWh, ${etat.serveur.zones[zone]}${solaire}`;
}
