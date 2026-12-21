"""The gateway proxies every API path, whatever its file extension.

nginx tries REGEX locations before prefix ones and a match ends the search, so
a `location ~ \\.mjs$` catches `/api/plugins/pdf/ui/pdf.worker.mjs` too — and
serves it from the static root, where nothing of the sort exists. The backend
never sees the request; nginx answers 404.

Seen on 2026-08-26: the PDF reader logged "Setting up fake worker" on every
report and rendered on the main thread, because its worker moved into the
plugin when the reader did (2026-08-23) and has been served under `/api/` ever
since. The regex was written when the worker was part of the application's own
bundle, where it was right.

`^~ /api/` is the fix and this is the guard: the API prefix must outrank every
regex location, because what the backend serves is the backend's to name —
including its media types, which is the only thing the regex was ever for.
"""
from __future__ import annotations

import re
from pathlib import Path

TEMPLATE = (Path(__file__).resolve().parents[3]
            / "js" / "app" / "deploy" / "nginx.conf.template")

_LOCATION = re.compile(r"^\s*location\s+(\S+)(?:\s+(\S+))?\s*\{", re.M)


def _locations() -> list[tuple[str, str]]:
    """(modifier, pattern) for every location block, `("", path)` for a plain
    prefix one."""
    out = []
    for first, second in _LOCATION.findall(TEMPLATE.read_text(encoding="utf-8")):
        out.append((first, second) if second else ("", first))
    return out


def test_the_template_is_there():
    assert TEMPLATE.is_file(), TEMPLATE


def test_the_api_prefix_outranks_every_regex_location():
    locations = _locations()
    regexes = [pattern for modifier, pattern in locations
               if modifier in ("~", "~*")]
    api = [modifier for modifier, pattern in locations if pattern == "/api/"]

    assert api, "the gateway must proxy /api/"
    if regexes:
        assert api == ["^~"], (
            f"regex locations {regexes} are tried before a plain prefix, so "
            f"one of them will swallow an API path sooner or later")


def test_the_mjs_rule_is_still_there_for_the_applications_own_bundle():
    """Removing the regex would fix the API and break the app: nginx's
    mime.types does not know `.mjs`, and a browser refuses a module script
    served as application/octet-stream."""
    text = TEMPLATE.read_text(encoding="utf-8")
    assert "\\.mjs$" in text
    assert "default_type text/javascript" in text
