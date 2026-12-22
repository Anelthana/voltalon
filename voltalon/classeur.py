"""Export .xlsx minimal, sans dépendance : une liste de feuilles (nom, lignes)."""
import io, re, zipfile
from xml.sax.saxutils import escape


def _col(i):
    s = ""
    while i >= 0:
        s, i = chr(65 + i % 26) + s, i // 26 - 1
    return s


def xlsx(feuilles):
    b, ns = io.BytesIO(), 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    noms, vus = [], set()
    for n, _ in feuilles:
        n = base = re.sub(r"[\[\]:*?/\\']", " ", n)[:28] or "Feuille"
        k = 2
        while n.lower() in vus:
            n, k = f"{base[:25]} {k}", k + 1
        vus.add(n.lower()); noms.append(n)
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        x = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        z.writestr("[Content_Types].xml", x + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" '
                   'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   + "".join(f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" ContentType="application/vnd.openxmlformats-'
                             'officedocument.spreadsheetml.worksheet+xml"/>' for i in range(len(noms))) + "</Types>")
        rr = 'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"'
        z.writestr("_rels/.rels", f'{x}<Relationships {rr}><Relationship Id="rId1" Type="{rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml", f'{x}<workbook {ns} xmlns:r="{rel}"><sheets>' + "".join(
            f'<sheet name="{escape(n, {chr(34): "&quot;"})}" sheetId="{i + 1}" r:id="rId{i + 1}"/>' for i, n in enumerate(noms)) + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", f"{x}<Relationships {rr}>" + "".join(
            f'<Relationship Id="rId{i + 1}" Type="{rel}/worksheet" Target="worksheets/sheet{i + 1}.xml"/>' for i in range(len(noms))) + "</Relationships>")
        for i, (_, lignes) in enumerate(feuilles):
            o = [f'{x}<worksheet {ns}><sheetData>']
            for r, l in enumerate(lignes, 1):
                o.append(f'<row r="{r}">')
                for c, v in enumerate(l):
                    if v is None:
                        continue
                    ref = f"{_col(c)}{r}"
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        o.append(f'<c r="{ref}"><v>{v}</v></c>')
                    else:
                        t = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(v))
                        o.append(f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{escape(t)}</t></is></c>')
                o.append("</row>")
            z.writestr(f"xl/worksheets/sheet{i + 1}.xml", "".join(o) + "</sheetData></worksheet>")
    return b.getvalue()
