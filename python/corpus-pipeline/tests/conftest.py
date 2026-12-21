"""A host for the tests.

The engine needs one — that is the point of the ports — so the suite builds the
smallest one that is still honest: a real SQLite database with the schema the
package ships, a blob store in a dictionary, and model ports that raise. The
models raising is deliberate: a unit test that reaches one has left the ground
the derivation and the fingerprint stand on, and should say so loudly rather
than quietly talk to a GPU.
"""
from __future__ import annotations

import pytest

from mpa_corpus import runtime, storage
from mpa_corpus.store import SqliteStore


class MemoryBlobs:
    """`ports.Blobs` over a dict."""

    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}

    def read(self, key):
        return self.data[key]

    def put(self, key, data):
        self.data[key] = data

    def exists(self, key):
        return key in self.data

    def delete(self, key):
        self.data.pop(key, None)

    def iter_keys(self, prefix=""):
        return [k for k in self.data if k.startswith(prefix)]

    def stream(self, key, chunk=1 << 20):
        yield self.data[key]

    def head(self, key):
        """Content-derived, like the real backends — reconciliation must never
        be able to read a change into bytes that did not change."""
        import hashlib
        if key not in self.data:
            return None
        return {"size": len(self.data[key]),
                "revision": hashlib.sha256(self.data[key]).hexdigest()[:32]}


class NoModels:
    """`ports.Chat` and `ports.Embed` that refuse. A test that wants a model
    stubs the executor it is testing."""

    def _refuse(self, *_a, **_kw):
        raise AssertionError(
            "a unit test reached a model — stub the executor instead")

    chat = warmup = strip_think = post_json = _refuse
    embed_texts = embed_images = _refuse

    def service_of(self, model):
        return None

    def loaded(self):
        return set()

    def is_cold(self, model=None):
        return True

    def wait_ready(self, service, timeout_s=None):
        return None

    def bases(self):
        return ["http://models.invalid"]


class DictSettings:
    """`ports.Settings` in memory, seeded with the engine's own defaults."""

    def __init__(self) -> None:
        from mpa_corpus.settings import DEFAULTS
        self.values = dict(DEFAULTS)
        # The seeding needs a model name to build the first pipeline from.
        self.values.update({"vlm_model": "vlm-test", "meta_model": "meta-test"})

    def get_setting(self, key, conn=None):
        return self.values.get(key, "")

    def get_settings(self, conn=None):
        return dict(self.values)

    def set_setting(self, key, value, conn=None):
        self.values[key] = value


@pytest.fixture()
def db(tmp_path):
    """A fresh corpus database with the packaged schema, and the runtime
    installed around it. Returns the store, so a test says `db.connect()`."""
    store = SqliteStore(tmp_path / "corpus.db")
    store.ensure_schema()
    models = NoModels()
    runtime.configure(runtime.Runtime(
        store=store, blobs=MemoryBlobs(), chat=models, embed=models,
        settings=DictSettings()))
    return store


@pytest.fixture(autouse=True)
def _pdf_plugin():
    """Every test runs with a PDF plugin enabled, and none leaks one.

    Not a convenience. Since the detection moved out (2026-08-24) the engine
    declares no picture type at all, so a suite without a plugin would be
    testing an engine that cannot describe anything — every vision step would
    have an empty scope and half of these tests would pass by finding nothing.
    The stand-in (`testing.PDF_MANIFEST`) contributes what the real plugin
    does and runs nothing.

    A test that wants the plugin-LESS engine calls `plugins.reset()` itself;
    the teardown here is what keeps that from reaching the next test.
    """
    from mpa_corpus import content, plugins, testing

    testing.enable_pdf_plugin()
    yield
    plugins.reset()
    content.reset()


@pytest.fixture(autouse=True)
def _clean_storage_registry():
    """The storage registry is process-wide, like the runtime. A test that
    registers a provider would otherwise leave it standing for every test after
    it — and a stray provider changes where a file is PLACED, which is exactly
    the kind of order-dependent failure that costs an afternoon."""
    yield
    storage.reset()
