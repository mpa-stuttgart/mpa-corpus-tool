"""`tools/pdf_equivalence.py` says the same twice, and says when it is not.

The tool is the yardstick for replacing the PDF engine: a snapshot of what the
plugins' public functions answer, taken on the old code and on the new, and a
comparison of the two. A yardstick that reported drift between two runs of the
same code, or none between two different answers, would measure nothing — so
this snapshots one tiny PDF and one drawing twice and compares, then changes a
page's text and compares again.

The PDF is written by hand rather than drawn with a library: the engine is
what is being replaced, and the fixture must not depend on either side of it.
"""
from __future__ import annotations

import json

from tools import pdf_equivalence as eq

SVG = (b'<svg xmlns="http://www.w3.org/2000/svg" width="120" height="60">'
       b'<rect x="5" y="5" width="110" height="50" fill="#246"/>'
       b'<text x="10" y="35">Probe</text></svg>')


def minimal_pdf(line: str) -> bytes:
    """One A6-ish page with one line of Helvetica, offsets computed."""
    stream = f"BT /F1 14 Tf 30 150 Td ({line}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream
        + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += (b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objects) + 1, xref))
    return bytes(out)


def _snapshots(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "probe.pdf").write_bytes(
        minimal_pdf("Zugfestigkeit 520 MPa"))
    (tmp_path / "in" / "drawing.svg").write_bytes(SVG)
    for name in ("a", "b"):
        eq.snapshot([str(tmp_path / "in")], tmp_path / name, ocr="none")
    return tmp_path / "a", tmp_path / "b"


def test_two_runs_of_the_same_code_are_identical_and_a_change_is_seen(
        tmp_path):
    base, new = _snapshots(tmp_path)
    manifest = json.loads((base / "manifest.json").read_text())
    assert {f["kind"] for f in manifest["files"]} == {"pdf", "svg"}
    assert all("signature" in c for c in manifest["contract"])
    pdf_file = next(f for f in manifest["files"] if f["kind"] == "pdf")
    page = json.loads((base / "files" / f"{pdf_file['sha256']}.json")
                      .read_text())["pages"]["1"]
    assert "Zugfestigkeit" in page["pdf.pages"]["value"]
    assert page["pdf.render"]["value"]["thumb"]

    same = eq.compare(base, new)
    scored = [r for r in same["rows"] if r["score"] is not None]
    assert scored and all(r["score"] == 1.0 for r in scored)
    assert "identical %d (100.00 %%)" % len(scored) in eq.report(same)

    target = new / "files" / f"{pdf_file['sha256']}.json"
    found = json.loads(target.read_text())
    found["pages"]["1"]["pdf.pages"]["value"] = "Zugfestigkeit 250 MPa"
    target.write_text(json.dumps(found))
    drift = eq.compare(base, new)
    changed = [r for r in drift["rows"] if r["score"] is not None
               and r["score"] < 1]
    assert [r["label"] for r in changed] == ["pdf.pages"]
    assert "| pdf.pages |" in eq.report(drift).split("## Per function")[0]
