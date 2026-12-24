# Voltalon

![Voltalon](docs/banniere.png)

[English](README.md) | Français

Logiciel gratuit et libre pour estimer ce qu'une batterie raccordée au réseau électrique peut gagner, comparer ce résultat au réel et calculer sa rentabilité. Il tourne sur ton ordinateur, sans compte ; tes données y restent.

> Outil d'étude, sans garantie. Les résultats sont des simulations, pas un conseil en investissement. Seul le revenu des batteries britanniques existantes est mesuré. Face à elles, le modèle standard surestime beaucoup les réserves : voir [Validation](#validation). Aucun revenu français n'est public. Projet indépendant, sans lien avec les entreprises et organismes cités.

![Page Repère de marché : revenu mensuel d'une batterie type](docs/application-fr.png)

## Lancer

1. Installer [Python 3.11 ou plus récent](https://www.python.org/downloads/) (sous Windows, cocher « Add python.exe to PATH »).
2. [Télécharger le projet](https://github.com/Anelthana/voltalon/archive/refs/heads/main.zip) et le décompresser.
3. Windows : double-cliquer sur `lancer.bat`. Mac et Linux : `sh lancer.sh`.

Le premier lancement installe les bibliothèques et charge environ 14 mois de prix, ce qui prend quelques minutes. L'interface s'ouvre ensuite sur http://127.0.0.1:8765, en français ou en anglais selon le navigateur ; un bouton en haut à droite change de langue.

## Pages

| Page | Question traitée |
|---|---|
| Repère de marché | Combien gagne une batterie type, mois par mois ? |
| Prix et prévision | Quelle volatilité, et quel prix demain ? |
| Rejeu de l'actif | Qu'aurait pu gagner cet actif sur une période ? |
| Comparaison publique | Voltalon est-il proche des chiffres publiés par d'autres ? |
| Batteries réelles | Voltalon se comporte-t-il comme les vraies batteries françaises ? |
| Grande-Bretagne | Qu'a gagné telle batterie britannique tel jour ? Que gagnerait un projet ? |
| Audit de performance | Pourquoi le réalisé est-il sous le repère ? |
| Valorisation | TRI, VAN, dette, sensibilités |
| Dimensionnement | Quelle durée de stockage ? |
| Offres de tolling | Quelle offre vaut le plus, à horizon égal ? |

L'API REST est décrite sur `/docs`, le serveur MCP répond sur `/mcp`.

## Origine des données

Aucun prix n'est fourni avec le logiciel : chaque utilisateur les charge lui-même depuis les sources ci-dessous, dont les conditions s'appliquent. La licence du code ne couvre pas ces données.

- **Day-ahead : réel.** Energy-Charts (Fraunhofer ISE), CC BY 4.0, données Bundesnetzagentur | SMARD.de. Exception : pour l'Espagne, usage privé et interne seulement.
- **FCR et capacité aFRR en France : réelles.** RTE, portail Services, page Balancing Capacities. Réutilisation permise en citant la source. L'aFRR est publiée en continu depuis le 1er janvier 2026. RTE publie en € par MW et par quart d'heure ; Voltalon convertit en €/MW/h.
- **Énergie aFRR en France : réelle.** RTE, page Balancing : volumes activés et prix moyen pondéré, au quart d'heure. La part activée d'une offre est le volume activé en France divisé par 950 MW, moyenne des offres sur 13 jours relevés.
- **Parc de batteries français : réel.** RTE éCO2mix via ODRÉ, Licence Ouverte 2.0. Le flux ne garde qu'environ deux mois ; l'historique local s'allonge à chaque lancement.
- **Volumes de réserve et puissance du parc en France : réel.** RTE, portail Services ; registre national des installations de stockage via ODRÉ, Licence Ouverte 2.0.
- **Grande-Bretagne : réel.** Programmes, compteurs et prix d'Elexon, enchères de réserve de NESO et prix de la veille de LCCC, chargés à l'ouverture de la page. Contrats du marché de capacité (registre NESO) fournis avec le logiciel.
- **Modélisés**, à partir d'hypothèses réglables : intraday et capacité aFRR française avant 2026. Un import (page Données) les remplace, et passe avant tout chargement automatique.
- **Solaire : modélisé** (géométrie solaire et nébulosité aléatoire).

Les prix se mettent à jour à chaque lancement (`VOLTALON_HORS_LIGNE=1` pour l'éviter). L'interface RTE utilisée est publique mais non documentée : si elle change, l'application continue avec les prix déjà chargés.

L'interface affiche la part du revenu qui dépend de prix modélisés.

## Méthode et limites

- Un programme linéaire par jour, au quart d'heure (`voltalon/moteur.py`).
- Central : la veille, day-ahead et réserves choisis sur des prévisions qui n'utilisent que le passé (réserves : moyenne par bloc des 7 derniers jours). Le jour même, activations aFRR réelles et réajustement intraday par pas de 4 h, sans connaître la suite. Règlement aux prix réels.
- Plafond : prix connus d'avance, inatteignable en pratique.
- Prudent : prix de la veille, sans intraday.
- Retour à mi-charge chaque soir : pour 2 h de stockage, cela coûte au plus 2 % du revenu. Aucun effet de la batterie sur les prix.
- L'énergie aFRR est répartie au prorata des offres et réglée au prix moyen, seulement quand ce prix bat le day-ahead. La simulation en livre moins que les vraies batteries : c'est prudent.
- La valorisation suit un scénario de saturation des réserves (3, 6 ou 12 ans, planchers de 20, 25 et 40 %). Le dispatch est ré-optimisé à chaque niveau de prix. Ces vitesses sont des hypothèses, pas des prévisions.
- Les revenus sont bruts : la commission de l'agrégateur (15 % par défaut) n'est déduite que dans la valorisation.
- Investissement par défaut : 620 k€/MW pour 2 h, ordre de grandeur publié par Solmeria pour la France.
- Offres de réserve : refusées si le marché paie moins que 25 % du prix attendu (réglable). Cette valeur redonne à peu près l'aFRR livrée par les vraies batteries. La puissance refusée est re-planifiée sur l'énergie.
- Réserves en France : une batterie ne peut pas vendre plus, par MW, que ce que RTE achète divisé par la puissance de toutes les batteries (registre national). C'est un maximum moyen, pas une prévision. Le réglage « Plafond des réserves » permet de le retirer, ou de réduire l'aFRR à ce que semblent livrer les batteries du réseau de transport (24 % de leur puissance à la hausse, 17 % à la baisse, fin 2026) : voir [Validation](validation/README.md#france).
- Réserves hors de France et de Grande-Bretagne : exclues tant que leurs prix ne sont pas importés, car aucun prix réel n'est chargé.
- Rendement aller-retour par défaut : 77 %, auxiliaires compris, mesuré sur les batteries françaises. Le mode Grande-Bretagne garde 85 %, mesuré sur les batteries britanniques.
- Taux de réalisation : la rentabilité ne retient que 80 % du revenu simulé. C'est le coefficient publié par Modo, tiré du marché britannique, pas une mesure française. Notre propre comparaison britannique ne le confirme pas : sur un hiver gardé de côté pour le test, les vraies batteries ont gagné 85 % du revenu simulé par le modèle Grande-Bretagne, mais 141 % de celui du modèle standard.
- Aucun revenu réel de batterie française n'est public. La page Batteries réelles valide le comportement (heures et prix de charge et de décharge), pas le revenu.
- Intraday : aucune source française gratuite et réutilisable automatiquement n'a été trouvée. Nord Pool et EPEX vendent l'historique ; les conditions de JAO interdisent la collecte par robot. L'effet est faible : annuler ou doubler l'écart modélisé entre intraday et day-ahead change le revenu de 2 % environ (76 jours de janvier à octobre 2026).

## Validation

**Le revenu des batteries britanniques existantes est reconstitué à partir de données publiques, sans modèle.** Choisis une des 164 batteries et un jour depuis avril 2025 : Voltalon suit la méthode des indices du secteur. C'est une estimation aux prix publics, pas la comptabilité de l'exploitant. Le marché de capacité est ajouté pour 112 d'entre elles. Sur 22 batteries parmi les mieux classées, comparées à une autre source publique pendant un mois, l'écart médian est de 4 300 £/MW/an, pour des revenus de 107 000 à 143 000. Les plus gros écarts viennent de conventions de calcul différentes.

**Les projets sont simulés.** Le modèle a été réglé sur avril à décembre 2026, puis testé sur l'hiver précédent, gardé de côté jusque-là (en £/MW/an, hors marché de capacité) :

| | Réel | Simulé | Réel / simulé |
|---|---|---|---|
| Réglage, avril à décembre 2026 | 65 400 | 61 600 | 106 % |
| Test, hiver 2025-26 | 39 000 | 45 900 | 85 % |

- C'est un rejeu, pas une prévision : le modèle reçoit les prix de la période et les réserves gagnées par les batteries du même type. Sur l'énergie seule, le test donne 80 %.
- Le test n'est pas parfaitement à l'aveugle : le modèle a été simplifié après. Voir [le détail](validation/README.md#simulated-revenue-of-a-project) (en anglais).
- Sur le test, l'erreur est d'environ 51 % pour une batterie seule. Aucun modèle essayé ne prédit une batterie précise un jour précis.
- Le modèle standard, sans plafond de réserves, vend presque trois fois trop de réserves (40 900 contre 15 100) et gagne trop peu sur l'énergie.
- Les versions précédentes annonçaient 96 %. Ce chiffre reposait sur une mesure moins juste du revenu réel : il est retiré.

Méthode, limites et script : [validation/README.md](validation/README.md) (en anglais).

## Développement

    python -m pip install -r requirements-dev.txt
    python -m pytest --cov
    ruff check . && ruff format --check . && mypy

Ces contrôles tournent à chaque envoi, sous Windows, macOS et Linux, avec une recherche des failles connues dans les dépendances. L'interface (`voltalon/static/js`) n'a pas d'étape de compilation ; elle est vérifiée avec [Biome](https://biomejs.dev).

| Fichiers | Contenu |
|---|---|
| `moteur.py`, `prevision.py` | optimisation d'une journée, prévision des prix |
| `marche.py` | sources publiques, imports, base locale |
| `etudes.py`, `projet.py`, `finance.py`, `audit.py`, `calage.py` | études affichées dans l'interface |
| `mesure.py`, `britannique.py` | Grande-Bretagne : revenu mesuré, projets simulés |
| `execution.py` | calculs en parallèle, résultats gardés |
| `app.py` | API, MCP et serveur web |
| `static/js/pages/` | un fichier par page |

Les dépendances sont déclarées dans `pyproject.toml` ; `requirements.txt` et `requirements-dev.txt` fixent leurs versions.

## Licence

[MIT](LICENSE) : chacun peut utiliser, modifier et redistribuer le logiciel, même à des fins commerciales, en gardant la mention de licence.

Les corrections et les idées sont bienvenues, en particulier des revenus réels de batteries, même anonymisés.
