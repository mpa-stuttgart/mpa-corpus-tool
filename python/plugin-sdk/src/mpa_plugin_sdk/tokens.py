"""Model tokens per item: what one item spent on models, said on its line.

A group sees the tokens its pipeline spent (`docs/develop/usage.md`). The
host cannot tell whose an HTTP call to its model door was — several replicas
answer that door, and only one of them runs the slice — but the item can: it
knows it made the call. So the tokens travel with the item, like its CPU
(`cpu.py`): the run loop opens a `Tally` per item (`cpu.metered`, `counting`), every model
call made for the item is charged to it, and the item's result line carries
the sum as `tokens`. The host applies the line on the replica that runs the
slice and books the tokens for the group of the item's own file.

**Calls through the host's model door** (`Step.chat`) are charged by the SDK
itself: the door answers what the call spent (`usage`), and a request made
while a tally is open carries `ACCOUNTED` so that the door does not book the
same call a second time. A request without it (no tally, or an older SDK) is
booked by the door, as before.

**Models reached another way** — a service the plugin's deployment runs that
itself calls a model — are charged with `charge_tokens`; what is only
estimated says so (`estimated=True`), and the usage view shows it as such.

Never in the way: charging never raises, and outside an item it is a no-op.
"""
from __future__ import annotations

import contextlib
import contextvars
import logging
import threading
from typing import Iterator

_log = logging.getLogger(__name__)

#: The header a model-door request carries when its tokens travel with the
#: item, so the door does not book the call itself.
ACCOUNTED = "X-Mpa-Accounted"
#: Its one value.
BY_ITEM = "item"


class Tally:
    """The model calls charged to one item, per model, service and whether
    the count is an estimate."""

    __slots__ = ("_by", "_lock")

    def __init__(self) -> None:
        #: (model, service, estimated) -> [prompt, completion, calls]
        self._by: dict[tuple[str, str, bool], list[int]] = {}
        # Charged from the item's thread, or a thread it fanned out to.
        self._lock = threading.Lock()

    def charge(self, model: str, service: str, prompt: int, completion: int,
               calls: int, estimated: bool) -> None:
        key = (model, service, estimated)
        with self._lock:
            got = self._by.setdefault(key, [0, 0, 0])
            got[0] += prompt
            got[1] += completion
            got[2] += calls

    def lines(self) -> list[dict]:
        """The tally as the result line's `tokens`."""
        with self._lock:
            return [{"model": m, "service": s, "prompt_tokens": v[0],
                     "completion_tokens": v[1], "calls": v[2],
                     **({"estimated": True} if est else {})}
                    for (m, s, est), v in self._by.items()]


_tally: contextvars.ContextVar[Tally | None] = contextvars.ContextVar(
    "mpa_token_tally", default=None)


def active() -> bool:
    """Whether a model call made here is charged to an item."""
    return _tally.get() is not None


def _count(value) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return max(0, int(value))


def charge_tokens(model: str | None, service: str | None, prompt,
                  completion, *, estimated: bool = False,
                  calls: int = 1) -> None:
    """Charge one model call (or `calls` of them) to the item being worked
    on: `prompt` tokens read, `completion` tokens written. `service` may be
    empty — the host names it from the model then. `estimated` marks counts
    that were not reported by the model's server. A no-op outside an item;
    never raises."""
    tally = _tally.get()
    if tally is None:
        return
    try:
        tally.charge(str(model or ""), str(service or ""), _count(prompt),
                     _count(completion), max(1, _count(calls)),
                     bool(estimated))
    except Exception as exc:                                  # noqa: BLE001
        _log.debug("tokens of a %s call not charged: %s", model, exc)


def charge_answer(usage) -> None:
    """Charge what the host's model door said a call spent (`usage`: a list
    of `{model, service, prompt_tokens, completion_tokens, calls}`). Whatever
    is not that shape is ignored."""
    if not isinstance(usage, list):
        return
    for entry in usage:
        if isinstance(entry, dict):
            charge_tokens(entry.get("model"), entry.get("service"),
                          entry.get("prompt_tokens"),
                          entry.get("completion_tokens"),
                          calls=entry.get("calls") or 1)


@contextlib.contextmanager
def counting(tally: Tally | None = None) -> Iterator[Tally]:
    """Charge the model calls of the block to `tally` (a fresh one when
    None)."""
    tally = tally if tally is not None else Tally()
    token = _tally.set(tally)
    try:
        yield tally
    finally:
        _tally.reset(token)


def shares(lines: list[dict], parts: int) -> list[list[dict]]:
    """`lines` divided over `parts` items, in whole numbers that add up
    (the first items take the remainder) — for a slice handler, whose tokens
    are known only for the batch as a whole."""
    if parts <= 0:
        return []
    out: list[list[dict]] = [[] for _ in range(parts)]
    for line in lines:
        for i in range(parts):
            share = {k: (v // parts + (1 if i < v % parts else 0))
                     if k in ("prompt_tokens", "completion_tokens", "calls")
                     else v for k, v in line.items()}
            if share["prompt_tokens"] or share["completion_tokens"] \
                    or share["calls"]:
                out[i].append(share)
    return out


__all__ = ["ACCOUNTED", "BY_ITEM", "Tally", "active", "charge_answer",
           "charge_tokens", "counting", "shares"]
