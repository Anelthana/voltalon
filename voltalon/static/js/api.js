/* Appels au serveur local et réglages gardés dans le navigateur. */
import { Tr, tr } from "./langue.js";

export const memoire = {
  lire(cle, defaut) {
    try {
      return JSON.parse(localStorage.getItem(`voltalon.${cle}`)) ?? defaut;
    } catch {
      return defaut;
    }
  },
  ecrire(cle, valeur) {
    localStorage.setItem(`voltalon.${cle}`, JSON.stringify(valeur));
  },
};

function messageDuServeur({ detail }, statut) {
  if (!Array.isArray(detail)) return tr(detail) || Tr`Erreur ${statut}`;
  return detail.map(({ loc, msg }) => `${(loc || []).slice(1).join(" › ")} : ${tr(msg)}`).join("\n");
}

async function requete(url, methode, corps) {
  const jeton = sessionStorage.getItem("jeton");
  const entetes = {};
  if (corps) entetes["Content-Type"] = "application/json";
  if (jeton) entetes.Authorization = `Bearer ${jeton}`;
  const reponse = await fetch(url, {
    method: methode,
    headers: entetes,
    body: corps ? JSON.stringify(corps) : undefined,
  });
  if (reponse.status === 401) {
    const saisi = prompt(tr("Jeton d'accès à Voltalon"));
    if (saisi) {
      sessionStorage.setItem("jeton", saisi);
      return requete(url, methode, corps);
    }
  }
  if (!reponse.ok) throw Error(messageDuServeur(await reponse.json().catch(() => ({})), reponse.status));
  return reponse;
}

export const lire = async (url) => (await requete(url, "GET")).json();
export const envoyer = async (url, corps) => (await requete(url, "POST", corps)).json();
export const envoyerPourFichier = async (url, corps) => (await requete(url, "POST", corps)).blob();
export const supprimer = async (url) => (await requete(url, "DELETE")).json();
