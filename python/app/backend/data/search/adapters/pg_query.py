"""The query string of the Postgres search, and what it is turned into.

The adapter builds its rungs as `tsquery` text — quoted operands, `'term':*`
for a prefix, `&`, `|`, `!` and brackets — so an exclusion can go straight to
`to_tsquery` (`postgres.text_match_expr`). The ladder joins the groups of a rung
with ` AND ` and ` OR ` (`shared._run_ladder`), and a pagination cursor carries
whatever a rung resolved to back in, so `compile_query` reads both spellings
and anything else a client might send, and always writes a well-formed
`tsquery`. Beside it, it collects the operands that stand on the positive side:
`pg_textsearch` ranks with `text <@> 'words'`, which scores words and knows
neither operators nor prefixes.

The index splits text with `pg_catalog.simple` (`postgres.TEXT_CONFIG`) — every
token as written, lowercased, no stemming, no stopwords — and `to_tsquery`
splits each operand the same way, so `'12.5'`, `'en iso 6892-1'` and
`'ab12-3'` find exactly what the index holds of them (a multi-token
operand becomes a phrase).
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

# One token of the query string. Single-quoted operands are tsquery's own
# spelling (a doubled quote inside), double-quoted ones the query language's
# phrase; a bare word is an operand too, so a hand-edited cursor still makes a
# query rather than a syntax error.
_TOKEN_RE = re.compile(r"""\s*(?:
    (?P<sq>'(?:[^']|'')*'(?::\*)?)
  | (?P<dq>"[^"]*"\*?)
  | (?P<lp>\() | (?P<rp>\))
  | (?P<and>&|AND(?![\w'"]))
  | (?P<or>\||OR(?![\w'"]))
  | (?P<not>!|NOT(?![\w'"]))
  | (?P<word>[^\s()&|!'"]+)
  | (?P<junk>['"])
)""", re.X)


def operand(text: str, prefix: bool = False) -> str:
    """One operand in tsquery spelling. A quote or a backslash inside would
    end or escape it; both are separators to the parser anyway."""
    clean = re.sub(r"['\\]", " ", text).strip()
    return f"'{clean}'" + (":*" if prefix else "")


@dataclass
class Compiled:
    """A query string, read: the tsquery for `@@` and `ts_headline`, the
    operands on its positive side — `(text, prefix)` — for the ranking, and
    the tree, to write the tsquery again with some operands replaced
    (`emit`)."""
    tsquery: str
    positive: list[tuple[str, bool]] = field(default_factory=list)
    tree: tuple | None = None

    def can_match(self, found: Callable[[str, bool], bool]) -> bool:
        """Whether the query can match anything, given which operands do —
        an AND with one operand nothing contains cannot."""
        return self.tree is not None and _can_match(self.tree, found)

    def conjuncts(self) -> list[list[tuple[str, bool]]]:
        """The positive operands of each part every match must satisfy — the
        parts of a top-level AND, or the whole — leaving out a NOT."""
        if self.tree is None:
            return []
        parts = self.tree[1] if self.tree[0] == "and" else [self.tree]
        out = []
        for part in parts:
            positive: list[tuple[str, bool]] = []
            _emit(part, False, positive)
            if positive:
                out.append(positive)
        return out

    def emit(self, substitute: Callable[[str, bool], str | None]) -> str:
        """The tsquery with every operand `substitute` has a text for
        replaced by it; None keeps the operand."""
        return _emit(self.tree, False, [], substitute) if self.tree else ""


def _tokens(query: str) -> list[tuple[str, str]]:
    out = []
    for m in _TOKEN_RE.finditer(query):
        kind = m.lastgroup
        if kind is None or kind == "junk":
            continue
        out.append((kind, m.group(kind)))
    return out


def _leaf(kind: str, raw: str) -> tuple:
    """An operand token -> ('op', text, prefix)."""
    if kind == "sq":
        prefix = raw.endswith(":*")
        body = raw[1:-3] if prefix else raw[1:-1]
        return ("op", body.replace("''", "'"), prefix)
    if kind == "dq":
        prefix = raw.endswith("*")
        return ("op", raw.strip('"*'), prefix)
    prefix = raw.endswith("*")
    return ("op", raw.rstrip("*").replace("*", " "), prefix)


class _Parser:
    """Recursive descent over the tokens: OR binds loosest, AND (written or
    implied by two operands side by side) tighter, NOT tightest — the
    precedence of `to_tsquery` and of the FTS5 query the SQLite twin writes."""

    def __init__(self, tokens: list[tuple[str, str]]) -> None:
        self.tokens, self.i = tokens, 0

    def peek(self) -> str | None:
        return self.tokens[self.i][0] if self.i < len(self.tokens) else None

    def either(self):
        parts = [self.both()]
        while self.peek() == "or":
            self.i += 1
            parts.append(self.both())
        return _node("or", parts)

    def both(self):
        parts = [self.unary()]
        while self.peek() not in (None, "or", "rp"):
            if self.peek() == "and":
                self.i += 1
            parts.append(self.unary())
        return _node("and", parts)

    def unary(self):
        kind = self.peek()
        if kind is None or kind in ("rp", "or", "and"):
            return None
        self.i += 1
        if kind == "not":
            child = self.unary()
            return ("not", child) if child is not None else None
        if kind == "lp":
            inner = self.either()
            if self.peek() == "rp":
                self.i += 1
            return inner
        return _leaf(kind, self.tokens[self.i - 1][1])


def _node(kind: str, parts: list):
    parts = [p for p in parts if p is not None]
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else (kind, parts)


def _can_match(node, found: Callable[[str, bool], bool]) -> bool:
    kind = node[0]
    if kind == "op":
        return found(node[1], node[2])
    if kind == "not":
        return True
    parts = (_can_match(p, found) for p in node[1])
    return all(parts) if kind == "and" else any(parts)


def _emit(node, negated: bool, positive: list,
          substitute: Callable[[str, bool], str | None] | None = None) -> str:
    kind = node[0]
    if kind == "op":
        _, text, prefix = node
        if not negated:
            positive.append((text, prefix))
        replaced = substitute(text, prefix) if substitute else None
        return replaced or operand(text, prefix)
    if kind == "not":
        return "!" + _emit(node[1], not negated, positive, substitute)
    joiner = " & " if kind == "and" else " | "
    return "(" + joiner.join(_emit(p, negated, positive, substitute)
                             for p in node[1]) + ")"


def compile_query(query: str) -> Compiled:
    """A rung's query string -> `Compiled`. Empty when nothing searchable is
    left, which the caller answers with no hits."""
    parser = _Parser(_tokens(query or ""))
    parts = [parser.either()]
    while parser.peek() is not None:     # a stray `)` ends nothing
        parser.i += 1
        parts.append(parser.either())
    tree = _node("and", parts)
    if tree is None:
        return Compiled("")
    positive: list[tuple[str, bool]] = []
    return Compiled(_emit(tree, False, positive), positive, tree)


def within_one_edit(a: str, b: str) -> bool:
    """Optimal-string-alignment distance <= 1: one letter inserted, dropped,
    changed or two neighbours swapped — what pg_search's `~1` matched."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
        if len(diff) == 1:
            return True
        return (len(diff) == 2 and diff[1] == diff[0] + 1
                and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    i = next((k for k, (x, y) in enumerate(zip(short, long_)) if x != y),
             len(short))
    return short[i:] == long_[i + 1:]
