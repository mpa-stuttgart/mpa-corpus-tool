"""What a step needs on the MACHINE before it can run at all.

A probe is registered under a NAME, a node type says which name it needs
(``NodeType.requires``), and the scheduler asks. Nothing in the loop knows what
any of them are. Before that, the one built-in kind that needed a binary
installed (Tesseract) was named in the scheduler's main loop by kind, probed
every cycle, and published under a field of its own; the next kind that needed
something installed would have added a second of each.

**Two sources, one question.** A name with no prefix is the engine's own and is
answered by a probe registered at the bottom of this module. A namespaced one
(``pdf/tesseract``) belongs to a plugin, which is the only thing that can
answer it — the binary is installed where the PLUGIN runs, which is another
container and possibly another machine. Those answers arrive through
``@plugin.readiness`` and are registered here by ``plugins.set_readiness``, so
the scheduler asks one function either way and a plugin's step is held back for
the same reason and with the same word (``not_ready``) as a built-in one.

That the two halves are declared separately — a node says what it needs, a
report says what is there — is the point. Reporting alone gives a status page a
red line; naming it on the node is what stops three thousand files being handed
to a step that will fail every one of them.

Two rules:

* **A probe answers about the machine, not about the work.** "Is Tesseract on
  the PATH" belongs here; "is there anything to OCR" is the scheduler's own
  question and is answered from the derivation.
* **A probe that raises is a "no".** It runs inside the scheduler's tick, and a
  missing binary must not be able to stop the loop that would have scheduled
  every other step.

Answers are cached for {@link TTL} seconds: this is asked once per node per
tick, and what it measures changes when somebody installs something — not
between two ticks.
"""
from __future__ import annotations

import threading
import time
from typing import Callable

#: How long an answer stands. Short enough that installing a binary takes
#: effect while the worker runs, long enough that a twenty-node pipeline does
#: not shell out twenty times a tick.
TTL = 30.0

_lock = threading.Lock()
_probes: dict[str, Callable[[], bool]] = {}
_cache: dict[str, tuple[float, bool]] = {}


def register(name: str, probe: Callable[[], bool]) -> None:
    """Declare how to find out whether `name` is available here."""
    with _lock:
        _probes[name] = probe
        _cache.pop(name, None)


def unregister(name: str) -> None:
    """Forget how to answer about `name` — back to "nobody can say", which
    reads as available.

    What a plugin last reported is LIVE state and stops being an answer the
    moment the plugin cannot be asked (`plugins.set_readiness(None)`). Keeping
    the last verdict would make "the service restarted" indistinguishable from
    "the binary is gone", and the first of those must not hold a step back for
    ever."""
    with _lock:
        _probes.pop(name, None)
        _cache.pop(name, None)


def available(name: str, *, now: float | None = None) -> bool:
    """Is `name` usable on this machine? An unregistered name is available —
    a requirement nobody knows how to check is not a reason to hold work back,
    and the step itself will say so if it is wrong."""
    if not name:
        return True
    now = time.monotonic() if now is None else now
    with _lock:
        probe = _probes.get(name)
        cached = _cache.get(name)
    if probe is None:
        return True
    if cached is not None and now - cached[0] < TTL:
        return cached[1]
    try:
        answer = bool(probe())
    except Exception:      # noqa: BLE001 — see the module docstring
        answer = False
    with _lock:
        _cache[name] = (now, answer)
    return answer


def snapshot() -> dict[str, bool]:
    """Every registered capability and whether it is there, for the status
    display. Uses the same cache, so asking costs nothing extra."""
    with _lock:
        names = list(_probes)
    return {name: available(name) for name in names}


def forget() -> None:
    """Drop the cached answers. For tests, and for a machine that has just had
    something installed and should not wait out the TTL."""
    with _lock:
        _cache.clear()


# --- What the engine's own kinds need ----------------------------------------
#
# Nothing, since 2026-08-24. There was one probe here, for Tesseract, because
# one built-in kind needed the binary: `ocr.tesseract`, which is the PDF
# plugin's `searchable` now and reports on its own installation
# (`pdf/tesseract`) from the container the binary is actually in — which is
# where the question always belonged, and not where the scheduler runs.
#
# `layout.paddle` can still reach for Tesseract, in its `tesseract_regions`
# engine, and deliberately does not name it here: what it needs depends on a
# PARAMETER, and a requirement that is true for one setting of a step and false
# for another is not a property of the kind. It raises with the reason instead.
# The module stays because a built-in kind that needs something installed is a
# thing that will exist again, and because it is the door a plugin's answers
# come in through (`plugins.set_readiness`).
