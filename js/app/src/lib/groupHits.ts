import type { ProjectGroup, SearchHit } from "@/composables/usePdfList";
import { isFilenameOnlySnippet } from "@/lib/snippet";

/**
 * Search hits, grouped the way a corpus of projects has to read them: by
 * project, and inside it by file.
 *
 * Two levels, because a project has a tree. The same query can reach the
 * report, the manuscript beside it and a measurement series below that, and
 * those are one finding about one piece of work — not three competing results
 * fighting each other for a place in the list.
 *
 * **Grouped by file ID, never by file name.** It was the name while a project
 * was a single PDF and identity and name were the same thing. Since a project
 * holds a tree, five files called `zugversuch.csv` in five projects collapsed
 * into one card, and which project the reader was looking at was anybody's
 * guess.
 *
 * The order is the server's, so a project sits where its best hit put it —
 * wherever in the tree that hit was found.
 */
export function groupByProject(hits: readonly SearchHit[]): ProjectGroup[] {
    const byProject = new Map<string, ProjectGroup>();
    const order: ProjectGroup[] = [];
    for (const hit of hits) {
        // A hit whose file belongs to no project (an older corpus) still
        // needs a home, and its own is the honest one.
        const projectKey = String(hit.project_id ?? `file:${hit.file_id ?? hit.filename}`);
        let group = byProject.get(projectKey);
        if (!group) {
            group = { project: hit, files: [] };
            byProject.set(projectKey, group);
            order.push(group);
        }
        // The header wants the report's facts, and the first file to match may
        // well be a CSV that has none. It asked `doc_type` — one of this
        // archive's five columns, and the wrong question for a corpus that
        // declares something else.
        if (!group.project.facts.length && hit.facts.length) group.project = hit;
        const fileKey = String(hit.file_id ?? hit.filename);
        let file = group.files.find((f) => String(f.doc.file_id ?? f.doc.filename) === fileKey);
        if (!file) {
            file = { doc: hit, matches: [] };
            group.files.push(file);
        }
        // A filename-only hit is not a text find: it contributes the file, so
        // the reader sees that it matched, and no match row to click.
        if (!isFilenameOnlySnippet(hit.snippet)) file.matches.push(hit);
    }
    return order;
}
