"""Where a text file divides, and the address of every part.

Kept apart from the plugin declaration for the reason the other plugins keep
their readers apart: this file knows about bytes, encodings and lines and
nothing about the contract, `__init__.py` knows about the contract and nothing
about lines.

**The address is the line range, and the byte range beside it.** A person
checks a citation into a text file by opening it in an editor and going to a
line, so a section names its first and last line (1-based, counted the way an
editor counts: `\\r\\n`, `\\r` and `\\n` each end one). The viewer needs the
bytes: a file of several hundred megabytes is not loaded to show one passage,
it is asked for the range `[start, end)` the section occupies. Both are
computed here, in one pass, from the same line breaks — so the two cannot
disagree.

**The text of a section is exactly its lines.** Nothing is repeated (a
continued chapter does not repeat its heading in the text; the heading is the
part's label), nothing is dropped between its first and last line, and the line
breaks are written as `\\n`. What a reader finds at "lines 120–158" is what was
indexed.

**Encodings.** A byte order mark decides (UTF-8, UTF-16 LE, UTF-16 BE); without
one, a file that is valid UTF-8 throughout is UTF-8, and anything else is
Windows-1252 — the encoding a text file written on a German Windows desktop
has. The five bytes Windows-1252 leaves undefined are read as the C1 controls
of the same number, which is what a browser's decoder does with them, so the
viewer and this reader agree on every byte. A NUL byte is not text, except
where it is half of a UTF-16 code unit: a file without a byte order mark whose
first `SNIFF_BYTES` hold NULs on one side of the code units only, as UTF-16
text of the Latin scripts does, and that decodes as UTF-16 throughout, is
UTF-16 (`utf16_without_bom`; 3,296 files of the house installation had been
refused on 2026-12-20). Any other NUL is a binary file under a text extension,
and it is refused rather than indexed as noise.

**Memory.** The bytes are held once (the SDK hands them over whole), lines are
found by a compiled pattern over them and decoded one at a time, and only the
lines of the section being built are kept as text. A paragraph that never ends
— a log file has no blank lines — is cut into sections as it streams past
rather than collected first.
"""
from __future__ import annotations

import codecs
import re
from dataclasses import dataclass
from typing import Callable, Iterator

#: The deepest Markdown heading that starts a section of its own — `##`, as
#: the office plugin divides a Word document at its second heading level.
SPLIT_LEVEL = 2
#: Where a section that runs on is cut, in characters: at a paragraph where
#: there is one, else at a line, else inside the line.
MAX_CHARS = 3000
#: The smallest `max_chars` taken seriously. Below it a section is a sentence
#: fragment, and a parameter typed by mistake would cut a file into thousands.
MIN_MAX_CHARS = 200
#: How much of the file is validated per decode call — the encoding check
#: never holds a decoded copy of the whole file.
VALIDATE_CHUNK = 1 << 20
#: How much of the head of a file without a byte order mark is looked at to
#: tell UTF-16 by its NULs (`utf16_without_bom`). The viewer looks at the same
#: bytes (`js/plaintext-plugin-ui/src/text.ts`, `utf16Of`), so both read the
#: file in the same encoding.
SNIFF_BYTES = 4096
#: How often a long division says where it is, in bytes.
PROGRESS_BYTES = 16 << 20

UTF8 = "utf-8"
UTF16LE = "utf-16-le"
UTF16BE = "utf-16-be"
CP1252 = "cp1252"


class Undecodable(ValueError):
    """The bytes are not text in any encoding this reader accepts."""


def _c1_controls(exc: UnicodeError):
    """Windows-1252's five undefined bytes, read as the C1 controls of the
    same number — the WHATWG decoder's reading, and so the viewer's."""
    if not isinstance(exc, UnicodeDecodeError):
        raise exc
    return "".join(chr(b) for b in exc.object[exc.start:exc.end]), exc.end


_C1 = "mpa_plaintext.c1"
codecs.register_error(_C1, _c1_controls)


@dataclass(frozen=True)
class Encoding:
    """How a file's bytes are read: the codec, the byte order mark in front
    of the text, and the width of a code unit (a line break in UTF-16 is two
    bytes, and only one at an even offset is a line break)."""
    name: str
    offset: int = 0
    unit: int = 1

    @property
    def errors(self) -> str:
        return _C1 if self.name == CP1252 else "strict"

    def decode(self, raw) -> str:
        return bytes(raw).decode(self.name, self.errors)

    def length(self, text: str) -> int:
        """The bytes `text` occupies in the file."""
        if self.name == CP1252:
            return len(text)
        return len(text.encode(self.name))


_BOMS = ((codecs.BOM_UTF8, UTF8, 1),
         (codecs.BOM_UTF16_LE, UTF16LE, 2),
         (codecs.BOM_UTF16_BE, UTF16BE, 2))


def _validate(data: bytes, encoding: Encoding) -> None:
    """Decode the whole file strictly, a chunk at a time, keeping nothing."""
    decoder = codecs.getincrementaldecoder(encoding.name)("strict")
    view = memoryview(data)
    for at in range(encoding.offset, len(data), VALIDATE_CHUNK):
        if "\x00" in decoder.decode(view[at:at + VALIDATE_CHUNK]):
            raise Undecodable("holds NUL characters — not a text file")
    decoder.decode(b"", final=True)


def detect(data: bytes) -> Encoding:
    """The encoding of a text file — see the module docstring for the rule.

    Raises `Undecodable` for bytes that are no text: a BOM followed by
    invalid sequences, or a NUL byte."""
    for bom, name, unit in _BOMS:
        if data.startswith(bom):
            found = Encoding(name, len(bom), unit)
            try:
                _validate(data, found)
            except UnicodeDecodeError as exc:
                raise Undecodable(
                    f"starts with a {name} byte order mark but is not"
                    f" {name} at byte {exc.start + found.offset}") from None
            return found
    if b"\x00" in data:
        sniffed = utf16_without_bom(data)
        if sniffed is not None:
            found = Encoding(sniffed, 0, 2)
            try:
                _validate(data, found)
                return found
            except (UnicodeDecodeError, Undecodable):
                pass
        raise Undecodable("holds NUL bytes — a binary file, or UTF-16"
                          " without a byte order mark that does not decode")
    try:
        _validate(data, Encoding(UTF8))
    except UnicodeDecodeError:
        return Encoding(CP1252)
    return Encoding(UTF8)


def utf16_without_bom(data: bytes) -> str | None:
    """`utf-16-le` or `utf-16-be` when the head of `data` looks like UTF-16
    without a byte order mark, else None.

    Text of the Latin scripts in UTF-16 has a zero high byte in nearly every
    code unit and never a zero code unit, so its NULs fall on one side: the
    odd bytes for little-endian, the even ones for big-endian. Asked of the
    first `SNIFF_BYTES` (an even count): at least half of the code units carry
    a NUL on one side and at most a tenth as many on the other. Only a guess
    about the encoding — `detect` still decodes the whole file strictly."""
    head = data[:min(len(data), SNIFF_BYTES) & ~1]
    units = len(head) // 2
    if not units:
        return None
    even = head[0::2].count(0)
    odd = head[1::2].count(0)
    for zeros, other, name in ((odd, even, UTF16LE), (even, odd, UTF16BE)):
        if 2 * zeros >= units and 10 * other <= zeros:
            return name
    return None


# --- lines --------------------------------------------------------------------

_BREAKS = {
    1: re.compile(rb"\r\n|\r|\n"),
    UTF16LE: re.compile(rb"\r\x00\n\x00|\r\x00|\n\x00"),
    UTF16BE: re.compile(rb"\x00\r\x00\n|\x00\r|\x00\n"),
}


def lines(data: bytes, encoding: Encoding) -> Iterator[tuple[int, int, int]]:
    """`(start, end, after)` of every line: its content is `data[start:end]`,
    the next one starts at `after`. A file that ends with a line break has no
    empty line after it, as in every editor."""
    size = len(data)
    pos = encoding.offset
    if encoding.unit == 1:
        for match in _BREAKS[1].finditer(data, pos):
            yield pos, match.start(), match.end()
            pos = match.end()
    else:
        search = _BREAKS[encoding.name].search
        at = pos
        while True:
            match = search(data, at)
            if match is None:
                break
            if (match.start() - encoding.offset) % 2:
                # Half of one character and half of the next: not a break.
                at = match.start() + 1
                continue
            yield pos, match.start(), match.end()
            pos = at = match.end()
    if pos < size:
        yield pos, size, size


@dataclass(frozen=True)
class Line:
    """One line, or one piece of a line too long for a section."""
    number: int
    start: int
    end: int
    text: str


# --- Markdown, as far as dividing needs it -------------------------------------

_ATX = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
_UNDERLINE = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
#: The first line of a paragraph that cannot be a setext heading's text: a
#: list item, a quote, a table row, an HTML block.
_NOT_A_TITLE = re.compile(r"^ {0,3}(?:[-*+][ \t]|\d{1,9}[.)][ \t]|>|<|\|)")

BLANK, BODY, OPEN, CLOSE, HEADING, UNDERLINE = range(6)

#: How far front matter may run before a `---` in the first line is taken for
#: a thematic break after all: a YAML header is a few lines, and one that never
#: closes would otherwise hide every heading of the file.
FRONT_MATTER_LINES = 200


def _markdown_roles(stream: Iterator[Line]) -> Iterator[tuple[Line, int, int, str]]:
    """`(line, role, level, title)` per line of a Markdown file.

    Only what decides where a section may start: ATX headings, setext
    underlines, fenced code (inside which a `#` is code, and which is a block
    of its own: `OPEN` and `CLOSE` end the paragraph around it) and front
    matter (inside which a `---` closes the block rather than underlining
    it)."""
    fence = ""
    front = False
    for line in stream:
        text = line.text
        if line.number == 1 and text.rstrip() == "---":
            front = True
            yield line, BODY, 0, ""
            continue
        if front and line.number <= FRONT_MATTER_LINES:
            if text.rstrip() in ("---", "..."):
                front = False
                yield line, CLOSE, 0, ""
            else:
                yield line, BODY, 0, ""
            continue
        front = False
        if fence:
            closing = _FENCE.match(text)
            if (closing and closing.group(1)[0] == fence[0]
                    and len(closing.group(1)) >= len(fence)
                    and not closing.group(2).strip()):
                fence = ""
                yield line, CLOSE, 0, ""
                continue
            yield line, BODY, 0, ""
            continue
        if not text.strip():
            yield line, BLANK, 0, ""
            continue
        opening = _FENCE.match(text)
        if opening and not (opening.group(1)[0] == "`" and "`" in opening.group(2)):
            fence = opening.group(1)
            yield line, OPEN, 0, ""
            continue
        heading = _ATX.match(text)
        if heading:
            yield line, HEADING, len(heading.group(1)), (heading.group(2) or "").strip()
            continue
        underline = _UNDERLINE.match(text)
        if underline:
            yield line, UNDERLINE, 1 if underline.group(1)[0] == "=" else 2, ""
            continue
        yield line, BODY, 0, ""


def _plain_roles(stream: Iterator[Line]) -> Iterator[tuple[Line, int, int, str]]:
    """Plain text knows paragraphs and nothing else."""
    for line in stream:
        yield line, (BODY if line.text.strip() else BLANK), 0, ""


# --- sections -----------------------------------------------------------------

@dataclass
class Section:
    number: int
    first_line: int
    last_line: int
    #: Byte range `[start, end)` in the file, without the closing line break.
    start: int
    end: int
    #: The heading the section is under ("" before the first one, and in a
    #: plain text file), and its level (0 for none).
    heading: str
    level: int
    text: str

    @property
    def chars(self) -> int:
        return len(self.text)


@dataclass
class Divided:
    encoding: Encoding
    sections: list[Section]
    lines: int


class _Builder:
    """Lines in, sections out — see `divide`."""

    def __init__(self, encoding: Encoding, split_level: int, max_chars: int):
        self.encoding = encoding
        self.split_level = split_level
        self.max_chars = max_chars
        self.made: list[Section] = []
        self.current: list[Line] = []
        self.size = 0
        self.has_body = False
        self.heading, self.level = "", 0
        #: Blank lines since the last line placed: inside a section if more
        #: follows in it, in none otherwise.
        self.gap: list[Line] = []
        #: The paragraph being read, held until it ends or outgrows a section.
        self.block: list[Line] = []
        self.block_size = 0
        self.block_title = True
        self.spilled = False

    # -- placing -------------------------------------------------------------

    def close(self) -> None:
        if self.current:
            parts: list[str] = []
            previous = None
            for line in self.current:
                if previous is not None:
                    # Two pieces of one long line meet without a break.
                    parts.append("" if previous.number == line.number else "\n")
                parts.append(line.text)
                previous = line
            first, last = self.current[0], self.current[-1]
            self.made.append(Section(
                number=len(self.made) + 1, first_line=first.number,
                last_line=last.number, start=first.start, end=last.end,
                heading=self.heading, level=self.level, text="".join(parts)))
        self.current, self.size, self.has_body = [], 0, False

    def _gap_size(self) -> int:
        return sum(len(g.text) + 1 for g in self.gap) if self.current else 0

    def _append(self, lines: list[Line], size: int) -> None:
        if self.current:
            self.current.extend(self.gap)
            self.size += self._gap_size()
        self.gap = []
        self.current.extend(lines)
        self.size += size

    def _place_line(self, line: Line) -> None:
        """One line of a paragraph too long to keep whole."""
        if len(line.text) + 1 > self.max_chars:
            for piece in self._pieces(line):
                self._place_line(piece)
            return
        size = len(line.text) + 1
        if self.has_body and self.size + self._gap_size() + size > self.max_chars:
            self.close()
        self._append([line], size)
        self.has_body = True

    def _pieces(self, line: Line) -> Iterator[Line]:
        """A line longer than a section, cut at a space in the second half of
        each piece where there is one, else at the limit."""
        text, start = line.text, line.start
        limit = self.max_chars - 1
        while len(text) > limit:
            cut = text.rfind(" ", limit // 2, limit)
            cut = cut + 1 if cut > 0 else limit
            piece = text[:cut]
            length = self.encoding.length(piece)
            yield Line(line.number, start, start + length, piece)
            text, start = text[cut:], start + length
        if text:
            yield Line(line.number, start, line.end, text)

    # -- paragraphs ----------------------------------------------------------

    def body(self, line: Line, plain: bool = True) -> None:
        if self.spilled:
            self._place_line(line)
            return
        if not self.block:
            self.block_title = plain and not _NOT_A_TITLE.match(line.text)
        elif not plain:
            self.block_title = False
        self.block.append(line)
        self.block_size += len(line.text) + 1
        if self.block_size > self.max_chars:
            # A paragraph longer than a section: what came before stays
            # whole, and this one is cut at its lines as it streams past.
            if self.has_body:
                self.close()
            held, self.block, self.block_size = self.block, [], 0
            self.spilled = True
            for each in held:
                self._place_line(each)

    def end_block(self) -> None:
        if self.spilled:
            self.spilled = False
            return
        if not self.block:
            return
        if self.has_body and (self.size + self._gap_size() + self.block_size
                              > self.max_chars):
            self.close()
        self._append(self.block, self.block_size)
        self.has_body = True
        self.block, self.block_size = [], 0

    def blank(self, line: Line) -> None:
        self.end_block()
        self.gap.append(line)

    # -- headings ------------------------------------------------------------

    def heading_block(self, lines: list[Line], level: int, title: str) -> None:
        size = sum(len(each.text) + 1 for each in lines)
        if level <= self.split_level:
            if self.has_body:
                self.close()
            if not self.current:
                # "1 Einleitung" followed at once by "1.1 Anlass" is one
                # section under the first heading, not an empty one.
                self.heading, self.level = title, level
            self._append(lines, size)
            return
        # A deeper heading belongs to the section it stands in, and says
        # nothing about whether that section has a body yet.
        if self.has_body and self.size + self._gap_size() + size > self.max_chars:
            self.close()
        self._append(lines, size)

    def atx(self, line: Line, level: int, title: str) -> None:
        self.end_block()
        self.heading_block([line], level, title)

    def underline(self, line: Line, level: int) -> bool:
        """A setext underline, when what stands above it can be a title;
        False when it is an ordinary line after all."""
        if not self.block or self.spilled or not self.block_title:
            return False
        held, self.block, self.block_size = self.block, [], 0
        title = " ".join(each.text.strip() for each in held)
        self.heading_block([*held, line], level, title)
        return True

    def finish(self) -> list[Section]:
        self.end_block()
        self.close()
        return self.made


def divide(data: bytes, markdown: bool, split_level: int = SPLIT_LEVEL,
           max_chars: int = MAX_CHARS,
           progress: Callable[[int, int], None] | None = None) -> Divided:
    """A text file divided into sections.

    Markdown at its headings down to `split_level`; plain text at its
    paragraphs (runs of lines between blank lines), collected up to
    `max_chars`. A section past `max_chars` is cut at a paragraph, a paragraph
    longer than one at a line, a line longer than one inside it.

    `progress(done, total)` is called every `PROGRESS_BYTES` with the byte
    position, for a file that takes long enough for anyone to wonder."""
    encoding = detect(data)
    split_level = max(1, int(split_level or SPLIT_LEVEL))
    max_chars = max(MIN_MAX_CHARS, int(max_chars or MAX_CHARS))
    builder = _Builder(encoding, split_level, max_chars)
    counted = 0
    size = len(data)
    reported = 0

    def stream() -> Iterator[Line]:
        nonlocal counted, reported
        for start, end, _after in lines(data, encoding):
            counted += 1
            if progress is not None and start - reported >= PROGRESS_BYTES:
                reported = start
                progress(start, size)
            yield Line(counted, start, end, encoding.decode(data[start:end]))

    roles = _markdown_roles if markdown else _plain_roles
    for line, role, level, title in roles(stream()):
        if role == BLANK:
            builder.blank(line)
        elif role == HEADING:
            builder.atx(line, level, title)
        elif role == UNDERLINE:
            if not builder.underline(line, level):
                builder.body(line, plain=False)
        elif role == OPEN:
            # A fence interrupts a paragraph and is a block of its own.
            builder.end_block()
            builder.body(line, plain=False)
        elif role == CLOSE:
            builder.body(line, plain=False)
            builder.end_block()
        else:
            builder.body(line)
    return Divided(encoding=encoding, sections=builder.finish(), lines=counted)
