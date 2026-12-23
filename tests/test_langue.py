"""Chaque texte affiché a sa traduction anglaise, et le dictionnaire ne contient rien d'inutile."""

import ast
import json
import re
from pathlib import Path

from voltalon import audit, marche, modeles

PAQUET = Path(marche.__file__).parent
JS = PAQUET / "static" / "js"
ANGLAIS = json.loads((JS / "en.js").read_text("utf-8").split("const EN = ", 1)[1].rstrip().rstrip(";"))
MODULES = ("app", "audit", "britannique", "calage", "etudes", "finance", "marche", "mesure", "modeles", "projet")

IDENTIQUES = {  # mêmes mots dans les deux langues, ou valeurs jamais affichées
    " MW",
    " MWh",
    " · Voltalon",
    " €/MWh",
    "API REST",
    "Bearer ",
    "Content-Type",
    "Europe/Paris",
    "FCR, €/MW/h",
    "Forsyt BESS Reference",
    "Français",
    "RTE éCO2mix",
    "SoC %",
    "Voltalon %",
    "en cours",
    "marché",
    "nav a",
    "use strict",
    "{0} MW / {1} MWh, {2}{3}",
    "éCO2mix",
}
TECHNIQUE = re.compile(
    r"^(margin|color|white-space|max-width|font-style|default-src)|SELECT|INSERT|UPDATE|CREATE|DELETE|=|^/"
)
CHAINE = re.compile(r'"(?:[^"\\\n]|\\.)*"')
COMMENTAIRE = re.compile(r"/\*.*?\*/", re.S)
CHAMPS_AFFICHES = {"nom", "action", "sujet"}
APPELS_AFFICHES = {"ValueError", "bilan", "JSONResponse"}
VARIABLES_AFFICHEES = {"CONSEILS", "effets"}


def phrases_a_trous(source):
    """Clés des gabarits Tr`...${x}...` : chaque trou devient {0}, {1}..."""
    cles = []

    def lire(i):
        """Lit le gabarit qui commence en i, juste après l'accent grave ; rend la position qui suit sa fin."""
        avant, cle, trous = source[: i - 1], "", 0
        while source[i] != "`":
            if source[i : i + 2] != "${":
                cle, i = cle + source[i], i + 1
                continue
            i, profondeur = i + 2, 1
            while profondeur:
                if source[i] == "`":
                    i = lire(i + 1)
                    continue
                if source[i] in "\"'":
                    i = source.index(source[i], i + 1)
                profondeur += (source[i] == "{") - (source[i] == "}")
                i += 1
            cle, trous = f"{cle}{{{trous}}}", trous + 1
        if avant.endswith("Tr"):
            cles.append(cle)
        return i + 1

    i = 0
    while i < len(source):
        if source[i] == "`":
            i = lire(i + 1)
        elif source[i] == '"':
            i = CHAINE.match(source, i).end()
        elif source.startswith("/*", i):
            i = source.index("*/", i) + 2
        else:
            i += 1
    return cles


def textes_de_l_interface():
    textes = set(re.findall(r"data-tr>([^<]+)<", (PAQUET / "static" / "index.html").read_text("utf-8")))
    for fichier in JS.rglob("*.js"):
        if fichier.name not in ("en.js", "langue.js"):
            source = fichier.read_text("utf-8")
            textes |= set(phrases_a_trous(source))
            textes |= {json.loads(chaine) for chaine in CHAINE.findall(COMMENTAIRE.sub("", source))}
    return textes


def constantes(noeud):
    """Textes d'une expression, sauf les phrases à trous, qui ne peuvent pas être traduites mot à mot."""
    if isinstance(noeud, ast.JoinedStr):
        return set()
    return {n.value for n in ast.walk(noeud) if isinstance(n, ast.Constant) and isinstance(n.value, str)}


def textes_des_calculs():
    """Messages et libellés que les calculs renvoient à l'interface."""
    textes = set()
    for module in MODULES:
        for noeud in ast.walk(ast.parse((PAQUET / f"{module}.py").read_text("utf-8"))):
            if isinstance(noeud, ast.Call) and getattr(noeud.func, "id", "") in APPELS_AFFICHES and noeud.args:
                textes |= constantes(noeud.args[0])
            elif isinstance(noeud, ast.Dict):
                for cle, valeur in zip(noeud.keys, noeud.values, strict=True):
                    if getattr(cle, "value", None) in CHAMPS_AFFICHES and isinstance(valeur, ast.Constant):
                        textes.add(valeur.value)
            elif isinstance(noeud, ast.Assign) and getattr(noeud.targets[0], "id", "") in VARIABLES_AFFICHEES:
                affiches = noeud.value.values if isinstance(noeud.value, ast.Dict) else noeud.value.elts
                textes |= {(x.elts[0] if isinstance(x, ast.Tuple) else x).value for x in affiches}
    return textes


def textes_des_references():
    references = json.loads((PAQUET / "references.json").read_text("utf-8"))
    sources = references["mensuel"] + references["annuel"]
    return {source[cle] for source in sources for cle in ("nom", "note")} | {references["parc"]["date"]}


def test_tout_est_traduit():
    listes = {*modeles.ZONES.values(), *marche.SERIES.values(), *modeles.PRODUITS, modeles.Actif().nom}
    textes = textes_de_l_interface() | textes_des_calculs() | textes_des_references() | listes
    a_traduire = {
        texte
        for texte in textes
        if re.search("[A-Za-zà-ÿ]{2}", texte)
        and (re.search("[à-ÿÀ-Ý]", texte) or " " in texte)
        and not TECHNIQUE.search(texte)
    }
    assert sorted(a_traduire - set(ANGLAIS) - IDENTIQUES) == []
    assert sorted(set(ANGLAIS) - textes) == []


def test_memes_trous_dans_les_deux_langues():
    for francais, anglais in ANGLAIS.items():
        assert sorted(re.findall(r"\{\d\}", francais)) == sorted(re.findall(r"\{\d\}", anglais)), francais


def test_csv_en_anglais():
    francais = (
        "horodatage;produit;volume_mwh;revenu_eur\n2026-11-01T00:00;afrr_capacite;;412,5\n2026-11-01T04:00;indispo;40;0"
    )
    anglais = (
        "timestamp;product;volume_mwh;revenue_eur\n2026-11-01T00:00;afrr_capacity;;412.5\n2026-11-01T04:00;outage;40;0"
    )
    assert audit.lire_registre(francais) == audit.lire_registre(anglais)
    assert len(audit.lire_registre(anglais)) == 2
    lignes = marche.lire_csv("timestamp;value\n2026-11-01T00:00;5")
    assert lignes == [{"horodatage": "2026-11-01T00:00", "valeur": "5"}]
