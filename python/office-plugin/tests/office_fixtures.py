"""Office files for the tests, written in code rather than committed.

A binary fixture is one nobody can read the diff of. The libraries the plugin
reads with can also write, so every file here is a few lines that say what is
in it — and a test that needs one more heading or one more slide adds a line.
"""
from __future__ import annotations

import io
import struct

from PIL import Image


def png(width: int = 320, height: int = 240, colour=(180, 40, 40)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), colour).save(out, format="PNG")
    return out.getvalue()


def report_docx(*, long_chapter: int = 0, header: str = "MPA-Bericht Nr. 4711",
                picture: bytes | None = None, icon: bytes | None = None) -> bytes:
    """A small test report: a preamble, two chapters, a table, a list, a
    figure with its caption, and the report number in the running head."""
    from docx import Document
    from docx.shared import Cm

    doc = Document()
    doc.sections[0].header.paragraphs[0].text = header
    doc.add_paragraph("Prüfbericht Schweißverbindungen", style="Title")
    doc.add_paragraph("Auftraggeber: Muster GmbH")
    doc.add_heading("1 Auftrag", level=1)
    doc.add_heading("1.1 Anlass", level=2)
    doc.add_paragraph("Zu prüfen waren drei Stumpfnähte an 1.4301.")
    doc.add_paragraph("Probe 1 mit Sichtprüfung", style="List Bullet")
    doc.add_heading("1.1.1 Einzelheiten", level=3)
    doc.add_paragraph("Die dritte Ebene bleibt im Abschnitt.")
    doc.add_heading("2 Ergebnisse", level=1)
    table = doc.add_table(rows=2, cols=3)
    for i, cell in enumerate(("Probe", "Rm in MPa", "Bruchlage")):
        table.rows[0].cells[i].text = cell
    for i, cell in enumerate(("P2", "612", "Grundwerkstoff")):
        table.rows[1].cells[i].text = cell
    if picture is not None:
        doc.add_picture(io.BytesIO(picture), width=Cm(6))
        doc.add_paragraph("Abbildung 3: Bruchfläche Probe 2", style="Caption")
    if icon is not None:
        doc.add_picture(io.BytesIO(icon), width=Cm(0.5))
    for i in range(long_chapter):
        doc.add_paragraph(f"Absatz {i}: " + "Messwerte und Befund. " * 20)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def deck_pptx(*, picture: bytes | None = None, notes: str = "",
              hidden_last: bool = False) -> bytes:
    """A small status presentation: a title slide, bullets, a table, a chart,
    and a slide that holds nothing but a picture."""
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches

    deck = Presentation()
    title = deck.slides.add_slide(deck.slide_layouts[0])
    title.shapes.title.text = "Statusbericht Schweißversuche"
    title.placeholders[1].text = "Stand Oktober"

    bullets = deck.slides.add_slide(deck.slide_layouts[1])
    bullets.shapes.title.text = "Befund"
    body = bullets.placeholders[1].text_frame
    body.text = "Bindefehler in Probe 3"
    body.add_paragraph().text = "Porosität unauffällig"
    if notes:
        bullets.notes_slide.notes_text_frame.text = notes

    tabular = deck.slides.add_slide(deck.slide_layouts[5])
    tabular.shapes.title.text = "Zugversuche"
    grid = tabular.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(4),
                                    Inches(1)).table
    grid.cell(0, 0).text, grid.cell(0, 1).text = "Probe", "Rm"
    grid.cell(1, 0).text, grid.cell(1, 1).text = "P2", "612"

    charted = deck.slides.add_slide(deck.slide_layouts[5])
    charted.shapes.title.text = "Härteverlauf"
    data = CategoryChartData()
    data.categories = ["GW", "WEZ", "SG"]
    data.add_series("HV10", (182.0, 215.5, 240.0))
    charted.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1),
                             Inches(2), Inches(6), Inches(4), data)

    pictured = deck.slides.add_slide(deck.slide_layouts[6])
    if picture is not None:
        shape = pictured.shapes.add_picture(io.BytesIO(picture), Inches(1),
                                            Inches(1))
        shape._element.nvPicPr.cNvPr.set(
            "descr", "Schliffbild der Naht. Automatisch generierte"
                     " Beschreibung")
    if hidden_last:
        pictured._element.set("show", "0")
    out = io.BytesIO()
    deck.save(out)
    return out.getvalue()


def workbook_xlsx(*, rows: int = 3, hidden: bool = False) -> bytes:
    """A measurement workbook: one sheet of results, one empty one, one of
    lookups."""
    import datetime as dt

    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "Zugversuche"
    sheet.append(["Probe", "Rm in MPa", "A in %", "Datum", "bestanden"])
    for i in range(rows):
        sheet.append([f"P{i + 1}", 600.0 + i, 31.25, dt.datetime(2026, 9, 1 + i % 28),
                      True])
    book.create_sheet("Leer")
    lookup = book.create_sheet("Werkstoffe")
    lookup.append(["1.4301", "X5CrNi18-10"])
    if hidden:
        lookup.sheet_state = "hidden"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


class FakeStep:
    """A step that already has the bytes — the host fetches them in real life
    and the handler's own logic is what is under test here."""

    def __init__(self, data: bytes, kind: str = "", **params):
        self._data = data
        self.kind = kind
        self.params = params
        # What the real SDK step reads off the node declaration.
        from mpa_office_plugin import plugin
        declared = next((n for n in plugin._nodes
                         if n["kind"] == kind), {})
        self.renditions = tuple(declared.get("renditions") or ())
        self.derived_calls: list[str] = []

    def fetch(self, item, timeout: int = 60) -> bytes:
        return self._data

    def derived(self, item, kind, make, media_type="application/octet-stream",
                timeout: int = 60):
        """`Step.derived` without a host: always made, recorded when declared."""
        from mpa_plugin_sdk import Derived, Rendition

        self.derived_calls.append(kind)
        data = make(self.fetch(item))
        rendition = (Rendition(kind=kind, blob_ref=f"_rendition/office/{kind}/1.1",
                               media_type=media_type)
                     if kind in self.renditions else None)
        return Derived(data=data, rendition=rendition, made=True)


_URL = iter(range(1, 1_000_000))


def docm(docx_bytes: bytes) -> bytes:
    """The same package as a macro-enabled document: the main part renamed,
    and a VBA project beside it that nothing may open."""
    import zipfile

    source = zipfile.ZipFile(io.BytesIO(docx_bytes))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename == "[Content_Types].xml":
                data = data.replace(
                    b"application/vnd.openxmlformats-officedocument."
                    b"wordprocessingml.document.main+xml",
                    b"application/vnd.ms-word.document.macroEnabled.main+xml")
            target.writestr(info, data)
        target.writestr("word/vbaProject.bin", b"\xd0\xcf\x11\xe0 not run")
    return out.getvalue()


def compound_file(*streams: str, storages: dict[str, tuple[str, ...]] | None = None,
                  filler: int = 0) -> bytes:
    """A compound file whose root storage holds these (empty) streams — what
    tells a `.doc`, a `.ppt` and an `.xls` apart (`compound.streams`) — and
    `storages`, each with streams of its own (an embedded object). Written
    from the specification ([MS-CFB]), 512-byte sectors: the allocation
    table, `filler` unused sectors, the directory, and the DIFAT sectors a
    table of more than 109 sectors needs — so `filler` past 13 952 puts the
    directory where only the DIFAT reaches, as in a large file."""
    end, free, fatsect, difsect, none = (0xFFFFFFFE, 0xFFFFFFFF, 0xFFFFFFFD,
                                         0xFFFFFFFC, 0xFFFFFFFF)
    rows = [["Root Entry", 5, none, none]]          # name, kind, right, child

    def chain(items) -> int:
        first = previous = None
        for name, kind, inner in items:
            i = len(rows)
            rows.append([name, kind, none, none])
            if previous is None:
                first = i
            else:
                rows[previous][2] = i
            previous = i
            if inner:
                rows[i][3] = chain([(n, 2, ()) for n in inner])
        return none if first is None else first

    rows[0][3] = chain([(n, 2, ()) for n in streams]
                       + [(n, 1, tuple(inner)) for n, inner in (storages or {}).items()])

    def entry(name: str, kind: int, right: int, child: int) -> bytes:
        raw = name.encode("utf-16-le") + b"\0\0"
        return (raw.ljust(64, b"\0") + struct.pack("<HBB", len(raw), kind, 1)
                + struct.pack("<III", none, right, child) + b"\0" * 36
                + struct.pack("<IQ", end, 0))

    directory = b"".join(entry(*row) for row in rows)
    directory = directory.ljust(-(-len(directory) // 512) * 512, b"\0")
    dirs = len(directory) // 512
    fats, difats = 1, 0
    while True:
        total = fats + filler + dirs + difats
        need = -(-total // 128)
        more = -(-max(0, need - 109) // 127)
        if (need, more) == (fats, difats):
            break
        fats, difats = need, more
    first_dir = fats + filler
    first_difat = first_dir + dirs
    table = [free] * (fats * 128)
    for i in range(fats):
        table[i] = fatsect
    for i in range(dirs):
        table[first_dir + i] = first_dir + i + 1 if i < dirs - 1 else end
    for i in range(difats):
        table[first_difat + i] = difsect
    fat_ids = list(range(fats))
    header = (bytes.fromhex("d0cf11e0a1b11ae1") + b"\0" * 16
              + struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + b"\0" * 6
              + struct.pack("<IIIIIIIII", 0, fats, first_dir, 0, 4096, end, 0,
                            first_difat if difats else end, difats)
              + struct.pack("<109I", *(fat_ids[:109] + [free] * (109 - len(fat_ids[:109])))))
    rest, difat = fat_ids[109:], b""
    for i in range(difats):
        ids = rest[i * 127:(i + 1) * 127]
        difat += struct.pack("<128I", *(ids + [free] * (127 - len(ids))),
                             first_difat + i + 1 if i < difats - 1 else end)
    return (header + struct.pack(f"<{len(table)}I", *table)
            + b"\0" * (512 * filler) + directory + difat)


#: Enough of a Word 97 file to be recognised as one: a compound file with a
#: `WordDocument` stream in its root storage.
WORD97 = compound_file("WordDocument", "1Table")

#: The same for a PowerPoint 97 presentation and an Excel 97 workbook.
PPT97 = compound_file("PowerPoint Document", "Current User")
XLS97 = compound_file("Workbook")


def run(kind: str, data: bytes, item: dict | None = None, **params):
    """One node handler, called the way the SDK calls it. Every call gets a
    content address of its own, so the plugin's parse cache cannot carry one
    test's file into the next."""
    from mpa_office_plugin import plugin

    item = {"id": 1, "type": "mpa/file",
            "content_url": f"/api/content/{next(_URL)}?version=1",
            **(item or {})}
    return plugin._handlers[kind](FakeStep(data, kind, **params), item)


def draw(content_type: str, data: bytes, locator: dict, **params):
    from mpa_office_plugin import plugin

    step = FakeStep(data, **params)
    entry = plugin._media[content_type]
    return entry["handler"](step, {
        "id": 1, "type": f"office/{content_type}", "locator": locator,
        "content_url": f"/api/content/{next(_URL)}?version=1"})
