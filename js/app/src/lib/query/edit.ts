/**
 * Block layout and AST edits for the advanced search field (docs/develop/query-language.md §7.1–§7.4).
 *
 * The field renders FROM the AST and every edit produces a NEW AST; the caller
 * then re-serializes and re-parses (`serialize` -> `parse`), which is stable and
 * idempotent by construction. That round trip is what keeps the blocks, the
 * query string, the URL and the backend request from ever telling three
 * different stories.
 *
 * Nodes are addressed by identity, never by index or span: the block holds the
 * very object it was rendered from, so an edit cannot hit the wrong clause when
 * two clauses happen to look alike.
 */
import type {
    Diagnostic,
    FilterNode,
    FilterValueNode,
    NodeOp,
    QueryNode,
    TextMode,
    TextNode,
} from "./types";
import { clauseCount, leaves } from "./types";
import { ALL_OPERATOR_WORDS, resolveField, type Registry } from "./registry";

/** One rendered element of the field, in source order. */
export type BlockItem =
    | {
          type: "clause";
          /** The clause itself — a filter chip or a text chip. */
          node: FilterNode | TextNode;
          /** What deleting the block must remove: the clause, or its `not`. */
          owner: QueryNode;
          negated: boolean;
      }
    | {
          type: "group";
          owner: QueryNode;
          negated: boolean;
          row: BlockRow;
          clauses: number;
      }
    | {
          /** A group nested deeper than the display cap — shown as "( n … )". */
          type: "summary";
          owner: QueryNode;
          negated: boolean;
          clauses: number;
      };

/** A row of blocks joined by ONE boolean operator (the AST's n-ary node). */
export interface BlockRow {
    op: "and" | "or";
    /** The `and`/`or` node the operator element edits; null for a single block. */
    node: QueryNode | null;
    items: BlockItem[];
}

/** Visual nesting cap of §7.4 — deeper groups collapse to a summary block. */
export const MAX_VISUAL_DEPTH = 2;

/** How many clauses a group may hold before deleting it asks for a confirm (§7.2). */
export const CONFIRM_DELETE_CLAUSES = 2;

function item(node: QueryNode, owner: QueryNode, negated: boolean, depth: number): BlockItem {
    if (node.kind === "group") {
        if (depth >= MAX_VISUAL_DEPTH) {
            return { type: "summary", owner, negated, clauses: clauseCount(node) };
        }
        return {
            type: "group",
            owner,
            negated,
            row: row(node.child, depth + 1),
            clauses: clauseCount(node),
        };
    }
    if (node.kind === "and" || node.kind === "or") {
        // A bare boolean node under a `not` (`-(a OR b)`) has no brackets of its
        // own in the AST but reads as a group in the field.
        if (depth >= MAX_VISUAL_DEPTH) {
            return { type: "summary", owner, negated, clauses: clauseCount(node) };
        }
        return { type: "group", owner, negated, row: row(node, depth + 1), clauses: clauseCount(node) };
    }
    return { type: "clause", node: node as FilterNode | TextNode, owner, negated };
}

function row(node: QueryNode, depth: number): BlockRow {
    if (node.kind === "and" || node.kind === "or") {
        return {
            op: node.kind,
            node,
            items: node.children.map((child) => unwrap(child, depth)),
        };
    }
    return { op: "and", node: null, items: [unwrap(node, depth)] };
}

/** Peel a `not` off, remembering it as the block's owner and its negated flag. */
function unwrap(node: QueryNode, depth: number): BlockItem {
    if (node.kind === "not") return item(node.child, node, true, depth);
    return item(node, node, false, depth);
}

/** The AST as the rows of blocks the field renders. */
export function toBlocks(root: QueryNode | null): BlockRow {
    if (!root) return { op: "and", node: null, items: [] };
    return row(root, 0);
}

/** The symbol spellings of the connectives, which are not in the word list. */
const SYMBOL_OPERATORS: Record<string, "and" | "or"> = { "&&": "and", "||": "or" };

/**
 * A connective that has been typed but has nothing to connect yet — what the
 * field draws after the last block while it waits (§7.1).
 *
 * The parser drops such a connective (it cannot be part of a tree) and records
 * it as `trailing_operator`. Showing it anyway is not cosmetic: without it a
 * typed `oder` leaves no trace until the NEXT block is finished, so the feedback
 * for one keystroke arrives several keystrokes late. `start` is where it begins
 * in the query string, which is what Backspace cuts off.
 */
export function pendingOperator(
    source: string,
    diagnostics: readonly Diagnostic[],
): { kind: "and" | "or" | "not"; start: number } | null {
    const diag = diagnostics.filter((d) => d.code === "trailing_operator").pop();
    // Only a connective at the very END of the query is waiting for something;
    // one dropped inside an unclosed bracket is a different kind of leftover and
    // must not be drawn after the last block.
    if (!diag || diag.span[1] < source.trimEnd().length) return null;
    const word = source.slice(diag.span[0], diag.span[1]).trim();
    const kind =
        SYMBOL_OPERATORS[word] ??
        ALL_OPERATOR_WORDS.find(([w]) => w.toLowerCase() === word.toLowerCase())?.[1];
    return kind ? { kind, start: diag.span[0] } : null;
}

/**
 * Where a rendered block sits in the query string.
 *
 * Only leaves carry a span, so a group's is the reach of its own leaves — and
 * the marks AROUND it (its brackets, a leading `-` or NOT) belong to the block
 * as much as its contents do: what is copied must parse back into the same
 * block, not into its positive twin.
 */
export function itemSpan(source: string, item: BlockItem): [number, number] | null {
    const parts = leaves(item.type === "clause" ? item.node : item.owner);
    if (!parts.length) return null;
    let start = Math.min(...parts.map((p) => p.span[0]));
    let end = Math.max(...parts.map((p) => p.span[1]));
    for (;;) {
        const before = source.slice(0, start).trimEnd();
        const negation = ALL_OPERATOR_WORDS.find(
            ([word, kind]) =>
                kind === "not" && before.toLowerCase().endsWith(word.toLowerCase()),
        );
        if (before.endsWith("(") || before.endsWith("-")) start = before.length - 1;
        else if (negation) start = before.length - negation[0].length;
        else break;
    }
    const after = source.slice(end);
    if (after.trimStart().startsWith(")")) end += after.indexOf(")") + 1;
    return [start, end];
}

/**
 * The query text behind a selection across the blocks — what Ctrl+C must put on
 * the clipboard (§7.1).
 *
 * The blocks are elements, not text: a browser copies their LABELS, so what
 * lands in the clipboard is neither the query nor anything that can be pasted
 * back. Every block knows its span in the query string, so a selection maps to
 * the range of source it covers — and a selection over everything is the query
 * itself, including whatever the parser dropped along the way.
 */
export function selectedQuery(
    source: string,
    items: readonly BlockItem[],
    selected: readonly boolean[],
): string {
    const spans = items
        .filter((_, index) => selected[index])
        .map((item) => itemSpan(source, item))
        .filter((span): span is [number, number] => span !== null);
    if (!spans.length) return "";
    if (spans.length === items.length) return source.trim();
    const start = Math.min(...spans.map((s) => s[0]));
    const end = Math.max(...spans.map((s) => s[1]));
    return source.slice(start, end).trim();
}

/**
 * A run of blocks the user has selected, by index in the rendered row.
 *
 * The field keeps its own selection instead of using the browser's, because the
 * browser cannot express this one: a DOM selection stops at the `<input>` that
 * holds the draft, it refuses to start on a button, and what it paints is the
 * LABELS of the blocks — the one thing that is not the query. `anchor` is where
 * the selection started and stays put; `focus` is the end that moves.
 */
export interface BlockSelection {
    anchor: number;
    focus: number;
}

/** The selected run, low index first — the direction it was made in drops out. */
export function selectionRange(selection: BlockSelection | null): [number, number] | null {
    if (!selection) return null;
    const { anchor, focus } = selection;
    return anchor <= focus ? [anchor, focus] : [focus, anchor];
}

/** The selection as the per-block flags `selectedQuery` reads. */
export function selectionCover(selection: BlockSelection | null, count: number): boolean[] {
    const range = selectionRange(selection);
    return Array.from(
        { length: count },
        (_, index) => Boolean(range && index >= range[0] && index <= range[1]),
    );
}

/**
 * Where Shift+Left / Shift+Right takes the selection (§7.1).
 *
 * The caret lives in the trailing input, which sits to the RIGHT of every block.
 * So Shift+Left reaches out of the input and takes the last block first, and
 * Shift+Right gives blocks back until the selection has walked out of the field
 * again — at which point there is nothing selected and the caret is simply back
 * where it started. Past the first block there is nowhere left to go.
 */
export function extendSelection(
    selection: BlockSelection | null,
    step: 1 | -1,
    count: number,
): BlockSelection | null {
    if (count <= 0) return null;
    if (!selection) return step === -1 ? { anchor: count - 1, focus: count - 1 } : null;
    const focus = selection.focus + step;
    if (focus > count - 1) return null;
    if (focus < 0) return selection;
    return { anchor: selection.anchor, focus };
}

/**
 * What a typed space does to the fragment in the trailing input (§7.1).
 *
 * A space is what CLOSES a fragment into a block — but not every space can:
 *
 * - `insert`  — the value is quoted and still open (`kunde:"Anna `): the space
 *               belongs to the value, and only the closing quote ends it.
 * - `swallow` — the fragment is not a clause yet but is waiting for something
 *               (`typ:`, `typ:Bericht,`, `jahr:>`, `jahr:2000..`). Committing it
 *               would write half a clause into the query; keeping the space
 *               would push the value away from its head (`typ: Bericht` is two
 *               things, not one). So the keystroke does nothing.
 * - `commit`  — everything else, `typ:Bericht` above all. That the space did
 *               NOT do this was the bug: inside a value it was declared to
 *               belong to the value, which is only true while a quote is open.
 *
 * A value that really needs a space needs quotes — the query string has no other
 * way to hold it, and the suggestions insert them for such values themselves.
 */
export type SpaceAction = "commit" | "swallow" | "insert";

/** Comparison tails (`jahr:>`), the range dots and the value separator. */
const AWAITING_TAIL = /(?::|,|\.\.|:[<>]=?)$/;

export function spaceAction(draft: string, registry: Registry): SpaceAction {
    if (!draft.trim()) return "swallow";
    if ((draft.match(/"/g)?.length ?? 0) % 2 === 1) return "insert";
    const cut = draft.indexOf(":");
    // Only inside a real `field:…` head do a trailing colon or comma mean "more
    // is coming"; in an ordinary search word they are just characters.
    if (cut >= 0 && resolveField(registry, draft.slice(0, cut)) && AWAITING_TAIL.test(draft)) {
        return "swallow";
    }
    return "commit";
}

// --- edits -------------------------------------------------------------------

/**
 * Replace `target` by `next` (or drop it when `next` is null), rebuilding the
 * spine above it. Boolean nodes that lose all but one child collapse, so a
 * deletion never leaves an `and` with a single leg behind.
 */
export function replaceNode(
    root: QueryNode | null,
    target: QueryNode,
    next: QueryNode | null,
): QueryNode | null {
    if (!root) return null;
    if (root === target) return next;
    switch (root.kind) {
        case "filter":
        case "text":
            return root;
        case "not":
        case "group": {
            const child = replaceNode(root.child, target, next);
            if (!child) return null;
            return child === root.child ? root : { ...root, child };
        }
        case "and":
        case "or": {
            const children: QueryNode[] = [];
            let changed = false;
            for (const child of root.children) {
                const rebuilt = replaceNode(child, target, next);
                if (rebuilt !== child) changed = true;
                if (rebuilt) children.push(rebuilt);
            }
            if (!changed) return root;
            if (children.length === 0) return null;
            if (children.length === 1) return children[0];
            return { ...root, children };
        }
    }
}

/** Delete a whole block — the clause and, with it, its adjacent operator (§7.2). */
export function removeNode(root: QueryNode | null, target: QueryNode): QueryNode | null {
    return replaceNode(root, target, null);
}

/** Negate / un-negate a block (the popover's "Negate" toggle, §7.3). */
export function toggleNegation(root: QueryNode | null, owner: QueryNode): QueryNode | null {
    if (owner.kind === "not") return replaceNode(root, owner, owner.child);
    return replaceNode(root, owner, { kind: "not", child: owner });
}

/** Flip the operator of a row — the n-ary node the operator element sits in (§7.4). */
export function setRowOperator(
    root: QueryNode | null,
    node: QueryNode,
    op: "and" | "or",
): QueryNode | null {
    if (node.kind !== "and" && node.kind !== "or") return root;
    if (node.kind === op) return root;
    return replaceNode(root, node, { kind: op, children: node.children });
}

/** Write a filter clause's values back (the value editor writes live, §7.3). */
export function setFilterValues(
    root: QueryNode | null,
    node: FilterNode,
    values: FilterValueNode[],
    op: NodeOp = node.op,
): QueryNode | null {
    // No values left means the clause says nothing — drop it rather than send a
    // filter that matches everything.
    if (op !== "exists" && values.length === 0) return removeNode(root, node);
    return replaceNode(root, node, { ...node, op, values });
}

/** Whether a value slot holds something the query string can actually carry. */
export function isSet(value: FilterValueNode | undefined): boolean {
    return value !== undefined && value.value !== null && value.value !== "";
}

/**
 * Switch a filter clause's operator (the operator row of the value editor).
 *
 * The editor writes LIVE: every intermediate state is serialized and parsed
 * again. A clause the query string cannot express therefore does not survive
 * the trip — `jahr:2010..` reads back as `jahr:>=2010`, and a clause with no
 * value at all is dropped. So the switch FILLS what the new operator needs,
 * using `seed` for a slot that has nothing yet; if there is nothing to seed
 * with, the operator stays as it was rather than destroying the clause.
 */
export function setFilterOp(
    root: QueryNode | null,
    node: FilterNode,
    op: NodeOp,
    seed: () => FilterValueNode | null,
): QueryNode | null {
    const values = [...node.values];
    if (op === "exists") return setFilterValues(root, node, [], op);
    if (!isSet(values[0])) {
        const first = seed();
        if (!first) return root;
        values[0] = first;
    }
    if (op === "..") {
        // A range with one open end is not a range but a comparison — and the
        // parser reads it back as exactly that, which is what made the button
        // look dead: the operator flipped back the moment it was set.
        if (!isSet(values[1])) values[1] = { ...values[0] };
        values.splice(2);
    } else {
        values.splice(1);
    }
    return setFilterValues(root, node, values, op);
}

/**
 * Whether a term's value can carry a match mode AT ALL.
 *
 * A value with a space only survives re-parsing when the written form holds it
 * together: quoted, `=`-marked or slashed. Written plainly, `offene naht` is two
 * terms — so "enthält", "Muster" and "ähnlich" are not options for such a value,
 * and the editor greys them out instead of offering a button that does nothing.
 */
export function modeApplies(value: string, mode: TextMode): boolean {
    if (!/\s/.test(value)) return true;
    return mode === "phrase" || mode === "exact" || mode === "regex";
}

/**
 * Switch a term's match mode (the mode row of the value editor).
 *
 * The mode is not stored anywhere — it is READ BACK from the written form, the
 * same way the parser reads what a user types. So the switch has to write a form
 * that actually says the new mode: `"…"` for a phrase, `=…` for exact, `/…/` for
 * a regular expression. Only "Muster" has no mark of its own — a pattern IS its
 * asterisk — which is why the button looked dead: `riss` set to wildcard is
 * written `riss`, and that reads back as "enthält".
 */
export function setTextMode(
    root: QueryNode | null,
    node: TextNode,
    mode: TextMode,
): QueryNode | null {
    if (!modeApplies(node.value, mode)) return root;
    let value = node.value;
    const patterned = /[*?]/.test(value);
    if (mode === "wildcard" && !patterned) {
        // The trailing asterisk is the smallest edit that makes it a pattern,
        // and it is the one users write anyway (`schweiß*`).
        value = `${value}*`;
    } else if ((mode === "analyzed" || mode === "fuzzy") && patterned) {
        // The other way round: a `*` left in the value would be read as a
        // pattern again — and fuzzy on a pattern is rejected outright.
        const stripped = value.replace(/[*?]/g, "");
        // Nothing but wildcards: keep the term rather than delete it under
        // the click.
        if (!stripped) return root;
        value = stripped;
    }
    return setTextTerm(root, node, {
        value,
        mode,
        fuzziness: mode === "fuzzy" ? 2 : undefined,
    });
}

/** Write a text clause's value/mode/scope back (the text editor of §7.3). */
export function setTextTerm(
    root: QueryNode | null,
    node: TextNode,
    next: Partial<Pick<TextNode, "value" | "mode" | "fuzziness" | "scope">>,
): QueryNode | null {
    const merged: TextNode = { ...node, ...next };
    if (!merged.value.trim()) return removeNode(root, node);
    if (merged.mode !== "fuzzy") delete merged.fuzziness;
    // "Everywhere" is the absence of a scope, not a third value of it.
    if (!merged.scope) delete merged.scope;
    return replaceNode(root, node, merged);
}

/** Append a clause at the end of the query (accepting a suggestion, §7.5). */
export function appendClause(root: QueryNode | null, clause: QueryNode): QueryNode {
    if (!root) return clause;
    if (root.kind === "and") return { kind: "and", children: [...root.children, clause] };
    return { kind: "and", children: [root, clause] };
}
