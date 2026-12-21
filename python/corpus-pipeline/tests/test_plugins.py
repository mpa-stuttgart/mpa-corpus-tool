"""The plugin contract: what a manifest may say, and what the host refuses.

Nearly every test here is about a refusal, and that is the point. A plugin that
is quietly not enabled looks exactly like a plugin that is enabled and does
nothing, and the pipeline it contributed a step to simply stops making progress
with nothing anywhere saying why. Every refusal carries its reason.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, graph, plugins
from mpa_corpus import nodes as node_types


def manifest(**over) -> dict:
    raw = {
        "id": "sheets",
        "contract": "1.0",
        "version": "2026-08-21.1",
        "name": {"de": "Tabellen", "en-US": "Spreadsheets"},
        "presentation": {"content_types": [
            {"id": "sheet", "parent": "mpa/file",
             "name": {"de": "Tabellenblatt", "en-US": "Sheet"},
             "locator": {"sheet": "string", "range": "string"}},
        ]},
        "analysis": {"nodes": [
            {"kind": "summarise", "group": "model", "input_type": "sheet",
             "outputs": ["out", "error"],
             "params": {"model": {"type": "model", "default": "qwen3:32b"},
                        "batch_size": {"type": "int", "default": 32,
                                       "affects_output": False}},
             "model_param": "model"},
        ]},
    }
    raw.update(over)
    return raw


@pytest.fixture(autouse=True)
def _clean():
    yield
    plugins.reset()
    content.reset()


# --- what a manifest may say --------------------------------------------------

def test_a_manifest_contributes_a_node_kind_and_a_content_type():
    m = plugins.parse(manifest())
    plugins.enable(m)

    # Namespaced by the HOST, not by the plugin — see the refusals below.
    nt = node_types.get("sheets:summarise")
    assert nt.input_type == "sheets/sheet"
    assert nt.model_param == "model"
    assert content.get("sheets/sheet").name["de"] == "Tabellenblatt"
    # A plugin's items live in `items` and record under their own type id.
    assert content.storage("sheets/sheet").table == "items"
    assert content.target_kind("sheets/sheet") == "sheets/sheet"
    # And its step settles the general way, not through a narrow fast path.
    assert nt.completion == node_types.C_GENERIC


def test_a_reference_to_a_built_in_type_is_written_out_in_full():
    """A bare name is the plugin's own; anything with a namespace is somebody
    else's and is taken as written."""
    m = plugins.parse(manifest(analysis={"nodes": [
        {"kind": "render", "input_type": "mpa/page", "output_type": "sheet"}]}))
    plugins.enable(m)
    nt = node_types.get("sheets:render")
    assert nt.input_type == "mpa/page"
    assert nt.output_type == "sheets/sheet"


def test_the_version_enters_the_step_fingerprint():
    """A plugin's code is as much an input to its output as a prompt is."""
    plugins.enable(plugins.parse(manifest()))
    first = graph.step_key("sheets:summarise", {}, [])

    plugins.disable("sheets")
    plugins.enable(plugins.parse(manifest(version="2026-08-22.1")))
    second = graph.step_key("sheets:summarise", {}, [])

    assert first != second, (
        "an upgraded plugin reused the old version's key — its results would "
        "be read as the new code's")


def test_a_built_in_kind_is_fingerprinted_without_a_plugin_key():
    """Absent, not empty. An empty value would still change the canonical JSON
    and re-key the whole existing corpus."""
    before = graph.step_key("vision.describe", {}, [])
    plugins.enable(plugins.parse(manifest()))
    assert graph.step_key("vision.describe", {}, []) == before


def test_a_parameter_that_does_not_affect_the_output_stays_out_of_the_key():
    plugins.enable(plugins.parse(manifest()))
    base = graph.step_key("sheets:summarise", {}, [])
    assert graph.step_key("sheets:summarise", {"batch_size": 512}, []) == base
    assert graph.step_key("sheets:summarise", {"model": "other"}, []) != base


def test_contributed_model_without_batch_size_gets_a_small_slice(db,
                                                                  monkeypatch):
    from mpa_corpus import runs, runtime, scheduler, work

    plugins.enable(plugins.parse(manifest()))
    nodes = [
        {"node_id": "implicit", "kind": "pdf:transcribe",
         "params": {"model": "vlm-test"}},
        {"node_id": "explicit", "kind": "sheets:summarise",
         "params": {"model": "qwen3:32b", "batch_size": 11}},
        {"node_id": "built_in", "kind": "llm.extract",
         "params": {"model": "qwen3:32b"}},
    ]
    conn = db.connect()
    pipeline = graph.create(conn, "Batchgrenzen", nodes, [])
    graph.set_active(conn, pipeline["id"])
    runs.start(conn, pipeline)

    class AvailablePlugins:
        @staticmethod
        def available(_plugin_id):
            return True

    monkeypatch.setattr(runtime, "plugins", lambda: AvailablePlugins())
    monkeypatch.setattr(
        work, "pending_count",
        lambda _conn, _pipeline, _node, active=False, cap=None: 20,
    )

    candidates, _ledger = scheduler._candidates(
        conn, {"vlm-test", "qwen3:32b"}, False)
    batches = {candidate["node"]["node_id"]: candidate["batch"]
               for candidate in candidates}
    assert batches == {"implicit": 4, "explicit": 11, "built_in": 64}
    conn.close()


# --- what the host refuses ----------------------------------------------------

def test_a_plugin_may_not_name_itself_something_else_than_it_was_registered_as():
    """The deployment decides what a plugin is called, or a plugin could rename
    itself into another one's contributions."""
    with pytest.raises(plugins.ManifestError, match="registered"):
        plugins.parse(manifest(), expect_id="pdf")


def test_a_manifest_without_a_version_is_refused():
    with pytest.raises(plugins.ManifestError, match="no version"):
        plugins.parse(manifest(version=""))


def test_a_different_contract_major_is_refused():
    with pytest.raises(plugins.ManifestError, match="contract"):
        plugins.parse(manifest(contract="2.0"))
    # A minor difference is the plugin's problem to be compatible with.
    assert plugins.parse(manifest(contract="1.7")).contract == "1.7"


def test_a_plugin_may_not_claim_a_kind_of_its_own_choosing():
    """It could otherwise claim `vision.describe` and take over a built-in
    step, or claim another plugin's."""
    with pytest.raises(plugins.ManifestError, match="host prefixes"):
        plugins.enable(plugins.parse(manifest(analysis={"nodes": [
            {"kind": "other:summarise", "input_type": "sheet"}]})))


def test_a_plugin_may_not_claim_a_namespace_of_its_own_choosing():
    with pytest.raises(plugins.ManifestError, match="host prefixes"):
        plugins.enable(plugins.parse(manifest(presentation={"content_types": [
            {"id": "mpa/page"}]})))


def test_a_node_without_an_input_type_is_refused():
    with pytest.raises(plugins.ManifestError, match="input_type"):
        plugins.enable(plugins.parse(manifest(analysis={"nodes": [
            {"kind": "summarise"}]})))


def test_an_id_carrying_a_separator_is_refused():
    with pytest.raises(plugins.ManifestError, match="may not contain"):
        plugins.parse(manifest(id="a:b"))
    with pytest.raises(plugins.ManifestError, match="may not contain"):
        plugins.parse(manifest(id="a@b"))


# --- the dependency graph -----------------------------------------------------

def _m(plugin_id: str, requires=()) -> plugins.Manifest:
    return plugins.parse({"id": plugin_id, "contract": "1.0", "version": "1",
                          "requires": list(requires)})


def test_dependencies_are_enabled_before_what_needs_them():
    graph_of = {"a": _m("a", [{"id": "b"}]), "b": _m("b", [{"id": "c"}]),
                "c": _m("c")}
    order = plugins.resolve(graph_of)
    assert order.index("c") < order.index("b") < order.index("a")


def test_a_missing_dependency_is_refused_with_its_name():
    with pytest.raises(plugins.ManifestError, match="not registered"):
        plugins.resolve({"a": _m("a", [{"id": "gone"}])})


def test_a_cycle_is_refused_and_names_the_ring():
    with pytest.raises(plugins.ManifestError, match="cycle"):
        plugins.resolve({"a": _m("a", [{"id": "b"}]),
                         "b": _m("b", [{"id": "a"}])})


def test_a_dependency_on_a_different_contract_major_is_refused():
    with pytest.raises(plugins.ManifestError, match="contract"):
        plugins.resolve({"a": _m("a", [{"id": "b", "contract": "2.0"}]),
                         "b": _m("b")})


# --- the digest ---------------------------------------------------------------

def test_the_digest_ignores_how_a_manifest_was_serialised():
    """The comparison is about what the plugin contributes, not about key
    order or whitespace."""
    assert plugins.digest({"a": 1, "b": [2, 3]}) \
        == plugins.digest({"b": [2, 3], "a": 1})
    assert plugins.digest(manifest()) != plugins.digest(manifest(version="2"))


def test_disabling_takes_the_contributions_back_out():
    plugins.enable(plugins.parse(manifest()))
    assert "sheets:summarise" in node_types.NODE_TYPES
    plugins.disable("sheets")
    assert "sheets:summarise" not in node_types.NODE_TYPES
    assert not content.known("sheets/sheet")
    # And the built-ins survive it.
    assert content.known(content.PAGE)
    assert "vision.describe" in node_types.NODE_TYPES


def test_disabling_one_plugin_leaves_another_ones_types_standing():
    plugins.enable(plugins.parse(manifest()))
    plugins.enable(plugins.parse(manifest(
        id="images", presentation={"content_types": [{"id": "region"}]},
        analysis={"nodes": []})))
    plugins.disable("sheets")
    assert content.known("images/region")
    assert not content.known("sheets/sheet")


# --- the storage axis ---------------------------------------------------------

class _Wire:
    def invoke(self, plugin_id, path, payload, timeout=None, on_progress=None): return {}
    def put_bytes(self, plugin_id, path, data): ...
    def get_bytes(self, plugin_id, path, chunk=1 << 20): yield b""
    def head_bytes(self, plugin_id, path): return None
    def delete_bytes(self, plugin_id, path): ...
    def available(self, plugin_id): return True
    def manifest(self, plugin_id): raise NotImplementedError


def test_a_storage_plugin_registers_a_provider_with_its_declared_policy(db):  # noqa: F811
    from mpa_corpus import storage

    m = plugins.parse(manifest(storage={
        "accepts": [{"content_types": ["application/pdf"],
                     "max_size": 50_000_000, "priority": 10}]}))
    plugins.enable(m, transport=_Wire())
    try:
        provider = storage.get("sheets")
        assert provider.accepts("application/pdf", 1_000) == 10
        assert provider.accepts("application/pdf", 90_000_000) is None
        # The configurable rule the plan is about: PDFs under a size live in
        # the platform, an .exe never does.
        assert provider.accepts("application/x-msdownload", 10) is None
    finally:
        storage.reset()


def test_a_plugin_without_a_transport_stores_nothing_and_says_nothing_else(db):  # noqa: F811
    """The same state as a plugin that is down, and honest for the same
    reason — its types and nodes still arrive, its bytes do not."""
    from mpa_corpus import storage

    plugins.enable(plugins.parse(manifest(storage={"accepts": [{"priority": 1}]})))
    assert "sheets" not in storage.registered()
    assert "sheets:summarise" in node_types.NODE_TYPES


def test_disabling_a_storage_plugin_takes_its_provider_with_it(db):  # noqa: F811
    from mpa_corpus import storage

    plugins.enable(plugins.parse(manifest(storage={"accepts": [{"priority": 1}]})),
                   transport=_Wire())
    assert "sheets" in storage.registered()
    plugins.disable("sheets")
    assert "sheets" not in storage.registered()
    # And the built-in one is still there to take the file.
    assert storage.place("application/pdf", 10).id == "builtin"


def test_a_priority_that_is_not_a_number_is_refused():
    """The priority is what decides between two providers that both want a
    file — an unreadable one would make placement arbitrary."""
    with pytest.raises(plugins.ManifestError, match="not a number"):
        plugins.parse(manifest(storage={"accepts": [{"priority": "high"}]}))


# --- what a plugin cannot make the interface do -------------------------------
#
# The inspector falls back to a plain text box for a parameter type it does not
# know, and the palette makes a section for a group it has no name for. Neither
# fails visibly, so both are refused here instead: the plugin author is told,
# rather than a user getting a text field where a model picker belonged.

def test_an_unknown_parameter_type_is_refused():
    with pytest.raises(plugins.ManifestError, match="not one of"):
        plugins.enable(plugins.parse(manifest(analysis={"nodes": [
            {"kind": "summarise", "input_type": "sheet",
             "params": {"model": {"type": "modell"}}}]})))


def test_every_type_the_inspector_renders_is_accepted():
    for param_type in node_types.PARAM_TYPES:
        entry = {"kind": "k", "input_type": "sheet",
                 "params": {"p": {"type": param_type}}}
        if param_type in ("outcomes", "rules"):
            entry["dynamic_outputs"] = "p"
        plugins.enable(plugins.parse(manifest(analysis={"nodes": [entry]})))
        assert node_types.get("sheets:k").params["p"].type == param_type
        plugins.disable("sheets")


def test_an_unknown_group_is_refused():
    with pytest.raises(plugins.ManifestError, match="palette"):
        plugins.enable(plugins.parse(manifest(analysis={"nodes": [
            {"kind": "summarise", "input_type": "sheet", "group": "sonstiges"}]})))


def test_dynamic_outputs_must_name_a_parameter_that_can_carry_ports():
    """`outputs_of` reads ports out of that parameter's value. Pointed at one
    that does not exist, or one holding a number, it yields no ports at all —
    and a node with no ports is a node nothing can be connected to, with
    nothing to say why."""
    with pytest.raises(plugins.ManifestError, match="not one of its parameters"):
        plugins.enable(plugins.parse(manifest(analysis={"nodes": [
            {"kind": "route", "input_type": "sheet",
             "dynamic_outputs": "nowhere"}]})))
    with pytest.raises(plugins.ManifestError, match="'outcomes' or 'rules'"):
        plugins.enable(plugins.parse(manifest(analysis={"nodes": [
            {"kind": "route", "input_type": "sheet",
             "params": {"n": {"type": "int"}}, "dynamic_outputs": "n"}]})))


def test_a_plugin_node_survives_the_editors_own_serialisation():
    """Whatever a manifest contributes has to come out of `schema_json()` in
    the shape the inspector reads — that is the one place the two houses meet."""
    plugins.enable(plugins.parse(manifest()))
    entry = next(n for n in node_types.schema_json()
                 if n["kind"] == "sheets:summarise")
    assert entry["group"] in node_types.GROUPS
    assert entry["input_type"] == "sheets/sheet"
    assert entry["plugin"] == "sheets@2026-08-21.1"
    assert set(entry["params"]) == {"model", "batch_size"}
    assert entry["params"]["model"]["type"] in node_types.PARAM_TYPES
    assert entry["params"]["batch_size"]["affects_output"] is False


# --- what a plugin may say ABOUT a file ---------------------------------------

def test_a_plugin_contributes_a_field_under_its_own_namespace():
    """A fact a plugin's node states is a field like any other — the host
    prefixes it, so two plugins cannot claim the same fact and neither can
    claim `doc_type`."""
    from mpa_corpus import fields

    plugins.enable(plugins.parse(manifest(analysis={
        "nodes": [],
        "fields": [{"id": "page_count", "type": "int", "facet": True,
                    "name": {"de": "Seiten", "en-US": "Pages"}}]})))
    f = fields.get("sheets/page_count")
    assert f is not None and f.type == "int" and f.facet
    assert f.plugin == "sheets@2026-08-21.1"
    assert f.column == ""      # the columns on `files` stay the host's
    plugins.disable("sheets")
    assert fields.get("sheets/page_count") is None


def test_a_field_claiming_a_column_is_refused():
    """A column on `files` is what the search ladder filters and sorts on. A
    plugin writing into one would be writing into the search."""
    with pytest.raises(plugins.ManifestError, match="the columns on `files`"):
        plugins.parse(manifest(analysis={
            "nodes": [],
            "fields": [{"id": "kind", "column": "doc_type"}]}))


def test_a_field_of_an_unrenderable_type_is_refused():
    with pytest.raises(plugins.ManifestError, match="cannot render"):
        plugins.parse(manifest(analysis={
            "nodes": [], "fields": [{"id": "kind", "type": "colour"}]}))


def test_a_field_may_not_name_a_namespace_of_its_own():
    with pytest.raises(plugins.ManifestError, match="prefixes the namespace"):
        plugins.parse(manifest(analysis={
            "nodes": [], "fields": [{"id": "mpa/doc_type"}]}))
