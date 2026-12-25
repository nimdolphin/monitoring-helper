"""База клиентов файлом Excel (.xlsx), без дополнительных программ."""
import io
import zipfile
from xml.sax.saxutils import escape

BAD = {c: None for c in range(32) if c not in (9, 10, 13)}


def col(i):
    return (chr(64 + i // 26) if i >= 26 else "") + chr(65 + i % 26)


def sheet(rows, widths):
    out = []
    for r, row in enumerate(rows, 1):
        cells = []
        for i, v in enumerate(row):
            ref, st = f"{col(i)}{r}", ' s="1"' if r == 1 else ""
            if v is None or v == "":
                continue
            if isinstance(v, (int, float)):
                cells.append(f'<c r="{ref}"{st}><v>{v}</v></c>')
            else:
                cells.append(f'<c r="{ref}" t="inlineStr"{st}><is><t xml:space="preserve">{escape(str(v).translate(BAD))}</t></is></c>')
        out.append(f'<row r="{r}">{"".join(cells)}</row>')
    cols = "".join(f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>' for i, w in enumerate(widths, 1))
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
            f'<cols>{cols}</cols><sheetData>{"".join(out)}</sheetData></worksheet>')


def workbook(sheets):
    """sheets: [(название, строки, ширина колонок)]. Возвращает байты файла."""
    ns = "http://schemas.openxmlformats.org"
    head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    n = range(1, len(sheets) + 1)
    files = {
        "[Content_Types].xml": f'{head}<Types xmlns="{ns}/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in n) + "</Types>",
        "_rels/.rels": f'{head}<Relationships xmlns="{ns}/package/2006/relationships"><Relationship Id="rId1" Type="{ns}/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'{head}<workbook xmlns="{ns}/spreadsheetml/2006/main" xmlns:r="{ns}/officeDocument/2006/relationships"><sheets>'
            + "".join(f'<sheet name="{escape(sheets[i - 1][0])}" sheetId="{i}" r:id="rId{i}"/>' for i in n) + "</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": f'{head}<Relationships xmlns="{ns}/package/2006/relationships">'
            + "".join(f'<Relationship Id="rId{i}" Type="{ns}/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in n)
            + f'<Relationship Id="rId{len(sheets) + 1}" Type="{ns}/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>',
        "xl/styles.xml": f'{head}<styleSheet xmlns="{ns}/spreadsheetml/2006/main"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border/></borders>'
            '<cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="2"><xf xfId="0"/><xf xfId="0" fontId="1" applyFont="1"/></cellXfs></styleSheet>',
    }
    for i in n:
        files[f"xl/worksheets/sheet{i}.xml"] = sheet(sheets[i - 1][1], sheets[i - 1][2])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for k, v in files.items():
            z.writestr(k, v)
    return buf.getvalue()


def clients_file(people, hm, now):
    """people: клиенты из Api.a_clients. Лист 1: клиенты с итогами, лист 2: все записи."""
    words = {"active": "", "cancelled": "отменена", "noshow": "визита не было"}
    top = [["Имя", "Ник в Telegram", "Телефон или контакт", "Визитов", "Оплачено всего", "Первый визит", "Последний визит", "Следующая запись", "Язык"]]
    every = [["Дата", "Начало", "Конец", "Имя", "Ник в Telegram", "Телефон или контакт", "Услуга", "Цена при записи", "Оплачено", "Состояние"]]
    for c in people:
        nick = "@" + c["username"] if c["username"] else ""
        good = [b for b in c["bookings"] if b["status"] == "active"]
        been = [b for b in good if (b["date"], b["start"]) <= now]
        soon = [b["date"] for b in good if (b["date"], b["start"]) > now]
        paid = [x for x in (b["due"] if b["paid"] is None else b["paid"] for b in been) if x is not None]
        top.append([c["name"], nick, c["contact"], len(been), sum(paid), min((b["date"] for b in been), default=""),
                    max((b["date"] for b in been), default=""), min(soon, default=""), "английский" if c["lang"] == "en" else "русский"])
        for b in c["bookings"]:
            came = (b["date"], b["start"]) <= now and b["status"] == "active"
            every.append([b["date"], hm(b["start"]), hm(b["end"]), c["name"], nick, c["contact"], b["title"], b["price"],
                          (b["due"] if b["paid"] is None else b["paid"]) if came else None, words[b["status"]] or ("была" if came else "будет")])
    every[1:] = sorted(every[1:], key=lambda r: (r[0], r[1].zfill(5)), reverse=True)
    return workbook([("Клиенты", top, [20, 20, 24, 10, 16, 14, 16, 18, 12]), ("Записи", every, [12, 9, 9, 20, 20, 24, 44, 26, 14, 16])])
