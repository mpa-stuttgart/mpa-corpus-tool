"""Word, PowerPoint and Excel in a running instance: a project of them, and a
pipeline that reads them.

    uv run python tools/office_demo.py [--host http://127.0.0.1:8040]

Three steps, each one left alone when it is already done:

1. **Documents.** Four invented files of the kind an MPA has besides its PDF
   reports — a test report and an expert opinion as `.docx`, a status
   presentation as `.pptx`, a measurement series as `.xlsx` — with tables, a
   chart, speaker notes, and pictures that look enough like micrographs for a
   vision model to have something to say. Invented, because the real holdings
   are confidential and not on a development machine; written in code, because
   a binary fixture is one nobody can read.
2. **A project**, "Office-Demo", analysed for `standard` (text, vectors and
   the figures described), filled through the upload door like any other.
3. **A pipeline**, "Office-Demo": the primary pipeline, node for node, plus
   one branch per office part type — the branches the seed draws for a fresh
   instance with the office plugin enabled (`graph._seed_graph`). They hang
   off the file router's `other` outcome through a router of their own rather
   than off new rules in the existing one: a fingerprint hashes a node's
   parameters, and a new rule in `kind` would re-key every step behind it and
   recompute the whole corpus to add three formats. The script checks that
   claim instead of asserting it.

The pipeline is started, not activated — adopting a data state takes a
finished run (`POST /api/admin/runs/{id}/activate`), which is a person's call.

Everything goes through the HTTP API with an admin's session, as a person in
the interface would; nothing here imports the host.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import random
import sys
import urllib.error
import urllib.request
from http.cookiejar import CookieJar

from PIL import Image, ImageDraw, ImageFilter, ImageOps

PROJECT = "Office-Demo"
PIPELINE = "Office-Demo"

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# The seed's annotations (`graph._UP_FROM_*`): a part's text is published from
# `minimal` up, its vector and every figure from `standard` up.
UP_FROM_MINIMAL = ["minimal", "standard", "full"]
UP_FROM_STANDARD = ["standard", "full"]


# --- pictures ------------------------------------------------------------------

def micrograph(seed: int, size=(720, 540), defect: bool = False) -> bytes:
    """Something with the texture of an etched cross-section: a network of
    grain boundaries out of blurred noise, and — for the specimen that failed
    — a dark elongated flaw along one side, where a lack of fusion would be."""
    random.seed(seed)
    noise = Image.effect_noise(size, 80).filter(ImageFilter.GaussianBlur(7))
    noise = ImageOps.autocontrast(noise)
    grains = noise.point(lambda v: (v // 42) * 42)
    edges = ImageOps.invert(grains.filter(ImageFilter.FIND_EDGES).point(
        lambda v: 255 if v > 8 else 0))
    tone = Image.new("L", size, 196)
    picture = Image.composite(tone, Image.new("L", size, 90),
                              edges).filter(ImageFilter.GaussianBlur(0.6))
    picture = Image.merge("RGB", (picture, picture.point(lambda v: int(v * 0.96)),
                                  picture.point(lambda v: int(v * 0.9))))
    draw = ImageDraw.Draw(picture)
    if defect:
        x0 = random.randint(80, 160)
        draw.ellipse((x0, 220, x0 + 380, 262), fill=(30, 28, 26))
    # A scale bar, the way a microscope export has one.
    draw.rectangle((size[0] - 170, size[1] - 40, size[0] - 30, size[1] - 32),
                   fill=(250, 250, 250))
    out = io.BytesIO()
    picture.save(out, format="JPEG", quality=88)
    return out.getvalue()


# --- documents -----------------------------------------------------------------

def _docx_table(doc, header: tuple[str, ...], rows) -> None:
    """A table with a header row and one row per entry of `rows`."""
    table = doc.add_table(rows=1, cols=len(header))
    for cell, text in zip(table.rows[0].cells, header):
        cell.text = text
    for row in rows:
        cells = table.add_row().cells
        for cell, text in zip(cells, row):
            cell.text = text


def _report_opening(doc) -> None:
    doc.sections[0].header.paragraphs[0].text = (
        "Materialprüfungsanstalt · Prüfbericht Nr. 2026-117")
    doc.add_paragraph("Prüfbericht 2026-117: Zugversuche an WIG-geschweißten"
                      " Stumpfnähten aus 1.4404", style="Title")
    meta = doc.add_table(rows=4, cols=2)
    for row, (key, value) in zip(meta.rows, (
            ("Auftraggeber", "Nordwerft Kiel GmbH"),
            ("Auftrag vom", "12.08.2026"),
            ("Prüfzeitraum", "25.08.2026 bis 05.09.2026"),
            ("Bearbeitung", "Prüflabor"))):
        row.cells[0].text, row.cells[1].text = key, value

    doc.add_heading("1 Auftrag und Prüfumfang", level=1)
    doc.add_paragraph(
        "Die Nordwerft Kiel GmbH beauftragte die Prüfung von fünf Stumpfnähten"
        " an Blechen aus dem austenitischen Stahl 1.4404 (X2CrNiMo17-12-2),"
        " geschweißt im WIG-Verfahren mit Zusatzwerkstoff 1.4430. Zu prüfen"
        " waren Zugfestigkeit, Härteverlauf und Gefüge der Verbindungen im"
        " Rahmen der Verfahrensprüfung nach DIN EN ISO 15614-1.")


def _report_specimens_and_methods(doc) -> None:
    doc.add_heading("2 Prüfgegenstand", level=1)
    _docx_table(doc, ("Probe", "Blechdicke in mm", "Lage", "Nahtvorbereitung"),
                (("Z1", "8", "PA", "V-Naht 60°"), ("Z2", "8", "PA", "V-Naht 60°"),
                 ("Z3", "8", "PF", "V-Naht 60°"), ("Z4", "12", "PA", "X-Naht"),
                 ("Z5", "12", "PF", "X-Naht")))

    doc.add_heading("3 Prüfverfahren", level=1)
    for line in ("Zugversuch nach DIN EN ISO 6892-1, Verfahren B, bei Raumtemperatur",
                 "Härteprüfung HV10 nach DIN EN ISO 9015-1 in drei Reihen",
                 "Makro- und Mikroschliffe nach DIN EN ISO 17639, Ätzung mit"
                 " V2A-Beize"):
        doc.add_paragraph(line, style="List Bullet")


def _report_results(doc) -> None:
    from docx.shared import Cm

    doc.add_heading("4 Ergebnisse", level=1)
    doc.add_heading("4.1 Zugversuch", level=2)
    doc.add_paragraph(
        "Vier der fünf Proben erreichten die geforderte Mindestzugfestigkeit"
        " von 520 MPa und brachen im Grundwerkstoff. Probe Z3 brach bei 471 MPa"
        " im Schweißgut, ausgehend vom Nahtübergang der Decklage.")
    _docx_table(doc, ("Probe", "Rp0,2 in MPa", "Rm in MPa", "A in %", "Bruchlage"),
                (("Z1", "312", "596", "41", "Grundwerkstoff"),
                 ("Z2", "305", "588", "39", "Grundwerkstoff"),
                 ("Z3", "298", "471", "12", "Schweißgut"),
                 ("Z4", "318", "601", "43", "Grundwerkstoff"),
                 ("Z5", "309", "579", "38", "Grundwerkstoff")))
    doc.add_heading("4.2 Härteprüfung", level=2)
    doc.add_paragraph(
        "Der Härteverlauf ist unauffällig: Grundwerkstoff 168 bis 175 HV10,"
        " Wärmeeinflusszone 182 bis 196 HV10, Schweißgut 201 bis 214 HV10."
        " Aufhärtungen über 250 HV10 traten nicht auf.")
    doc.add_heading("4.3 Gefüge", level=2)
    doc.add_paragraph(
        "Das Schweißgut zeigt ein dendritisches austenitisches Gefüge mit"
        " geringem Deltaferritanteil. Im Querschliff von Probe Z3 ist am"
        " Nahtübergang ein langgestreckter Bindefehler von etwa 2,4 mm Länge"
        " erkennbar.")
    doc.add_picture(io.BytesIO(micrograph(11)), width=Cm(11))
    doc.add_paragraph("Abbildung 1: Gefüge im Schweißgut, Probe Z1,"
                      " V2A-Beize, 200:1", style="Caption")
    doc.add_picture(io.BytesIO(micrograph(23, defect=True)), width=Cm(11))
    doc.add_paragraph("Abbildung 2: Querschliff Probe Z3 mit Bindefehler am"
                      " Nahtübergang der Decklage, 50:1", style="Caption")


def _report_assessment(doc) -> None:
    doc.add_heading("5 Bewertung", level=1)
    doc.add_paragraph(
        "Die Proben Z1, Z2, Z4 und Z5 erfüllen die Anforderungen der"
        " Verfahrensprüfung. Probe Z3 (Schweißposition PF) erfüllt sie wegen"
        " des Bindefehlers nicht; der Fehler ist auf eine zu geringe"
        " Streckenenergie in der Decklage zurückzuführen. Empfohlen wird eine"
        " Wiederholungsprüfung an zwei Ersatzproben in Position PF mit"
        " angepassten Schweißparametern.")
    doc.add_heading("6 Zusammenfassung", level=1)
    doc.add_paragraph(
        "Vier von fünf Stumpfnähten bestanden. Die in Position PF geschweißte"
        " Probe Z3 versagte im Zugversuch bei 471 MPa infolge eines"
        " Bindefehlers am Nahtübergang.")


def report_docx() -> bytes:
    from docx import Document

    doc = Document()
    _report_opening(doc)
    _report_specimens_and_methods(doc)
    _report_results(doc)
    _report_assessment(doc)
    return _saved(doc)


def opinion_docx() -> bytes:
    from docx import Document
    from docx.shared import Cm

    doc = Document()
    doc.sections[0].header.paragraphs[0].text = (
        "Materialprüfungsanstalt · Gutachten Nr. 2026-131")
    doc.add_paragraph("Gutachten 2026-131: Lochkorrosion an einem"
                      " Trinkwasser-Pufferspeicher aus 1.4301", style="Title")
    doc.add_paragraph("Auftraggeber: Stadtwerke Musterstadt, Haustechnik")
    doc.add_heading("1 Anlass", level=1)
    doc.add_paragraph(
        "Ein 800-Liter-Pufferspeicher aus 1.4301 (X5CrNi18-10) wurde nach drei"
        " Jahren Betrieb undicht. Der Auftraggeber bat um Klärung der"
        " Schadensursache und um eine Empfehlung für den Ersatz.")
    doc.add_heading("2 Befund", level=1)
    doc.add_paragraph(
        "Im unteren Drittel des Behälters finden sich zahlreiche Lochkorrosions"
        "stellen mit Durchmessern bis 1,5 mm, gehäuft entlang der"
        " Rundnaht und unter Ablagerungen. Die Schweißnaht selbst ist frei von"
        " Rissen; Anlauffarben an der Wurzelseite wurden nicht entfernt.")
    doc.add_picture(io.BytesIO(micrograph(37, defect=True)), width=Cm(10))
    doc.add_paragraph("Abbildung 1: Lochfraß unter einer Ablagerung neben der"
                      " Rundnaht, Querschliff, 100:1", style="Caption")
    doc.add_heading("3 Wasseranalyse", level=1)
    water = doc.add_table(rows=1, cols=3)
    for cell, text in zip(water.rows[0].cells, ("Kenngröße", "Messwert", "Einheit")):
        cell.text = text
    for row in (("Chlorid", "248", "mg/l"), ("Sulfat", "96", "mg/l"),
                ("pH-Wert", "7,4", "–"), ("Betriebstemperatur", "65", "°C")):
        cells = water.add_row().cells
        for cell, text in zip(cells, row):
            cell.text = text
    doc.add_heading("4 Schadensursache", level=1)
    doc.add_paragraph(
        "Der Chloridgehalt von 248 mg/l bei einer Betriebstemperatur von 65 °C"
        " übersteigt die Beständigkeitsgrenze von 1.4301 deutlich. Die nicht"
        " entfernten Anlauffarben an der Rundnaht haben die Passivschicht"
        " zusätzlich geschwächt und die Lochkorrosion dort begünstigt.")
    doc.add_heading("5 Empfehlung", level=1)
    doc.add_paragraph(
        "Für den Ersatzbehälter wird der Duplexstahl 1.4462 empfohlen;"
        " Schweißnähte sind zu beizen und zu passivieren. Alternativ ist der"
        " Chloridgehalt durch Wasseraufbereitung unter 50 mg/l zu senken.")
    return _saved(doc)


def _bullet_slide(deck, title: str, lines: list[str], notes: str = ""):
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = title
    frame = slide.placeholders[1].text_frame
    frame.text = lines[0]
    for line in lines[1:]:
        frame.add_paragraph().text = line
    if notes:
        slide.notes_slide.notes_text_frame.text = notes
    return slide


def _plan_slide(deck) -> None:
    from pptx.util import Inches

    plan = deck.slides.add_slide(deck.slide_layouts[5])
    plan.shapes.title.text = "Prüfplan"
    rows = (("Prüfung", "Norm", "Proben", "Status"),
            ("Zugversuch", "DIN EN ISO 6892-1", "Z1–Z5", "abgeschlossen"),
            ("Härte HV10", "DIN EN ISO 9015-1", "Z1–Z5", "abgeschlossen"),
            ("Gefüge", "DIN EN ISO 17639", "Z1, Z3", "abgeschlossen"),
            ("Wiederholung PF", "DIN EN ISO 6892-1", "Z6, Z7", "offen"))
    table = plan.shapes.add_table(len(rows), 4, Inches(0.8), Inches(1.8),
                                  Inches(11.5), Inches(3)).table
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            table.cell(r, c).text = text


def _chart_slide(deck) -> None:
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches

    charted = deck.slides.add_slide(deck.slide_layouts[5])
    charted.shapes.title.text = "Zugfestigkeit je Probe"
    data = CategoryChartData()
    data.categories = ["Z1", "Z2", "Z3", "Z4", "Z5"]
    data.add_series("Rm in MPa", (596, 588, 471, 601, 579))
    data.add_series("Mindestwert", (520, 520, 520, 520, 520))
    chart = charted.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1),
                                     Inches(1.6), Inches(11), Inches(5.4),
                                     data).chart
    chart.has_legend = True


def _picture_slide(deck) -> None:
    from pptx.util import Inches, Pt

    pictured = deck.slides.add_slide(deck.slide_layouts[5])
    pictured.shapes.title.text = "Querschliff Probe Z3"
    shape = pictured.shapes.add_picture(io.BytesIO(micrograph(23, defect=True)),
                                        Inches(1), Inches(1.6), height=Inches(5.4))
    shape._element.nvPicPr.cNvPr.set(
        "descr", "Querschliff Probe Z3 mit Bindefehler am Nahtübergang")
    caption = pictured.shapes.add_textbox(Inches(8.4), Inches(2.2), Inches(4.4),
                                          Inches(3)).text_frame
    caption.word_wrap = True
    caption.text = "Bindefehler, Länge etwa 2,4 mm"
    caption.add_paragraph().text = "Ursache: zu geringe Streckenenergie in der Decklage"
    for paragraph in caption.paragraphs:
        paragraph.runs[0].font.size = Pt(20)


def status_pptx() -> bytes:
    from pptx import Presentation
    from pptx.util import Inches

    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(13.333), Inches(7.5)

    first = deck.slides.add_slide(deck.slide_layouts[0])
    first.shapes.title.text = "Statusbericht Verfahrensprüfung Nordwerft"
    first.placeholders[1].text = "Prüfbericht 2026-117 · Stand Oktober 2026"

    _bullet_slide(deck, "Auftrag und Ziel", [
        "Verfahrensprüfung WIG an 1.4404 nach DIN EN ISO 15614-1",
        "Fünf Stumpfnähte, 8 und 12 mm, Positionen PA und PF",
        "Zugversuch, Härteverlauf HV10, Makro- und Mikroschliffe",
    ])
    _plan_slide(deck)
    _chart_slide(deck)
    _picture_slide(deck)
    _bullet_slide(deck, "Befund und nächste Schritte", [
        "Z1, Z2, Z4, Z5 bestanden, Bruch im Grundwerkstoff",
        "Z3 (PF) nicht bestanden: Rm 471 MPa, Bindefehler",
        "Wiederholung an Z6 und Z7 mit angepassten Parametern",
    ], notes="Kunde wünscht die Wiederholungsprüfung noch im Oktober;"
             " Termin in KW 43 mit der Fertigung abstimmen. Schweißer für"
             " Position PF nachschulen lassen.")
    return _saved(deck)


def series_xlsx() -> bytes:
    import datetime as dt

    from openpyxl import Workbook

    book = Workbook()
    tensile = book.active
    tensile.title = "Zugversuche"
    tensile.append(["Probe", "Rp0,2 in MPa", "Rm in MPa", "A in %", "Bruchlage",
                    "Prüfdatum", "bestanden"])
    for i, (probe, rp, rm, a, where) in enumerate((
            ("Z1", 312, 596, 41, "Grundwerkstoff"),
            ("Z2", 305, 588, 39, "Grundwerkstoff"),
            ("Z3", 298, 471, 12, "Schweißgut"),
            ("Z4", 318, 601, 43, "Grundwerkstoff"),
            ("Z5", 309, 579, 38, "Grundwerkstoff"))):
        tensile.append([probe, rp, rm, a, where, dt.date(2026, 8, 25 + i),
                        rm >= 520])

    hardness = book.create_sheet("Härte HV10")
    hardness.append(["Probe", "Zone", "Abstand zur Nahtmitte in mm", "HV10"])
    random.seed(7)
    for probe in ("Z1", "Z3", "Z4"):
        for zone, distance, base in (("GW", -12, 171), ("WEZ", -4, 189),
                                     ("SG", 0, 207), ("WEZ", 4, 191),
                                     ("GW", 12, 170)):
            hardness.append([probe, zone, distance, base + random.randint(-5, 6)])

    specimens = book.create_sheet("Proben")
    specimens.append(["Probe", "Werkstoff", "Charge", "Blechdicke in mm", "Position"])
    for row in (("Z1", "1.4404", "C-7731", 8, "PA"), ("Z2", "1.4404", "C-7731", 8, "PA"),
                ("Z3", "1.4404", "C-7731", 8, "PF"), ("Z4", "1.4404", "C-7802", 12, "PA"),
                ("Z5", "1.4404", "C-7802", 12, "PF")):
        specimens.append(list(row))
    return _saved(book)


def _saved(document) -> bytes:
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


DOCUMENTS = (
    ("Berichte/Pruefbericht_2026-117_Zugversuche.docx", DOCX, report_docx),
    ("Berichte/Gutachten_2026-131_Lochkorrosion.docx", DOCX, opinion_docx),
    ("Praesentationen/Statusbericht_Nordwerft_Oktober.pptx", PPTX, status_pptx),
    ("Messdaten/Messreihe_2026-117.xlsx", XLSX, series_xlsx),
)


# --- the API -------------------------------------------------------------------

class Api:
    def __init__(self, host: str):
        self.host = host.rstrip("/")
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(CookieJar()))

    def call(self, method: str, path: str, body=None, raw: bytes | None = None,
             content_type: str = "application/json"):
        data = raw if raw is not None else (
            json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(f"{self.host}{path}", data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", content_type)
        try:
            with self.opener.open(req, timeout=120) as res:
                text = res.read().decode() or "null"
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:400]
            raise SystemExit(f"{method} {path}: {exc.code} {detail}") from None
        return json.loads(text)


def ensure_project(api: Api) -> int:
    listed = api.call("GET", "/api/projects")
    projects = listed.get("projects", listed) if isinstance(listed, dict) else listed
    for project in projects:
        if project.get("name") == PROJECT:
            print(f"project {project['id']} ({PROJECT}) exists")
            return int(project["id"])
    made = api.call("POST", "/api/projects", {
        "name": PROJECT,
        "description": "Erfundene Office-Dokumente: Prüfbericht, Gutachten,"
                       " Statusbericht und Messreihe — zum Ausprobieren des"
                       " Office-Plugins.",
        "aspects": ["standard"],
    })
    project_id = int((made.get("project") or made)["id"])
    print(f"created project {project_id} ({PROJECT}), analysed for standard")
    return project_id


def upload(api: Api, project_id: int) -> None:
    tree = api.call("GET", f"/api/projects/{project_id}")["tree"]
    have = {n.get("path") for n in _walk(tree)}
    for path, media, build in DOCUMENTS:
        if path in have:
            print(f"  {path}: already there")
            continue
        api.call("PUT", f"/api/projects/{project_id}/files/{path}",
                 raw=build(), content_type=media)
        print(f"  {path}: uploaded")


def _walk(nodes):
    for node in nodes or ():
        yield node
        yield from _walk(node.get("children"))


def _copied_graph(base: dict) -> tuple[list[dict], list[dict]]:
    nodes = [{k: n.get(k) for k in ("node_id", "kind", "label", "params",
                                    "pos_x", "pos_y", "aspects")}
             for n in base["nodes"]]
    edges = [{k: e.get(k) for k in ("from_node", "from_port", "to_node",
                                    "to_port", "waypoints") if k in e}
             for e in base["edges"]]
    return nodes, edges


class _Drawing:
    """The nodes and edges of a graph being drawn, and the pens to add to them."""

    def __init__(self, nodes: list[dict], edges: list[dict]):
        self.nodes, self.edges = nodes, edges

    def params_of(self, kind: str) -> dict:
        found = [n for n in self.nodes if n["kind"] == kind]
        return json.loads(json.dumps(found[0]["params"])) if found else {}

    def node(self, node_id, kind, x, y, params=None, aspects=None):
        self.nodes.append({"node_id": node_id, "kind": kind, "label": None,
                           "params": params or {}, "pos_x": x, "pos_y": y,
                           "aspects": aspects})

    def edge(self, a, b, from_port="out", to_port="in"):
        self.edges.append({"from_node": a, "from_port": from_port, "to_node": b,
                           "to_port": to_port})


def _office_branch(draw: _Drawing, row: int, branch: tuple, frame: dict,
                   with_meta: bool) -> None:
    """One office part type: divide, project, and its figures if it has any."""
    fmt, part, divider, figures = branch
    left, step, embed = frame["left"], frame["step"], frame["embed"]
    y = frame["top"] + 120 + row * 380
    divide = f"divide_{part}"
    project = f"project_{part}"
    draw.node(divide, divider, left + step, y)
    draw.edge("office", divide, fmt)
    draw.node(project, "store.item", left + 3 * step, y, {"model": embed},
              {"text": UP_FROM_MINIMAL, "vector": UP_FROM_STANDARD})
    draw.edge(divide, project, "out", "text")
    if with_meta:
        meta = f"meta_{part}"
        draw.node(meta, "llm.extract", left + 4 * step, y + 40, frame["extract"])
        draw.edge("office", meta, fmt)
        draw.edge(divide, meta, "out", "text")
        draw.edge(meta, "derive")
    if figures:
        detect = f"detect_{part}_figure"
        describe_id = f"describe_{part}_figure"
        draw.node(detect, figures, left + 2 * step, y + 170)
        draw.edge(divide, detect)
        draw.node(describe_id, "vision.describe", left + 3 * step - 140, y + 170,
                  frame["describe"])
        draw.edge(detect, describe_id)
        draw.node(f"project_{part}_figure", "store.item", left + 3 * step + 140,
                  y + 170, {"model": embed},
                  {"text": UP_FROM_STANDARD, "vector": UP_FROM_STANDARD})
        draw.edge(describe_id, f"project_{part}_figure", "out", "text")


_OFFICE_BRANCHES = (
    ("docx", "section", "office:sections", "office:section_figures"),
    ("pptx", "slide", "office:slides", "office:slide_figures"),
    ("xlsx", "sheet", "office:sheets", None),
)


def build_graph(base: dict) -> tuple[list[dict], list[dict], set[str]]:
    """The base graph, plus a router and one branch per office part type."""
    nodes, edges = _copied_graph(base)
    by_id = {n["node_id"]: n for n in nodes}
    taken = set(by_id)
    if {"office"} & taken or any(n["kind"].startswith("office:") for n in nodes):
        raise SystemExit("the base pipeline already reads office files")

    routers = [n for n in nodes if n["kind"] == "route.file"]
    entry, port = ("source", "out") if not routers else (routers[0]["node_id"], "other")
    # Whatever the copy keeps, it keeps its fingerprint — except the steps
    # downstream of the new extractions, which gain an input.
    reach = {"derive", "attributes"}

    draw = _Drawing(nodes, edges)
    embed = draw.params_of("store.item").get("model", "")
    describe = draw.params_of("vision.describe")
    extract = draw.params_of("llm.extract")

    top = max(float(n["pos_y"] or 0) for n in nodes) + 360
    left = float(by_id[entry]["pos_x"] or 0) if entry in by_id else 0.0
    xs = sorted({float(n["pos_x"] or 0) for n in nodes})
    right = xs[-1] if xs else 2000.0

    draw.node("office", "route.file", left, top, {"rules": [
        {"id": "docx", "field": "content_type", "op": "==", "value": DOCX},
        {"id": "pptx", "field": "content_type", "op": "==", "value": PPTX},
        {"id": "xlsx", "field": "content_type", "op": "==", "value": XLSX},
    ]})
    draw.edge(entry, "office", port)

    frame = {"top": top, "left": left, "step": (right - left) / 5,
             "embed": embed, "describe": describe, "extract": extract}
    for row, branch in enumerate(_OFFICE_BRANCHES):
        _office_branch(draw, row, branch, frame,
                       with_meta=bool(extract and "derive" in by_id))
    return nodes, edges, reach


def ensure_pipeline(api: Api, base_id: int) -> dict:
    base = api.call("GET", f"/api/admin/pipelines/{base_id}")
    listed = api.call("GET", "/api/admin/pipelines")["pipelines"]
    existing = [p for p in listed if p["name"] == PIPELINE]
    nodes, edges, reach = build_graph(base)
    if existing:
        pipeline = api.call("PUT", f"/api/admin/pipelines/{existing[0]['id']}/graph",
                            {"nodes": nodes, "edges": edges})
        print(f"updated pipeline {pipeline['id']} ({PIPELINE})")
    else:
        pipeline = api.call("POST", "/api/admin/pipelines", {
            "name": PIPELINE,
            "description": f"{base['name']}, dazu Word, PowerPoint und Excel:"
                           " Abschnitte, Folien und Blätter, die eingebetteten"
                           " Bilder beschrieben und eingebettet.",
            "nodes": nodes, "edges": edges,
        })
        print(f"created pipeline {pipeline['id']} ({PIPELINE})")

    # The claim in the docstring, checked: every copied node kept its key.
    was = {n["node_id"]: n["step_key"] for n in base["nodes"]}
    now = {n["node_id"]: n["step_key"] for n in pipeline["nodes"]}
    moved = sorted(k for k in was if was[k] != now.get(k) and k not in reach)
    if moved:
        print(f"  WARNING re-keyed, will recompute: {', '.join(moved)}",
              file=sys.stderr)
    else:
        kept = len(was) - len([k for k in reach if was.get(k) != now.get(k)])
        print(f"  {kept} of {len(was)} copied steps keep their fingerprint —"
              f" only {', '.join(sorted(reach))} recompute (no model)")
    return pipeline


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default=f"http://127.0.0.1:{os.environ.get('MPA_PORT', '8040')}")
    ap.add_argument("--user", default=os.environ.get("MPA_AUTH_ADMIN_USER", "admin"))
    ap.add_argument("--password", default=os.environ.get("MPA_AUTH_ADMIN_PASSWORD", "admin"))
    ap.add_argument("--no-run", action="store_true", help="create, do not start")
    args = ap.parse_args()

    api = Api(args.host)
    api.call("POST", "/api/auth/login", {"username": args.user, "password": args.password})
    plugins = api.call("GET", "/api/plugins")
    listed = plugins.get("plugins", plugins) if isinstance(plugins, dict) else plugins
    if not any(p.get("id") == "office" for p in listed):
        raise SystemExit("the host has no office plugin — add office=… to"
                         " MPA_PLUGINS and restart the backend")

    project_id = ensure_project(api)
    upload(api, project_id)
    active = api.call("GET", "/api/admin/pipelines")["active_id"]
    pipeline = ensure_pipeline(api, active)
    if not args.no_run:
        run = api.call("POST", f"/api/admin/pipelines/{pipeline['id']}/run")
        print(f"  run {run['run_id']}: {run['status']}")
        print(f"  watch it at /runs/{pipeline['id']}/{run['run_id']}; once it is"
              f" through, adopt it with POST /api/admin/runs/{run['run_id']}/activate")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
