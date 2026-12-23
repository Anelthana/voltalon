"""Export .xlsx minimal, sans dépendance : une liste de feuilles (nom, lignes)."""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Iterable, Sequence
from typing import Any
from xml.sax.saxutils import escape, quoteattr

ENTETE = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
FORMATS = "http://schemas.openxmlformats.org"
ESPACE_FEUILLE = f'xmlns="{FORMATS}/spreadsheetml/2006/main"'
ESPACE_RELATIONS = f'xmlns="{FORMATS}/package/2006/relationships"'
RELATION = f"{FORMATS}/officeDocument/2006/relationships"
TYPE_CLASSEUR = "application/vnd.openxmlformats-officedocument.spreadsheetml"
CARACTERES_INTERDITS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

Lignes = Sequence[Sequence[Any]]


def _colonne(rang: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA."""
    lettres = ""
    while rang >= 0:
        lettres, rang = chr(65 + rang % 26) + lettres, rang // 26 - 1
    return lettres


def _noms_uniques(noms: Iterable[str]) -> list[str]:
    """Noms acceptés par Excel : 31 caractères au plus, sans signe interdit ni doublon."""
    retenus: list[str] = []
    for nom in noms:
        base = re.sub(r"[\[\]:*?/\\']", " ", nom)[:28] or "Feuille"
        candidat, numero = base, 2
        while candidat.lower() in {retenu.lower() for retenu in retenus}:
            candidat, numero = f"{base[:25]} {numero}", numero + 1
        retenus.append(candidat)
    return retenus


def _cellule(reference: str, valeur: Any) -> str:
    if isinstance(valeur, (int, float)) and not isinstance(valeur, bool):
        return f'<c r="{reference}"><v>{valeur}</v></c>'
    texte = escape(CARACTERES_INTERDITS.sub("", str(valeur)))
    return f'<c r="{reference}" t="inlineStr"><is><t xml:space="preserve">{texte}</t></is></c>'


def _feuille(lignes: Lignes) -> str:
    morceaux = [f"{ENTETE}<worksheet {ESPACE_FEUILLE}><sheetData>"]
    for numero, ligne in enumerate(lignes, 1):
        cellules = (_cellule(f"{_colonne(c)}{numero}", v) for c, v in enumerate(ligne) if v is not None)
        morceaux.append(f'<row r="{numero}">{"".join(cellules)}</row>')
    return "".join(morceaux) + "</sheetData></worksheet>"


def _types(nb_feuilles: int) -> str:
    feuilles = "".join(
        f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="{TYPE_CLASSEUR}.worksheet+xml"/>'
        for i in range(1, nb_feuilles + 1)
    )
    return (
        f'{ENTETE}<Types xmlns="{FORMATS}/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f'<Override PartName="/xl/workbook.xml" ContentType="{TYPE_CLASSEUR}.sheet.main+xml"/>'
        f"{feuilles}</Types>"
    )


def _relations(cibles: Sequence[tuple[str, str]]) -> str:
    """cibles : (type, fichier)."""
    liens = "".join(
        f'<Relationship Id="rId{i}" Type="{RELATION}/{nature}" Target="{fichier}"/>'
        for i, (nature, fichier) in enumerate(cibles, 1)
    )
    return f"{ENTETE}<Relationships {ESPACE_RELATIONS}>{liens}</Relationships>"


def _classeur(noms: Sequence[str]) -> str:
    feuilles = "".join(f'<sheet name={quoteattr(nom)} sheetId="{i}" r:id="rId{i}"/>' for i, nom in enumerate(noms, 1))
    return f'{ENTETE}<workbook {ESPACE_FEUILLE} xmlns:r="{RELATION}"><sheets>{feuilles}</sheets></workbook>'


def xlsx(feuilles: Sequence[tuple[str, Lignes]]) -> bytes:
    noms = _noms_uniques(nom for nom, _ in feuilles)
    fichiers = [("worksheet", f"worksheets/sheet{i}.xml") for i in range(1, len(noms) + 1)]
    contenu = io.BytesIO()
    with zipfile.ZipFile(contenu, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", _types(len(noms)))
        archive.writestr("_rels/.rels", _relations([("officeDocument", "xl/workbook.xml")]))
        archive.writestr("xl/workbook.xml", _classeur(noms))
        archive.writestr("xl/_rels/workbook.xml.rels", _relations(fichiers))
        for (_, fichier), (_, lignes) in zip(fichiers, feuilles, strict=True):
            archive.writestr(f"xl/{fichier}", _feuille(lignes))
    return contenu.getvalue()
