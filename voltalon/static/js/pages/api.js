/* API et méthode : comment les chiffres sont produits, et comment les utiliser ailleurs. */
import { bloc, h, lienExterne } from "../dom.js";
import { Tr } from "../langue.js";
import { enTete } from "../tableau.js";

const texte = (contenu) => h("p", { style: "max-width:75ch" }, contenu);
const section = (titre, ...contenu) => bloc(h("h3", {}, titre), ...contenu);

function afficher(page) {
  page.append(
    ...enTete("API et méthode", "Comment les chiffres sont produits, et comment les utiliser ailleurs."),
    section(
      "Calcul du repère",
      texte(
        "Chaque journée est un problème d'optimisation linéaire au quart d'heure. Il respecte la puissance, l'énergie, le rendement, le raccordement, la limite de cycles et l'énergie à garder derrière chaque MW de réserve.",
      ),
      texte(
        "Cas central : la veille, les positions day-ahead et les réserves sont fixées sur des prévisions qui n'utilisent que le passé, prix de réserve compris. Le jour même, la batterie subit les activations aFRR réelles et se réajuste en intraday toutes les 4 heures, sans connaître la suite de la journée. Tout est réglé aux prix réels.",
      ),
      texte("Plafond : tous les prix sont connus d'avance. Aucun opérateur ne peut l'atteindre."),
    ),
    section(
      "Limites à garder en tête",
      texte(
        "La batterie revient à mi-charge chaque soir : pour 2 h de stockage, cela coûte au plus 2 % du revenu. Les réserves sont limitées à ce que RTE achète, partagé entre toutes les batteries : c'est une moyenne, une batterie précise peut faire mieux ou moins bien. Hors de France et de Grande-Bretagne, une réserve ne compte que si tu importes ses prix. Les prix intraday sont modélisés, faute de source libre : effet d'environ 2 %. La simulation livre moins d'énergie aFRR que les vraies batteries, ce qui est prudent. Les revenus réels des batteries françaises ne sont pas publics : personne ne peut vérifier un total, seulement le comportement.",
      ),
    ),
    section(
      "API REST",
      texte("Toutes les études sont accessibles en JSON."),
      h(
        "p",
        {},
        lienExterne("/docs", "Ouvrir la documentation interactive"),
        " (elle charge ses scripts depuis Internet)",
      ),
      texte("Pour exiger un jeton, définis la variable d'environnement VOLTALON_JETON avant le lancement."),
    ),
    section(
      "Assistants IA (MCP)",
      texte(
        Tr`Adresse du serveur MCP : ${location.origin}/mcp. Outils : indice_repere, simuler_periode, valoriser_actif, comparer_offres_tolling.`,
      ),
    ),
  );
}

export default { titre: "API et méthode", groupe: "Régler", afficher };
