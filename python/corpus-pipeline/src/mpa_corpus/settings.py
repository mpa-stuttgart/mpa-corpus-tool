"""The operating switches the engine reads while it runs.

Not configuration: what a step DOES is a node's parameters, held in the graph
and fingerprinted into its results. What is here is changed by a person during
a run, takes effect without a restart, and changes nothing about any result —
so it is read from the host every time rather than captured at startup. A host
without a settings port gets the defaults below, which are the "nothing is
paused" case.

The line between the two is worth keeping: an OCR language and a set of models
lived here once, and both were a second answer to a question the graph already
answered per node.
"""
from __future__ import annotations

from typing import Any

from mpa_corpus import runtime

# The keys the engine reads, with the values that mean "nothing is paused and
# nothing has been chosen yet". A host's settings port normally answers instead;
# these are what a host without one gets.
DEFAULTS = {
    # "1" = hold every step that spends a model, so the GPU goes to the live
    # chat. Which steps those are is a property of the KIND
    # (`NodeType.model_param`) — everything that needs no model carries on.
    "models_paused": "0",
    "background_paused": "0",
    "active_pipeline_id": "",   # empty = the oldest pipeline is the primary one
    "active_run_id": "",        # empty = the primary pipeline's head
    # An operator's analysis levels as JSON (`aspects.LEVELS_SETTING`); empty =
    # the seed's (`graph.SEED_LEVELS`).
    "aspect_levels": "",
    # Model tags as JSON `{name: model}` (`mpa_corpus.model_tags`); empty =
    # none defined.
    "model_tags": "",
}


def _port():
    return runtime.current().settings if runtime.configured() else None


def get_setting(key: str, conn: Any = None) -> str:
    port = _port()
    if port is None:
        return DEFAULTS.get(key, "")
    return port.get_setting(key, conn)


def get_settings(conn: Any = None) -> dict[str, str]:
    port = _port()
    if port is None:
        return dict(DEFAULTS)
    return port.get_settings(conn)


def set_setting(key: str, value: str, conn: Any = None) -> None:
    port = _port()
    if port is None:
        return
    port.set_setting(key, value, conn)
