"""Who holds a file's bytes — the seam, with one provider on the inside of it.

Whether and where a file is stored is not a property of the corpus, it is a
DECISION, and that decision is a plugin's to make: a PDF under a configurable
size lives in the platform, an `.exe` never does, and a third provider keeps
only a reference to a file that stays on a departmental server. A plugin whose
manifest declares `storage` is registered here like any other provider
(`plugins.enable`), and the directory plugin is one. The shape they fill:

  * a provider is named, and its name is what `files.storage_plugin` records,
  * a provider DECLARES what it accepts (content type, size) and with what
    priority, so the host can route a new file without asking anybody —
    deterministically, and readably in a log,
  * bytes go in and out through the provider, never past it.

One provider is always registered: `BlobStorage`, over the blob store this tool
already runs. It accepts everything at priority zero, which is what makes it the
fallback anything with an opinion outranks.

The registry is process-wide and filled at startup, like `runtime.configure()`.
It holds no `MPA_*` and reaches for no host module: a provider arrives already
built.
"""
from __future__ import annotations

from typing import Iterator, Protocol, runtime_checkable

#: A provider that accepts a file returns a priority; higher wins, and ties
#: fall to the name so the choice is never arbitrary. The built-in provider
#: sits at zero so anything with an opinion outranks it.
FALLBACK_PRIORITY = 0


@runtime_checkable
class StorageProvider(Protocol):
    """One place bytes can live."""

    #: What `files.storage_plugin` records. Stable — it is written into rows.
    id: str

    def accepts(self, content_type: str, size: int | None,
                name: str = "") -> int | None:
        """Priority for this file, or None to decline it.

        Declarative on purpose: the host routes without a round trip, and a
        placement is explainable after the fact from the provider list alone.
        `name` is the file's leaf name, so a rule can be about an extension
        the content type does not distinguish — `.xlsx` and `.docx` are both
        zip archives to anything that only looks at bytes."""

    def put(self, ref: str, data: bytes) -> None: ...
    def read(self, ref: str) -> bytes: ...
    def stream(self, ref: str, chunk: int = 1 << 20) -> Iterator[bytes]: ...
    def exists(self, ref: str) -> bool: ...
    def delete(self, ref: str) -> None: ...

    #: OPTIONAL. `{"size": int, "revision": str}` or None. A provider that does
    #: not offer it is never reconciled — see `BlobStorage.head`.

    #: OPTIONAL. `stream_range(ref, start, length, chunk) -> Iterator | None`
    #: — a slice of the bytes without transferring what lies before it. What a
    #: viewer's range request needs from a store it cannot seek in cheaply
    #: otherwise; None (or no method) and the host reads past the head.

    #: OPTIONAL. `size(ref) -> int | None` — the byte length, CHEAPLY. What it
    #: buys is a range request: a viewer that can ask for the last kilobyte of
    #: a hundred-megabyte scan does not download the other ninety-nine. A
    #: provider that would have to transfer the object to answer must not
    #: implement it — `head()` already hashes, and one hash per page turn is
    #: worse than no ranges at all.


#: The id of the provider that is the host's OWN blob store.
#:
#: Not a privileged case and not a fallback written into a branch: it goes
#: through `register()` like a storage plugin's, `get()` cannot tell the two
#: apart, and `accepts()` puts it last so anything that states a claim wins.
#: What it is, is a NAME — and it is written into `files.storage_plugin` for
#: every row a deployment already has, which is why it is a constant three
#: modules import rather than a literal three modules spell.
HOST_PROVIDER = "builtin"


class BlobStorage:
    """The built-in provider: the host's own blob store, key = `storage_ref`.

    Accepts everything at the fallback priority. That is the whole placement
    policy of stage 1 — and it is deliberately the least opinionated one, so
    every provider added later takes precedence simply by saying so."""

    def __init__(self, blobs, provider_id: str = HOST_PROVIDER) -> None:
        self.id = provider_id
        self._blobs = blobs

    def accepts(self, content_type: str, size: int | None,
                name: str = "") -> int | None:
        return FALLBACK_PRIORITY

    def put(self, ref: str, data: bytes) -> None:
        self._blobs.put(ref, data)

    def read(self, ref: str) -> bytes:
        return self._blobs.read(ref)

    def stream(self, ref: str, chunk: int = 1 << 20) -> Iterator[bytes]:
        return self._blobs.stream(ref, chunk)

    def stream_range(self, ref: str, start: int, length: int,
                     chunk: int = 1 << 20) -> Iterator[bytes] | None:
        """`length` bytes from `start`, when the store can seek; None when it
        cannot, and the caller reads past the head as before. Both shipped
        stores can — `local` seeks, `s3` sends the range on."""
        ask = getattr(self._blobs, "stream_range", None)
        return ask(ref, start, length, chunk) if callable(ask) else None

    def size(self, ref: str) -> int | None:
        """The byte length. Both shipped stores answer without transferring —
        `local` stats the file, `s3` heads the key — which is what makes a range
        request over a rendition worth offering. An absent key is None, not an
        error: the caller then serves what it can rather than refusing."""
        ask = getattr(self._blobs, "size", None)
        return ask(ref) if callable(ask) else None

    def exists(self, ref: str) -> bool:
        return self._blobs.exists(ref)

    def delete(self, ref: str) -> None:
        self._blobs.delete(ref)

    def head(self, ref: str) -> dict | None:
        """Size and revision, for reconciliation. A blob store that predates
        this question answers None, and a provider that cannot name its
        revision is simply never reconciled — which is the safe direction: no
        revision means no change is ever adopted, and no derived data is ever
        dropped on a guess."""
        ask = getattr(self._blobs, "head", None)
        return ask(ref) if callable(ask) else None


# --- a provider that lives in a plugin ---------------------------------------

def _matches(rule: dict, content_type: str, size: int | None, name: str) -> bool:
    """Does one declared `accepts` rule cover this file?

    Every clause a rule leaves out is a clause it does not care about. A rule
    with no `content_types` takes any type; one with no `max_size` takes any
    size. That is what makes "everything else, by reference" a one-line rule
    rather than an enumeration of what exists."""
    types = rule.get("content_types")
    if types:
        if not any(_type_matches(pattern, content_type) for pattern in types):
            return False
    patterns = rule.get("path_patterns")
    if patterns:
        import fnmatch
        if not any(fnmatch.fnmatch(name.lower(), p.lower()) for p in patterns):
            return False
    if size is not None:
        maximum = rule.get("max_size")
        minimum = rule.get("min_size")
        if maximum is not None and size > int(maximum):
            return False
        if minimum is not None and size < int(minimum):
            return False
    return True


def _type_matches(pattern: str, content_type: str) -> bool:
    """`application/pdf`, or `image/*`, or `*`."""
    pattern = (pattern or "").strip().lower()
    value = (content_type or "").strip().lower()
    if pattern in ("", "*", "*/*"):
        return True
    if pattern.endswith("/*"):
        return value.startswith(pattern[:-1])
    return pattern == value


class PluginStorage:
    """`StorageProvider` over the plugin transport.

    The placement rules are DECLARED in the manifest and evaluated here, so
    routing a new file costs no round trip and a placement can be explained
    from the manifest alone. A plugin that needs a real decision may still
    expose `POST /placement`; the declarative rule is the default and the
    dynamic hook the exception, because a policy you can read beats a policy
    you have to ask about.

    Bytes go through the host on their way in and out. That is not a detour —
    it is the reason there is exactly one place where access to the corpus is
    decided.
    """

    def __init__(self, plugin_id: str, rules: list[dict], transport,
                 endpoint: str = "/content", dynamic: bool = False) -> None:
        self.id = plugin_id
        self.rules = list(rules or ())
        self.endpoint = endpoint or "/content"
        self.dynamic = dynamic
        self._transport = transport

    def accepts(self, content_type: str, size: int | None,
                name: str = "") -> int | None:
        best: int | None = None
        for rule in self.rules:
            if not _matches(rule, content_type, size, name):
                continue
            priority = int(rule.get("priority", FALLBACK_PRIORITY))
            best = priority if best is None else max(best, priority)
        if best is not None:
            return best
        if not self.dynamic:
            return None
        # The exception: a plugin that says its policy cannot be written down.
        # A transport failure here is a decline, not a crash — placement runs
        # on an upload, and one plugin being down must not stop a file being
        # stored by somebody else.
        try:
            answer = self._transport.invoke(
                self.id, "/placement",
                {"content_type": content_type, "size": size, "name": name})
        except Exception:      # noqa: BLE001
            return None
        priority = answer.get("priority")
        return int(priority) if priority is not None else None

    # -- bytes ----------------------------------------------------------------

    def put(self, ref: str, data: bytes) -> None:
        self._transport.put_bytes(self.id, f"{self.endpoint}/{ref}", data)

    def read(self, ref: str) -> bytes:
        return b"".join(self.stream(ref))

    def stream(self, ref: str, chunk: int = 1 << 20) -> Iterator[bytes]:
        return self._transport.get_bytes(self.id, f"{self.endpoint}/{ref}",
                                         chunk=chunk)

    def stream_range(self, ref: str, start: int, length: int,
                     chunk: int = 1 << 20) -> Iterator[bytes] | None:
        """`length` bytes from `start`, where the transport can ask for a span
        (`get_range`, a directory agent's channel); None otherwise, and the
        caller reads past the head as before."""
        ask = getattr(self._transport, "get_range", None)
        if not callable(ask):
            return None
        return ask(self.id, f"{self.endpoint}/{ref}", start, length,
                   chunk=chunk)

    def exists(self, ref: str) -> bool:
        try:
            return self.head(ref) is not None
        except Exception:      # noqa: BLE001
            return False

    def delete(self, ref: str) -> None:
        self._transport.delete_bytes(self.id, f"{self.endpoint}/{ref}")

    def head(self, ref: str) -> dict | None:
        """Size and revision without the bytes — what the reconciliation loop
        asks so it can notice a changed file without downloading every file in
        the corpus to find out.

        None means the plugin ANSWERED and does not have it. A plugin that did
        not answer raises, and the difference is the whole point: reconciliation
        marks a file missing on the first and does nothing at all on the second,
        so a plugin restarting does not mark its entire share as gone."""
        return self._transport.head_bytes(self.id, f"{self.endpoint}/{ref}")


# --- the registry ------------------------------------------------------------

_PROVIDERS: dict[str, StorageProvider] = {}


def register(provider: StorageProvider) -> None:
    """Make a provider available for placement and for reading back. Replacing
    an id is allowed — a host reconfigures, and a stale provider under a live
    id would serve bytes from the wrong place."""
    _PROVIDERS[provider.id] = provider


def unregister(provider_id: str) -> None:
    """Take a provider out. Rows that name it stay — and reading one now raises
    with its name in the message, which is the honest outcome: the bytes are
    somewhere, and that somewhere is no longer configured."""
    _PROVIDERS.pop(provider_id, None)


def registered() -> dict[str, StorageProvider]:
    return dict(_PROVIDERS)


def reset() -> None:
    """Empty the registry — for tests and for a host that reconfigures."""
    _PROVIDERS.clear()


def get(provider_id: str) -> StorageProvider:
    """The provider a stored row names. A missing one is an error and not an
    empty result: the bytes exist somewhere, and silently reading zero of them
    is how a corpus goes quiet without anybody noticing."""
    try:
        return _PROVIDERS[provider_id]
    except KeyError:
        raise LookupError(
            f"no storage provider '{provider_id}' registered"
            f" (have: {sorted(_PROVIDERS)})") from None


def place(content_type: str, size: int | None = None,
          name: str = "") -> StorageProvider | None:
    """Which provider takes a new file of this type, size and name — None if
    the file is not to be stored at all, which is a legitimate answer (`.exe`
    is accepted into the tree and never into the platform).

    Highest declared priority wins; a tie falls to the provider id, so the
    choice is deterministic and a placement can be explained after the fact
    from the provider list alone rather than from what happened to be asked
    first."""
    ranked = []
    for provider_id, provider in _PROVIDERS.items():
        try:
            priority = provider.accepts(content_type, size, name)
        except TypeError:
            # A provider written against the earlier two-argument signature.
            priority = provider.accepts(content_type, size)
        if priority is not None:
            ranked.append((priority, provider_id))
    if not ranked:
        return None
    return _PROVIDERS[max(ranked)[1]]


# --- reading a stored file ---------------------------------------------------

def read(row) -> bytes:
    """The bytes of a `files` row, from whoever holds them."""
    return get(row["storage_plugin"]).read(row["storage_ref"])


def stream(row, chunk: int = 1 << 20) -> Iterator[bytes]:
    return get(row["storage_plugin"]).stream(row["storage_ref"], chunk)


def exists(row) -> bool:
    if not row["storage_plugin"] or not row["storage_ref"]:
        return False
    return get(row["storage_plugin"]).exists(row["storage_ref"])
