"""The storage seam — one provider today, the shape several will fill.

What is worth asserting now is the routing, because stage 4 changes only WHO is
registered and not how the choice is made: a declared priority decides, the
built-in provider is the fallback everything outranks, and a file nobody accepts
is a legitimate outcome rather than an error.
"""
from __future__ import annotations

import pytest

from mpa_corpus import runtime, storage


class OnlyPdfs:
    """A provider with an opinion — the shape a stage-4 plugin declares."""

    id = "pdf-vault"

    def __init__(self, max_size: int) -> None:
        self.max_size = max_size
        self.data: dict[str, bytes] = {}

    def accepts(self, content_type, size):
        if content_type != "application/pdf":
            return None
        if size is not None and size > self.max_size:
            return None
        return 10

    def put(self, ref, data):
        self.data[ref] = data

    def read(self, ref):
        return self.data[ref]

    def stream(self, ref, chunk=1 << 20):
        yield self.data[ref]

    def exists(self, ref):
        return ref in self.data

    def delete(self, ref):
        self.data.pop(ref, None)


class RefusesEverything:
    id = "nothing"

    def accepts(self, content_type, size):
        return None

    def put(self, ref, data): ...
    def read(self, ref): return b""
    def stream(self, ref, chunk=1 << 20): yield b""
    def exists(self, ref): return False
    def delete(self, ref): ...


def test_configure_registers_the_builtin_provider(db):
    assert storage.get("builtin").id == "builtin"


def test_the_builtin_provider_reads_and_writes_the_host_blobs(db):
    blobs = runtime.get_blobs()
    provider = storage.get("builtin")
    provider.put("a/b.pdf", b"bytes")
    assert blobs.read("a/b.pdf") == b"bytes"
    assert provider.read("a/b.pdf") == b"bytes"
    assert provider.exists("a/b.pdf")
    assert b"".join(provider.stream("a/b.pdf")) == b"bytes"
    provider.delete("a/b.pdf")
    assert not provider.exists("a/b.pdf")


def test_a_declared_priority_outranks_the_fallback(db):
    storage.register(OnlyPdfs(max_size=1_000))
    assert storage.place("application/pdf", 500).id == "pdf-vault"
    # Too big, and the wrong type: both fall back rather than failing.
    assert storage.place("application/pdf", 5_000).id == "builtin"
    assert storage.place("application/vnd.ms-excel", 10).id == "builtin"


def test_a_file_nobody_accepts_is_placed_nowhere(db):
    """Not an error: stage 4 puts `.exe` in the tree and never in the platform."""
    storage.reset()
    storage.register(RefusesEverything())
    assert storage.place("application/x-msdownload", 10) is None


def test_reading_a_row_whose_provider_is_gone_says_so(db):
    """A missing provider must not read as an empty file — that is how a corpus
    goes quiet without anybody noticing."""
    row = {"storage_plugin": "vanished", "storage_ref": "a/b.pdf"}
    with pytest.raises(LookupError, match="vanished"):
        storage.read(row)


def test_a_row_without_storage_exists_nowhere(db):
    """A folder, or a file that lives on a server the platform only references."""
    assert not storage.exists({"storage_plugin": None, "storage_ref": None})


# --- a provider that lives in a plugin ----------------------------------------

class Wire:
    """The byte verbs of the transport, in a dictionary."""

    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}
        self.revisions: dict[str, str] = {}
        self.calls: list[str] = []
        self.placement: dict | None = None
        self.down = False

    def _check(self):
        if self.down:
            raise OSError("connection refused")

    def invoke(self, plugin_id, path, payload, timeout=None, on_progress=None):
        self._check()
        self.calls.append(path)
        return self.placement or {}

    def put_bytes(self, plugin_id, path, data):
        self._check()
        self.data[path] = data

    def get_bytes(self, plugin_id, path, chunk=1 << 20):
        self._check()
        body = self.data[path]
        for i in range(0, len(body), chunk):
            yield body[i:i + chunk]

    def head_bytes(self, plugin_id, path):
        self._check()
        if path not in self.data:
            return None
        return {"size": len(self.data[path]),
                "revision": self.revisions.get(path)}

    def delete_bytes(self, plugin_id, path):
        self._check()
        self.data.pop(path, None)

    def available(self, plugin_id):
        return not self.down

    def manifest(self, plugin_id):
        raise NotImplementedError


def _vault(rules, **kw):
    return storage.PluginStorage("vault", rules, Wire(), **kw)


def test_a_declared_rule_takes_what_it_says_and_declines_the_rest(db):
    vault = _vault([{"content_types": ["application/pdf"],
                     "max_size": 1_000, "priority": 10}])
    assert vault.accepts("application/pdf", 500) == 10
    assert vault.accepts("application/pdf", 5_000) is None
    assert vault.accepts("image/png", 500) is None


def test_a_clause_a_rule_leaves_out_is_one_it_does_not_care_about(db):
    """What makes "everything else, by reference" a one-line rule rather than
    an enumeration of every type that exists."""
    catch_all = _vault([{"priority": 1}])
    assert catch_all.accepts("application/x-msdownload", 10_000_000_000) == 1
    assert catch_all.accepts("anything/at-all", None) == 1


def test_a_type_rule_may_be_a_wildcard(db):
    images = _vault([{"content_types": ["image/*"], "priority": 5}])
    assert images.accepts("image/png", 10) == 5
    assert images.accepts("image/tiff", 10) == 5
    assert images.accepts("application/pdf", 10) is None


def test_a_rule_may_be_about_the_name_when_the_type_cannot_tell(db):
    """`.xlsx` and `.docx` are both zip archives to anything that only looks at
    the bytes."""
    sheets = _vault([{"path_patterns": ["*.xlsx"], "priority": 7}])
    assert sheets.accepts("application/zip", 10, "messreihen.xlsx") == 7
    assert sheets.accepts("application/zip", 10, "bericht.docx") is None


def test_the_highest_declared_priority_wins_and_ties_are_deterministic(db):
    storage.register(_vault([{"content_types": ["application/pdf"],
                              "priority": 10}]))
    other = storage.PluginStorage("archive", [{"priority": 10}], Wire())
    storage.register(other)
    # Same priority: the id decides, so a placement is explainable from the
    # provider list rather than from what happened to be asked first.
    assert storage.place("application/pdf", 10).id == "vault"
    assert storage.place("image/png", 10).id == "archive"


def test_bytes_go_out_and_come_back_through_the_transport(db):
    vault = _vault([{"priority": 1}])
    vault.put("p1/bericht.pdf", b"%PDF-1.4 body")
    assert vault.read("p1/bericht.pdf") == b"%PDF-1.4 body"
    assert vault.exists("p1/bericht.pdf")
    assert b"".join(vault.stream("p1/bericht.pdf")) == b"%PDF-1.4 body"
    vault.delete("p1/bericht.pdf")
    assert not vault.exists("p1/bericht.pdf")


def test_head_reports_size_and_revision_without_the_bytes(db):
    """What lets the reconciliation loop notice a changed file without
    downloading the corpus to find out."""
    vault = _vault([{"priority": 1}])
    vault.put("p1/b.pdf", b"12345")
    vault._transport.revisions["/content/p1/b.pdf"] = "rev-2"
    assert vault.head("p1/b.pdf") == {"size": 5, "revision": "rev-2"}
    assert vault.head("p1/gone.pdf") is None


def test_a_plugin_that_is_down_declines_rather_than_crashing_an_upload(db):
    """Placement runs on an upload. One plugin being unreachable must not stop
    a file being stored by somebody else."""
    vault = _vault([], dynamic=True)
    vault._transport.down = True
    assert vault.accepts("application/pdf", 10) is None
    # And the built-in fallback still takes it.
    storage.register(vault)
    assert storage.place("application/pdf", 10).id == "builtin"


def test_the_dynamic_hook_is_the_exception_and_only_asked_when_no_rule_fits(db):
    vault = _vault([{"content_types": ["application/pdf"], "priority": 3}],
                   dynamic=True)
    vault._transport.placement = {"priority": 9}
    # A rule fits: no round trip at all — a policy you can read beats a policy
    # you have to ask about.
    assert vault.accepts("application/pdf", 10) == 3
    assert vault._transport.calls == []
    # No rule fits: now it asks.
    assert vault.accepts("image/png", 10) == 9
    assert vault._transport.calls == ["/placement"]


def test_a_provider_taken_out_of_the_registry_is_missed_loudly(db):
    """The bytes are somewhere; that somewhere is no longer configured, and
    reading zero bytes instead would be how a corpus goes quiet."""
    storage.register(_vault([{"priority": 1}]))
    storage.unregister("vault")
    with pytest.raises(LookupError, match="vault"):
        storage.read({"storage_plugin": "vault", "storage_ref": "p1/b.pdf"})
