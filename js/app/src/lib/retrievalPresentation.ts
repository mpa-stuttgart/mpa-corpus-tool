/**
 * Turn the retrieval channel ids from the search service into structure the
 * interface can name. Channel ids are transport addresses (`items:mpa/page`),
 * not copy: showing one verbatim makes an implementation detail look like a
 * status the reader is expected to understand.
 */

export type RetrievalChannelKind = "keyword" | "semantic" | "visual" | "unknown";

export interface RetrievalChannelDescriptor {
    kind: RetrievalChannelKind;
    /** The content type whose vectors were searched, where the id carries it. */
    itemType?: string;
    /** A readable last-resort label for an unknown channel. */
    fallback: string;
}
/** A conservative humanisation: discard namespaces and separators, never
 * invent a domain-specific word for a plugin type we do not know. */
export function humanizeChannelPart(id: string): string {
    const tail = id.split(/[/:]/).filter(Boolean).at(-1) ?? id;
    const words = tail.replace(/[-_]+/g, " ").trim();
    return words ? words.charAt(0).toUpperCase() + words.slice(1) : id;
}

export function describeRetrievalChannel(id: string): RetrievalChannelDescriptor {
    if (id === "bm25") return { kind: "keyword", fallback: "BM25" };

    // Compatibility with stored/live turns from before vector channels named
    // the item set explicitly.
    if (id === "dense") {
        return { kind: "semantic", itemType: "mpa/page", fallback: "Dense" };
    }
    if (id === "evidence") {
        return { kind: "semantic", itemType: "mpa/evidence", fallback: "Evidence" };
    }
    if (id === "visual") {
        return { kind: "visual", itemType: "mpa/page", fallback: "Visual" };
    }

    const visual = /^items-visual:(.+)$/.exec(id);
    if (visual) {
        return {
            kind: "visual",
            itemType: visual[1],
            fallback: humanizeChannelPart(visual[1]),
        };
    }
    const semantic = /^items:(.+)$/.exec(id);
    if (semantic) {
        return {
            kind: "semantic",
            itemType: semantic[1],
            fallback: humanizeChannelPart(semantic[1]),
        };
    }
    return { kind: "unknown", fallback: humanizeChannelPart(id) };
}
