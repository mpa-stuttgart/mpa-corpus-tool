"""Routes: /api/admin/pipelines and /api/admin/pipeline/* — the analysis graph.

Backs the pipeline editor (`js/app/src/components/pipelines/`). The graph, its
parameters AND its canvas layout live here in the index, so the drawing belongs
to the pipeline instead of to one browser session and stays editable after the
fact — reopening the editor on another machine shows the same picture.

Two things are deliberately separate from saving:

  * `POST .../validate` — the problems a graph has (cycle, unwired outcome,
    unknown placeholder in a prompt). A draft stays saveable while it is
    incomplete; only activation demands a clean graph.
  * `POST .../preview` — what a change would COST before it is made: which steps
    get a new fingerprint and how many stored results the new step is missing.
    That number is the whole point of keying results by step, and it is what a
    person needs before touching a prompt that 13.131 descriptions hang off.

`POST .../dry-run` runs a single node on one real item and returns the prompt
verbatim plus the answer, storing nothing. Editing a prompt blind is how bad
prompts reach a corpus.

Guarded by deps.require_machine (2026-10-15): a group's admins run their
group's pipelines, the global admin every one.

The routes are split by topic into the modules of this package. All of them
register on one router (`_common.router`), and the modules are imported here
in the order their routes were declared, so every URL and the order they match
in stay as they were. Every name of every module is re-exported, so
`backend.api.routes.pipelines.<name>` keeps answering.
"""
from __future__ import annotations

from . import (_common, editing, runs, items, failures, review,  # noqa: I001
               results, trace, vectors, recompute, demand, lifecycle)

_MODULES = (_common, editing, runs, items, failures, review, results, trace,
            vectors, recompute, demand, lifecycle)
_MODULE_NAMES = {m.__name__.rsplit(".", 1)[-1] for m in _MODULES}

for _module in _MODULES:
    globals().update({name: value for name, value in vars(_module).items()
                      if not name.startswith("__")
                      and name not in _MODULE_NAMES
                      and name != "require_machine"})

# The real admission, on the package: `_common.require_machine` reads it here
# at call time, so whoever replaces it here replaces it for every route.
from backend.api.deps import require_machine  # noqa: E402,F401
