"""The invented files of the development corpus: the reports, and the tree of
manuscript, measurements, pictures and annexes that lies beside one.

Pure generators — seeded `random.Random` in, bytes out; nothing here touches a
database or a blob store. `fabricate_corpus.py` writes what they make into the
corpus; `fabricate_share.py` and `dir_agent_demo.py` write the same files into
a directory. Why the content is German, and why every file is a real file of
its type, is said in `fabricate_corpus.py` and at the tree section below.
"""
from __future__ import annotations

import json
import math
import random
from pathlib import Path

WERKSTOFFE = ["S355J2+N", "X5CrNi18-10", "AlMg3", "42CrMo4", "16Mo3",
              "EN AW-6082", "P265GH", "1.4571"]
VERFAHREN = ["MAG-Schweißen", "WIG-Schweißen", "Unterpulverschweißen",
             "Reibrührschweißen", "Laserstrahlschweißen", "Widerstandspunkt"]
PRUEFUNGEN = ["Zugversuch", "Kerbschlagbiegeversuch", "Härteprüfung nach Vickers",
              "Metallografische Untersuchung", "Biegeversuch", "Zeitstandversuch"]
NORMEN = ["DIN EN ISO 6892-1", "DIN EN ISO 148-1", "DIN EN ISO 9015-1",
          "DIN EN ISO 17639", "DIN EN ISO 5173", "DIN EN ISO 204"]
KUNDEN = ["Maschinenbau Weiss GmbH", "Anlagenbau Süd AG", "Kesselbau Nord",
          "Rohrwerk Mitte GmbH", "Forschungsvorhaben AiF"]
TYPEN = ["Abschlussbericht", "Bericht", "Masterarbeit", "Studienarbeit"]
MASCHINEN = ["Universalprüfmaschine Z250", "Universalprüfmaschine 1200 kN",
             "Pendelschlagwerk PSW 300", "Härteprüfer HV-1000"]
PRUEFER = ["M. Hartmann", "S. Bergmann", "T. Kellner", "A. Vogler"]


# --- the report --------------------------------------------------------------

def _page_text(rng: random.Random, page_no: int, meta: dict) -> str:
    if page_no == 1:
        return (f"MPA-Nr. {meta['mpa_no']}\n"
                f"{meta['doc_type']}\n\n"
                f"{meta['title']}\n\n"
                f"Auftraggeber: {meta['kunde']}\n"
                f"Werkstoff: {meta['werkstoff']}\n"
                f"Verfahren: {meta['verfahren']}\n"
                f"Prüfdatum: {meta['jahr']}-{rng.randint(1, 12):02d}-"
                f"{rng.randint(1, 28):02d}\n")
    pruefung = rng.choice(PRUEFUNGEN)
    norm = rng.choice(NORMEN)
    return (
        f"{page_no - 1}. {pruefung}\n\n"
        f"Die Prüfung erfolgte nach {norm} an Proben aus "
        f"{meta['werkstoff']}, gefügt mittels {meta['verfahren']}.\n\n"
        f"Es wurden {rng.randint(3, 12)} Proben entnommen. Die Zugfestigkeit "
        f"lag zwischen {rng.randint(380, 520)} und {rng.randint(521, 700)} MPa, "
        f"die Streckgrenze bei {rng.randint(240, 420)} MPa. Die Bruchdehnung "
        f"betrug im Mittel {rng.randint(8, 32)} Prozent.\n\n"
        f"Die Kerbschlagarbeit bei {rng.choice([-40, -20, 0, 20])} Grad Celsius "
        f"erreichte {rng.randint(27, 180)} Joule. Das Bruchbild war "
        f"{rng.choice(['zäh', 'spröde', 'gemischt'])} ausgeprägt.\n\n"
        f"Bild {page_no - 1}: Schliffbild der Schweißnaht, "
        f"Vergrößerung {rng.choice([25, 50, 100, 200])}-fach.\n\n"
        f"Tabelle {page_no - 1}: Einzelwerte der {pruefung.lower()}.\n"
    )


def _make_pdf(path: Path, rng: random.Random, pages: int, meta: dict) -> bytes:
    sheet = _Sheet()
    for page_no in range(1, pages + 1):
        if page_no > 1:
            sheet.next_page()
        sheet.textbox((56, 56, 540, 780), _page_text(rng, page_no, meta), 11)
    return sheet.pdf()


class _Sheet:
    """Pages drawn onto a reportlab canvas, in the frame these generators
    were written in (PyMuPDF's until 2026-12-16): origin top left, y down,
    colours as RGB fractions, Helvetica for every word."""

    def __init__(self, width: float = 595, height: float = 842) -> None:
        import io

        from reportlab.pdfgen import canvas

        self._out = io.BytesIO()
        self.height = height
        self.cv = canvas.Canvas(self._out, pagesize=(width, height))

    def next_page(self) -> None:
        self.cv.showPage()

    def _y(self, y: float) -> float:
        return self.height - y

    def _paint(self, color, fill, width: float) -> dict:
        if color:
            self.cv.setStrokeColorRGB(*color)
        if fill:
            self.cv.setFillColorRGB(*fill)
        self.cv.setLineWidth(width)
        return {"stroke": 1 if color else 0, "fill": 1 if fill else 0}

    def rect(self, box, color=None, width: float = 1.0, fill=None) -> None:
        x0, y0, x1, y1 = box
        self.cv.rect(x0, self._y(y1), x1 - x0, y1 - y0,
                     **self._paint(color, fill, width))

    def line(self, a, b, color, width: float) -> None:
        self._paint(color, None, width)
        self.cv.line(a[0], self._y(a[1]), b[0], self._y(b[1]))

    def polyline(self, points, color=None, width: float = 1.0, fill=None,
                 close: bool = False) -> None:
        path = self.cv.beginPath()
        path.moveTo(points[0][0], self._y(points[0][1]))
        for x, y in points[1:]:
            path.lineTo(x, self._y(y))
        if close:
            path.close()
        self.cv.drawPath(path, **self._paint(color, fill, width))

    def circle(self, centre, radius: float, fill) -> None:
        self.cv.circle(centre[0], self._y(centre[1]), radius,
                       **self._paint(None, fill, 0))

    def text(self, at, words: str, size: float, rotate: float = 0) -> None:
        """`words` on the baseline from `at`; `rotate` 90 reads upwards."""
        self.cv.saveState()
        self.cv.setFillColorRGB(0, 0, 0)
        self.cv.setFont("Helvetica", size)
        self.cv.translate(at[0], self._y(at[1]))
        self.cv.rotate(rotate)
        self.cv.drawString(0, 0, words)
        self.cv.restoreState()

    def textbox(self, box, text: str, size: float) -> None:
        """`text` wrapped into `box` line by line, as far as it fits."""
        from reportlab.lib.utils import simpleSplit

        x0, y0, x1, y1 = box
        baseline = y0 + size
        for paragraph in text.split("\n"):
            for line in simpleSplit(paragraph, "Helvetica", size, x1 - x0) or [""]:
                if baseline > y1:
                    return
                self.text((x0, baseline), line, size)
                baseline += size * 1.2

    def pdf(self) -> bytes:
        self.cv.showPage()
        self.cv.save()
        return self._out.getvalue()

    def raster(self, dpi: float):
        """The first page as a Pillow RGB image at `dpi`, drawn by the PDF
        plugin's engine (PDFium) — the picture a camera or scanner would
        have handed over."""
        from mpa_pdf_plugin import engine

        with engine.open(self.pdf()) as doc:
            return doc.page(0).render(dpi).image()


# --- the tree ----------------------------------------------------------------
#
# Three shapes, because a corpus where every project looks alike tests the
# surface at exactly one width: `flat` keeps everything beside the report,
# `sorted` sorts it into three folders, `deep` is the one that goes three
# levels down and is where a wrong `path_in_project` shows itself.
#
# The files are real files of their type — a LaTeX source that would compile,
# a CSV a spreadsheet opens, a PNG a browser draws. Invented content that is
# not actually of its type would make every icon, every viewer and every
# placement decision a lie, which is the one thing a demonstration corpus must
# not be.

SHAPES = ("flat", "sorted", "deep")

#: Extension -> content type. The upload route decides the same way for PDFs
#: (there the extension outranks the header), and everything else here is a
#: type the surface has to route on with no plugin claiming it.
CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    # The formats the image plugin claims. Three of them are here because a
    # real MPA holding is not all PNG: a lab camera writes JPEG, a scanner
    # writes TIFF, and the plugin says it decodes both. A development corpus
    # of nothing but PNG would let a broken TIFF path ship unnoticed.
    ".jpg": "image/jpeg",
    ".tif": "image/tiff",
    ".md": "text/markdown",
    ".tex": "text/x-tex",
    ".bib": "text/x-bibtex",
    ".csv": "text/csv",
    ".txt": "text/plain",
    ".json": "application/json",
}

#: The chapters a manuscript is cut into: file name -> heading. No umlauts in
#: the slugs, because they are what `\input` names.
CHAPTERS = {
    "einleitung": "Einleitung",
    "werkstoff-und-proben": "Werkstoff und Proben",
    "versuchsdurchfuehrung": "Versuchsdurchführung",
    "ergebnisse": "Ergebnisse",
    "diskussion": "Diskussion und Ausblick",
}

#: What a top-level folder holds, for the project's README.
FOLDER_NOTE = {
    "manuskript": "Berichtsquellen (LaTeX) und Literatur",
    "messwerte": "Rohdaten der Prüfungen, ein CSV je Reihe",
    "bilder": "Schliffbilder und Diagramme",
    "anhang": "Prüfzeugnis, Protokolle, Zeichnungen",
}


def _layout(rng: random.Random, shape: str, meta: dict,
            with_scan: bool = False) -> list[str]:
    """The paths of one project's tree, below the report that is already in it.

    Records what it decided on `meta` — the chapters and the top-level folders
    — because two files talk about the rest of the tree: the manuscript inputs
    the chapter files that exist, and the README lists the folders that exist.
    Drawing that twice is how a README comes to name a folder nobody made."""
    no = meta["mpa_no"]
    if shape == "flat":
        paths = ["notizen.md", "zugversuch.csv", "schliffbild-quer-100x.png",
                 f"Prüfplan_{no}.pdf"]
        if rng.random() < 0.6:
            paths.append("kraft-weg-diagramm.png")
        if rng.random() < 0.5:
            paths.append("prüfprotokoll.txt")
    elif shape == "sorted":
        paths = ["README.md",
                 "messwerte/zugversuch.csv",
                 "messwerte/härte-hv10.csv",
                 "bilder/schliffbild-quer-100x.png",
                 # What the lab camera wrote, beside what the scanner did. Two
                 # formats in one folder is the ordinary case in a real
                 # holding, and the case a corpus of nothing but PNG never
                 # tests.
                 "bilder/probe-nach-versuch.jpg",
                 "bilder/kraft-weg-diagramm.png",
                 f"anhang/Prüfzeugnis_{no}.pdf"]
        if rng.random() < 0.6:
            paths.append("messwerte/kerbschlag.csv")
        if rng.random() < 0.5:
            paths.append("anhang/prüfprotokoll.txt")
    else:
        chapters = list(CHAPTERS)[:rng.randint(3, len(CHAPTERS))]
        meta["chapters"] = chapters
        paths = ["README.md", "manuskript/bericht.tex",
                 "manuskript/literatur.bib"]
        paths += [f"manuskript/kapitel/{i:02d}-{slug}.tex"
                  for i, slug in enumerate(chapters, 1)]
        paths += [f"messwerte/zugversuch/probe-{i:02d}.csv"
                  for i in range(1, rng.randint(3, 6) + 1)]
        paths += ["messwerte/härte/reihe-a.csv",
                  "messwerte/roh/messkanäle.json",
                  f"bilder/schliffbilder/naht-quer-{rng.choice([50, 100, 200])}x.png",
                  "bilder/schliffbilder/wärmeeinflusszone-200x.png",
                  "bilder/diagramme/kraft-weg.png",
                  f"anhang/Prüfzeugnis_{no}.pdf",
                  "anhang/prüfprotokoll.txt"]
        if rng.random() < 0.6:
            paths.append("messwerte/härte/reihe-b.csv")
        if rng.random() < 0.5:
            paths.append(f"anhang/Zeichnung_{no}.pdf")
    if with_scan:
        # A flatbed's output: uncompressed, grey, and past the image plugin's
        # rendering cap. Exactly one in the corpus — see `SCAN_DPI`.
        paths.append("bilder/übersicht-scan.tif" if shape != "deep"
                     else "bilder/schliffbilder/übersicht-scan.tif")
    meta["folders"] = sorted({p.split("/")[0] for p in paths if "/" in p})
    # Sorted, so the ids in the tree run the way a listing shows them and the
    # optional files above do not all land at the end.
    return sorted(paths)


def _content(rng: random.Random, meta: dict, path: str) -> tuple[bytes, str]:
    """The bytes of one tree file, and the content type they are."""
    suffix = Path(path).suffix.lower()
    content_type = CONTENT_TYPES[suffix]
    if suffix == ".pdf":
        return _annex_pdf(rng, meta, path), content_type
    if suffix in _RASTERS:
        return _picture(rng, meta, path), content_type
    return _TEXT[suffix](rng, meta, path).encode("utf-8"), content_type


def _date(rng: random.Random, meta: dict) -> str:
    return (f"{meta['jahr']}-{rng.randint(1, 12):02d}-"
            f"{rng.randint(1, 28):02d}")


def _decimal(value: float, digits: int = 1) -> str:
    """A German decimal separator — what the measuring software writes, and
    what a spreadsheet opened here expects."""
    return f"{value:.{digits}f}".replace(".", ",")


# --- text files --------------------------------------------------------------

def _md(rng: random.Random, meta: dict, path: str) -> str:
    if Path(path).stem.lower() == "readme":
        folders = "\n".join(f"- `{name}/` — {FOLDER_NOTE[name]}"
                            for name in meta.get("folders", [])
                            if name in FOLDER_NOTE)
        return (f"# {meta['title']}\n\n"
                f"MPA-Nr. {meta['mpa_no']} · {meta['doc_type']} · "
                f"{meta['jahr']}  \n"
                f"Auftraggeber: {meta['kunde']}\n\n"
                "## Was hier liegt\n\n"
                f"{folders}\n\n"
                "## Werkstoff und Verfahren\n\n"
                f"Untersucht wurde {meta['werkstoff']}, gefügt mittels "
                f"{meta['verfahren']}. Die Probenentnahme erfolgte nach "
                f"{rng.choice(NORMEN)}; die Prüfungen wurden im Labor 2 "
                "durchgeführt.\n\n"
                "## Stand\n\n"
                f"Der {meta['doc_type']} ist abgegeben. Offen ist nur die "
                "Nachprüfung der Kerbschlagarbeit bei -20 °C.\n")
    days = sorted(_date(rng, meta) for _ in range(3))
    count = rng.randint(4, 9)
    return (f"# Notizen zur Prüfreihe {meta['mpa_no']}\n\n"
            f"- {days[0]}: {count} Proben aus {meta['werkstoff']} entnommen, "
            f"Kennzeichnung A1 bis A{count}.\n"
            f"- {days[1]}: Zugversuch nach {rng.choice(NORMEN)} gefahren. Die "
            "Streuung der Streckgrenze ist auffällig gering.\n"
            f"- {days[2]}: Schliffbilder angefertigt, "
            f"{rng.choice([50, 100, 200])}-fache Vergrößerung. In Probe A3 ist "
            "ein Bindefehler zu sehen, das gehört in den Bericht.\n\n"
            "Offen: Kerbschlagarbeit bei -20 °C nachprüfen, das Prüfzeugnis "
            "des Auftraggebers fehlt noch.\n")


def _tex_manuscript(meta: dict) -> str:
    """The main file: preamble, title page, one `\\input` per chapter."""
    inputs = "\n".join(f"\\input{{kapitel/{i:02d}-{slug}}}"
                       for i, slug in enumerate(meta["chapters"], 1))
    return ("\\documentclass[11pt,a4paper]{scrreprt}\n"
            "\\usepackage[ngerman]{babel}\n"
            "\\usepackage{graphicx}\n"
            "\\usepackage{booktabs}\n"
            "\\usepackage{siunitx}\n\n"
            f"\\title{{{meta['title']}}}\n"
            "\\author{Materialprüfungsanstalt}\n"
            f"\\date{{{meta['jahr']}}}\n\n"
            "\\begin{document}\n"
            "\\maketitle\n"
            "\\tableofcontents\n\n"
            f"{inputs}\n\n"
            "\\bibliographystyle{unsrtdin}\n"
            "\\bibliography{literatur}\n"
            "\\end{document}\n")


def _tex_results_table(rng: random.Random) -> str:
    rows = "\n".join(
        f"    A{i} & {rng.randint(240, 420)} & {rng.randint(380, 700)} & "
        f"{rng.randint(8, 32)} \\\\"
        for i in range(1, rng.randint(4, 7)))
    return ("\\begin{table}[htbp]\n"
            "  \\centering\n"
            "  \\caption{Einzelwerte des Zugversuchs.}\n"
            "  \\label{tab:zugversuch}\n"
            "  \\begin{tabular}{lrrr}\n"
            "    \\toprule\n"
            "    Probe & $R_\\mathrm{p0,2}$ [MPa] & $R_\\mathrm{m}$ [MPa]"
            " & $A_5$ [\\%] \\\\\n"
            "    \\midrule\n"
            f"{rows}\n"
            "    \\bottomrule\n"
            "  \\end{tabular}\n"
            "\\end{table}\n")


def _tex_chapter(rng: random.Random, meta: dict, slug: str) -> str:
    heading = CHAPTERS.get(slug, slug.replace("-", " ").capitalize())
    body = (f"\\chapter{{{heading}}}\n"
            f"\\label{{cha:{slug}}}\n\n"
            f"Untersucht wurde {meta['werkstoff']}, gefügt mittels "
            f"{meta['verfahren']}. Die Proben stammen aus dem Auftrag "
            f"{meta['mpa_no']} des Auftraggebers {meta['kunde']} "
            "\\cite{din6892}.\n\n")
    if slug == "ergebnisse":
        body += _tex_results_table(rng)
    elif slug == "versuchsdurchfuehrung":
        body += ("\\begin{figure}[htbp]\n"
                 "  \\centering\n"
                 "  \\includegraphics[width=0.7\\textwidth]"
                 "{../bilder/diagramme/kraft-weg}\n"
                 "  \\caption{Kraft-Weg-Kurve einer Probe der Serie A.}\n"
                 "  \\label{fig:kraft-weg}\n"
                 "\\end{figure}\n")
    else:
        body += (f"Die Prüfung erfolgte nach {rng.choice(NORMEN)}. Der "
                 "Werkstoffzustand entspricht dem Lieferzustand; eine "
                 "Wärmenachbehandlung fand nicht statt "
                 "\\cite{schulze2010}.\n")
    return body


def _tex(rng: random.Random, meta: dict, path: str) -> str:
    stem = Path(path).stem
    if stem == "bericht":
        return _tex_manuscript(meta)
    return _tex_chapter(rng, meta, stem.split("-", 1)[1])


def _bib(rng: random.Random, meta: dict, path: str) -> str:
    return ("@book{schulze2010,\n"
            "  author    = {Schulze, Günter},\n"
            "  title     = {Die Metallurgie des Schweißens},\n"
            "  publisher = {Springer},\n"
            "  address   = {Berlin, Heidelberg},\n"
            "  year      = {2010}\n"
            "}\n\n"
            "@manual{din6892,\n"
            "  title        = {DIN EN ISO 6892-1: Metallische Werkstoffe --"
            " Zugversuch},\n"
            "  organization = {DIN Deutsches Institut für Normung},\n"
            "  address      = {Berlin},\n"
            "  year         = {2019}\n"
            "}\n\n"
            "@manual{din148,\n"
            "  title        = {DIN EN ISO 148-1: Metallische Werkstoffe --"
            " Kerbschlagbiegeversuch nach Charpy},\n"
            "  organization = {DIN Deutsches Institut für Normung},\n"
            "  address      = {Berlin},\n"
            "  year         = {2017}\n"
            "}\n\n"
            "@article{mpa" + str(meta["mpa_no"]) + ",\n"
            f"  author  = {{{rng.choice(PRUEFER)}}},\n"
            f"  title   = {{Zum Einfluss der Streckenenergie beim "
            f"{meta['verfahren']}}},\n"
            "  journal = {Schweißen und Schneiden},\n"
            f"  year    = {{{meta['jahr']}}},\n"
            f"  pages   = {{{rng.randint(10, 90)}--{rng.randint(91, 140)}}}\n"
            "}\n")


def _csv(rng: random.Random, meta: dict, path: str) -> str:
    """Measurements in the German locale: semicolon-separated, decimal comma.
    Which reading it is comes from the path — a raw specimen curve, a hardness
    traverse, an impact series, or the tensile summary."""
    if "probe-" in path:
        specimen = Path(path).stem.split("-")[-1]
        rows = [f"# Probe A{specimen}, {meta['werkstoff']}, "
                f"{rng.choice(MASCHINEN)}",
                "Zeit [s];Weg [mm];Kraft [kN];Spannung [MPa]"]
        rm = rng.randint(380, 700)
        for step in range(1, rng.randint(24, 40)):
            travel = step * 0.25
            stress = rm * (1 - math.exp(-travel / 2.2)) * rng.uniform(.97, 1.0)
            rows.append(f"{_decimal(step * 0.5)};{_decimal(travel, 2)};"
                        f"{_decimal(stress * 0.0785, 2)};{_decimal(stress)}")
        return "\n".join(rows) + "\n"
    if "härte" in path or "reihe" in path:
        rows = [f"# Härteprüfung HV10 nach DIN EN ISO 9015-1, "
                f"{meta['werkstoff']}",
                "Messpunkt;Abstand von Nahtmitte [mm];HV10"]
        base = rng.randint(150, 210)
        for i, distance in enumerate(range(-6, 7), 1):
            peak = int(70 * math.exp(-abs(distance) / 2.5))
            rows.append(f"{i};{distance};{base + peak + rng.randint(-6, 6)}")
        return "\n".join(rows) + "\n"
    if "kerbschlag" in path:
        rows = [f"# Kerbschlagbiegeversuch nach DIN EN ISO 148-1, "
                f"{meta['werkstoff']}",
                "Probe;Temperatur [°C];Kerbschlagarbeit [J];Bruchbild"]
        for i in range(1, rng.randint(5, 10)):
            temp = rng.choice([-40, -20, 0, 20])
            rows.append(f"KV{i};{temp};{_decimal(rng.uniform(27, 180))};"
                        f"{rng.choice(['zäh', 'spröde', 'gemischt'])}")
        return "\n".join(rows) + "\n"
    rows = [f"# Zugversuch nach DIN EN ISO 6892-1, {meta['werkstoff']}, "
            f"{meta['verfahren']}",
            "Probe;Rp0,2 [MPa];Rm [MPa];A5 [%];Z [%]"]
    for i in range(1, rng.randint(5, 9)):
        rows.append(f"A{i};{rng.randint(240, 420)};{rng.randint(380, 700)};"
                    f"{_decimal(rng.uniform(8, 32))};{_decimal(rng.uniform(30, 70))}")
    return "\n".join(rows) + "\n"


def _txt(rng: random.Random, meta: dict, path: str) -> str:
    day = _date(rng, meta)
    hour = rng.randint(8, 15)
    rows = [
        f"{day} {hour:02d}:{rng.randint(0, 59):02d}  Probenserie A "
        f"eingerichtet, Vorkraft {_decimal(rng.uniform(1, 3))} kN",
        f"{day} {hour + 1:02d}:{rng.randint(0, 59):02d}  Zugversuch A1 bis "
        f"A{rng.randint(4, 8)} gefahren, keine Auffälligkeiten",
        f"{day} {hour + 2:02d}:{rng.randint(0, 59):02d}  Probe A3 mit "
        "Bindefehler, Wert nicht gewertet",
        f"{day} {hour + 3:02d}:{rng.randint(0, 59):02d}  Anlage gereinigt, "
        "Messschrieb archiviert",
    ]
    return (f"Prüfprotokoll {meta['mpa_no']}\n"
            f"Anlage: {rng.choice(MASCHINEN)}, Kalibrierung gültig bis "
            f"{meta['jahr'] + 1}-06-30\n"
            f"Prüfer: {rng.choice(PRUEFER)}\n"
            f"Raumtemperatur {_decimal(rng.uniform(19, 23))} °C, relative "
            f"Luftfeuchte {rng.randint(35, 55)} %\n"
            f"{'-' * 62}\n" + "\n".join(rows) + "\n")


def _json_file(rng: random.Random, meta: dict, path: str) -> str:
    data = {
        "auftrag": meta["mpa_no"],
        "anlage": rng.choice(MASCHINEN),
        "abtastrate_hz": rng.choice([50, 100, 200]),
        "kalibriert_am": _date(rng, meta),
        "kanäle": [
            {"name": "Kraft", "einheit": "kN", "bereich": [0, 250],
             "auflösung": 0.01},
            {"name": "Weg", "einheit": "mm", "bereich": [0, 100],
             "auflösung": 0.001},
            {"name": "Dehnung", "einheit": "%", "bereich": [0, 40],
             "auflösung": 0.01},
            {"name": "Temperatur", "einheit": "°C", "bereich": [-60, 200],
             "auflösung": 0.1},
        ],
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


_TEXT = {".md": _md, ".tex": _tex, ".bib": _bib, ".csv": _csv,
         ".txt": _txt, ".json": _json_file}


# --- pictures ----------------------------------------------------------------
#
# Drawn, not embedded: a picture drawn by the same `_Sheet` the reports are
# drawn with needs no asset in the repository and no licence question, and it
# is a real PNG rather than a coloured rectangle.

#: The suffixes `_content` sends here, and what each is encoded as (Pillow
#: writes all three).
_RASTERS = (".png", ".jpg", ".tif")

#: What a flatbed leaves behind — ~2100 px across, just past the plugin's 2048
#: rendering cap on purpose, uncompressed, and GREY, because that is what a
#: scan of a Schliffbild is.
#:
#: Exactly ONE project in the corpus gets one (`_layout`). It is there to keep
#: three paths honest — the cap, the TIFF decoder and the single-channel
#: colourspace — and one file does that; a copy in every deep project would
#: multiply a 2 MB development corpus by ten for no further coverage.
SCAN_DPI = 420


def _picture(rng: random.Random, meta: dict, path: str) -> bytes:
    """One picture, drawn and then encoded as its suffix says.

    The DRAWING does not depend on the format — a Schliffbild is a Schliffbild
    whether it arrives as PNG or as a scanner's TIFF — so the format is a last
    step over the same pixels. That is also what makes this corpus a useful
    check on the image plugin: the same picture in three encodings has to come
    out of `image.render` looking the same.
    """
    import io

    if "diagramm" in path or "kraft-weg" in path:
        image = _diagram(rng, meta)
    else:
        # A flatbed leaves something several thousand pixels wide. Worth having
        # one: it is what makes `image.render`'s cap do anything, and what
        # would otherwise turn into minutes of transfer per vision step.
        dpi = SCAN_DPI if "scan" in path else 110
        image = _micrograph(rng, meta, path, dpi=dpi)
    suffix = Path(path).suffix.lower()
    out = io.BytesIO()
    if suffix == ".jpg":
        # What a lab camera writes. Lossy on purpose: a JPEG artefact under a
        # vision model is a real thing the pipeline meets.
        image.save(out, "JPEG", quality=95)
    elif suffix == ".tif":
        # An uncompressed baseline TIFF — what a flatbed scanner leaves. GREY
        # for the scan: one sample per pixel is what a scan of a Schliffbild
        # really is, and it puts a single-channel raster into the corpus,
        # which the image plugin would otherwise never meet.
        image.convert("L" if "scan" in path else "RGB").save(out, "TIFF")
    else:
        image.save(out, "PNG")
    return out.getvalue()


def _micrograph(rng: random.Random, meta: dict, path: str, dpi: int = 110):
    """A micrograph: the base metal, the weld between its two fusion lines, and
    a scale bar. The seam is drawn as its own band because that is the whole
    reason such a picture is taken — a field of uniform grains says nothing."""
    page = _Sheet(360, 270)
    page.rect((0, 0, 360, 270), width=0, fill=(0.63, 0.62, 0.60))

    centre = rng.uniform(112, 150)
    half = rng.uniform(26, 44)
    slope = rng.uniform(-0.06, 0.09)

    def _boundary(side: int) -> list:
        return [(x, centre + side * half + x * slope + rng.uniform(-3.5, 3.5))
                for x in range(-6, 367, 12)]

    def _grains(count: int, shade: tuple[float, float],
                size: tuple[float, float], band: bool) -> None:
        for _ in range(count):
            x = rng.uniform(0, 360)
            seam = centre + x * slope
            y = (rng.uniform(seam - half, seam + half) if band
                 else rng.uniform(0, 244))
            if not band and seam - half < y < seam + half:
                continue
            grey = rng.uniform(*shade)
            page.circle((x, y), rng.uniform(*size), fill=(grey, grey, grey * 0.97))

    _grains(300, (0.42, 0.82), (2.0, 9.0), band=False)
    upper, lower = _boundary(-1), _boundary(1)
    page.polyline(upper + list(reversed(lower)), width=0,
                  fill=(0.55, 0.54, 0.53), close=True)
    _grains(150, (0.30, 0.62), (1.2, 4.5), band=True)
    for boundary in (upper, lower):
        for previous, point in zip(boundary, boundary[1:]):
            page.line(previous, point, color=(0.20, 0.19, 0.19), width=1.1)

    page.rect((0, 244, 360, 270), width=0, fill=(1, 1, 1))
    page.rect((276, 254, 344, 258), width=0, fill=(0, 0, 0))
    page.text((276, 267), "50 µm" if "200x" in path else "100 µm", 7)
    caption = ("Wärmeeinflusszone" if "wärme" in path.lower()
               else "Schweißnaht, Querschliff")
    page.text((8, 262), f"{caption} — {meta['werkstoff']}, "
                        f"{meta['verfahren']}", 7)
    return page.raster(dpi)


def _diagram(rng: random.Random, meta: dict):
    """A stress-strain curve with axes, ticks and units."""
    page = _Sheet(380, 260)
    page.rect((0, 0, 380, 260), width=0, fill=(1, 1, 1))
    left, bottom, right, top = 52.0, 214.0, 356.0, 34.0
    for i in range(1, 6):                       # grid
        y = bottom - i * (bottom - top) / 5
        page.line((left, y), (right, y), color=(0.88, 0.88, 0.88), width=0.5)
    page.line((left, bottom), (right, bottom), color=(0.1, 0.1, 0.1), width=0.9)
    page.line((left, bottom), (left, top), color=(0.1, 0.1, 0.1), width=0.9)

    rm = rng.randint(420, 690)
    fracture = rng.uniform(0.62, 0.92)             # where the specimen tears
    curve = (0.15, 0.35, 0.75)
    previous = None
    for step in range(0, 101):
        share = step / 100
        if share > fracture:
            break
        height = (1 - math.exp(-share * 7)) * rng.uniform(0.99, 1.0)
        point = (left + share * (right - left),
                 bottom - height * (bottom - top) * 0.92)
        if previous is not None:
            page.line(previous, point, color=curve, width=1.4)
        previous = point
    if previous is not None:                      # the drop at fracture
        page.line(previous, (previous[0] + 6, bottom - 12), color=curve,
                  width=1.4)

    for i in range(6):
        y = bottom - i * (bottom - top) / 5
        page.text((22, y + 3), f"{int(i * rm / 5):>4}", 7)
    for i in range(6):
        x = left + i * (right - left) / 5
        page.text((x - 4, bottom + 12), f"{i * 6}", 7)
    page.text((left, 20), f"Spannungs-Dehnungs-Kurve — {meta['werkstoff']}, "
                          f"{meta['verfahren']}", 8)
    page.text((right - 74, bottom + 26), "Dehnung [%]", 7)
    page.text((14, top + 76), "Spannung [MPa]", 7, rotate=90)
    return page.raster(110)


# --- annexes -----------------------------------------------------------------

def _annex_pdf(rng: random.Random, meta: dict, path: str) -> bytes:
    name = Path(path).stem.lower()
    if name.startswith("zeichnung"):
        return _drawing_pdf(rng, meta)
    if name.startswith("prüfplan"):
        return _text_pdf(_test_plan(rng, meta))
    return _text_pdf(_certificate(rng, meta))


def _text_pdf(text: str) -> bytes:
    sheet = _Sheet()
    sheet.textbox((56, 56, 540, 780), text, 11)
    return sheet.pdf()


def _certificate(rng: random.Random, meta: dict) -> str:
    norm = rng.choice(NORMEN)
    return (f"Prüfzeugnis {meta['mpa_no']}\n\n"
            f"Auftraggeber: {meta['kunde']}\n"
            f"Werkstoff: {meta['werkstoff']}\n"
            f"Fügeverfahren: {meta['verfahren']}\n"
            f"Prüfnorm: {norm}\n"
            f"Prüfdatum: {_date(rng, meta)}\n"
            f"Prüfer: {rng.choice(PRUEFER)}\n\n"
            "Ergebnisse\n\n"
            f"Zugfestigkeit Rm: {rng.randint(380, 700)} MPa\n"
            f"Streckgrenze Rp0,2: {rng.randint(240, 420)} MPa\n"
            f"Bruchdehnung A5: {rng.randint(8, 32)} Prozent\n"
            f"Kerbschlagarbeit bei -20 °C: {rng.randint(27, 180)} J\n"
            f"Härte HV10 im Schweißgut: {rng.randint(150, 280)}\n\n"
            f"Die geprüften Eigenschaften entsprechen den Anforderungen der "
            f"{norm}. Das Zeugnis gilt ausschließlich für die geprüften "
            "Proben.\n")


def _test_plan(rng: random.Random, meta: dict) -> str:
    checks = rng.sample(PRUEFUNGEN, k=rng.randint(3, 5))
    rows = "\n".join(
        f"{i}. {p}\n   nach {rng.choice(NORMEN)}, "
        f"{rng.randint(3, 12)} Proben, Entnahme quer zur Naht\n"
        for i, p in enumerate(checks, 1))
    return (f"Prüfplan {meta['mpa_no']}\n\n"
            f"Auftraggeber: {meta['kunde']}\n"
            f"Werkstoff: {meta['werkstoff']}\n"
            f"Fügeverfahren: {meta['verfahren']}\n"
            f"Geplanter Prüfbeginn: {_date(rng, meta)}\n\n"
            "Umfang\n\n"
            f"{rows}\n"
            "Abweichungen vom Plan sind im Prüfprotokoll festzuhalten.\n")


def _draw_seam(page: _Sheet, top: float, bottom: float, centre: float,
               gap: float, bevel: float) -> None:
    black = (0, 0, 0)
    # Two plates with their bevel, and the weld metal that fills what is left
    # between them. The V opens upwards, which is why the wide edge is `top`.
    page.polyline([(95, top), (centre - gap - bevel, top),
                   (centre - gap, bottom), (95, bottom)],
                  color=black, width=1, close=True)
    page.polyline([(500, top), (centre + gap + bevel, top),
                   (centre + gap, bottom), (500, bottom)],
                  color=black, width=1, close=True)
    page.polyline([(centre - gap - bevel, top), (centre, top - 7),
                   (centre + gap + bevel, top)],
                  color=black, width=1)      # the reinforcement


def _draw_thickness(page: _Sheet, top: float, bottom: float,
                    thickness: int) -> None:
    black = (0, 0, 0)
    # The thickness, dimensioned the way a drawing dimensions it.
    page.line((72, top), (72, bottom), color=black, width=0.7)
    for y, direction in ((top, 1), (bottom, -1)):
        page.line((72, y), (68, y + 5 * direction), color=black, width=0.7)
        page.line((72, y), (76, y + 5 * direction), color=black, width=0.7)
        page.line((72, y), (95, y), color=(0.4, 0.4, 0.4), width=0.4)
    page.text((48, (top + bottom) / 2 + 3), f"t = {thickness}", 9)


def _draw_title_block(page: _Sheet, meta: dict) -> None:
    black = (0, 0, 0)
    page.rect((345, 300, 575, 401), color=black, width=1)
    for y in (330, 360):
        page.line((345, y), (575, y), color=black, width=0.7)
    page.text((352, 320), f"Zeichnung {meta['mpa_no']}", 11)
    page.text((352, 350), f"Werkstoff {meta['werkstoff']} · {meta['verfahren']}", 9)
    page.text((352, 378), f"Maßstab 1:2 · Maße in mm · {meta['jahr']}", 9)
    page.text((352, 394), f"MPA · {meta['kunde']}", 9)


def _drawing_pdf(rng: random.Random, meta: dict) -> bytes:
    """A drawing rather than a page of text: two plates, the V-seam that joins
    them, a thickness dimension and a title block. Not every PDF in a project
    is prose, and a corpus in which they all are hides what a viewer does with
    one that is not."""
    page = _Sheet(595, 421)
    page.rect((20, 20, 575, 401), color=(0, 0, 0), width=1.2)

    thickness = rng.choice([8, 10, 12, 16])
    top, bottom = 150.0, 150.0 + thickness * 7          # the plate, drawn to scale
    centre, gap, bevel = 297.0, 3.0, thickness * 3.4  # root gap, bevel width
    _draw_seam(page, top, bottom, centre, gap, bevel)
    _draw_thickness(page, top, bottom, thickness)
    page.text((centre + bevel + 14, top - 14), "60°", 9)
    page.text((95, top - 34), "Stumpfstoß, V-Naht", 10)
    page.text((95, bottom + 26), f"Schweißverfahren: {meta['verfahren']}", 9)

    _draw_title_block(page, meta)
    return page.pdf()
