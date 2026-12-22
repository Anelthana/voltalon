"""Chaque texte affiché a sa traduction anglaise, et le dictionnaire ne contient rien d'inutile."""
import ast, json, re
from pathlib import Path
from voltalon import etudes, marche, modeles

R = Path(__file__).parent.parent / "voltalon"
EN = json.loads((R / "static/en.js").read_text("utf-8").split("const EN=", 1)[1].rstrip().rstrip(";"))
IDENTIQUES = {"use strict", "Content-Type", "Bearer ", "Europe/Paris", "nav a", " · Voltalon", "Français", " €/MWh", " MW", "Voltalon %", "SoC %",
              "API REST", "FCR, €/MW/h", "{0} MW / {1} MWh, {2}{3}", "Forsyt BESS Reference", "RTE éCO2mix", "éCO2mix",
              "marché", "en cours"}     # les deux derniers sont des valeurs internes, jamais affichées
TECHNIQUE = re.compile(r"^(margin|color|white-space|max-width|font-style|default-src)|SELECT|INSERT|UPDATE|CREATE|DELETE|=|^/")


def gabarits(s):
    """Phrases à trous Tr`...` : (position, clé)."""
    out = []
    def lire(i):
        d, k, n = i - 1, "", 0
        while s[i] != "`":
            if s[i:i + 2] == "${":
                i, p = i + 2, 1
                while p:
                    if s[i] == "`":
                        i = lire(i + 1); continue
                    if s[i] in "\"'":
                        i = s.index(s[i], i + 1)
                    p += (s[i] == "{") - (s[i] == "}"); i += 1
                k += "{%d}" % n; n += 1
            else:
                k += s[i]; i += 1
        if s[:d].endswith("Tr"):
            out.append(k)
        return i + 1
    i = 0
    while i < len(s):
        if s[i] == "`": i = lire(i + 1)
        elif s[i] == '"': i = re.compile(r'"(?:[^"\\]|\\.)*"').match(s, i).end()
        elif s.startswith("/*", i): i = s.index("*/", i) + 2
        else: i += 1
    return out


def textes():
    T = set()
    for f in ("app.js", "graphes.js"):
        s = (R / "static" / f).read_text("utf-8")
        T |= set(gabarits(s)) | {json.loads(m) for m in re.findall(r'"(?:[^"\\\n]|\\.)*"', re.sub(r"/\*.*?\*/", "", s, flags=re.S))}
    T |= set(re.findall(r"data-tr>([^<]+)<", (R / "static/index.html").read_text("utf-8")))
    ref = json.loads((R / "references.json").read_text("utf-8"))
    T |= {*modeles.ZONES.values(), *marche.SERIES.values(), *modeles.PRODUITS, modeles.Actif().nom, ref["parc"]["date"]}
    T |= {x[k] for g in ("mensuel", "annuel") for x in ref[g] for k in ("nom", "note")}
    for f in ("etudes", "finance", "marche", "modeles", "app", "britannique"):     # messages et libellés renvoyés par les calculs
        a = ast.parse((R / f"{f}.py").read_text("utf-8"))
        for n in ast.walk(a):
            if isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("ValueError", "bilan", "JSONResponse"):
                T |= {c.value for x in n.args[:1] for c in ast.walk(x) if isinstance(c, ast.Constant) and isinstance(c.value, str) and not isinstance(x, ast.JoinedStr)}
            if isinstance(n, ast.keyword) and n.arg in ("nom", "action", "sujet") and isinstance(n.value, ast.Constant):
                T.add(n.value.value)
            if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "texte_action":
                T |= {v.value for v in n.value.values}
            if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "cas" and isinstance(n.value, ast.List):
                T |= {e.elts[0].value for e in n.value.elts if isinstance(e, ast.Tuple) and isinstance(e.elts[0], ast.Constant)}
    return T


def test_tout_est_traduit():
    T = textes()
    a_traduire = {k for k in T if re.search("[A-Za-zà-ÿ]{2}", k) and (re.search("[à-ÿÀ-Ý]", k) or " " in k) and not TECHNIQUE.search(k)}
    assert sorted(a_traduire - set(EN) - IDENTIQUES) == []
    assert sorted(set(EN) - T) == []
    for k, v in EN.items():
        assert sorted(re.findall(r"\{\d\}", k)) == sorted(re.findall(r"\{\d\}", v)), k


def test_csv_en_anglais():
    fr = "horodatage;produit;volume_mwh;revenu_eur\n2026-11-01T00:00;afrr_capacite;;412,5\n2026-11-01T04:00;indispo;40;0"
    en = "timestamp;product;volume_mwh;revenue_eur\n2026-11-01T00:00;afrr_capacity;;412.5\n2026-11-01T04:00;outage;40;0"
    assert etudes.lire_registre(fr) == etudes.lire_registre(en) and len(etudes.lire_registre(en)) == 2
    assert marche.lire_csv("timestamp;value\n2026-11-01T00:00;5") == [dict(horodatage="2026-11-01T00:00", valeur="5")]
