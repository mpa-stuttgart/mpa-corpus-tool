"""One desktop file, put into a chat.

The composer's paperclip (and a file dropped or pasted onto it) lands here. A
file some plugin claims — a PDF, an Office document, a picture — is stored the
way a project upload is and referred to in the chat like any `#` reference;
it belongs to that chat and is no holding, and it is analysed when the agent
asks for it — page by page, its figures, a citation with a place
(`backend.services.corpus.uploads`). Until 2026-10-06 every file was reduced
to 6 000 characters of text here and forgotten — a scan refused as "no text",
a presentation as an unknown format.

What no plugin claims is read here as before and rides along as a quote chip:
plain text is its own content, and a deployment without, say, the image
plugin still gets a picture described by the house VLM rather than refused.
"""
from __future__ import annotations

import csv
import io
import logging
import os
import re
import zipfile
from xml.etree import ElementTree

from fastapi import APIRouter, HTTPException, Request, UploadFile
from starlette.concurrency import run_in_threadpool

from backend.api.deps import optional_user
from backend.i18n import normalize, t

router = APIRouter()
_log = logging.getLogger("backend.attachments")

#: Upload cap for a file read into a quote — a context file, not an archive
#: migration.
MAX_BYTES = 15 * 1024 * 1024
#: And for one that is stored and analysed: a report, scans included, is what
#: the holdings hold, and they are bigger than a letter.
MAX_STORED_BYTES = int(os.environ.get("MPA_UPLOAD_MAX_MB", "200")) * 1024 * 1024
#: What of it the prompt gets. Beyond this the model reads filler, not signal;
#: the cut is announced (`truncated`) so nobody mistakes a slice for the whole.
MAX_CHARS = 6000

_DOCX_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_XLSX_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _decode(raw: bytes) -> str:
    for enc in ("utf-8", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _docx_text(raw: bytes) -> str:
    """Paragraph text out of word/document.xml — tables included, marks not."""
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        xml = z.read("word/document.xml")
    root = ElementTree.fromstring(xml)
    out: list[str] = []
    for p in root.iter(f"{_DOCX_NS}p"):
        line = "".join(node.text or "" for node in p.iter(f"{_DOCX_NS}t"))
        out.append(line)
    return "\n".join(out).strip()


def _xlsx_text(raw: bytes) -> str:
    """Every sheet as tab-separated rows, sheet name as a heading.

    Shared strings resolved, inline strings read, numbers as stored. Enough
    for "the spreadsheet says" — formatting and formulas are not content."""
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = z.namelist()
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            for si in ElementTree.fromstring(
                    z.read("xl/sharedStrings.xml")).iter(f"{_XLSX_NS}si"):
                shared.append("".join(node.text or ""
                                      for node in si.iter(f"{_XLSX_NS}t")))
        out: list[str] = []
        sheets = sorted(n for n in names
                        if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))
        for sheet in sheets:
            rows: list[str] = []
            for row in ElementTree.fromstring(z.read(sheet)).iter(f"{_XLSX_NS}row"):
                cells: list[str] = []
                for c in row.iter(f"{_XLSX_NS}c"):
                    v = c.find(f"{_XLSX_NS}v")
                    if c.get("t") == "s" and v is not None:
                        try:
                            cells.append(shared[int(v.text or "0")])
                        except (ValueError, IndexError):
                            cells.append("")
                    elif c.get("t") == "inlineStr":
                        cells.append("".join(node.text or ""
                                             for node in c.iter(f"{_XLSX_NS}t")))
                    else:
                        cells.append(v.text or "" if v is not None else "")
                if any(cell.strip() for cell in cells):
                    rows.append("\t".join(cells).rstrip())
                if len(rows) >= 300:      # a context slice, not an export
                    rows.append("…")
                    break
            if rows:
                out.append(f"[{sheet.rsplit('/', 1)[-1]}]\n" + "\n".join(rows))
    return "\n\n".join(out).strip()


def _pdf_text(raw: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(raw))
    out: list[str] = []
    for page in reader.pages[:40]:
        out.append((page.extract_text() or "").strip())
    return "\n\n".join(part for part in out if part).strip()


def _csv_text(raw: bytes) -> str:
    text = _decode(raw)
    try:
        dialect = csv.Sniffer().sniff(text[:2000])
        rows = list(csv.reader(io.StringIO(text), dialect))
        return "\n".join("\t".join(r) for r in rows[:300])
    except csv.Error:
        return text


_HANDLERS = {
    "txt": _decode, "md": _decode, "log": _decode, "json": _decode,
    "csv": _csv_text,
    "docx": _docx_text,
    "xlsx": _xlsx_text,
    "pdf": _pdf_text,
}

#: What the house VLM reads as pixels (Ollama takes base64 PNG/JPEG; the rest
#: of the raster family works the same way through it).
_IMAGE_EXTS = {"png", "jpg", "jpeg", "webp", "bmp", "gif"}


def _image_text(raw: bytes, lang: str) -> str:
    """A picture becomes chat context the same way a docx does — as TEXT.

    The description is written by the HOUSE VLM (`app_settings.vlm_model`):
    the pixels go to the local model and nowhere else, so a sketch of a joint
    can inform a local research without anything leaving the house."""
    import base64

    from backend.data import access
    from backend.data.app_settings import get_setting
    from backend.services import llm
    from backend.services.agentgraph import research_prompts

    # The picture prompt of the group the person reads in (the request's
    # viewer, carried into this thread).
    from backend.data.usage import record
    group = access.group_carried_for(None)
    prompt = research_prompts.text("attach.image_prompt", lang, group)
    with record.spending(record.ATTACHMENT, group):
        res = llm.ollama_chat(prompt,
                              images=[base64.b64encode(raw).decode("ascii")],
                              model=get_setting("vlm_model"), num_predict=1000)
    return res.text


@router.post("/api/agent/attachment")
async def api_attachment(file: UploadFile, request: Request = None,
                         lang: str | None = None) -> dict:
    """ONE file for the chat: stored where a plugin claims it (`stored: true`,
    the composer refers to `file`), otherwise its text for a quote chip
    (`stored: false`, nothing kept).

    Storing needs a name: the file is kept under the person who put it there.
    Reading a text file into a chip does not, as before."""
    from mpa_corpus import plugins as contract
    from backend.services.corpus import uploads

    L = normalize(lang)
    name = os.path.basename((file.filename or "").replace("\\", "/")).strip() \
        or "datei"
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    claimed = contract.declared_media_type(ext) if ext else ""
    handler = _HANDLERS.get(ext)
    if not claimed and handler is None and ext not in _IMAGE_EXTS:
        raise HTTPException(415, t("err.attach.kind", L, name=name))
    cap = MAX_STORED_BYTES if claimed else MAX_BYTES
    raw = await file.read(cap + 1)
    if len(raw) > cap:
        raise HTTPException(413, t("err.attach.size", L, name=name,
                                   mb=cap // (1024 * 1024)))
    if claimed:
        user = optional_user(request) if request is not None else None
        if not user:
            raise HTTPException(401, t("err.attach.sign_in", L, name=name))
        if not raw:
            raise HTTPException(422, t("err.attach.empty", L, name=name))
        stored = await run_in_threadpool(uploads.attach, user, name, raw,
                                         claimed, L)
        return {**stored, "kind": ext, "stored": True}
    try:
        text = handler(raw) if handler else _image_text(raw, L)
    except Exception as exc:   # noqa: BLE001 — one bad file must answer, not 500
        _log.warning("attachment %s not readable: %s", name, exc)
        raise HTTPException(422, t("err.attach.broken", L, name=name)) from None
    text = (text or "").strip()
    if not text:
        raise HTTPException(422, t("err.attach.empty", L, name=name))
    truncated = len(text) > MAX_CHARS
    if truncated:
        cut = text[:MAX_CHARS]
        space = cut.rfind("\n")
        text = (cut[:space] if space > MAX_CHARS * 0.6 else cut).rstrip() + "\n[…]"
    return {"name": name, "kind": ext, "text": text, "truncated": truncated,
            "stored": False}
