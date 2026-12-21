/**
 * One name per step, and no two steps of a graph with the same one.
 *
 * Every surface that names a step — the card, the slot strip, the run list,
 * the step panel, a failure — used to have its own fallback for a step nobody
 * had named: the strip and the card the kind's name, the run list the node id.
 * On the standard pipeline, whose steps carry no authored label, the strip
 * said "Element veröffentlichen" four times where the list beside it said
 * `project_page`, `project_figure`, … (2026-12-18). And an authored label does
 * not make a step unique either: the Text-RAG graph has three steps called
 * "Bildunterschrift (kleines Sehmodell)".
 *
 * So the name is the authored label or the kind's name, as before, and where
 * that name occurs more than once in the graph it is followed by what the step
 * works on ("· Seite", "· Abbildung") — the badge the card already shows —
 * and, only if that still repeats, by a number in graph order. The node id is
 * never a name: it is a key the seed made up.
 */

export interface TitledNode {
    node_id: string;
    kind: string;
    label?: string | null;
}

/**
 * The title of every node, by node id.
 *
 * `name` gives a node's plain name (authored label or kind name), `unit` what
 * it works on, empty when unknown. Pure: the caller brings the translations.
 */
export function uniqueStepTitles<N extends TitledNode>(
    nodes: readonly N[],
    name: (node: N) => string,
    unit: (node: N) => string,
): Map<string, string> {
    const named = nodes.map((n) => ({ node: n, title: name(n) }));
    const widened = repeatedBy(named, (title, n) => {
        const u = unit(n);
        return u ? `${title} · ${u}` : title;
    });
    const seen = new Map<string, number>();
    const counted = repeatedBy(widened, (title) => {
        const nth = (seen.get(title) ?? 0) + 1;
        seen.set(title, nth);
        return `${title} · ${nth}`;
    });
    return new Map(counted.map((x) => [x.node.node_id, x.title]));
}

/** `titled`, with `widen` applied to every title that occurs more than once. */
function repeatedBy<N>(
    titled: { node: N; title: string }[],
    widen: (title: string, node: N) => string,
): { node: N; title: string }[] {
    const count = new Map<string, number>();
    for (const x of titled) count.set(x.title, (count.get(x.title) ?? 0) + 1);
    return titled.map((x) => (count.get(x.title) ?? 0) > 1
        ? { node: x.node, title: widen(x.title, x.node) }
        : x);
}

/**
 * The authored label a server row carries, or nothing. A run's stored summary
 * wrote the node id where a step had no label (until 2026-12-18), and that is
 * not a name somebody gave it.
 */
export function authoredLabel(row: { node_id?: string | null; label?: string | null }):
    string {
    return row.label && row.label !== row.node_id ? row.label : "";
}
