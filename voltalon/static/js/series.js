/* Séries de graphique tirées des résultats du serveur. */
import { COULEURS, PRODUITS } from "./graphes.js";

/* Une série par marché présent dans les lignes ; ceux qui restent sous 0,5 € partout sont omis. */
export function seriesParProduit(lignes, facteur = 1) {
  const present = (produit) => lignes.some((ligne) => Math.abs(ligne[produit] || 0) > 0.5);
  return PRODUITS.filter(present).map((produit) => ({
    nom: produit,
    couleur: COULEURS[produit],
    valeurs: lignes.map((ligne) => (ligne[produit] || 0) * facteur),
  }));
}
