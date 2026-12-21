import type { RingKind, RingRole, RingWarning, SearchRing } from "@/stores/groups";

/**
 * The rules of the search-ring editor (2026-11-30), apart from the component
 * so they can be read and tested without a page: how a term is written into a
 * ring, how a member's role turns, how a ring is found, and the CSV a list
 * goes out and comes back in.
 *
 * The server checks again (`backend.data.search.rings.check`): terms
 * trimmed and lowercased, duplicates in a ring dropped, a ring of fewer than
 * two members dropped.
 */

export const ROLES: RingRole[] = ["both", "input", "target"];
export const KINDS: RingKind[] = ["synonym", "material"];

/** The warning the server gave on a ring (2026-12-04, `rings.clashes`): it
 *  holds two values of one vocabulary group. Found by its terms as the
 *  server stores them, in any order. */
export function clashOf(ring: SearchRing, warnings: RingWarning[]): RingWarning | undefined {
    const key = (terms: string[]) => [...new Set(terms.map(normalTerm))].sort().join("\n");
    const terms = key(ring.members.map((m) => m.term));
    return warnings.find((w) => key(w.terms) === terms);
}

/** A term as the server stores it. */
export function normalTerm(raw: string): string {
    return raw.trim().split(/\s+/).join(" ").toLowerCase();
}

/** A ring with `raw` added; the same ring when it is empty or already in it. */
export function withTerm(ring: SearchRing, raw: string): SearchRing {
    const term = normalTerm(raw);
    if (!term || ring.members.some((m) => m.term === term)) return ring;
    return { ...ring, members: [...ring.members, { term, role: "both" }] };
}

/** The role after `role`, round: both → input → target → both. */
export function nextRole(role: RingRole): RingRole {
    return ROLES[(ROLES.indexOf(role) + 1) % ROLES.length];
}

/** Whether a ring has a member containing `query` (case and spacing
 *  ignored); every ring for an empty query. */
export function matches(ring: SearchRing, query: string): boolean {
    const q = normalTerm(query);
    return !q || ring.members.some((m) => m.term.includes(q));
}

/**
 * The CSV is written for the spreadsheet a group admin opens it in
 * (2026-12-09): semicolons, the German Excel default, and UTF-8 behind a byte
 * order mark, without which Excel reads `Prüfung` as `PrÃ¼fung` (the eval
 * export does the same). Read back, either separator is taken, and a file
 * that is not UTF-8 is read as Windows-1252, which is what Excel writes when
 * it saves a CSV; read as UTF-8, every umlaut became U+FFFD and the ring
 * stopped matching.
 */
const COLUMNS = ["ring", "kind", "term", "role"];
const SEP = ";";
/** The byte order mark that tells a spreadsheet the file is UTF-8. */
export const UTF8_BOM = "\uFEFF";

function cell(value: string): string {
    return /[";,\n]/.test(value) ? `"${value.replace(/"/g, '""')}"` : value;
}

/** A list as CSV, one line per member: `ring;kind;term;role`. */
export function toCsv(rings: SearchRing[]): string {
    const lines = [COLUMNS.join(SEP)];
    rings.forEach((ring, n) => {
        for (const m of ring.members) lines.push([String(n + 1), ring.kind, cell(m.term), m.role].join(SEP));
    });
    return lines.join("\n") + "\n";
}

/** The text of a CSV file: UTF-8 when it is, otherwise Windows-1252. */
export function decodeCsv(bytes: ArrayBuffer | Uint8Array): string {
    let text: string;
    try {
        text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    } catch {
        text = new TextDecoder("windows-1252").decode(bytes);
    }
    return text.startsWith(UTF8_BOM) ? text.slice(1) : text;
}

/** The cells of one CSV line, quotes honoured. */
function cells(line: string, sep: string): string[] {
    const out: string[] = [];
    let cur = "";
    let quoted = false;
    for (let i = 0; i < line.length; i++) {
        const c = line[i];
        if (quoted) {
            if (c === '"' && line[i + 1] === '"') {
                cur += '"';
                i++;
            } else if (c === '"') quoted = false;
            else cur += c;
        } else if (c === '"') quoted = true;
        else if (c === sep) {
            out.push(cur);
            cur = "";
        } else cur += c;
    }
    out.push(cur);
    return out.map((v) => v.trim());
}

/** The separator of a file: the one that splits its first line into the
 *  most cells, a semicolon on a tie. */
function separatorOf(lines: string[]): string {
    const first = lines.find((l) => l.trim()) ?? "";
    return cells(first, ",").length > cells(first, ";").length ? "," : ";";
}

/** A list read back from CSV (the header optional, `;` or `,` as the
 *  separator); lines that name no ring, an unknown kind or role are skipped
 *  and counted. */
export function fromCsv(text: string): { rings: SearchRing[]; skipped: number } {
    const byRing = new Map<string, SearchRing>();
    let skipped = 0;
    const lines = (text.startsWith(UTF8_BOM) ? text.slice(1) : text).split(/\r?\n/);
    const sep = separatorOf(lines);
    for (const line of lines) {
        if (!line.trim()) continue;
        const [ring, kind, term, role = "both"] = cells(line, sep);
        if (ring.toLowerCase() === COLUMNS[0] && kind?.toLowerCase() === COLUMNS[1]) continue;
        if (!ring || !term || !KINDS.includes(kind as RingKind) || !ROLES.includes(role as RingRole)) {
            skipped++;
            continue;
        }
        const found = byRing.get(ring) ?? { kind: kind as RingKind, members: [] };
        byRing.set(ring, { ...withTerm(found, term), kind: found.kind });
        const last = byRing.get(ring)!;
        const member = last.members.find((m) => m.term === normalTerm(term));
        if (member) member.role = role as RingRole;
    }
    return { rings: [...byRing.values()], skipped };
}
