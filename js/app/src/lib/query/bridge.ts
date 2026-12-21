/**
 * The seams between the query language and the rest of the app (docs/develop/query-language.md §8, §9,
 * §10): the mode switch, the filter bar, the URL and the request.
 *
 * Everything here is a pure function over the AST — the store and the components
 * stay thin, and the switching rules (what is lossless, what is lossy and must
 * be confirmed) are testable on their own.
 */
import { parse, parseSimple } from "./parser";
import { serialize, serializeTextTerms } from "./serialize";
import {
    FILTER_REGISTRY,
    declaredField,
    getField,
    type DeclaredField,
    type Registry,
} from "./registry";
import type { Ast, FilterValueNode, QueryNode } from "./types";
import { isPlainText, leaves } from "./types";
import { controlFor, emptyFilterState, type FilterState } from "@/lib/filters";

export type SearchMode = "simple" | "advanced";

/** Where the mode is remembered (§8 — no server-side preference store exists). */
export const MODE_STORAGE_KEY = "search.mode";

/**
 * Parse in whichever mode is active — one AST shape either way (§0). `locale`
 * only decides the spelling of a "did you mean"; every language's field names
 * and keywords are understood regardless.
 */
export function parseIn(
    mode: SearchMode,
    source: string,
    registry: Registry,
    locale?: string,
): Ast {
    return mode === "advanced" ? parse(source, registry, locale) : parseSimple(source);
}

/**
 * The registry for one data set: the two text scopes plus every field
 * `/api/filters` published.
 *
 * It used to be the six static entries with their option lists filled in, and
 * the declared fields APPENDED to them — which meant the corpus's own filters
 * were whatever this file said they were, and a declaration could only ever add
 * to that. Now the whole list comes from the endpoint, so a data set that knows
 * a `mandant` and no `verfahren` produces exactly that registry: the parser,
 * the suggestions, the cheat sheet and the badges all read it.
 *
 * Order matters — it is the order the suggestion surface shows — so the fields
 * come first and the two scopes last, which is the arrangement the static list
 * had.
 */
export function registryFor(fields: readonly DeclaredField[] = []): Registry {
    return [...fields.map(declaredField), ...FILTER_REGISTRY];
}

// --- filter bar <-> query string ---------------------------------------------

function valueNode(raw: string, registry: Registry, field: string): FilterValueNode {
    const options = getField(registry, field)?.values ?? [];
    const hit = options.find((o) => o.value === raw);
    return { raw, value: raw, label: hit?.label };
}

/** The registry entry a field id belongs to — the state is keyed by id, the
 *  query language by key (`docx/author` vs `docx.author`). */
function byId(registry: Registry, id: string) {
    return registry.find((f) => (f.id ?? f.key) === id) ?? null;
}

/**
 * The filter-bar selection as query-language clauses. Used when switching
 * simple -> advanced: the badges the user had set become blocks instead of
 * quietly staying behind in a bar that is no longer shown.
 *
 * One loop over the registry rather than a hand-written table per field: which
 * of the three shapes a badge has follows from the field's declared type, and
 * the same three shapes are what `FilterState` holds.
 */
export function filterStateToClauses(state: FilterState, registry: Registry): QueryNode[] {
    const clauses: QueryNode[] = [];
    const clause = (field: string, op: QueryNode extends never ? never : string,
                    values: FilterValueNode[]): QueryNode =>
        ({ kind: "filter", field, op: op as never, values, span: [0, 0] });

    for (const [id, values] of Object.entries(state.values)) {
        const field = byId(registry, id);
        if (!field || !values.length) continue;
        clauses.push(clause(field.key, ":",
                            values.map((v) => valueNode(v, registry, field.key))));
    }
    for (const [id, raw] of Object.entries(state.texts)) {
        const field = byId(registry, id);
        const text = raw.trim();
        if (!field || !text) continue;
        clauses.push(clause(field.key, ":", [{ raw: text, value: text }]));
    }
    for (const [id, range] of Object.entries(state.ranges)) {
        const field = byId(registry, id);
        if (!field) continue;
        const { from, to } = range;
        if (from === null && to === null) continue;
        const num = (n: number): FilterValueNode => ({ raw: String(n), value: n });
        if (from !== null && to !== null) {
            clauses.push(from === to
                ? clause(field.key, ":", [num(from)])
                : clause(field.key, "..", [num(from), num(to)]));
        } else if (from !== null) {
            clauses.push(clause(field.key, ":>=", [num(from)]));
        } else if (to !== null) {
            clauses.push(clause(field.key, ":<=", [num(to)]));
        }
    }
    return clauses;
}

/**
 * simple -> advanced (§8): keep the text, append the filter badges as clauses.
 * Lossless — bare words are valid in both grammars, and the badges become the
 * blocks that stand for them.
 */
export function toAdvanced(
    text: string,
    state: FilterState,
    registry: Registry,
    locale?: string,
): string {
    const clauses = filterStateToClauses(state, registry);
    if (!clauses.length) return text;
    const serialized = clauses
        .map((clause) => serialize(clause, registry, locale))
        .join(" ");
    const trimmed = text.trim();
    return trimmed ? `${trimmed} ${serialized}` : serialized;
}

/**
 * The inverse direction: the filter clauses of a query as a filter-bar
 * selection. Used by the hand-off to the agent composer, which owns badges, not
 * a query language. Only what the badges can express survives — a clause under
 * a negation or inside an OR has no badge, so it is reported as `dropped`
 * instead of being quietly flattened into something narrower.
 */
export function toFilterState(
    root: QueryNode | null,
    registry: Registry = FILTER_REGISTRY,
): { state: FilterState; dropped: number } {
    const state = emptyFilterState();
    let dropped = 0;
    const walk = (node: QueryNode | null, negated: boolean, inOr: boolean): void => {
        if (!node) return;
        switch (node.kind) {
            case "text":
                return;
            case "not":
                walk(node.child, !negated, inOr);
                return;
            case "group":
                walk(node.child, negated, inOr);
                return;
            case "and":
                node.children.forEach((c) => walk(c, negated, inOr));
                return;
            case "or":
                node.children.forEach((c) => walk(c, negated, true));
                return;
            case "filter": {
                const field = getField(registry, node.field);
                if (negated || inOr || node.op === "exists" || !field
                    || field.textScope) {
                    // A clause under a negation or inside an OR has no badge,
                    // and neither has a text scope — reported rather than
                    // quietly flattened into something narrower.
                    dropped++;
                    return;
                }
                const id = field.id ?? field.key;
                if (controlFor(field.type) === "values") {
                    const target = (state.values[id] ??= []);
                    for (const value of node.values) target.push(String(value.value ?? value.raw));
                    return;
                }
                if (controlFor(field.type) === "text") {
                    state.texts[id] = String(node.values[0]?.value ?? "");
                    return;
                }
                const numbers = node.values.map((v) => Number(v.value)).filter(Number.isFinite);
                const range = (state.ranges[id] ??= { from: null, to: null });
                if (node.op === "..") {
                    range.from = numbers[0] ?? null;
                    range.to = numbers[1] ?? null;
                } else if (node.op === ":>" || node.op === ":>=") {
                    range.from = numbers[0] ?? null;
                } else if (node.op === ":<" || node.op === ":<=") {
                    range.to = numbers[0] ?? null;
                } else {
                    range.from = numbers[0] ?? null;
                    range.to = numbers[0] ?? null;
                }
            }
        }
    };
    walk(root, false, false);
    return { state, dropped };
}

/**
 * What a switch to simple mode would drop (§8): the filter clauses, plus every
 * term the plain field cannot hold — a scoped one (`titel:riss`) or a regular
 * expression.
 */
export function droppedBySimple(ast: Ast): number {
    return leaves(ast.root).filter(
        (node) => node.kind === "filter" || !isPlainText(node),
    ).length;
}

/**
 * advanced -> simple (§8): only the text terms survive. Lossy on purpose, so
 * the caller warns first and names the count from {@link droppedBySimple}.
 */
export function toSimple(ast: Ast): string {
    return serializeTextTerms(ast);
}

// --- request and URL ---------------------------------------------------------

/**
 * The `/api/search` parameters for a parsed query. In advanced mode the AST
 * travels as JSON (`ast=`) and the backend compiles it; in simple mode the plain
 * text goes into `q=` exactly as before, so nothing changes for a user who never
 * turns the advanced field on.
 *
 * An `error` diagnostic (too many clauses, too deep — §10) blocks execution:
 * the caller shows the diagnostic instead of firing a request that the backend
 * would reject anyway.
 */
export function searchParams(mode: SearchMode, source: string, ast: Ast): Record<string, string> {
    if (mode !== "advanced") {
        const q = source.trim();
        return q ? { q } : {};
    }
    if (!ast.root) return {};
    return { ast: JSON.stringify(ast) };
}

export function hasBlockingError(ast: Ast): boolean {
    return ast.diagnostics.some((d) => d.severity === "error");
}

/**
 * The URL parameter of §9: always the canonical serialization of the AST, never
 * the raw input — a shared link then reproduces the query the user saw, not
 * their typos on the way there.
 */
export function urlQuery(
    mode: SearchMode,
    source: string,
    ast: Ast,
    registry: Registry,
    locale?: string,
): string {
    return mode === "advanced" ? serialize(ast, registry, locale) : source.trim();
}

/**
 * Whether a query string coming from a URL needs the advanced mode to be
 * understood at all (§8: honour the URL for that navigation, without
 * overwriting the user's stored preference).
 */
export function needsAdvanced(source: string, registry: Registry): boolean {
    if (!source.trim()) return false;
    const ast = parse(source, registry);
    return leaves(ast.root).some((node) => node.kind === "filter" || !isPlainText(node));
}
