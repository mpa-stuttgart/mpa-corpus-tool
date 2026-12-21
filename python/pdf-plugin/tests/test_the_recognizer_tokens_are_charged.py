"""The parser's recognizer spends tokens the host's door never sees.

`blocks_vlm` on the `full` engine posts a page to the parser service, which
has every region read by PaddleOCR-VL itself. Those tokens are charged to the
page: as the parser reports them, otherwise as an estimate that says it is
one. Measuring changes nothing the step makes.
"""
from __future__ import annotations

import json
import struct
import urllib.request
import zlib
from unittest import mock

from mpa_plugin_sdk import tokens

from mpa_pdf_plugin import layout
from mpa_pdf_plugin import recognizer_tokens as rt


def _png(width: int, height: int) -> bytes:
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    chunk = b"IHDR" + header
    return (b"\x89PNG\r\n\x1a\n" + struct.pack(">I", len(header)) + chunk
            + struct.pack(">I", zlib.crc32(chunk)))


def _blocks():
    return [{"label": "text", "bbox": [0, 0, 560, 280], "content": "a" * 30,
             "order": 0},
            {"label": "image", "bbox": [0, 300, 560, 900], "content": "",
             "order": 1}]


def _parsed(answer: dict, model="paddleocr-vl") -> list[dict]:
    """`parse_page_full` against a parser answering `answer`, inside an item."""
    body = json.dumps(answer).encode()

    class _Res:
        def read(self): return body
        def __enter__(self): return self
        def __exit__(self, *a): return False

    with mock.patch.object(urllib.request, "urlopen", lambda *a, **k: _Res()), \
            tokens.counting() as tally:
        found = layout.parse_page_full(_png(1654, 2339), 200,
                                       url="http://parser", model=model)
    assert found          # the blocks are what they were
    return tally.lines()


def test_reported_usage_is_charged_as_it_is():
    [line] = _parsed({"blocks": _blocks(),
                      "usage": {"prompt_tokens": 900,
                                "completion_tokens": 33}})
    assert line == {"model": "paddleocr-vl", "service": "",
                    "prompt_tokens": 900, "completion_tokens": 33, "calls": 1}


def test_usage_per_block_is_summed():
    blocks = _blocks()
    blocks[0]["usage"] = {"prompt_tokens": 400, "completion_tokens": 10}
    blocks[1]["prompt_tokens"], blocks[1]["completion_tokens"] = 50, 2
    [line] = _parsed({"blocks": blocks})
    assert (line["prompt_tokens"], line["completion_tokens"],
            line["calls"]) == (450, 12, 2)
    assert "estimated" not in line


def test_without_usage_an_estimate_is_charged_and_says_so():
    [line] = _parsed({"blocks": _blocks()}, model="ocr-vl")
    # One region was read (the image region answered nothing): 560×280 px is
    # 20×10 tokens of 28 px, plus the prompt text; 30 characters answered.
    assert line == {"model": "ocr-vl", "service": "",
                    "prompt_tokens": 200 + rt.PROMPT_TEXT_TOKENS,
                    "completion_tokens": 10, "calls": 1, "estimated": True}


def test_a_page_nothing_was_read_on_costs_nothing():
    with tokens.counting() as tally:
        rt.charge({"blocks": []}, _png(10, 10), "m")
        rt.charge("not an answer", b"", "m")
    assert tally.lines() == []


def test_the_image_estimate_keeps_to_the_processors_bounds():
    # A tiny region is scaled up to at least MIN_PIXELS, a huge one down.
    assert rt.image_tokens(28, 28) * 28 * 28 >= rt.MIN_PIXELS
    assert rt.image_tokens(10_000, 10_000) * 28 * 28 <= rt.MAX_PIXELS
    assert rt.image_tokens(560, 280) == 200
    assert rt.answer_tokens("abcd") == 2


def test_a_region_without_a_box_is_estimated_at_the_page():
    data = {"blocks": [{"label": "text", "content": "x"}]}
    prompt, completion, calls = rt.estimate(data, (1680, 1680))
    assert (prompt, completion, calls) == (3600 + rt.PROMPT_TEXT_TOKENS, 1, 1)
