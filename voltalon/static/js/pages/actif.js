/* Actifs : description des batteries étudiées. */
import { envoyer, memoire, supprimer } from "../api.js";
import { bloc, h, parId } from "../dom.js";
import { actif, charger, etat, rafraichir } from "../etat.js";
import { champ, champNombre, filtres, lireNombres, listeNommee } from "../formulaires.js";
import { Tr, tr } from "../langue.js";
import { enTete } from "../tableau.js";

const CHAMPS = [
  ["puissance_mw", "Puissance, MW"],
  ["energie_mwh", "Énergie, MWh"],
  ["rendement", "Rendement aller-retour, %", 100],
  ["soc_min", "SoC minimum, %", 100],
  ["soc_max", "SoC maximum, %", 100],
  ["cycles_max_jour", "Cycles maximum par jour"],
  ["disponibilite", "Disponibilité, %", 100],
  ["export_mw", "Limite d'injection, MW (vide = puissance)"],
  ["import_mw", "Limite de soutirage, MW (vide = puissance)"],
  ["pv_mwc", "Solaire associé, MWc"],
  ["frais_mwh", "Frais de transaction, €/MWh"],
  ["tarif_soutirage", "Tarif réseau au soutirage, €/MWh"],
  ["cout_usage", "Gain minimal pour décharger, €/MWh"],
];
const MARCHES = ["DA", "ID", "FCR", "aFRR"];

function groupeDeChamps(titre, contenu) {
  return h("fieldset", {}, h("legend", {}, titre), contenu);
}

function afficher(page) {
  const courant = actif();
  const { choisi } = etat;
  const statut = h("div", { role: "status" });

  function lireFormulaire() {
    const { nom, zone } = formulaire.elements;
    return {
      nom: nom.value,
      zone: zone.value,
      ...lireNombres(formulaire, CHAMPS),
      marches: MARCHES.filter((marche) => formulaire.elements[`m_${marche}`].checked),
    };
  }
  async function enregistrer(id) {
    try {
      const reponse = await envoyer("/api/actifs", { actif: lireFormulaire(), id });
      memoire.ecrire("actif", reponse.id);
      await charger();
      rafraichir();
      parId("page").prepend(h("p", { class: "note", role: "status" }, "Actif enregistré."));
    } catch (erreur) {
      statut.replaceChildren(h("p", { class: "erreur", style: "white-space:pre-line" }, erreur.message));
    }
  }
  async function demanderSuppression() {
    if (!confirm(Tr`Supprimer « ${choisi.actif.nom} » ?`)) return;
    await supprimer(`/api/actifs/${choisi.id}`);
    memoire.ecrire("actif", null);
    await charger();
    rafraichir();
  }

  const nom = h("input", {
    name: "nom",
    value: choisi ? courant.nom : tr(courant.nom),
    required: true,
    maxLength: 80,
  });
  const identite = h(
    "div",
    { class: "grille" },
    champ("Nom", nom),
    champ("Pays", listeNommee("zone", etat.serveur.zones, courant.zone)),
  );
  const technique = h(
    "div",
    { class: "grille" },
    CHAMPS.map((description) => champNombre(courant, description)),
  );
  const marches = h(
    "div",
    { class: "coches" },
    MARCHES.map((marche) =>
      h(
        "label",
        {},
        h("input", { type: "checkbox", name: `m_${marche}`, checked: courant.marches.includes(marche) }),
        marche,
      ),
    ),
  );
  const boutonsActifExistant = choisi && [
    h("button", { type: "button", onclick: () => enregistrer(null) }, "Enregistrer comme nouvel actif"),
    h("button", { type: "button", onclick: demanderSuppression }, "Supprimer"),
  ];
  const onsubmit = (evenement) => {
    evenement.preventDefault();
    enregistrer(choisi?.id);
  };
  const formulaire = h(
    "form",
    { onsubmit },
    groupeDeChamps("Identité", identite),
    groupeDeChamps("Technique et raccordement", technique),
    groupeDeChamps("Marchés accessibles", marches),
    filtres(h("button", { class: "fort" }, choisi ? "Enregistrer" : "Créer cet actif"), boutonsActifExistant),
    statut,
  );
  page.append(
    ...enTete("Actifs", "Décris la batterie : toutes les études utilisent ces paramètres."),
    bloc(formulaire),
  );
}

export default { titre: "Actifs", groupe: "Régler", afficher };
