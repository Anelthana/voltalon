/* Tableaux, chiffres clés, blocs de graphique et export Excel. */
import { envoyerPourFichier } from "./api.js";
import { bloc, h, paragraphe } from "./dom.js";
import { nombre } from "./format.js";
import { tr } from "./langue.js";

function cellule(valeur) {
  if (typeof valeur === "number") return nombre(valeur, Math.abs(valeur) < 100 && valeur % 1 ? 2 : 0);
  return valeur ?? "–";
}

/* Les premières colonnes, au nombre de aGauche, contiennent du texte : elles sont alignées à gauche. */
export function tableau(colonnes, lignes, aGauche = 1) {
  const classe = (i) => (i < aGauche ? "g" : "");
  const tete = colonnes.map((nom, i) => h("th", { scope: "col", class: classe(i) }, nom));
  const corps = lignes.map((ligne) =>
    h(
      "tr",
      {},
      ligne.map((valeur, i) => h("td", { class: classe(i) }, cellule(valeur))),
    ),
  );
  return h("div", { class: "defile" }, h("table", {}, h("thead", {}, h("tr", {}, tete)), h("tbody", {}, corps)));
}

/* feuilles : [[nom, lignes], ...] */
export async function telechargerClasseur(nom, feuilles) {
  const traduites = feuilles.map(([titre, lignes]) => [tr(titre), lignes.map((ligne) => ligne.map(tr))]);
  try {
    const adresse = URL.createObjectURL(await envoyerPourFichier("/api/classeur", { feuilles: traduites }));
    h("a", { href: adresse, download: `${tr(nom)}.xlsx` }).click();
    setTimeout(() => URL.revokeObjectURL(adresse), 5000);
  } catch (erreur) {
    alert(erreur.message);
  }
}

/* Bloc complet : titre, graphique, bascule vers le tableau et export. */
export function figure(titre, sousTitre, graphique, colonnes, lignes) {
  const vueGraphique = h("div", {}, graphique);
  const vueTableau = h("div", { hidden: true }, tableau(colonnes, lignes));
  const bascule = h("button", { type: "button", class: "mini", "aria-pressed": "false", onclick: basculer }, "Tableau");
  const exporter = () => telechargerClasseur(titre, [[titre, [colonnes, ...lignes]]]);

  function basculer() {
    vueTableau.hidden = !vueTableau.hidden;
    vueGraphique.hidden = !vueTableau.hidden;
    bascule.textContent = tr(vueTableau.hidden ? "Tableau" : "Graphique");
    bascule.setAttribute("aria-pressed", String(!vueTableau.hidden));
  }

  return bloc(
    h(
      "div",
      { class: "tete" },
      h("div", {}, h("h3", {}, titre), sousTitre && h("p", {}, sousTitre)),
      h(
        "div",
        { class: "outils" },
        bascule,
        h("button", { type: "button", class: "mini", onclick: exporter }, "Excel"),
      ),
    ),
    vueGraphique,
    vueTableau,
  );
}

/* Chiffres clés : [[libellé, valeur, précision], ...] */
export function chiffres(liste) {
  const cases = liste.map(([libelle, valeur, precision]) =>
    h("div", {}, h("dt", {}, libelle), h("dd", {}, valeur, precision && h("small", {}, precision))),
  );
  return h("dl", { class: "chiffres" }, cases);
}

export const enTete = (titre, intro) => [h("h1", {}, titre), paragraphe(intro)];
