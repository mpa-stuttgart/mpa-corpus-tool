"""What the parser's recognizer spent on a page, charged to the page.

`blocks_vlm` on the `full` engine posts a page to the parser service
(`layout.parse_page_full`), and the parser has every layout region read by the
PaddleOCR-VL recognizer itself — a model the host's door never sees. Its
tokens are charged to the item here (`mpa_plugin_sdk.charge_tokens`), so a
group's usage view counts them for the group whose page it was:

  * **as reported** when the parser's answer carries counts — `usage` (or bare
    `prompt_tokens`/`completion_tokens`) at the top level, or the same per
    block; the parser is not in this repository, so every one of these shapes
    is read and none is required;
  * **as an estimate**, marked `estimated`, when it carries none (`estimate`):
    the image tokens of every region read, and the characters it answered.

Measuring changes nothing the step makes: no parameter, no output, no key.
"""
from __future__ import annotations

import math
import struct

from mpa_plugin_sdk import charge_tokens

#: PaddleOCR-VL's image processor (`preprocessor_config.json` of
#: PaddlePaddle/PaddleOCR-VL, read 2026-12-16): patch 14 px, 2×2 patches
#: merged into one token, and the image resized to between these many pixels.
PATCH_PX = 14 * 2
MIN_PIXELS = 147_384
MAX_PIXELS = 2_822_400
#: The chat template and the task prompt ("OCR:", "Table Recognition:")
#: around each region's image: an assumption, small beside the image.
PROMPT_TEXT_TOKENS = 12
#: Characters per answered token: an assumption for the mixed German and
#: English text, numbers and table markup the recognizer writes.
CHARS_PER_TOKEN = 3


def image_tokens(width: float, height: float) -> int:
    """The visual tokens PaddleOCR-VL makes of a `width`×`height` px image.

    Assumes the Qwen2-VL rule its processor follows (`smart_resize`): each
    side rounded to a multiple of 28 px, the area scaled into
    [`MIN_PIXELS`, `MAX_PIXELS`] keeping the aspect, then one token per
    28×28 px. The processor's own code was not read — the config names the
    numbers, not the rule — so the count is an estimate."""
    w, h = max(1.0, float(width)), max(1.0, float(height))
    w_bar = max(PATCH_PX, round(w / PATCH_PX) * PATCH_PX)
    h_bar = max(PATCH_PX, round(h / PATCH_PX) * PATCH_PX)
    if w_bar * h_bar > MAX_PIXELS:
        beta = math.sqrt(w * h / MAX_PIXELS)
        w_bar = max(PATCH_PX, math.floor(w / beta / PATCH_PX) * PATCH_PX)
        h_bar = max(PATCH_PX, math.floor(h / beta / PATCH_PX) * PATCH_PX)
    elif w_bar * h_bar < MIN_PIXELS:
        beta = math.sqrt(MIN_PIXELS / (w * h))
        w_bar = math.ceil(w * beta / PATCH_PX) * PATCH_PX
        h_bar = math.ceil(h * beta / PATCH_PX) * PATCH_PX
    return (w_bar // PATCH_PX) * (h_bar // PATCH_PX)


def answer_tokens(text: str) -> int:
    """The tokens an answer of `text` took to write: one per
    `CHARS_PER_TOKEN` characters, rounded up (an assumption)."""
    return math.ceil(len(text or "") / CHARS_PER_TOKEN)


def png_size(png: bytes) -> tuple[int, int] | None:
    """Width and height off a PNG's header, or None for anything else."""
    if len(png or b"") < 24 or png[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", png[16:24])


def _counts(where) -> tuple[int, int] | None:
    """(prompt, completion) a mapping reports, in either naming."""
    if not isinstance(where, dict):
        return None
    usage = where.get("usage") if isinstance(where.get("usage"), dict) \
        else where
    prompt = usage.get("prompt_tokens", usage.get("input_tokens"))
    completion = usage.get("completion_tokens", usage.get("output_tokens"))
    if not any(isinstance(v, (int, float)) and not isinstance(v, bool)
               for v in (prompt, completion)):
        return None
    return _whole(prompt), _whole(completion)


def _whole(value) -> int:
    ok = isinstance(value, (int, float)) and not isinstance(value, bool)
    return max(0, int(value)) if ok else 0


def _blocks(data: dict) -> list[dict]:
    return [b for b in (data.get("blocks") or []) if isinstance(b, dict)]


def reported(data: dict) -> tuple[int, int, int] | None:
    """(prompt, completion, calls) the parser's answer reports, or None."""
    top = _counts(data)
    if top is not None:
        usage = data.get("usage") if isinstance(data.get("usage"), dict) \
            else data
        calls = _whole(usage.get("calls") or usage.get("requests")) \
            or len(read_blocks(data)) or 1
        return (*top, calls)
    per_block = [c for c in (_counts(b) for b in _blocks(data))
                 if c is not None]
    if not per_block:
        return None
    return (sum(p for p, _ in per_block), sum(c for _, c in per_block),
            len(per_block))


def read_blocks(data: dict) -> list[dict]:
    """The regions the recognizer read: those it answered something for."""
    return [b for b in _blocks(data) if str(b.get("content") or "").strip()]


def estimate(data: dict, page: tuple[int, int] | None
             ) -> tuple[int, int, int]:
    """(prompt, completion, calls) of the recognizer, estimated: one call per
    region read, its image tokens (`image_tokens` of its box, in the pixels of
    the page that was sent; the whole page where it has no usable box) and
    `PROMPT_TEXT_TOKENS`, and `answer_tokens` of what it answered."""
    prompt = completion = 0
    regions = read_blocks(data)
    for block in regions:
        try:
            x0, y0, x1, y1 = (float(v) for v in block["bbox"][:4])
            size = (x1 - x0, y1 - y0)
        except (KeyError, TypeError, ValueError):
            size = page or (1, 1)
        prompt += image_tokens(*size) + PROMPT_TEXT_TOKENS
        completion += answer_tokens(str(block.get("content") or ""))
    return prompt, completion, len(regions)


def charge(data, png: bytes, model: str) -> None:
    """Charge the recognizer's tokens for this page to the item being worked
    on: as reported, else estimated and marked so. Never raises."""
    try:
        if not isinstance(data, dict):
            return
        found = reported(data)
        if found is not None:
            charge_tokens(model, "", found[0], found[1], calls=found[2])
            return
        prompt, completion, calls = estimate(data, png_size(png))
        if calls:
            charge_tokens(model, "", prompt, completion, calls=calls,
                          estimated=True)
    except Exception:                                         # noqa: BLE001
        return
