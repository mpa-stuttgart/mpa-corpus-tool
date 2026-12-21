"""A value in a claim must stand in the part it cites (2026-12-04).

Before the verifier model is asked, every number of a claim is looked up in
the cited part's text (agentgraph/verify.py, `missing_values`,
`value_check`):

  * a changed digit and a changed unit settle the claim as unsupported with
    the reason `value_missing`, without a model call, and the claim goes to
    the correction like any other unsupported one;
  * a decimal comma against a point, a thousands separator, a thin space, a
    minus sign, a range written with a dash, "bis" or "to" are found;
  * a designation the part carries verbatim (1.4301, EN ISO 6892-1) is a
    string, not a number; one it does not carry is looked up as a number;
  * a place in the report and the cited file's own name are no values;
  * a claim without numbers, and one whose numbers are all found, is asked
    as before: the lookup never makes a claim supported;
  * a bracket shared with other pages is left to the model, and a figure
    stays unchecked;
  * the closing log line and the trace count the claims settled this way.

No model and no store: the page text comes from a fake fetch, the verifier
is scripted and records what it was asked.
"""
from __future__ import annotations

import logging

import pytest

from backend.services.agentgraph import graph as G
from backend.services.agentgraph import sources
from backend.services.agentgraph import verify as V

PAGE = ("Zugversuch nach DIN EN ISO 6892-1:2020 an Werkstoff 1.4301."
        " Die Zugfestigkeit Rm lag bei 510 MPa, die Dehngrenze Rp0,2 bei"
        " 355 MPa. Bruchdehnung A 22 %. Streubereich Rm 480–510 MPa."
        " Prüftemperatur −20 °C. Kerbschlagarbeit 1 250 J. Härte 0.5 mm"
        " unter der Oberfläche.")


# -- the lookup ----------------------------------------------------------------------

@pytest.mark.parametrize("prose, missing", [
    # A changed digit.
    ("Die Zugfestigkeit lag bei 520 MPa.", ["520 MPa"]),
    ("Die Zugfestigkeit lag bei 510 MPa.", []),
    # A changed unit.
    ("Die Bruchdehnung betrug 22 mm.", ["22 mm"]),
    ("Die Bruchdehnung betrug 22 %.", []),
    ("Rp0,2 = 355 N/mm²", []),
    # A decimal comma against a point, either way round.
    ("Die Härte wurde 0,5 mm unter der Oberfläche gemessen.", []),
    ("Rp0.2 lag bei 355 MPa.", []),
    # Thousands separators, a thin space, a minus sign.
    ("Die Kerbschlagarbeit betrug 1250 J.", []),
    ("Die Kerbschlagarbeit betrug 1.250 J.", []),
    ("Die Kerbschlagarbeit betrug 1 250 J.", []),
    ("Geprüft wurde bei -20 °C.", []),
    ("Geprüft wurde bei −30 °C.", ["-30 °C"]),
    # A range, by dash, "bis" or "to", and one whose end is not on the page.
    ("Rm streute von 480 bis 510 MPa.", []),
    ("Rm streute von 480-510 MPa.", []),
    ("Rm ranged from 480 to 510 MPa.", []),
    ("Rm streute von 480 bis 520 MPa.", ["520 MPa"]),
    # A tolerance the page does not give.
    ("Rm lag bei 510 ± 5 MPa.", ["5 MPa"]),
])
def test_a_number_is_looked_up_in_the_cited_part(prose, missing):
    assert V.missing_values(prose, PAGE) == missing


def test_a_designation_the_part_carries_is_a_string_not_a_number():
    # Both on the page verbatim: nothing to look up, not even the "1" of
    # "6892-1" or the year of the edition.
    assert V.missing_values(
        "Werkstoff 1.4301 wurde nach EN ISO 6892-1:2020 geprüft.", PAGE) == []
    # Not on the page: the material number is looked up as a number, and
    # 1.4401 is not 1.4301.
    assert V.missing_values("Werkstoff 1.4401 wurde geprüft.", PAGE) == ["1.4401"]
    # An edition the page does not name.
    assert V.missing_values("Geprüft nach EN ISO 6892-1:2016.", PAGE) == ["2016"]


def test_a_place_in_the_report_and_the_report_itself_are_no_values():
    prose = ("Laut Bericht 752329.pdf, S. 4, Tabelle 3, lag Rm bei 510 MPa;"
             " Bericht 752329 nennt das ebenso.")
    assert V.missing_values(prose, PAGE, "752329.pdf") == []
    # Without the file, the report number is a number like any other.
    assert V.missing_values(prose, PAGE) == ["752329"]


def test_a_claim_without_numbers_has_nothing_to_look_up():
    assert V.missing_values("Die Probe brach spröde.", PAGE) == []
    assert V.missing_values("Rm lag bei 510 MPa.", "") == []


# -- the pass --------------------------------------------------------------------------

def _reg() -> dict:
    reg = sources.new()
    sources.register(reg, "752329.pdf", "S. 4", matches=["Rm"], file_id=1,
                     file_version=1, item_type="mpa/page", item_id=41,
                     locator={"page_no": 4})
    sources.register(reg, "752329.pdf", "S. 9", figure={"image_key": "k9"},
                     file_id=1, file_version=1, item_type="pdf/figure",
                     item_id=9)
    sources.register(reg, "801.pdf", "S. 2", file_id=2, file_version=1,
                     item_type="mpa/page", item_id=42, locator={"page_no": 2})
    return reg


def _fetch(info: dict) -> tuple[str | None, str]:
    if info.get("figure"):
        return None, V.FIGURE
    if info.get("item_id") == 41:
        return PAGE, ""
    if info.get("item_id") == 42:
        return "Die Zugfestigkeit Rm lag bei 530 MPa.", ""
    return None, V.NO_TEXT


def _ask(asked: list):
    """A verifier that finds every claim supported and records what it saw."""
    def ask(claim, excerpt, file, place):
        asked.append(claim.prose)
        return V.SUPPORTED, "Rm lag bei 510 MPa"
    return ask


def _run(text: str, asked: list) -> list[V.Verdict]:
    reg = _reg()
    return list(V.run(V.claims_of(text, reg), reg, "de", "small",
                      ask=_ask(asked), fetch=_fetch, budget_s=5,
                      concurrency=2))


def test_a_missing_value_settles_the_claim_without_the_model():
    asked: list = []
    verdicts = _run("Rm lag bei 520 MPa [Quelle 1]. Rm lag bei 510 MPa [Quelle 1].",
                    asked)
    wrong, right = verdicts if verdicts[0].prose.endswith("520 MPa.") \
        else verdicts[::-1]
    assert (wrong.verdict, wrong.reason, wrong.missing) == (
        V.UNSUPPORTED, V.VALUE_MISSING, ("520 MPa",))
    assert wrong.as_dict()["missing"] == ["520 MPa"]
    # The model was asked about the other claim only, and its verdict
    # stands: the lookup never makes a claim supported, nor takes the
    # model's word away where every number is found.
    assert asked == ["Rm lag bei 510 MPa."]
    assert right.verdict == V.SUPPORTED and right.reason == ""
    # The settled claim goes to the correction like any other, with the
    # page's text and what is missing.
    assert V.to_mend(verdicts) == [wrong]
    assert "510 MPa" in wrong.excerpt
    assert "520 MPa" in V._said(wrong, "de") and "520 MPa" in V._said(wrong, "en")


def test_a_claim_without_numbers_is_asked():
    asked: list = []
    [verdict] = _run("Die Probe brach spröde [Quelle 1].", asked)
    assert asked == ["Die Probe brach spröde."]
    assert verdict.verdict == V.SUPPORTED


def test_a_shared_bracket_is_left_to_the_model_and_a_figure_stays_unchecked():
    asked: list = []
    # Each page carries its part of a range given for both at once.
    verdicts = _run("Rm lag zwischen 510 und 530 MPa [Quelle 1, 3]."
                    " Die Abbildung zeigt 7 Risse [Quelle 2].", asked)
    assert sorted(asked) == ["Rm lag zwischen 510 und 530 MPa."] * 2
    assert {v.no: (v.verdict, v.reason) for v in verdicts} == {
        1: (V.SUPPORTED, ""), 3: (V.SUPPORTED, ""), 2: (V.UNCHECKED, V.FIGURE)}


def test_each_part_of_a_sentence_is_looked_up_in_its_own_page():
    asked: list = []
    verdicts = _run("Rm lag bei 510 MPa [Quelle 1], in Probe B bei 530 MPa"
                    " [Quelle 3] und in Probe C bei 540 MPa [Quelle 1].", asked)
    by_prose = {v.prose: v for v in verdicts}
    assert by_prose["und in Probe C bei 540 MPa"].reason == V.VALUE_MISSING
    assert sorted(asked) == ["Rm lag bei 510 MPa", "in Probe B bei 530 MPa"]
    # A part too short to be a claim is read as the whole sentence, whose
    # other values belong to other pages: that one is left to the model.
    asked.clear()
    verdicts = _run("Rm lag bei 510 MPa [Quelle 1], 530 MPa [Quelle 3].", asked)
    assert [v.reason for v in verdicts] == ["", ""]
    assert sorted(asked) == ["Rm lag bei 510 MPa", "Rm lag bei 510 MPa, 530 MPa."]


def test_the_check_counts_the_claims_it_settled(caplog):
    asked: list = []
    verdicts = _run("Rm lag bei 520 MPa [Quelle 1]. Rp0,2 lag bei 355 MPa [Quelle 1].",
                    asked)
    assert V.by_value(verdicts) == 1
    assert V.by_value([v.as_dict() | {"reason": v.reason} for v in verdicts]) == 1
    events: list = []
    with caplog.at_level(logging.INFO, logger=G._log.name):
        update = G._verify_closed(verdicts, [], V.counts(verdicts), 2, "small",
                                  3, events.append, V.by_value(verdicts))
    assert "1 settled by value" in caplog.text
    [trace] = update["trace"]
    assert trace["by_value"] == 1 and trace["unsupported"] == 1
