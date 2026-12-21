"""An Office 97–2003 file, read as the OOXML package it converts to.

python-docx, python-pptx and openpyxl read OOXML and nothing older, and the
one program that reads a `.doc`, a `.ppt` or an `.xls` faithfully is
LibreOffice — which this plugin does not run. It asks the `convert` helper
(`mpa_office_convert`), a service the deployment gives no network, and reads
what comes back as any other Word document, presentation or workbook.

The conversion is made once per file and generation. The rendition named
after the target format (`docx`, `pptx`, `xlsx`) is where it is kept: the
dividing step records it (`Step.derived`), and every later step, every drawn
figure and the viewer read that copy instead of converting again. A section,
a slide and a figure of an old file are therefore addressed exactly like those
of the new one — by position and by the media part inside the converted
package — and stay valid as long as the file does not change.

The viewer reads most of these files without any of this: the browser library
has a reader of its own for each of the three. What that reader refuses,
before a run has converted the file, the reader has converted on request
(`presentation.renditions`); that conversion is not recorded, and stays in
this process for the dividing step to find (2026-10-24, `.ppt` and `.xls`
since 2026-10-28).
"""
from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass

from mpa_plugin_sdk import compound
from mpa_plugin_sdk.helpers import call, helper_url

from mpa_office_plugin import ooxml

#: The helper.
HELPER = "convert"

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

#: The signature of an OLE compound file — every Office 97–2003 file, and a
#: few other things (`Binary.holds` says which).
CFB_MAGIC = compound.MAGIC

#: The streams of an Office file saved with a password: the package itself is
#: encrypted inside a compound file.
_ENCRYPTED = "encryptedpackage"


@dataclass(frozen=True)
class Binary:
    """One of the three binary formats, and what it becomes."""

    #: What a person calls it, in an error.
    what: str
    #: The helper's operation that converts it.
    op: str
    #: The rendition its conversion is kept as — the target format's name.
    rendition: str
    #: The target format's media type.
    media_type: str
    #: The streams in the root storage one of these has, lower-cased
    #: (`compound.streams`).
    streams: tuple[str, ...]

    def holds(self, data: bytes) -> bool:
        """Whether these bytes are a compound file of this format — read from
        its directory, so an embedded workbook inside a Word file does not
        make the Word file a workbook."""
        return not compound.streams(data).isdisjoint(self.streams)

    def not_it(self, data: bytes) -> ooxml.Unreadable | None:
        """Why bytes this format does not hold are no Office file at all, or
        None when they may still be one for the OOXML reader (a zip — a
        `.doc` that is really a `.docx` under the old name).

        Without this the reader would say "not a zip file", which is true and
        sends a person to the wrong remedy: the file is damaged, encrypted,
        or of another format, and what makes it readable is opening it in
        Office and saving it again."""
        if compound.is_compound(data):
            found = compound.streams(data)
            if _ENCRYPTED in found:
                return ooxml.Unreadable(
                    "an Office file saved with a password; save it without"
                    " one to have it read")
            return ooxml.Unreadable(
                f"an OLE2 compound file, but not {self.what}"
                + (" (its directory cannot be read)" if not found else "")
                + "; open it in Office and save it again")
        if zipfile.is_zipfile(io.BytesIO(data)):
            return None
        return ooxml.Unreadable(
            f"neither an Office Open XML package nor {self.what} (no OLE2"
            " compound file): damaged, or another format under an Office"
            " name; open it in Office and save it again")


WORD = Binary("a Word 97–2003 file", "doc-to-docx", "docx", DOCX,
              ("worddocument",))
POWERPOINT = Binary("a PowerPoint 97–2003 file", "ppt-to-pptx", "pptx", PPTX,
                    ("powerpoint document",))
#: `Workbook` is Excel 97 on (BIFF8), `Book` Excel 5 and 95 (BIFF5).
EXCEL = Binary("an Excel 97–2003 file", "xls-to-xlsx", "xlsx", XLSX,
               ("workbook", "book"))


class NoConverter(LookupError):
    """This deployment runs no converter, so an old file cannot be read here
    at all. The item's error, not the slice's: holding the step would hold
    every new file sharing a slice with it, for a helper that is not coming."""


def configured() -> bool:
    return bool(helper_url(HELPER))


def convert(binary: Binary, data: bytes) -> bytes:
    """The OOXML package of an old file, from the helper.

    `HelperRefused` (the file is damaged, encrypted, not of this format) is
    the item's; `HelperUnavailable` (the helper is restarting) is the
    slice's."""
    if not configured():
        raise NoConverter(
            f"{binary.what} needs the converter, and this deployment runs"
            " none (MPA_HELPER_CONVERT)")
    return call(HELPER, binary.op, data)


def package(step, item, binary: Binary):
    """This item's file as OOXML: the file itself, or — for an old file of
    `binary`'s format — its converted copy. Returns `(bytes, rendition)`, the
    rendition being what a recording step hands back in its `Result`.
    Raises `ooxml.Unreadable` for bytes that are no Office file
    (`Binary.not_it`)."""
    data = step.fetch(item)
    if not binary.holds(data):
        refusal = binary.not_it(data)
        if refusal is not None:
            raise refusal
        return data, None
    got = step.derived(item, binary.rendition,
                       lambda raw: convert(binary, raw),
                       media_type=binary.media_type)
    return got.data, got.rendition
