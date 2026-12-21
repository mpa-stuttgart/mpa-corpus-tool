import type { HitFact } from "@/composables/usePdfList";

/**
 * The file behind a report — its header metadata, and the tree node a viewer
 * is opened on.
 *
 * A citation READS as a report's filename: that is what the agent writes into
 * an answer and what survives the wire format of a quote. What it POINTS AT is
 * an address, and `file_id` is part of it — so nearly every caller here
 * already knows which file it means and asks by id. A name is not an identity
 * in a tree of projects: two projects may both hold a `Bericht.pdf`, and a
 * file a plugin placed has no `filename` at all.
 *
 * The name arm stays, because three callers genuinely have only a name: a
 * quote chip, a report attached to a prompt, and a citation stored before
 * addresses existed. It is one request either way, cached, and `/api/doc`
 * resolves both.
 */

/** Document info as `GET /api/doc` serves it. */
export interface DocInfo {
    id: number;
    filename: string;
    content_type: string;
    content_version: number;
    path: string | null;
    parts: number | null;
    part_type: string | null;
    /** What this corpus DECLARES it knows about the file, labelled and in the
     *  declared order (`mpa_corpus.fields`, `display="line"`). It was five of
     *  the MPA's own, typed out here — so a department with a client and a
     *  revision opened a report whose header said nothing about it. */
    facts: readonly HitFact[];
    /** The project holding the file, and the folders above it outermost
     *  first — what a source list names and what "reveal in file tree" opens.
     *  Null for a chat upload, which is no project anybody browses. */
    project_id?: number | null;
    project_name?: string | null;
    path_in_project?: string | null;
    ancestors?: number[];
    /** Whether the person asking administers the project — the global admin
     *  and the admins of its group. What the reader offers "open in the
     *  project" on: nobody else has a project page to be sent to. */
    can_manage?: boolean;
}

/** Cached per id where the caller had one, per name otherwise. Two keys for
 *  one file is harmless — both hold the same answer, and the id key is the one
 *  that is unambiguous. */
const cache = new Map<string, DocInfo>();
/** In-flight requests, so two surfaces opening the same report at the same
 *  moment make one call rather than two. */
const pending = new Map<string, Promise<DocInfo | null>>();

function keyOf(file: string, fileId?: number | null): string {
    return fileId != null ? `#${fileId}` : file;
}

/** `fileId` is the address a citation carries. Pass it wherever it exists —
 *  the name arm is for the callers that have only a name. */
export function loadDocInfo(file: string,
                            fileId?: number | null): Promise<DocInfo | null> {
    const key = keyOf(file, fileId);
    const cached = cache.get(key);
    if (cached) return Promise.resolve(cached);
    const already = pending.get(key);
    if (already) return already;

    const query = fileId != null
        ? `file_id=${fileId}`
        : `file=${encodeURIComponent(file)}`;
    const request = fetch(`/api/doc?${query}`)
        .then(async (res) => {
            // A report the index does not know is a real answer and not an
            // error: the corpus is a moving target and a citation can outlive
            // its file. Anything else — a gateway with no backend behind it
            // for the minute of a rollout, a dropped connection — is NOT that
            // answer, and it rejects, so a caller can say "not reachable right
            // now" instead of "no such file" (2026-09-26: five citations
            // clicked during a rollout all showed the empty column).
            if (res.status === 404) return null;
            if (!res.ok) throw new Error(`doc lookup answered ${res.status}`);
            const info = (await res.json()) as DocInfo;
            cache.set(key, info);
            return info;
        })
        .finally(() => pending.delete(key));
    pending.set(key, request);
    return request;
}

/** The same file in the shape the tree hands over, for the viewers that take a
 *  file rather than a cited item. A report IS a file of a project's tree; this
 *  is the same row, reached by name instead of by walking to it. */
export function docAsFile(info: DocInfo) {
    return {
        id: info.id,
        name: info.filename,
        filename: info.filename,
        content_type: info.content_type,
        content_version: info.content_version,
        is_folder: false,
    };
}

/** For tests, and for a corpus that changed under a long-open page. */
export function forgetDocs(): void {
    cache.clear();
    pending.clear();
}
