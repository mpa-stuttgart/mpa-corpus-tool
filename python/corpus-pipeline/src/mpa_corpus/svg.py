"""An icon from a manifest, made safe to put in a page.

A plugin declares the icon for its file type as an SVG string, and the browser
renders it inline — which is the only way an icon takes the host's colour and
the host's theme. Inline means `v-html`, and `v-html` means the string is
parsed as markup by the page that already holds the session cookie. An SVG is
not a picture format for this purpose; it is a document format that can carry
`<script>`, event-handler attributes, SMIL animations that assign to `href`,
external references that fetch, and `javascript:` URLs.

So nothing a plugin sends is passed through. This parses the icon and rebuilds
it from an ALLOWLIST of elements and attributes — anything not named here does
not survive, including anything invented after this was written. That direction
is the whole point: a denylist protects against the attacks somebody thought
of, an allowlist against the ones they did not.

Refused outright (rather than stripped) is anything that cannot be an
accident: an icon that does not parse, one that is not an `<svg>` at all, and
one larger than an icon has any business being. A plugin whose icon is refused
is told so; its other contributions stand.
"""
from __future__ import annotations

import re
from xml.etree import ElementTree

#: Bigger than any icon and small enough that a manifest cannot become a
#: payload. Checked before parsing, because parsing is the expensive part.
MAX_BYTES = 16 * 1024

SVG_NS = "http://www.w3.org/2000/svg"

#: Elements that draw, group or describe. `use`, `image`, `foreignObject`,
#: `script`, `style` and the whole SMIL family (`animate`, `set`,
#: `animateTransform`) are absent on purpose — each is a way to reach outside
#: the icon: at another document, at the network, at the DOM, or at an
#: attribute this module has just finished vetting.
ELEMENTS = frozenset({
    "svg", "g", "title", "desc", "defs", "symbol",
    "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
    "linearGradient", "radialGradient", "stop",
    "clipPath", "mask", "text", "tspan",
})

#: Attributes that describe geometry, paint or text. No `style` (it can carry
#: `url(...)`), no `href`/`xlink:href` (it can leave the document), nothing
#: beginning with `on`.
ATTRIBUTES = frozenset({
    "id", "class", "viewBox", "preserveAspectRatio", "xmlns",
    "width", "height", "x", "y", "x1", "y1", "x2", "y2",
    "cx", "cy", "r", "rx", "ry", "d", "points", "transform",
    "fill", "fill-opacity", "fill-rule", "clip-rule", "clip-path", "mask",
    "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin",
    "stroke-dasharray", "stroke-dashoffset", "stroke-opacity",
    "opacity", "offset", "stop-color", "stop-opacity",
    "gradientUnits", "gradientTransform", "spreadMethod",
    "font-size", "font-family", "font-weight", "text-anchor",
    "dominant-baseline", "letter-spacing",
})

#: Attribute values that reach out of the document even on an allowed
#: attribute — `fill="url(http://…)"` fetches, `clip-path="url(#…)"` does not.
_EXTERNAL = re.compile(r"url\(\s*['\"]?(?!#)", re.IGNORECASE)
_SCHEME = re.compile(r"(javascript|data|vbscript)\s*:", re.IGNORECASE)


class IconError(ValueError):
    """An icon the host will not put in a page, with the reason."""


def _local(tag) -> str:
    """`{http://www.w3.org/2000/svg}path` -> `path`; a bare tag unchanged."""
    if not isinstance(tag, str):
        return ""          # a comment or processing instruction
    return tag.rsplit("}", 1)[-1]


def _clean_value(name: str, value: str) -> str | None:
    if _SCHEME.search(value) or _EXTERNAL.search(value):
        return None
    return value


def _clean(node, depth: int = 0):
    """One element, rebuilt from what is allowed. Returns None when the element
    itself is not."""
    if depth > 32:
        # An icon is not a tree of that depth; a hand-made one that deep is
        # either generated nonsense or an attempt to cost the parser.
        raise IconError("icon is nested deeper than 32 elements")
    name = _local(node.tag)
    if name not in ELEMENTS:
        return None
    out = ElementTree.Element(name)
    for key, value in node.attrib.items():
        attr = _local(key)
        if attr not in ATTRIBUTES:
            continue
        cleaned = _clean_value(attr, str(value))
        if cleaned is not None:
            out.set(attr, cleaned)
    if node.text and node.text.strip():
        out.text = node.text
    for child in node:
        kept = _clean(child, depth + 1)
        if kept is None:
            continue
        if child.tail and child.tail.strip():
            kept.tail = child.tail
        out.append(kept)
    return out


def sanitize(raw: str) -> str:
    """The icon as the host is willing to render it. Raises `IconError`."""
    text = (raw or "").strip()
    if not text:
        raise IconError("icon is empty")
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise IconError(f"icon is larger than {MAX_BYTES} bytes — an icon is an"
                        f" icon, not an attachment")
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as exc:
        raise IconError(f"icon is not well-formed XML: {exc}") from None
    if _local(root.tag) != "svg":
        raise IconError(f"icon's root element is <{_local(root.tag)}>, not <svg>")

    kept = _clean(root)
    if kept is None:                      # unreachable: the root IS an svg
        raise IconError("icon has no drawable content")
    if len(root) and not len(kept):
        # Everything the icon was made of was stripped. Rendering the empty
        # `<svg>` that is left would show a blank square and tell nobody
        # anything — the author would see a bug in their icon, not a refusal.
        dropped = sorted({_local(c.tag) for c in root} - ELEMENTS)
        raise IconError(
            "nothing in the icon survived sanitising"
            + (f" — {', '.join('<' + d + '>' for d in dropped)} "
               f"{'is' if len(dropped) == 1 else 'are'} not allowed"
               if dropped else ""))
    kept.set("xmlns", SVG_NS)
    # Without a viewBox an icon cannot be scaled to the slot it is drawn in, and
    # width/height in the markup would fight the host's sizing class.
    if "viewBox" not in kept.attrib:
        raise IconError("icon declares no viewBox — it cannot be scaled")
    kept.attrib.pop("width", None)
    kept.attrib.pop("height", None)
    return ElementTree.tostring(kept, encoding="unicode")
