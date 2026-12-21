/**
 * A tool call's arguments as the reader reads them: localized, labelled
 * parts — "Werkstoffgruppe: Stahl", not `material_group=Stahl` — built from
 * the structured arguments (`raw_args` on the stream).
 *
 * Written once for every surface that shows a call: the lead's tool rows
 * (`AgentToolStep`) and a swarm worker's row (`AgentSwarmPanel`), which showed
 * the backend's `k=v` dump of English schema names on a German page before.
 */

/** Which of a tool's arguments are NOT metadata filters. Everything else is
 *  one, labelled with the name the corpus declares for it (the filter
 *  arguments a tool takes are the declared facets since 2026-08-29,
 *  `agentgraph.tools._filter_args`). */
const NOT_A_FILTER = new Set(["query", "note", "file", "page", "mode", "task",
                              "tasks", "url", "text", "id"]);

export interface ArgPart {
    label?: string;
    value: string;
}

export interface ArgWords {
    /** The page's `t`. */
    t: (key: string, params?: Record<string, unknown>) => string;
    /** What a declared field is called in the reader's language. */
    nameOf: (id: string) => string;
}

/**
 * The parts of one call. `raw` is the structured arguments; without them (a
 * chat rebuilt from history keeps only the display string) the `fallback`
 * string is the one part.
 */
export function toolArgParts(
    raw: Record<string, unknown> | undefined,
    fallback: string | undefined,
    words: ArgWords,
): ArgPart[] {
    const { t, nameOf } = words;
    if (!raw) return fallback ? [{ value: fallback }] : [];
    const parts: ArgPart[] = [];
    if (typeof raw.query === "string" && raw.query) parts.push({ value: raw.query });
    if (typeof raw.note === "string" && raw.note) parts.push({ value: raw.note });
    // The report filename reads as a bare token without a label (e.g. a figure
    // browse is just "Foo.pdf"); label it like the metadata filters do.
    if (typeof raw.file === "string" && raw.file) {
        parts.push({ label: t("agent.fileArg"), value: raw.file });
    }
    // The ARGUMENT the model gave, not a place in the corpus: `read_page` takes
    // a number, and its own description says what that number means for a file
    // that has no pages. So it renders as a bare position, `#3` — writing "p."
    // in front would be a claim about a kind of file the host cannot make.
    if (raw.page !== undefined && raw.page !== null) {
        parts.push({ value: t("agent.pageArg", { page: raw.page }) });
    }
    // A range arrives as two arguments and reads as one chip, so the bounds
    // are collected first and the plain filters afterwards.
    const bounds: Record<string, { from?: unknown; to?: unknown }> = {};
    for (const [key, value] of Object.entries(raw)) {
        if (NOT_A_FILTER.has(key) || value === undefined || value === null || value === "") {
            continue;
        }
        const from = key.endsWith("_from");
        const to = key.endsWith("_to");
        if (from || to) {
            const id = key.slice(0, from ? -5 : -3);
            (bounds[id] ??= {})[from ? "from" : "to"] = value;
            continue;
        }
        parts.push({ label: nameOf(key), value: String(value) });
    }
    for (const [id, { from, to }] of Object.entries(bounds)) {
        const value =
            from && to
                ? `${from}–${to}`
                : from
                  ? t("filters.range.fromShort", { value: from })
                  : t("filters.range.toShort", { value: to });
        parts.push({ label: nameOf(id), value });
    }
    return parts;
}

/** What a field is called, out of the corpus's own declaration (`/api/filters`).
 *  Falls back to the raw id — a chat rebuilt from history may name a field the
 *  adopted data set has since stopped declaring, and the id is truer than a
 *  guess. */
export function fieldName(
    fields: readonly { readonly id: string; readonly name: Readonly<Record<string, string>> }[]
        | undefined,
    id: string,
    locale: string,
): string {
    const f = fields?.find((field) => field.id === id);
    if (!f) return id;
    return f.name[locale] || f.name["en-US"] || Object.values(f.name)[0] || id;
}

/** The parts condensed to one line (truncated by CSS where it is shown). */
export function argLine(parts: ArgPart[]): string {
    return parts.map((p) => (p.label ? `${p.label}: ${p.value}` : p.value)).join(" · ");
}
