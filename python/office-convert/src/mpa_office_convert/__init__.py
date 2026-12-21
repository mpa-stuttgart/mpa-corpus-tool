"""An Office 97–2003 file in, its OOXML package out — LibreOffice, in a box.

The office plugin reads Word documents, presentations and workbooks with
python-docx, python-pptx and openpyxl, which read OOXML and nothing else. A
`.doc`, a `.ppt` and an `.xls` are the binary formats before it: OLE compound
files with a `WordDocument`, a `PowerPoint Document` or a `Workbook` stream,
readable by one maintained open-source program, LibreOffice. So the plugin
hands the bytes here and gets a `.docx`, `.pptx` or `.xlsx` back, which it
then reads like any other — and keeps as the file's rendition of that name,
so this runs once per file and generation (`Step.derived`). One operation per
format (`OPERATIONS`).

**Why a helper and not a library in the plugin.** LibreOffice is a very large
parser in C++, and the files are not ours: whatever a crafted one can make it
do, it does in a container the deployment gives no network, not even a name
server (`mpa_plugin_sdk.helpers`). And per file, the conversion itself is
held down further (`convert`):

  * only a file of the operation's format is admitted, and LibreOffice is
    TOLD it is one (`--infilter`, the newest of the format's binary filters
    first, `Binary.filters`) rather than left to guess from the bytes — these
    are three converters, not a door to every format LibreOffice can open,
  * a fresh profile per file, in a directory removed afterwards, with macros
    off and links never updated, so nothing carries from one customer's file
    into the next and nothing in a document is fetched or run,
  * a time limit, an address-space limit and a file-size limit from the
    kernel, and the whole process tree killed when it is over.
"""
from __future__ import annotations

import os
import zipfile
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from mpa_plugin_sdk import compound
from mpa_plugin_sdk.helpers import Refused, helper_app, isolated, which, workdir

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

#: The signature of an OLE compound file — every Office 97–2003 file.
CFB_MAGIC = compound.MAGIC

#: Seconds one conversion may take (`MPA_CONVERT_TIMEOUT_S`). A long report
#: converts in a few; the limit is for the file that never finishes.
TIMEOUT_S = float(os.environ.get("MPA_CONVERT_TIMEOUT_S") or 120)

#: Address space for one conversion, in MiB (`MPA_CONVERT_MEMORY_MB`).
#: Reserved, not used: LibreOffice maps far more than it touches, and at 4 GiB
#: a document with an embedded object failed or hung every time (measured on
#: the Apache POI corpus, 2026-10-23) while it converts in a second at 16.
#: What a conversion may really USE is the container's memory limit.
MEMORY_MB = int(os.environ.get("MPA_CONVERT_MEMORY_MB") or 16384)

#: The largest file one conversion may write, in MiB.
OUTPUT_MB = int(os.environ.get("MPA_CONVERT_OUTPUT_MB") or 512)

#: What a fresh profile says before LibreOffice reads the document: no macro
#: of any kind runs, a link in a document or a workbook is never updated (that
#: is what would fetch from an address the file names; Writer counts "never"
#: as 2, Calc as 1), and fields keep the values the file stored.
PROFILE = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="BlockUntrustedRefererLinks" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>2</value></prop></item>
<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Field" oor:op="fuse"><value>false</value></prop></item>
<item oor:path="/org.openoffice.Office.Calc/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>1</value></prop></item>
</oor:items>
"""


#: What of the helper's own environment LibreOffice is given: where its
#: libraries and fonts are, and nothing else (`isolated` starts from empty).
PASSED_ENV = ("LD_LIBRARY_PATH", "FONTCONFIG_PATH", "FONTCONFIG_FILE")


def passed_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k in PASSED_ENV}


def soffice() -> str | None:
    """The LibreOffice binary: `MPA_CONVERT_SOFFICE`, else `soffice` on PATH."""
    return which("soffice", "MPA_CONVERT_SOFFICE")


@dataclass(frozen=True)
class Binary:
    """One binary format, and the OOXML format it is converted to."""

    #: What it is called in a refusal, with its article.
    what: str
    #: The streams in the root storage one has, lower-cased
    #: (`compound.streams`).
    streams: tuple[str, ...]
    #: The import filters tried, in order — all of them the format's own
    #: binary filters.
    filters: tuple[str, ...]
    #: The extension of the file handed in and of the file that comes out.
    source: str
    target: str
    #: The export filter.
    export: str
    media_type: str
    #: The part every package of the target format has.
    main_part: str

    def holds(self, data: bytes) -> bool:
        """Whether these bytes are a compound file of this format. A compound
        file without such a stream is another format, or something this
        converter does not open; a file older than compound files (Word 2.0,
        Excel 4.0, PowerPoint 95) is not admitted either. Read from the
        directory, a few sectors of a file of any size."""
        return not compound.streams(data).isdisjoint(self.streams)


#: A Word 6 or Word 95 file has the same `WordDocument` stream as a Word 97
#: one and is refused by the Word 97 filter, so it is asked second.
WORD = Binary("a Word 97–2003 document", ("worddocument",),
              ("MS Word 97", "MS WinWord 6.0", "MS Word 95"),
              "doc", "docx", "MS Word 2007 XML", DOCX, "word/document.xml")
POWERPOINT = Binary("a PowerPoint 97–2003 presentation", ("powerpoint document",),
                    ("MS PowerPoint 97",),
                    "ppt", "pptx", "Impress MS PowerPoint 2007 XML", PPTX,
                    "ppt/presentation.xml")
#: `Workbook` is Excel 97 on (BIFF8), `Book` Excel 5 and 95 (BIFF5).
EXCEL = Binary("an Excel 97–2003 workbook", ("workbook", "book"),
               ("MS Excel 97", "MS Excel 95", "MS Excel 5.0/95"),
               "xls", "xlsx", "Calc MS Excel 2007 XML", XLSX, "xl/workbook.xml")

#: The helper's operations, one per format.
OPERATIONS = {"doc-to-docx": WORD, "ppt-to-pptx": POWERPOINT,
              "xls-to-xlsx": EXCEL}


def convert(data: bytes, binary: Binary = WORD) -> tuple[bytes, str]:
    """One old file in, its OOXML package out."""
    if not binary.holds(data):
        raise Refused(f"not {binary.what}")
    program = soffice()
    if program is None:
        raise RuntimeError("LibreOffice is not installed (soffice)")
    why: list[str] = []
    for name in binary.filters:
        out = _convert_with(program, data, binary, name, why)
        if out is not None:
            break
    else:
        # LibreOffice says very little on a file it cannot read — an
        # encrypted one, a damaged one — and exits 0 anyway.
        raise Refused("LibreOffice could not read the document"
                      + (f": {why[-1][:200]}" if why else ""))
    if not _is_package(out, binary.main_part):
        raise Refused(f"the conversion produced no {binary.target} package")
    return out, binary.media_type


def _convert_with(program: str, data: bytes, binary: Binary, infilter: str,
                  why: list[str]) -> bytes | None:
    """One attempt, in a profile and a directory of its own. None when the
    filter did not take the file; a conversion over its time is final."""
    with workdir() as tmp:
        root = Path(tmp)
        (root / "in").mkdir()
        (root / "out").mkdir()
        user = root / "profile" / "user"
        user.mkdir(parents=True)
        (user / "registrymodifications.xcu").write_text(PROFILE, encoding="utf-8")
        source = root / "in" / f"document.{binary.source}"
        source.write_bytes(data)
        ran = isolated(
            [program, "--headless", "--invisible", "--norestore", "--nologo",
             "--nodefault", "--nolockcheck", "--nofirststartwizard",
             f"-env:UserInstallation={(root / 'profile').as_uri()}",
             f"--infilter={infilter}",
             "--convert-to", f"{binary.target}:{binary.export}",
             "--outdir", str(root / "out"), str(source)],
            cwd=root, timeout=TIMEOUT_S,
            memory_bytes=MEMORY_MB * 1024 * 1024,
            max_file_bytes=OUTPUT_MB * 1024 * 1024,
            env=passed_env(),
        )
        if ran.timed_out:
            raise Refused(f"the conversion took longer than {TIMEOUT_S:.0f} s")
        made = root / "out" / f"document.{binary.target}"
        if made.is_file():
            return made.read_bytes()
        why.extend((ran.stderr or ran.stdout or "").strip().splitlines()[-1:])
        return None


def _is_package(data: bytes, main_part: str) -> bool:
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            return main_part in archive.namelist()
    except zipfile.BadZipFile:
        return False


def _operation(binary: Binary):
    return lambda data: convert(data, binary)


app = helper_app("convert", {op: _operation(b) for op, b in OPERATIONS.items()},
                 ready_check=lambda: soffice() is not None)

__all__ = ["DOCX", "EXCEL", "OPERATIONS", "POWERPOINT", "PPTX", "WORD", "XLSX",
           "app", "convert", "soffice"]
