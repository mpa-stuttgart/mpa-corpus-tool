import type { ItemAddress } from "./citations";
import { isFilenameOnlySnippet, snippetSegments } from "./snippet";

/**
 * What a clickable source carries, whichever list it stands in: a citation
 * of an answer, a place in the sources list, a row under a tool step, a find
 * of a swarm worker, a picture in the gallery. Every field optional — the
 * viewer store's `openCited` reads what is there and opens accordingly.
 */
export interface CitedSource extends ItemAddress {
    file?: string | null;
    /** The words the retrieval matched at this place — what the viewer paints
     *  until it has something better, and where it finds nothing better. */
    matches?: string[] | null;
    /** A passage the source carried verbatim from the item: the snippet of a
     *  find under a tool step, the text of an older citation. */
    snippet?: string | null;
    text?: string | null;
}

/** Most terms painted for a source; a passage is better said as a passage. */
export const MAX_HIGHLIGHT_TERMS = 8;
/** A passage shorter than this is a word or two and paints as its words. */
export const MIN_PASSAGE_CHARS = 20;

/**
 * Best-effort highlight terms for the viewer — what a source paints until
 * the sentences its claim rests on arrive (`viewer.showEvidence`), and where
 * the viewer finds none of them on the page. Whole terms, not spans
 * (2026-07-15). The backend reports the terms it matched at the place
 * (`matches`) — the ideal input; the distinct words of a passage (`text`)
 * are the fallback for the older documented shape.
 */
export function highlightTerms(source: CitedSource): string[] {
    const words = source.matches?.length ? source.matches : (source.text ?? "").split(/\s+/);
    const seen = new Set<string>();
    const terms: string[] = [];
    for (const raw of words) {
        const word = raw.replace(/[^\p{L}\p{N}-]/gu, "");
        if (word.length < 3) continue;
        const key = word.toLowerCase();
        if (seen.has(key)) continue;
        seen.add(key);
        terms.push(word);
        if (terms.length >= MAX_HIGHLIGHT_TERMS) break;
    }
    return terms;
}

/**
 * The passage a source carried, as the viewer can paint it: the FTS marks
 * (`>>…<<`) and the ellipsis a cut left behind removed, whitespace
 * collapsed. Empty where there is none, where the only "match" was the
 * filename (no place in the page text), or where it is too short to be a
 * passage rather than a word.
 *
 * A find's snippet IS the place the retrieval found — for a vector hit, the
 * passage the embedding matched — so a row that opens with it painted shows
 * why it was offered, not every other mention of its words on the page.
 */
export function passageOf(source: CitedSource): string {
    const raw = source.snippet ?? source.text ?? "";
    if (!raw || isFilenameOnlySnippet(raw)) return "";
    const plain = snippetSegments(raw).map((seg) => seg.text).join("")
        .replace(/\s+/g, " ").replace(/^[\s…]+|[\s…]+$/g, "");
    return plain.length >= MIN_PASSAGE_CHARS ? plain : "";
}

/** What `/api/evidence` answers: the sentences, and how they were found. */
export interface EvidenceResult {
    /** Verbatim sentences of the cited item, in the order they stand there. */
    sentences: string[];
    /** `dense` (embedder and words), `lexical` (words alone, embedder down or
     *  cold), `none` (no claim or no text). */
    method: "dense" | "lexical" | "none";
    /** Readings of the item looked at, sentences ranked. */
    readings: number;
    candidates: number;
    ms: { split: number; rank: number };
}

/**
 * The sentences of the cited item that carry `claim`, or null where there is
 * nothing to ask (no item, no claim) or the lookup failed. A failure is not
 * shown: the item is already open with its search words, which is what a
 * click showed before this existed.
 */
export async function fetchEvidence(address: ItemAddress, claim: string,
                                    signal?: AbortSignal): Promise<EvidenceResult | null> {
    if (!address.item_type || address.item_id == null || !claim.trim()) return null;
    try {
        const res = await fetch("/api/evidence", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ item_type: address.item_type, item_id: address.item_id, claim }),
            signal,
        });
        if (!res.ok) return null;
        return (await res.json()) as EvidenceResult;
    } catch {
        return null;
    }
}
