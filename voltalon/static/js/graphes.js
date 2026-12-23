/* Graphiques SVG de Voltalon, avec légende et survol.

Une série est un objet { nom, couleur, valeurs } ; couleur est une variable CSS de style.css. */
import { couleurCss, h, survol, svg, texteSvg } from "./dom.js";
import { euros, eurosCourts, graduation, nombre } from "./format.js";
import { tr } from "./langue.js";

export const COULEURS = {
  DA: "--DA",
  ID: "--ID",
  FCR: "--FCR",
  "aFRR capacité": "--aFRRc",
  "aFRR énergie": "--aFRRe",
  PV: "--PV",
  Coûts: "--Couts",
};
export const PRODUITS = Object.keys(COULEURS);

const GAUCHE = 62; /* place des graduations verticales */
const BAS = 26; /* place des étiquettes horizontales */
const HAUT = 20;
const DROITE = 8;

const largeurParDefaut = () => (innerWidth < 820 ? 480 : 1000);
const etroit = (largeur) => largeur < 600;
const identite = (x) => x;
const somme = (valeurs) => valeurs.reduce((total, x) => total + x, 0);

/* Graduations rondes (1, 2, 2,5 ou 5 fois une puissance de 10) qui couvrent [min, max]. */
function graduations(min, max, nombreVise = 5) {
  const haut = max - min < 1e-9 ? min + 1 : max;
  const brut = (haut - min) / nombreVise;
  const puissance = 10 ** Math.floor(Math.log10(brut));
  const pas = [1, 2, 2.5, 5, 10].find((k) => k * puissance >= brut) * puissance;
  const premiere = Math.floor(min / pas + 1e-9) * pas;
  const derniere = Math.ceil(haut / pas - 1e-9) * pas;
  const liste = [];
  for (let x = premiere; x <= derniere + pas / 1e3; x += pas) liste.push(Math.abs(x) < pas / 1e6 ? 0 : x);
  return liste;
}

/* entrees : [[nom, couleur, trait plutôt que carré], ...] */
function legende(entrees) {
  return h(
    "div",
    { class: "legende" },
    entrees.map(([nom, couleur, trait]) =>
      h("span", {}, h("i", { class: trait ? "trait" : "", style: `background:${couleurCss(couleur)}` }), nom),
    ),
  );
}

const toile = (largeur, hauteur, description) =>
  svg("svg", { class: "g", viewBox: `0 0 ${largeur} ${hauteur}`, role: "img", "aria-label": description });

const zoneSensible = (attributs, contenu) => survol(svg("rect", { ...attributs, fill: "transparent" }), contenu);

/* Fond d'un graphique vertical : lignes horizontales, graduations et unité. */
function cadreVertical({ largeur, hauteur, axe, unite, series }) {
  const bas = axe[0];
  const haut = axe.at(-1);
  const y = (valeur) => HAUT + ((hauteur - HAUT - BAS) * (haut - valeur)) / (haut - bas);
  const dessin = toile(largeur, hauteur, series.map(({ nom }) => tr(nom)).join(", "));
  for (const valeur of axe) {
    dessin.append(
      svg("line", {
        x1: GAUCHE,
        x2: largeur - DROITE,
        y1: y(valeur),
        y2: y(valeur),
        stroke: couleurCss(valeur === 0 ? "--encre-2" : "--grille"),
        "stroke-width": 1,
      }),
      texteSvg({ x: GAUCHE - 8, y: y(valeur) + 4, "text-anchor": "end" }, graduation(valeur)),
    );
  }
  dessin.append(texteSvg({ x: 0, y: 11 }, unite));
  return { dessin, y };
}

/* Fond d'un graphique horizontal : lignes verticales et graduations. */
function cadreHorizontal({ largeur, hauteur, axe, x, description, zeroMarque = false }) {
  const dessin = toile(largeur, hauteur, description);
  for (const valeur of axe) {
    dessin.append(
      svg("line", {
        x1: x(valeur),
        x2: x(valeur),
        y1: 0,
        y2: hauteur - 22,
        stroke: couleurCss(zeroMarque && valeur === 0 ? "--encre-2" : "--grille"),
      }),
      texteSvg({ x: x(valeur), y: hauteur - 6, "text-anchor": "middle" }, graduation(valeur)),
    );
  }
  return dessin;
}

/* Barres empilées, négatifs sous zéro. traits : séries de référence, dessinées d'un trait par barre. */
export function barresEmpilees(abscisses, series, options = {}) {
  const { unite = "€", hauteur = 300, etiquette = identite, traits = [], format = eurosCourts } = options;
  const largeur = options.largeur ?? largeurParDefaut();
  const totaux = abscisses.map((_, i) => ({
    positif: somme(series.map(({ valeurs }) => Math.max(valeurs[i], 0))),
    negatif: somme(series.map(({ valeurs }) => Math.min(valeurs[i], 0))),
  }));
  const axe = graduations(
    Math.min(0, ...totaux.map(({ negatif }) => negatif)),
    Math.max(...totaux.map(({ positif }) => positif), ...traits.flatMap(({ valeurs }) => valeurs)),
  );
  const { dessin, y } = cadreVertical({ largeur, hauteur, axe, unite, series });
  const pas = (largeur - GAUCHE - DROITE) / abscisses.length;
  const epaisseur = Math.min(pas * 0.7, 46);
  const uneEtiquetteSur = Math.ceil(abscisses.length / (largeur / 72));

  abscisses.forEach((abscisse, i) => {
    const centre = GAUCHE + pas * (i + 0.5);
    let pile = { positif: 0, negatif: 0 };
    for (const { valeurs, couleur } of series) {
      const valeur = valeurs[i];
      if (!valeur) continue;
      const cote = valeur > 0 ? "positif" : "negatif";
      const depart = y(pile[cote]);
      const arrivee = y(pile[cote] + valeur);
      pile = { ...pile, [cote]: pile[cote] + valeur };
      const taille = Math.abs(arrivee - depart);
      if (taille <= 0.4) continue;
      const espace = taille > 3 ? 1 : 0;
      dessin.append(
        svg("rect", {
          x: centre - epaisseur / 2,
          y: Math.min(depart, arrivee) + espace,
          width: epaisseur,
          height: Math.max(taille - 2 * espace, 0.4),
          fill: couleurCss(couleur),
          rx: taille > 8 ? 2 : 0,
        }),
      );
    }
    for (const { valeurs, couleur } of traits) {
      dessin.append(
        svg("line", {
          x1: centre - epaisseur / 2 - 4,
          x2: centre + epaisseur / 2 + 4,
          y1: y(valeurs[i]),
          y2: y(valeurs[i]),
          stroke: couleurCss(couleur),
          "stroke-width": 2,
        }),
      );
    }
    if (i % uneEtiquetteSur === 0) {
      dessin.append(texteSvg({ x: centre, y: hauteur - 6, "text-anchor": "middle" }, etiquette(abscisse)));
    }
    const ligne = ({ nom, valeurs }) => [nom, format(valeurs[i])];
    dessin.append(
      zoneSensible({ x: GAUCHE + pas * i, y: 14, width: pas, height: hauteur - BAS - 10 }, () => [
        etiquette(abscisse),
        [
          ...series.filter(({ valeurs }) => valeurs[i]).map(ligne),
          ["Total", format(totaux[i].positif + totaux[i].negatif)],
          ...traits.map(ligne),
        ],
      ]),
    );
  });

  const entrees = [
    ...series.map(({ nom, couleur }) => [nom, couleur]),
    ...traits.map(({ nom, couleur }) => [nom, couleur, true]),
  ];
  return h("div", {}, legende(entrees), dessin);
}

/* Tracé SVG d'une série ; une valeur absente coupe la ligne. */
function trace(valeurs, x, y, enMarches) {
  let chemin = "";
  let ligneOuverte = false;
  valeurs.forEach((valeur, i) => {
    if (valeur == null) {
      ligneOuverte = false;
      return;
    }
    if (!ligneOuverte) chemin += `M${x(i)},${y(valeur)}`;
    else if (enMarches) chemin += `H${x(i)}V${y(valeur)}`;
    else chemin += `L${x(i)},${y(valeur)}`;
    ligneOuverte = true;
  });
  return chemin;
}

/* Courbes. Une série peut être en tirets ou en points ; bande : { bas, haut, couleur } pour P10 à P90. */
export function courbes(abscisses, series, options = {}) {
  const { unite = "", hauteur = 260, etiquette = identite, bande = null, enMarches = false } = options;
  const { format = (x) => nombre(x, 1), min = null, max = null } = options;
  const largeur = options.largeur ?? largeurParDefaut();
  const utile = largeur - GAUCHE - DROITE;
  const dernier = abscisses.length - 1;
  const connues = [...series.flatMap(({ valeurs }) => valeurs), ...(bande ? [...bande.bas, ...bande.haut] : [])].filter(
    (valeur) => valeur != null,
  );
  const axe = graduations(min ?? Math.min(...connues), max ?? Math.max(...connues));
  const { dessin, y } = cadreVertical({ largeur, hauteur, axe, unite, series });
  const x = (i) => GAUCHE + utile * (dernier > 0 ? i / dernier : 0.5);

  if (bande) {
    const bord = (valeurs) => valeurs.map((valeur, i) => `${x(i)},${y(valeur)}`);
    const contour = `M${bord(bande.haut).join("L")}L${bord(bande.bas).reverse().join("L")}Z`;
    dessin.append(svg("path", { d: contour, fill: couleurCss(bande.couleur), opacity: 0.18 }));
  }
  for (const { valeurs, couleur, tirets } of series) {
    dessin.append(
      svg("path", {
        d: trace(valeurs, x, y, enMarches),
        fill: "none",
        stroke: couleurCss(couleur),
        "stroke-width": 2,
        "stroke-linejoin": "round",
        "stroke-dasharray": tirets ? "6 5" : null,
      }),
    );
  }
  for (const { valeurs, couleur } of series.filter(({ points }) => points)) {
    valeurs.forEach((valeur, i) => {
      if (valeur == null) return;
      dessin.append(
        svg("circle", {
          cx: x(i),
          cy: y(valeur),
          r: 5,
          fill: couleurCss(couleur),
          stroke: couleurCss("--surface-1"),
          "stroke-width": 2,
        }),
      );
    });
  }
  const uneEtiquetteSur = Math.ceil(abscisses.length / (largeur / 110));
  for (let i = 0; i <= dernier; i += uneEtiquetteSur) {
    dessin.append(
      texteSvg({ x: x(i), y: hauteur - 6, "text-anchor": i ? "middle" : "start" }, etiquette(abscisses[i])),
    );
  }
  ajouterRepereVertical({ dessin, largeur, hauteur, utile, dernier, x }, (i) => [
    etiquette(abscisses[i]),
    [
      ...series.map(({ nom, valeurs }) => [nom, format(valeurs[i])]),
      ...(bande
        ? [
            ["P90", format(bande.haut[i])],
            ["P10", format(bande.bas[i])],
          ]
        : []),
    ],
  ]);

  const entrees = series.map(({ nom, couleur }) => [nom, couleur, true]);
  if (bande) entrees.push(["Entre P10 et P90", bande.couleur]);
  return h("div", {}, entrees.length > 1 && legende(entrees), dessin);
}

/* Ligne verticale qui suit la souris et montre les valeurs du point le plus proche. */
function ajouterRepereVertical({ dessin, largeur, hauteur, utile, dernier, x }, contenu) {
  const repere = svg("line", {
    y1: 18,
    y2: hauteur - BAS,
    stroke: couleurCss("--encre-2"),
    "stroke-width": 1,
    visibility: "hidden",
  });
  const zone = zoneSensible({ x: GAUCHE, y: 10, width: utile, height: hauteur - BAS }, (evenement) => {
    const cadre = dessin.getBoundingClientRect();
    const position = ((evenement.clientX - cadre.left) / cadre.width) * largeur - GAUCHE;
    const i = Math.max(0, Math.min(dernier, Math.round((position / utile) * dernier)));
    repere.setAttribute("x1", x(i));
    repere.setAttribute("x2", x(i));
    repere.setAttribute("visibility", "visible");
    return contenu(i);
  });
  zone.addEventListener("pointerleave", () => repere.setAttribute("visibility", "hidden"));
  dessin.append(repere, zone);
}

/* Carte de chaleur : une seule teinte, ou deux teintes autour de zéro si divergente. */
export function carteDeChaleur(lignes, colonnes, valeurs, options = {}) {
  const { format = eurosCourts, divergente = false, unite = "" } = options;
  const largeur = largeurParDefaut();
  const marge = 92;
  const cote = 26;
  const hauteur = lignes.length * cote + 24;
  const pas = (largeur - marge) / colonnes.length;
  const toutes = valeurs.flat();
  const min = Math.min(...toutes);
  const max = Math.max(...toutes);
  const extreme = Math.max(...toutes.map(Math.abs), 1e-9);

  const melange = (couleur, part, fond) =>
    `color-mix(in oklab,${couleurCss(couleur)} ${Math.round(part)}%,var(${fond}))`;
  const teinte = (valeur) =>
    divergente
      ? melange(valeur < 0 ? "--rouge" : "--plus", (Math.abs(valeur) / extreme) * 100, "--neutre")
      : melange("--serie", ((valeur - min) / (max - min || 1)) * 92 + 8, "--surface-1");

  const dessin = toile(largeur, hauteur, "Carte de chaleur");
  lignes.forEach((ligne, i) => {
    dessin.append(texteSvg({ x: marge - 8, y: i * cote + 17, "text-anchor": "end" }, ligne));
    colonnes.forEach((colonne, j) => {
      const case_ = svg("rect", {
        x: marge + j * pas + 1,
        y: i * cote + 1,
        width: pas - 2,
        height: cote - 2,
        rx: 2,
        style: `fill:${teinte(valeurs[i][j])}`,
      });
      dessin.append(survol(case_, () => [`${tr(ligne)}, ${tr(colonne)}`, [["Valeur", format(valeurs[i][j])]]]));
    });
  });
  const uneEtiquetteSur = Math.ceil(colonnes.length / (largeur / 80));
  colonnes.forEach((colonne, j) => {
    if (j % uneEtiquetteSur) return;
    dessin.append(texteSvg({ x: marge + (j + 0.5) * pas, y: hauteur - 5, "text-anchor": "middle" }, colonne));
  });

  const bornes = divergente ? [-extreme, 0, extreme] : [min, max];
  const degrade = `linear-gradient(90deg,${bornes.map(teinte).join(",")})`;
  const echelle = h(
    "div",
    { class: "legende" },
    h("span", {}, format(bornes[0])),
    h("span", { style: `width:150px;height:11px;border-radius:3px;align-self:center;background:${degrade}` }),
    h("span", {}, format(bornes.at(-1)) + (unite ? ` ${tr(unite)}` : "")),
  );
  return h("div", {}, echelle, dessin);
}

/* Cascade horizontale : totaux gris, gains bleus, pertes rouges. etapes : [{ nom, valeur, type }] */
export function cascade(etapes, options = {}) {
  const { format = eurosCourts, formatBulle = euros, titre = "Cascade du repère au réalisé" } = options;
  const largeur = largeurParDefaut();
  const marge = 150;
  const cote = 34;
  const hauteur = etapes.length * cote + 26;
  let cumul = 0;
  const bornes = etapes.map(({ type, valeur }) => {
    const debut = type === "total" ? 0 : cumul;
    cumul = debut + valeur;
    return [debut, cumul];
  });
  const axe = graduations(Math.min(0, ...bornes.flat()), Math.max(...bornes.flat()));
  const x = (valeur) => marge + ((largeur - marge - 90) * (valeur - axe[0])) / (axe.at(-1) - axe[0]);
  const dessin = cadreHorizontal({ largeur, hauteur, axe, x, description: titre });

  etapes.forEach(({ nom, valeur, type }, i) => {
    const gauche = x(Math.min(...bornes[i]));
    const droite = x(Math.max(...bornes[i]));
    const estTotal = type === "total";
    const couleur = estTotal ? "--gris" : valeur < 0 ? "--rouge" : "--plus";
    const barre = svg("rect", {
      x: gauche,
      y: i * cote + 6,
      width: Math.max(droite - gauche, 1.5),
      height: cote - 12,
      rx: 3,
      fill: couleurCss(couleur),
    });
    dessin.append(
      texteSvg({ x: marge - 10, y: i * cote + 22, "text-anchor": "end", class: "fort" }, nom),
      survol(barre, () => [nom, [["Montant", formatBulle(valeur)]]]),
      texteSvg(
        { x: droite + 6, y: i * cote + 22, class: "fort" },
        (!estTotal && valeur > 0 ? "+" : "") + format(valeur),
      ),
    );
  });
  return dessin;
}

/* Sensibilités : effet défavorable et favorable de part et d'autre de zéro. */
export function tornade(facteurs) {
  const largeur = largeurParDefaut();
  const marge = etroit(largeur) ? 190 : 230;
  const cote = 34;
  const hauteur = facteurs.length * cote + 26;
  const extreme = Math.max(...facteurs.flatMap(({ bas, haut }) => [Math.abs(bas), Math.abs(haut)]), 1);
  const axe = graduations(-extreme, extreme, 6);
  const borne = axe.at(-1);
  const x = (valeur) => marge + ((largeur - marge - 20) * (valeur + borne)) / (2 * borne);
  const dessin = cadreHorizontal({
    largeur,
    hauteur,
    axe,
    x,
    description: "Sensibilité de la VAN",
    zeroMarque: true,
  });

  facteurs.forEach(({ facteur, bas, haut }, i) => {
    dessin.append(texteSvg({ x: marge - 10, y: i * cote + 22, "text-anchor": "end", class: "fort" }, facteur));
    for (const valeur of [bas, haut]) {
      dessin.append(
        svg("rect", {
          x: x(Math.min(valeur, 0)) + (valeur > 0 ? 1 : 0),
          y: i * cote + 7,
          width: Math.max(Math.abs(x(valeur) - x(0)) - 1, 0.5),
          height: cote - 14,
          rx: 3,
          fill: couleurCss(valeur < 0 ? "--rouge" : "--plus"),
        }),
      );
    }
    dessin.append(
      zoneSensible({ x: marge, y: i * cote, width: largeur - marge, height: cote }, () => [
        facteur,
        [
          ["Défavorable", eurosCourts(bas)],
          ["Favorable", eurosCourts(haut)],
        ],
      ]),
    );
  });
  const entrees = [
    ["Cas défavorable", "--rouge"],
    ["Cas favorable", "--plus"],
  ];
  return h("div", {}, legende(entrees), dessin);
}

/* Une barre de P10 à P90 par offre, avec un point au P50. */
export function intervalles(offres) {
  const largeur = largeurParDefaut();
  const marge = etroit(largeur) ? 190 : 210;
  const cote = 40;
  const hauteur = offres.length * cote + 26;
  const axe = graduations(Math.min(0, ...offres.map(({ p10 }) => p10)), Math.max(...offres.map(({ p90 }) => p90)));
  const x = (valeur) => marge + ((largeur - marge - 30) * (valeur - axe[0])) / (axe.at(-1) - axe[0]);
  const dessin = cadreHorizontal({ largeur, hauteur, axe, x, description: "Offres : P10, P50 et P90" });

  offres.forEach(({ nom, p10, p50, p90 }, i) => {
    const y = i * cote + 20;
    dessin.append(
      texteSvg({ x: marge - 10, y: y + 4, "text-anchor": "end", class: "fort" }, tr(nom).slice(0, 30)),
      svg("line", {
        x1: x(p10),
        x2: x(p90),
        y1: y,
        y2: y,
        stroke: couleurCss("--serie"),
        "stroke-width": 8,
        "stroke-linecap": "round",
        opacity: 0.35,
      }),
      svg("circle", {
        cx: x(p50),
        cy: y,
        r: 6,
        fill: couleurCss("--serie"),
        stroke: couleurCss("--surface-1"),
        "stroke-width": 2,
      }),
      texteSvg({ x: x(p50), y: y - 11, "text-anchor": "middle", class: "fort" }, eurosCourts(p50)),
      zoneSensible({ x: marge, y: i * cote, width: largeur - marge, height: cote }, () => [
        nom,
        [
          ["P90", eurosCourts(p90)],
          ["P50", eurosCourts(p50)],
          ["P10", eurosCourts(p10)],
        ],
      ]),
    );
  });
  return dessin;
}
