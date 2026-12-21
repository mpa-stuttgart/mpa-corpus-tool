"""What the three formats have in common: a zip of XML parts, and pictures.

Word, PowerPoint and Excel files are all Office Open XML — a zip archive whose
members are XML documents and the media they reference. The format modules
(`docx`, `pptx`, `xlsx`) each read their own grammar; what is here is the part
of the job that does not care which one it is in:

  * text, cleaned the same way for all three, so a keyword search treats a
    paragraph, a slide and a cell alike,
  * a table as Markdown, because a table read as a run of stray numbers is
    worse than a table read as rows — the same rule the PDF plugin follows
    for the tables it finds on a page,
  * a picture: whether it can be decoded at all, how big it is, and a PNG of
    it for a vision model or a browser,
  * a small cache of PARSED documents. Every part-level step and every
    drawing opens the whole file, and a 40-slide deck parsed once per slide is
    forty parses of the same bytes.
"""
from __future__ import annotations

import functools
import gc
import io
import os
import re
import threading
import time
import zipfile
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from mpa_plugin_sdk import HostUnreachable, glyphs
from PIL import Image, UnidentifiedImageError

#: Longest edge of a drawing when the caller does not say. Big enough for a
#: reader to zoom, small enough that a 40-megapixel photo pasted into a slide
#: does not travel as one.
DEFAULT_MAX_PX = 1600

#: The longest edge a caller may ask for. A request is a parameter in a URL,
#: and a URL is not a reason to rasterise a poster.
LIMIT_MAX_PX = 4000

#: Pillow's own guard against decompression bombs, kept but made explicit: a
#: picture past this is refused rather than decoded.
MAX_PIXELS = 120_000_000
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


class Unreadable(ValueError):
    """The bytes are not a document of the kind they claim to be."""


def in_fonts(text: str, low: str | None, high: str | None,
             symbol: str | None = None) -> str:
    """A run's text as its fonts print it (`mpa_plugin_sdk.glyphs`).

    Word and PowerPoint name a run's font per range: `low` for ASCII (Word's
    `w:ascii`, DrawingML's `a:latin`), `high` for the rest (`w:hAnsi`), and a
    private-use code U+F020–F0FF is a position in whichever of them — or in
    `symbol` (`a:sym`) — is a Symbol or Wingdings font. A run in an ordinary
    font comes back as it is."""
    pictographic = [f for f in (symbol, low, high) if glyphs.table_of(f)]
    if not pictographic:
        return text
    out = []
    for ch in text:
        code = ord(ch)
        font = (pictographic[0] if 0xF020 <= code <= 0xF0FF
                else low if code < 0x80 else high)
        out.append(glyphs.from_font(ch, font))
    return "".join(out)


def symbol_char(font: str | None, code: str | None) -> str:
    """Word's `w:sym` — a glyph inserted by number from a font
    (`w:font="Symbol" w:char="F073"`) — as the character it prints."""
    try:
        value = int(code or "", 16)
    except ValueError:
        return ""
    if glyphs.table_of(font):
        return glyphs.from_font(chr(value if value >= 0xF000 else 0xF000 + value),
                                font)
    # An ordinary font numbers its glyphs by Unicode, or by the same
    # private-use offset for its first 256.
    return chr(value - 0xF000 if 0xF000 <= value <= 0xF0FF else value)


def refusal(what: str, exc: Exception) -> Unreadable:
    """`Unreadable`, worded for the person reading a run's error list.

    The readers name the stream they were handed ("file '<_io.BytesIO object
    at 0x…>' is not a Word file"), which says nothing to anybody; what is left
    without it — usually the content type the file actually has — does."""
    why = re.sub(r"file '<[^>]*>' ", "", str(exc)).strip()
    return Unreadable(f"not {what} ({why})" if why else f"not {what}")


def clean(text: str) -> str:
    """One line of text, as the index should see it.

    Runs of spaces and tabs collapse, non-breaking and zero-width characters
    go, and the vertical tab PowerPoint uses for a soft line break becomes a
    newline. Kept deliberately small: what a document says is not this
    module's to rewrite."""
    text = (text.replace(" ", " ").replace("​", "")
            .replace("\v", "\n").replace("\r", "\n"))
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    return "\n".join(lines).strip()


def join_blocks(blocks: Iterable[str]) -> str:
    """Blocks of text, one blank line between them, empty ones dropped."""
    return "\n\n".join(b for b in (b.strip() for b in blocks) if b)


def _cell(value: str) -> str:
    """A table cell on one line, safe inside a Markdown pipe table."""
    return re.sub(r"\s+", " ", value or "").replace("|", "\\|").strip()


def markdown_table(rows: list[list[str]]) -> str:
    """Rows of cells as a Markdown pipe table, the first row as its head.

    Ragged rows are padded rather than refused — merged cells and a table
    with a caption row are ordinary in a report — and a table with no text in
    any cell is no table at all."""
    rows = [[_cell(c) for c in row] for row in rows]
    rows = [row for row in rows if any(row)]
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]
    lines = ["| " + " | ".join(rows[0]) + " |",
             "|" + "---|" * width]
    lines += ["| " + " | ".join(row) + " |" for row in rows[1:]]
    return "\n".join(lines)


def open_zip(data: bytes) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise Unreadable(f"not an Office Open XML file ({exc})") from exc


def member(data: bytes, name: str) -> bytes:
    """One member of the archive by its part name (`ppt/media/image3.png`).

    The part name comes out of a locator, which a plugin wrote and the host
    stored — so it is checked against the archive's own listing rather than
    trusted as a path."""
    name = name.lstrip("/")
    with open_zip(data) as archive:
        if name not in archive.namelist():
            raise LookupError(f"no part {name!r} in this file")
        return archive.read(name)


# --- pictures -----------------------------------------------------------------

@dataclass(frozen=True)
class PictureFacts:
    width: int
    height: int
    format: str


def picture_facts(blob: bytes) -> PictureFacts | None:
    """Size and format of an embedded picture, or None if it cannot be drawn.

    None is the ordinary answer for a vector format — EMF and WMF from Office
    itself, SVG from newer versions — which Pillow does not rasterise here. A
    picture nobody can draw is not offered as a figure: it would be a vision
    step failing one item at a time over a format, which reads as a broken
    file rather than an unsupported one."""
    try:
        with Image.open(io.BytesIO(blob)) as image:
            width, height = image.size
            kind = (image.format or "").lower()
            if kind in ("wmf", "emf"):
                return None
            # Decoding the header is not decoding the picture; a truncated
            # JPEG has a perfectly good header.
            image.load()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError,
            Image.DecompressionBombError):
        return None
    return PictureFacts(width=width, height=height, format=kind)


def render_png(blob: bytes, max_px: int = DEFAULT_MAX_PX) -> bytes:
    """An embedded picture as an opaque RGB PNG, longest edge at most `max_px`.

    Opaque because a transparent background reaches a vision model as black,
    and RGB because a CMYK JPEG out of a print workflow is the other common
    way of showing a model something nobody else sees."""
    max_px = max(16, min(LIMIT_MAX_PX, int(max_px or DEFAULT_MAX_PX)))
    try:
        image = Image.open(io.BytesIO(blob))
        image.load()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError,
            Image.DecompressionBombError) as exc:
        raise Unreadable(f"picture not decodable ({exc})") from exc
    if image.mode in ("RGBA", "LA", "P", "PA"):
        image = image.convert("RGBA")
        backdrop = Image.new("RGB", image.size, (255, 255, 255))
        backdrop.paste(image, mask=image.getchannel("A"))
        image = backdrop
    elif image.mode != "RGB":
        image = image.convert("RGB")
    image.thumbnail((max_px, max_px))
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=False)
    return out.getvalue()


# --- letting go of a parsed file ----------------------------------------------

def lets_go(parse: Callable[..., Any]) -> Callable[..., Any]:
    """`parse`, followed by a full collection of cyclic garbage.

    python-docx, python-pptx and openpyxl build a package whose parts point
    back at it, so a document dropped after parsing is a reference CYCLE —
    and it still holds every part of the file: a deck's pictures, a
    workbook's sheets. CPython frees a cycle only when its cyclic collector
    runs, and that is triggered by how many objects were made, not by how
    many bytes they hold: a few hundred objects holding a gigabyte wait for a
    full collection that may not come for an hour.

    Measured 2026-12-17: eight threads parsing a 250 MB deck, round after
    round, RSS 3.2 → 7.0 → 7.5 GiB with nothing alive between rounds; one
    `gc.collect()` at the end found 13,800 objects and RSS fell to 0.7 GiB.
    With a collection after every parse it stayed at 0.3 GiB. The installed
    plugin climbed to 22 GiB this way over an hour of decks reaching 1.6 GB,
    and was OOM-killed. `malloc_trim` did not help: the memory was not free,
    it was garbage nobody had collected.

    A full collection costs milliseconds against a parse of seconds, and it
    is the only thing that reaches what the parse left behind."""
    @functools.wraps(parse)
    def parsing(*args, **kwargs):
        try:
            return parse(*args, **kwargs)
        finally:
            gc.collect()
    return parsing


# --- the parse budget ---------------------------------------------------------

#: How many bytes of source this process parses at once, in MiB
#: (`MPA_OFFICE_PARSE_MB`). A parse holds the whole package as objects —
#: several times the file's size — until it ends and `lets_go` collects it;
#: what it RETURNS is text and part names. So the live parses are what a pod
#: holds, and how many run was decided by how many slices the Service happened
#: to route here: one pod at 26.9 GiB and OOM-killed beside siblings at 1 and
#: 4.5 GiB (2026-12-18), with up to eight parses per kind under way.
#:
#: Weighted by the file's size rather than a count of seats: a workbook of
#: 94 kB (the median) is not held up behind a deck of 1.6 GB, and four decks
#: of 1.6 GB do not run side by side because four is the number. A file
#: larger than the whole budget waits until nothing else is parsing and then
#: parses alone — refused it would be a file this plugin never reads.
PARSE_BUDGET = max(1, int(os.environ.get("MPA_OFFICE_PARSE_MB") or 512)) * 1024 * 1024

#: How often a parse waiting for the budget says so, in seconds: the host's
#: deadline is for silence, and a thread waiting here computes nothing.
_PARSE_WAIT_NOTE_S = 15

_budget = threading.Condition()
_parsing = 0                    # bytes under way


@contextmanager
def parse_budget(nbytes: int, step: Any = None) -> Iterator[None]:
    """Hold `nbytes` of the parse budget for the duration (see
    `PARSE_BUDGET`). `step`, when given, hears about a wait while it lasts."""
    global _parsing
    want = min(max(1, nbytes), PARSE_BUDGET)
    began = noted = time.monotonic()
    with _budget:
        while _parsing + want > PARSE_BUDGET:
            _budget.wait(_PARSE_WAIT_NOTE_S)
            if getattr(step, "gone", False):
                # The host gave the slice up: parsing for nobody would hold
                # the budget from the next slice that does want the answer.
                raise HostUnreachable("the host gave this slice up while it "
                                      "waited for the parse budget")
            now = time.monotonic()
            if step is not None and now - noted >= _PARSE_WAIT_NOTE_S:
                noted = now
                step.progress("waiting for the parse budget",
                              waited_s=int(now - began), bytes=nbytes)
        _parsing += want
    try:
        yield
    finally:
        with _budget:
            _parsing -= want
            _budget.notify_all()


def parsing_now() -> int:
    """Bytes of source under parse in this process — for a test and a probe."""
    with _budget:
        return _parsing


# --- the cache of parsed documents --------------------------------------------

#: Parsed documents kept per process. What is kept is what a parse RETURNS —
#: text and the names of picture parts, never the package — so an entry is the
#: size of the file's text, and four is no memory question. It is what keeps a
#: figure step from parsing a 300-slide deck once per slide; bounding it by the
#: SOURCE size would evict exactly those decks. The bytes a parse holds while
#: it runs are bounded by `parse_budget`.
_PARSED_MAX = 4
_parsed: "OrderedDict[tuple[str, str], Any]" = OrderedDict()
_parsed_lock = threading.Lock()


def parsed(key: str, kind: str, data: Callable[[], bytes],
           parse: Callable[[bytes], Any], step: Any = None) -> Any:
    """`parse(data())`, remembered under `(key, kind)`, inside the parse
    budget.

    `key` is the item's `content_url`, which carries the file AND its
    generation — so a hit is the same bytes, and replaced bytes miss by
    construction rather than by an expiry somebody has to get right. Without a
    key nothing is remembered."""
    if not key:
        raw = data()
        with parse_budget(len(raw), step):
            return parse(raw)
    with _parsed_lock:
        hit = _parsed.get((key, kind))
        if hit is not None:
            _parsed.move_to_end((key, kind))
            return hit
    raw = data()
    with parse_budget(len(raw), step):
        made = parse(raw)
    with _parsed_lock:
        _parsed[(key, kind)] = made
        while len(_parsed) > _PARSED_MAX:
            _parsed.popitem(last=False)
    return made
