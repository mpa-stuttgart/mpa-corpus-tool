"""The files a browser module is allowed to bring with it.

One file was enough while a plugin's surface was a list. It stopped being
enough the moment a viewer had to DECODE something: a decoder that runs off the
main thread is by definition a second file, and the WASM it loads is a third.
So a plugin may ship a directory beside its module, and the host serves it
under its own origin next to that module.

Two rules, and both are about the fact that these bytes end up on the HOST's
origin:

  * **A kind that is not on the list is not served.** Not because a plugin's
    module is untrusted — it already runs in the host's page with everything
    that implies — but because the mistakes this catches are accidents rather
    than attacks: a build that sweeps its whole source tree into the output, a
    `.env` next to a font, an `index.html` that turns a plugin's asset
    directory into a second application at the host's address.
  * **A path that leaves the directory is not a path.** Checked after
    resolution, not by looking for `..` in the text: `%2e%2e`, a symlink and a
    Windows separator are all the same request, and only the resolved answer
    tells them apart.

The list is deliberately about MEDIA and CODE that a viewer needs to draw. It
is not a general file server, and a plugin that wants to hand somebody a
document has a content endpoint for that.
"""
from __future__ import annotations

from pathlib import Path

#: Extension → what it is served as. A kind not in here is not served at all.
MEDIA_TYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".wasm": "application/wasm",
    ".map": "application/json; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".bcmap": "application/octet-stream",
    ".pfb": "application/octet-stream",
    ".txt": "text/plain; charset=utf-8",
}


class AssetError(Exception):
    """A path that will not be served, with the reason as a code the caller
    maps to a status: `escapes`, `kind`, `missing`."""

    def __init__(self, code: str, path: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.path = path


def media_type(name: str) -> str | None:
    """What a file of this name is served as, or None for a kind not served."""
    return MEDIA_TYPES.get(Path(name).suffix.lower())


def resolve(root: Path, path: str) -> Path:
    """The file `path` names inside `root`, or an `AssetError` saying why not.

    `root` is resolved too. A plugin whose asset directory is itself reached
    through a symlink is ordinary — an editable install, a build output linked
    into place — and comparing an unresolved root against a resolved child
    would refuse every one of those."""
    base = Path(root).resolve()
    if not path or path.endswith("/"):
        raise AssetError("missing", path)
    target = (base / path).resolve()
    # `is_relative_to` and not a string prefix: `/srv/ui-secrets` starts with
    # `/srv/ui` as text and is a different directory.
    if not target.is_relative_to(base):
        raise AssetError("escapes", path)
    if media_type(target.name) is None:
        raise AssetError("kind", path)
    if not target.is_file():
        raise AssetError("missing", path)
    return target
