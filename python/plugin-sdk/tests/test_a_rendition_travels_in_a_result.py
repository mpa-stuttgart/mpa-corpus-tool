"""A result that carries a rendition can be serialized (2026-09-01).

The regression this pins: `Rendition.payload()` was taught to fold `error`
into `detail` (e5bdab9, "error lives IN detail") but the dataclass never got
the two fields the new code reads — every `/run` answer carrying a rendition
died with AttributeError, live: no searchable variant was ever stored and the
reader had no PDF to show.
"""
from __future__ import annotations

from mpa_plugin_sdk.plugin import Rendition, Result


def test_a_plain_rendition_serializes():
    out = Result(outcome="out",
                 rendition=Rendition(kind="searchable", blob_ref="b/1",
                                     media_type="application/pdf")).payload(7)
    assert out["rendition"] == {"kind": "searchable", "blob_ref": "b/1",
                                "media_type": "application/pdf"}


def test_a_rendition_error_lands_in_detail():
    rendition = Rendition(kind="searchable", blob_ref="b/2",
                          error="x" * 400, detail={"pages": 3})
    out = rendition.payload()
    assert out["detail"]["pages"] == 3
    assert out["detail"]["error"] == "x" * 300
