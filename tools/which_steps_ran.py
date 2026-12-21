"""Which node kinds does the test suite actually EXECUTE?

Run it as a pytest plugin over the suite; it wraps `runner.run` — the single
door every dispatch goes through — and prints the kinds that never reach an
executor.

    PYTHONPATH=tools uv run pytest -q -p no:cacheprovider -p which_steps_ran

`PYTHONPATH` and not pytest's own `pythonpath` setting: `-p` is resolved during
preparse, before an `-o pythonpath=` has been applied, so the plugin would not
be importable yet.

Run it over the WHOLE suite. Over a subset it reports every kind the subset
does not touch, which is true and useless.

**Why this exists.** On 2026-08-25 a column rename broke `llm.extract` and
1167 green tests said nothing: every test that mentioned the kind BUILT a graph
containing one — model lists, fingerprint freezes, graph validation — and none
ever dispatched it. Measuring it turned "there are probably more" into nine of
thirty, which is a different conversation.

**Why measuring beats grepping.** The sweep that missed the break was
`grep -n "\bpages\b" ... | grep -v "page_no\|_pages\|pages of\|pages,"`, and
the line it hid was `SELECT id, filename, doc_type, pages, native_chars FROM
files` — the exclusion filter contained `pages,`. That is not carelessness,
that is what exclusion filters do. A wrapper cannot be fooled by a spelling.

**Reading the output.** A kind with no dispatch is not automatically a gap:

  * `source.documents` and `merge` are pass-throughs with no body.
  * A plugin's kinds are exercised at their HANDLER in the plugin's own suite;
    the remote executor is the transport, not the unit.
  * A kind whose model is about to move is better left uncovered than pinned.

Everything else is a step that nobody runs until a corpus does.
"""
import json
import os

SEEN: set[str] = set()

#: Where to write the raw list, for diffing two runs. Optional — without it the
#: report goes to the terminal only.
OUT = os.environ.get("STEPS_RAN_OUT")


def pytest_configure(config):
    from mpa_corpus import runner

    original = runner.run

    def probed(conn, pipeline, node, item_ids, *a, **kw):
        SEEN.add(node["kind"])
        return original(conn, pipeline, node, item_ids, *a, **kw)

    runner.run = probed


def pytest_sessionfinish(session, exitstatus):
    from mpa_corpus import nodes as node_types, testing

    # The registry is per-process and a suite resets it constantly, so ask for
    # the shape a deployment has: the engine's own kinds plus a file plugin's.
    testing.enable_pdf_plugin()
    kinds = set(node_types.NODE_TYPES)
    never = sorted(kinds - SEEN)

    if OUT:
        with open(OUT, "w") as fh:
            json.dump(sorted(SEEN), fh)

    write = session.config.get_terminal_writer().line
    write("")
    write(f"node kinds dispatched: {len(kinds) - len(never)} of {len(kinds)}")
    for kind in never:
        nt = node_types.get(kind)
        write(f"  never run: {kind:<24} "
              f"{'(plugin) ' if nt.plugin else ''}{nt.group}")
