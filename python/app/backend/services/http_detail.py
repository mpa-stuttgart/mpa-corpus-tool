"""What the other end said, read out of the body of an error answer.

`urllib.error.HTTPError.__str__` is the status line and nothing else — "HTTP
Error 500: Internal Server Error" — and that is the string that reaches the
operator as a step's reason, in a run's error list and in a log. The sentence
that would name the failure is in the BODY, and nobody reads it unless it is
read here.

Two shapes, because the two ends fail differently:

- `detail(exc)` returns the sentence, for a caller that wraps the failure in an
  error of its own. The plugin doors do: another service's error is not this
  process's HTTP error, and saying so as one invites a handler to treat it as
  one.
- `spoken(exc)` folds the sentence into `reason` and hands back the SAME
  exception. The model doors do: their callers branch on `exc.code` to tell a
  cold start (502/503/504, wake and retry) from a refusal, and wrapping would
  take the cold-start patience away.

Neither ever raises. Both run while another error is being reported, and a
failure to read a failure would replace the interesting one.
"""
from __future__ import annotations

import json
import urllib.error

#: Enough of the body to name the failure, not enough to put a stack trace or
#: an HTML error page into a database column.
LIMIT = 300


def detail(exc: urllib.error.HTTPError) -> str:
    """The sentence the other end wrote: a JSON `detail`/`error`, else the raw
    body, else the reason from the status line."""
    try:
        body = exc.read()
    except Exception:      # noqa: BLE001 -- see the module docstring
        return exc.reason or ""
    try:
        parsed = json.loads(body.decode("utf-8"))
    except Exception:      # noqa: BLE001
        text = body.decode("utf-8", "replace")[:LIMIT].strip()
        return text or (exc.reason or "")
    if isinstance(parsed, dict):
        said = parsed.get("detail") or parsed.get("error") or parsed
        return str(said)[:LIMIT]
    return str(parsed)[:LIMIT]


def spoken(exc: urllib.error.HTTPError) -> urllib.error.HTTPError:
    """The same exception, with the body folded into the status line.

    Written to `msg`, which is what `__str__` renders and what `reason` reads;
    `reason` is a read-only property over it. The type, the code and the
    headers are untouched, so every handler that branches on them keeps
    working — only `str(exc)` gains the sentence. Reading consumes the body,
    which is why this is the one place that reads it."""
    said = detail(exc)
    if said and said != exc.msg:
        exc.msg = f"{exc.msg}: {said}" if exc.msg else said
    return exc
