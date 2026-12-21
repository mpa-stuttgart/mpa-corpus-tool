"""The node, the manifest, and what the host makes of both.

The plugin package may not import the host; its TESTS may, because the
question here is whether the host accepts what the plugin says and draws the
branch it should from it.
"""
from __future__ import annotations

import pytest

from mpa_plaintext_plugin import MARKDOWN, TEXT, divide, is_markdown, plugin


class FakeStep:
    """A step that already has the bytes — the host fetches them in real life
    and the handler's own logic is what is under test here."""

    def __init__(self, data: bytes, **params):
        self._data = data
        self.params = params
        self.notes: list[dict] = []

    def fetch(self, item, timeout: int = 60) -> bytes:
        return self._data

    def progress(self, note: str = "", **facts) -> None:
        self.notes.append({"note": note, **facts})


def run(data: bytes, media_type: str = TEXT, **params):
    handler = plugin._handlers["sections"]
    return handler(FakeStep(data, **params),
                   {"id": 1, "type": "mpa/file", "media_type": media_type,
                    "content_url": "/api/content/1?version=1"})


MD = "# Bericht\n\nEinleitung.\n\n## Zugversuch\n\nRm = 480 MPa.\n".encode()


def test_markdown_is_divided_at_its_headings_and_cited_by_its_lines():
    result = run(MD, MARKDOWN)
    assert result.outcome == "out"
    assert [m.label for m in result.items] == ["Bericht", "Zugversuch"]
    second = result.items[1]
    assert second.text == "## Zugversuch\n\nRm = 480 MPa."
    assert second.locator == {"section_no": 2, "first_line": 5, "last_line": 7,
                              "start": MD.index(b"## Zug"), "end": len(MD) - 1}
    assert second.meta == {"heading": "Zugversuch", "level": 2,
                           "chars": len(second.text)}
    assert result.detail["encoding"] == "utf-8"
    assert result.detail["markdown"] is True
    assert result.detail["sections"] == 2


def test_the_same_bytes_as_plain_text_are_paragraphs():
    """Which of the two a file is, is the media type the host recorded and
    sends — not a guess from the bytes."""
    result = run(MD, TEXT)
    assert len(result.items) == 1
    assert result.items[0].label is None
    assert result.detail["markdown"] is False


def test_markdown_is_recognised_under_both_of_its_names():
    assert is_markdown("text/markdown")
    assert is_markdown("Text/X-Markdown; charset=utf-8")
    assert not is_markdown("text/plain")
    assert not is_markdown(None)


def test_the_parameters_reach_the_divider():
    result = run(MD, MARKDOWN, split_level=1)
    assert [m.label for m in result.items] == ["Bericht"]


def test_a_file_without_a_word_leaves_by_empty():
    result = run(b"\n \n", TEXT)
    assert result.outcome == "empty"
    assert result.items == []
    assert result.detail["sections"] == 0


def test_bytes_that_are_no_text_are_an_error_of_the_item():
    result = run(b"%PDF-1.7\x00\x00binary", TEXT)
    assert result.outcome == "error"
    assert result.error.startswith("not a text file: ")
    assert "NUL" in result.error


def test_a_long_division_says_where_it_is():
    step = FakeStep(b"Zeile\n" * (divide.PROGRESS_BYTES // 6 + 10))
    plugin._handlers["sections"](step, {"id": 1, "type": "mpa/file",
                                        "media_type": TEXT})
    assert any(n["note"] == "dividing" for n in step.notes)


# --- the manifest ------------------------------------------------------------------

def test_three_extensions_two_kinds_one_part():
    found = {f["content_type"]: (f["extensions"], f["subdivides"])
             for f in plugin.manifest()["presentation"]["file_types"]}
    assert found == {TEXT: ([".txt"], "section"),
                     MARKDOWN: ([".md", ".markdown"], "section")}


def test_the_label_renders_the_locator_the_node_writes():
    [section] = plugin.manifest()["presentation"]["content_types"]
    assert section["parent"] == "mpa/file"
    assert "visual" not in section
    locator = run(MD, MARKDOWN).items[1].locator
    assert section["label"]["de"].format(**locator) == "Z. 5–7"
    assert section["label"]["en-US"].format(**locator) == "lines 5–7"


# --- the host's reading ---------------------------------------------------------------

@pytest.fixture()
def enabled():
    contract = pytest.importorskip("mpa_corpus.plugins")
    from mpa_corpus import content

    contract.reset()
    content.reset()
    contract.enable(contract.parse(plugin.manifest()))
    yield contract
    contract.reset()
    content.reset()


def test_the_host_accepts_the_manifest_and_knows_the_kinds(enabled):
    from mpa_corpus import content

    assert enabled.produces("plaintext/section") == "plaintext:sections"
    assert enabled.subdivides(TEXT) == "plaintext/section"
    assert enabled.subdivides(MARKDOWN) == "plaintext/section"
    assert enabled.declared_media_type(".md") == MARKDOWN
    assert enabled.declared_media_type(".TXT") == TEXT
    # A passage a search may land on, cited by its lines.
    assert content.is_passage("plaintext/section")
    assert content.render_locator(
        "plaintext/section",
        {"section_no": 3, "first_line": 120, "last_line": 158,
         "start": 0, "end": 10}, "de") == "Z. 120–158"
    # "Read me section 3" finds section 3, never a section that starts on
    # line 3.
    assert content.numbered("plaintext/section",
                            {"section_no": 3, "first_line": 1, "last_line": 9}, 3)
    assert not content.numbered("plaintext/section",
                                {"section_no": 1, "first_line": 3, "last_line": 9}, 3)


def _branch(graph_nodes, edges, divider_id):
    """Every node reachable from the divider."""
    found, todo = set(), [divider_id]
    while todo:
        node = todo.pop()
        for e in edges:
            if e["from_node"] == node and e["to_node"] not in found:
                found.add(e["to_node"])
                todo.append(e["to_node"])
    return {n["node_id"]: n for n in graph_nodes if n["node_id"] in found}


def test_the_seed_draws_a_text_branch_without_a_vision_step(enabled):
    """Alone or beside other plugins, the seed finds the divider through the
    declaration and draws the text end every branch with words has: the
    projection (text from the lowest level, its vector from the level above
    it up) and the metadata extraction — and nothing that looks at a
    picture, because a section has none."""
    from mpa_corpus import graph as pipelines

    for others in ((), ("pdf", "office")):
        for other in others:
            module = pytest.importorskip(f"mpa_{other}_plugin")
            enabled.enable(enabled.parse(module.plugin.manifest()))
        graph_nodes, edges = pipelines._seed_graph("vlm", "llm", "embed")
        assert pipelines.validate(graph_nodes, edges) == []
        [divider] = [n for n in graph_nodes if n["kind"] == "plaintext:sections"]
        branch = _branch(graph_nodes, edges, divider["node_id"])
        kinds = sorted(n["kind"] for n in branch.values())
        assert kinds == ["attr.derive", "llm.extract", "store.attributes",
                         "store.item"], others
        assert not any(k.startswith(("vision.", "embed.visual")) for k in kinds)
        [project] = [n for n in branch.values() if n["kind"] == "store.item"]
        assert project["aspects"] == {"text": list(pipelines._UP_FROM_MINIMAL),
                                      "vector": list(pipelines._UP_FROM_MINIMAL_PLUS)}
        assert project["params"]["model"] == "embed"
        if others:
            # Routed apart from the other kinds by the file's media type.
            router = next(n for n in graph_nodes if n["kind"] == "route.file")
            values = {r["value"] for r in router["params"]["rules"]}
            assert {TEXT, MARKDOWN} <= values
            office = next(n for n in graph_nodes if n["kind"] == "office:sections")
            office_project = next(
                n for n in _branch(graph_nodes, edges, office["node_id"]).values()
                if n["kind"] == "store.item")
            assert office_project["aspects"] == project["aspects"]
