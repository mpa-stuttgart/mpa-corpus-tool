"""The layout family, now the plugin's (2026-08-25).

`layout.route`, `layout.native` and `layout.paddle` were the last three steps
that opened a PDF and read its geometry inside the engine, and therefore the
last reason `pymupdf` was a dependency of the core package. They are
`layout_route`, `blocks` and `blocks_vlm` here.

What made the move possible is that a block needed no machinery of its own.
`page_blocks` was a narrow table with a bare page id; a block is an item with
`indexable=False` under the page, which is a shape the contract has had since
crops became items. So this file checks the two claims that shape makes:

  * the blocks come back as ITEMS, with the verbatim text as `label` and never
    as `text` — `text` is a reading a later step may outbid, and a table's own
    digits are nobody's reading,
  * the composed page text comes back as `Result.text`, a CANDIDATE reading of
    the page that `store.item` decides between and a transcription.
"""
from __future__ import annotations

import atexit
import io
import os
import tempfile

from reportlab.pdfgen import canvas

from mpa_pdf_plugin import layout, pdf, plugin


def make_pdf(pages: list[list[tuple[str, float, float]]]) -> bytes:
    """A PDF whose pages carry text at given positions and sizes: a list per
    page of (text, y from the top, fontsize). Made with a library that writes
    PDFs and read by the engine that reads them — a hand-built fixture would
    test the fixture."""
    out = io.BytesIO()
    cv = canvas.Canvas(out, pagesize=(595, 842))
    for lines in pages:
        for text, y, size in lines:
            cv.setFont("Helvetica", size)
            cv.drawString(72, 842 - y, text)
        cv.showPage()
    cv.save()
    return out.getvalue()



def on_disk(data: bytes) -> str:
    """`data` in a file of its own, as `Step.fetch_path` hands it over."""
    handle, path = tempfile.mkstemp(suffix=".pdf")
    with os.fdopen(handle, "wb") as out:
        out.write(data)
    atexit.register(os.unlink, path)
    return path

class Step:
    """What the host hands a handler. `fetch` is the only way to bytes, `chat`
    the only way to a model and `wake_model` the only way to start the service
    behind one — all stubbed, because what is under test is the handler and not
    the wire."""

    def __init__(self, data: bytes, answers=None, awake: bool = True,
                 **params):
        self.data = data
        self.params = params
        self.answers = list(answers or [])
        self.asked: list[tuple[str, int]] = []
        self.woke = 0
        self.awake = awake
        self.kind = self.step_key = self.input_type = self.output_type = ""

    def fetch(self, item, timeout: int = 60) -> bytes:
        assert item.get("content_url"), "a node must ask for a content_url"
        return self.data

    def fetch_path(self, item, timeout: int = 60) -> str:
        """`fetch` on disk, as the SDK hands a large file over."""
        return on_disk(self.fetch(item, timeout))

    def wake_model(self, model=None, timeout: int = 420) -> bool:
        """The host waking the service a model is served by. Stubbed for the
        same reason `chat` is — and counted, because a step whose work reaches
        the model INDIRECTLY has to wake it, and once is the whole point."""
        self.woke += 1
        return self.awake

    def chat(self, prompt, images=None, **kw):
        self.asked.append((prompt, len(images or [])))
        if self.answers:
            return self.answers.pop(0)
        return Answer(True, "gelesen")


class Answer:
    def __init__(self, ok: bool, text: str = "", error: str | None = None):
        self.ok, self.text, self.error, self.duration_s = ok, text, error, 0.1


PAGE_ITEM = {"id": 42, "type": "mpa/page", "file_id": 7, "file_version": 1,
             "locator": {"page_no": 1},
             "content_url": "/api/content/7?version=1"}


def run(kind: str, data: bytes, page_no: int = 1, answers=None,
        awake: bool = True, **params):
    handler = plugin._handlers[kind]              # noqa: SLF001 -- its own test
    step = Step(data, answers=answers, awake=awake, **params)
    item = dict(PAGE_ITEM, locator={"page_no": page_no})
    return handler(step, item), step


# --- the type ----------------------------------------------------------------

def test_a_block_is_not_a_place_a_search_result_lands():
    """`indexable=False` is the whole point of the type. The page is this
    file's passage level; offering blocks as hits would answer one question
    with the same sentence twice, once as the page and once as the paragraph
    inside it."""
    declared = {t["id"]: t
                for t in plugin.manifest()["presentation"]["content_types"]}
    block = declared["block"]
    assert block["indexable"] is False
    assert block["citable"] is False
    assert block["parent"] == "mpa/page"
    # And no picture. A block CAN be drawn — the re-read below does exactly
    # that — but `visual` is a claim about what a thing is FOR, and declaring
    # it would put every paragraph of every report in front of the platform's
    # vision steps.
    assert not block.get("visual")


def test_the_rectangle_and_the_kind_are_both_the_address():
    """Two blocks at almost the same place — a table and its caption — are
    told apart by `kind`, so it belongs in the locator and not only in meta."""
    declared = {t["id"]: t
                for t in plugin.manifest()["presentation"]["content_types"]}
    assert set(declared["block"]["locator"]) == {
        "page_no", "x0", "y0", "x1", "y1", "kind"}


# --- layout_route ------------------------------------------------------------

def test_a_page_with_letters_of_its_own_goes_native():
    result, _ = run("layout_route", make_pdf([[("Zugversuch an Probe A", 720, 11)]]),
                    min_chars=8, max_garbled=0.15)
    assert result.outcome == "native"
    assert result.detail["chars"] >= 8


def test_an_empty_page_needs_a_model():
    result, _ = run("layout_route", make_pdf([[]]), min_chars=8, max_garbled=0.15)
    assert result.outcome == "vlm"
    assert result.detail == {"chars": 0, "garbled": 0.0}


def test_a_damaged_text_layer_needs_a_model_too(monkeypatch):
    """The failure that used to be found the hard way: the page HAS a text
    layer and it is mojibake, so a search returns nothing for a report anybody
    can read on screen. Two measurements, not one — a page can fail by having
    no characters or by having damaged ones.

    The damage is injected at the measurement rather than into a fixture,
    because a PDF built by this library cannot carry a text layer its own font
    cannot encode: making the fixture would mean making a broken PDF, which
    tests the fixture."""
    assert layout.garbled_ratio("Zugversuch") == 0.0
    assert layout.garbled_ratio("\ufffd\ufffd\ufffdZ") == 0.75
    monkeypatch.setattr(layout, "page_text_health", lambda data, page: (400, 0.4))
    result, _ = run("layout_route", make_pdf([[("Zugversuch", 720, 11)]]),
                    min_chars=1, max_garbled=0.15)
    assert result.outcome == "vlm"
    assert result.detail == {"chars": 400, "garbled": 0.4}


def test_the_page_question_is_not_the_file_question():
    """`route` asks whether a FILE needs a searchable copy; this asks whether
    THIS page's letters can be trusted. A report with a scanned annex has a
    text layer and still has pages that need a model."""
    data = make_pdf([[(f"Absatz {i} mit genug Text, damit die Datei "
                        f"als Bericht mit Textebene gilt.", 720 - i * 20, 11)
                       for i in range(6)], []])
    assert pdf.is_scan(pdf.pages(data)) is False        # the FILE is fine
    assert run("layout_route", data, page_no=2,
               min_chars=8, max_garbled=0.15)[0].outcome == "vlm"


# --- blocks ------------------------------------------------------------------

def test_the_blocks_come_back_as_items_under_the_page():
    result, _ = run("blocks", make_pdf([[("1. Zugversuch", 700, 16),
                                         ("Die Probe wurde bis zum Bruch"
                                          " belastet.", 660, 11)]]),
                    heading_scale=1.15, tables=True, max_blocks=200)
    assert result.outcome == "out"
    assert len(result.items) == 2
    for made in result.items:
        assert made.locator["page_no"] == 1
        assert made.locator["kind"] in ("text", "heading", "caption",
                                        "table", "figure", "header_footer")
        assert made.locator["x1"] > made.locator["x0"]
    # Reading order is the ordinal, and it is what everything downstream that
    # walks a page relies on.
    assert [m.ordinal for m in result.items] == [0, 1]


def test_the_verbatim_text_is_a_label_and_never_a_reading():
    """`text` is a candidate a later step may outbid; `label` is what the
    producer already knows and nothing supersedes. A table's own digits are
    nobody's reading, and sent as `text` the first model to say anything about
    the block would replace them."""
    result, _ = run("blocks", make_pdf([[("Streckgrenze 355 MPa", 700, 11)]]),
                    heading_scale=1.15, tables=True, max_blocks=200)
    made = result.items[0]
    assert "355" in made.label
    assert made.text is None


def test_the_composed_page_text_is_a_candidate_for_the_page():
    """Composed from the blocks rather than taken from get_text(), because the
    block order IS the reading order — a table read as a run of stray numbers
    is worse than a table read as rows. It comes back as `Result.text`, which
    the host stores as a reading of the PAGE, not of a block."""
    result, _ = run("blocks", make_pdf([[("1. Zugversuch", 700, 16),
                                         ("Probe A", 660, 11)]]),
                    heading_scale=1.15, tables=True, max_blocks=200)
    assert "Zugversuch" in result.text and "Probe A" in result.text
    assert result.locator == {"page_no": 1}


def test_a_running_head_stays_in_the_page_text():
    """It carries the MPA number, and the keyword search has to keep finding
    it — which is why the composition does not drop header_footer blocks even
    though it knows which they are."""
    data = make_pdf([[("MPA 900123", 20, 8),
                      ("Die Probe wurde bis zum Bruch belastet.", 400, 11)]])
    result, _ = run("blocks", data, heading_scale=1.15, tables=True,
                    max_blocks=200)
    kinds = [m.locator["kind"] for m in result.items]
    assert "header_footer" in kinds
    assert "900123" in result.text


def test_a_page_with_no_text_layer_leaves_by_empty():
    """A routable answer, not an error and not an empty success: the model
    path is what it routes to."""
    result, _ = run("blocks", make_pdf([[]]), heading_scale=1.15, tables=True,
                    max_blocks=200)
    assert result.outcome == "empty"
    assert result.items == []


def test_max_blocks_is_a_cap_and_not_a_sample():
    lines = [(f"Absatz Nummer {i} mit genug Text", 700 - i * 20, 11)
             for i in range(12)]
    result, _ = run("blocks", make_pdf([lines]), heading_scale=1.15,
                    tables=True, max_blocks=5)
    assert len(result.items) == 5
    assert [m.ordinal for m in result.items] == [0, 1, 2, 3, 4]


# --- blocks_vlm --------------------------------------------------------------

def test_without_tesseract_and_without_a_parser_the_page_is_one_block(monkeypatch):
    """Honest degradation: the letters are in the index and the rectangle is
    the page. Better than nothing, and visibly so — `full_page` says which
    kind of answer this is."""
    monkeypatch.setattr(layout, "resolve_tesseract", lambda: None)
    result, step = run("blocks_vlm", make_pdf([[("Scan", 700, 11)]]),
                       engine="tesseract_regions", lang="deu", dpi=100,
                       max_blocks=200,
                       answers=[Answer(True, "Zugfestigkeit 520 MPa")])
    assert result.outcome == "out"
    assert len(result.items) == 1
    assert result.items[0].meta["detail"] == {"full_page": True}
    assert "520" in result.items[0].label
    assert step.asked == [("OCR:", 1)]


def test_a_refused_model_call_fails_the_page_and_not_silently(monkeypatch):
    monkeypatch.setattr(layout, "resolve_tesseract", lambda: None)
    result, _ = run("blocks_vlm", make_pdf([[("Scan", 700, 11)]]),
                    engine="tesseract_regions", lang="deu", dpi=100,
                    max_blocks=200,
                    answers=[Answer(False, "", "model unreachable")])
    assert result.outcome == "error"
    assert result.error == "model unreachable"


def test_an_unconfigured_parser_is_an_error_and_names_the_setting(monkeypatch):
    """An environment problem, not an item failure — and the message has to
    say which knob, because the alternative engine is a parameter away."""
    monkeypatch.delenv(layout.PARSER_URL_ENV, raising=False)
    result, _ = run("blocks_vlm", make_pdf([[("Scan", 700, 11)]]),
                    engine="full", dpi=100, max_blocks=200)
    assert result.outcome == "error"
    assert layout.PARSER_URL_ENV in result.error


def test_the_declaration_says_it_spends_a_model():
    """Declare-then-do: `model_param` is what lets the deployment's brake hold
    this step before it is ever dispatched."""
    declared = {n["kind"]: n for n in plugin.manifest()["analysis"]["nodes"]}
    assert declared["blocks_vlm"]["model_param"] == "model"
    assert declared["blocks_vlm"]["text"] is True
    # And the deterministic one spends nothing.
    assert not declared["blocks"].get("model_param")
    assert declared["blocks"]["text"] is True


def test_what_hangs_off_a_parameter_is_not_declared_as_a_requirement():
    """`blocks_vlm` reaches for Tesseract in one of its two modes and for a
    parser service in the other, so what it needs is not a property of the
    KIND. Declared, the scheduler would hold back a step that could run — a
    false negative that reads exactly like a broken deployment.

    `searchable` is the contrast and it does declare one: there the binary IS
    the step, in every mode it has."""
    declared = {n["kind"]: n for n in plugin.manifest()["analysis"]["nodes"]}
    assert not declared["blocks_vlm"].get("requires")
    assert declared["searchable"]["requires"] == "tesseract"


# --- the table markup --------------------------------------------------------

def test_a_table_answer_keeps_its_grid_and_loses_its_markup():
    """Two wants out of one answer: the flat text, which is what a search and
    a grounding context read, and the grid, which is what a reader wants.
    Keeping the markup in the text would put angle brackets into every excerpt
    a model is shown."""
    answer = "<fcel>Probe<fcel>Rp0,2<nl><fcel>A<fcel>355"
    assert layout.markup_cells(answer) == [["Probe", "Rp0,2"], ["A", "355"]]
    assert layout.markup_plain(answer) == "Probe | Rp0,2\nA | 355"
    # An answer without markup is left exactly alone.
    assert layout.markup_plain("Ein Absatz") == "Ein Absatz"
    assert layout.markup_cells("Ein Absatz") == []


# --- the pure helpers, ported with the module --------------------------------
#
# These three came over from `python/corpus-pipeline/tests/test_docgraph.py`,
# where they tested `mpa_corpus.executors.layout`. They are unchanged in
# substance on purpose: the point of a port is that the answers do not move,
# and a rewritten test cannot say that.

def test_the_text_helpers_answer_as_they_did_in_the_engine():
    assert layout.garbled_ratio("sauberer Text") == 0.0
    assert layout.garbled_ratio("ab��") == 0.5
    tab = "Probe  12,4   245\nProbe  13,1   251\nProbe  11,9   238"
    assert layout.looks_tabular(tab) is True
    assert layout.looks_tabular("Ein normaler Satz ohne Spalten.") is False
    md = "|Probe|HV10|\n|---|---|\n|A1|245|"
    assert layout._flatten_markdown_table(md) == "Probe | HV10\nA1 | 245"
    blocks = [{"text": "Kopf"}, {"text": ""}, {"text": "Absatz"}]
    assert layout.compose_page_text(blocks) == "Kopf\n\nAbsatz"


def test_a_parser_answer_maps_labels_scales_boxes_and_keeps_order():
    data = {"width": 1654, "height": 2339, "blocks": [
        {"label": "paragraph_title", "bbox": [100, 50, 500, 90],
         "content": "3.1 Versuchsdurchführung", "order": 1},
        {"label": "doc_title", "bbox": [100, 0, 500, 40],
         "content": "Prüfbericht", "order": 0},
        {"label": "table", "bbox": [100, 400, 900, 700],
         "content": "<table><tr><th>Probe</th><th>HV10</th></tr>"
                    "<tr><td>A1</td><td>245</td></tr></table>", "order": 3},
        {"label": "figure_title", "bbox": [100, 720, 500, 750],
         "content": "Bild 4: Schliffbild", "order": 4},
        {"label": "header", "bbox": [0, 0, 50, 10], "content": "MPA", "order": 5},
        {"label": "unknown_new_label", "bbox": [0, 800, 50, 900],
         "content": "Resttext", "order": 6},
    ]}
    blocks = layout.parser_blocks_from_response(data, dpi=200)
    # Reading order wins over list order.
    assert [b["kind"] for b in blocks] == [
        "heading", "heading", "table", "caption", "header_footer", "text"]
    assert blocks[0]["detail"]["label"] == "doc_title"
    assert blocks[0]["detail"]["level"] == 1
    # Numbered paragraph title: level from the numbering depth.
    assert blocks[1]["detail"]["level"] == 2
    # Pixel boxes at 200 dpi -> PDF points (factor 72/200).
    assert blocks[1]["bbox"] == (36.0, 18.0, 180.0, 32.4)
    # HTML table -> cell grid + pipe-row text.
    assert blocks[2]["detail"]["cells"] == [["Probe", "HV10"], ["A1", "245"]]
    assert blocks[2]["text"] == "Probe | HV10\nA1 | 245"
    assert all(b["source"] == "paddle" for b in blocks)
    # An unknown label lands on `text` rather than being dropped: a mislabeled
    # block is still searchable, a dropped one is not.
    assert blocks[5]["text"] == "Resttext"


def test_table_cells_come_out_of_markdown_and_out_of_html():
    md = "| Probe | HV10 |\n|---|---|\n| A1 | 245 |\n| A2 | 251 |"
    assert layout.table_cells_from_content(md) == [
        ["Probe", "HV10"], ["A1", "245"], ["A2", "251"]]
    html = ("<table><tr><th>Probe</th><th>HV10</th></tr>"
            "<tr><td>A1</td><td><b>245</b></td></tr></table>")
    assert layout.table_cells_from_content(html) == [
        ["Probe", "HV10"], ["A1", "245"]]
    assert layout.table_cells_from_content("kein Raster") == []


# --- the service behind the parser -------------------------------------------

def test_the_full_engine_asks_the_host_to_wake_the_recognizer(monkeypatch):
    """The parser is a CPU detector this plugin talks to directly; the model
    behind it is the host's. Nothing this step sends ever reaches that model,
    so there is no request for the host to be patient with — on a deployment
    that scales to zero the parser would relay a cold start as a failure, once
    per page, and it would read as a model that cannot see.

    The built-in step this replaced woke the service once per slice. That call
    left with the step, and a plugin cannot make it: which services exist and
    how one is started is the deployment's knowledge."""
    seen = {}

    def _parsed(png, dpi, **kw):
        seen["called"] = True
        return [{"kind": "text", "source": "paddle", "text": "gelesen",
                 "bbox": (0.0, 0.0, 100.0, 20.0), "detail": {"label": "text"}}]

    monkeypatch.setattr(layout, "parse_page_full", _parsed)
    _, step = run("blocks_vlm", make_pdf([[("Seite", 100, 12)]]),
                  engine="full")
    assert step.woke == 1
    assert seen.get("called")


def test_a_recognizer_that_will_not_wake_is_not_the_pages_fault(monkeypatch):
    """It reports an error and never posts. A page charged with a failure the
    deployment caused is the confusion `readiness` and `requires` exist to
    end."""
    def _never(*a, **kw):
        raise AssertionError("the parser must not be posted to while asleep")

    monkeypatch.setattr(layout, "parse_page_full", _never)
    result, step = run("blocks_vlm", make_pdf([[("Seite", 100, 12)]]),
                       engine="full", awake=False)
    assert result.outcome == "error"
    assert "wake" in result.error
    assert step.woke == 1
