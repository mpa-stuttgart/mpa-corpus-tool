/**
 * What a group uses (2026-12-16): the shapes of `/api/groups/{id}/usage` and
 * `/api/admin/usage`, the period a page asks for, and the arithmetic and
 * formatting the usage tables draw with. Pure: the components only lay it out.
 *
 * Exact and estimated stay apart here as they do on the server: storage rows,
 * tokens, items and the measured milliseconds are counted; a slice's time and
 * tokens split over the groups it computed for, and a group's share of a
 * shared index, are allocations — the page says so beside them; tokens a
 * model's server did not report are estimates, and marked as such.
 */
export interface Measured {
    bytes: number;
    rows: number;
}

export type StorageKinds = Record<string, Measured>;

export interface IndexShare {
    bytes: number;
    share: number;
}

export interface TokenRow {
    purpose: string;
    detail: string;
    model: string;
    service: string;
    prompt: number;
    completion: number;
    calls: number;
    /** Of `prompt`/`completion`, how many are an estimate (a model a
     *  plugin's service reached itself without reporting its tokens). */
    estimated_prompt?: number;
    estimated_completion?: number;
}

export interface StepRow {
    kind: string;
    demand: boolean;
    slices: number;
    slice_ms: number;
    items: number;
    item_ms: number;
    ms_items: number;
    cpu_ms: number;
    cpu_items: number;
}

export interface PipelineUsage {
    wall_ms: number;
    days: { day: string; wall_ms: number }[];
    pipelines: { pipeline_id: number; name: string; wall_ms: number }[];
    steps: StepRow[];
}

export interface StorageUsage {
    taken_at: string | null;
    kinds: StorageKinds;
    index_estimate?: Record<string, IndexShare>;
    running: boolean;
    error: string;
}

export interface GroupUsage {
    period: { from: string; to: string };
    group: { id: number; name: string };
    storage: StorageUsage;
    tokens: TokenRow[];
    pipeline: PipelineUsage;
}

export interface GroupFigures {
    id: number;
    name: string;
    prompt: number;
    completion: number;
    calls: number;
    /** Of the group's tokens, how many are an estimate. */
    estimated?: number;
    wall_ms: number;
    slices: number;
    slice_ms: number;
    items: number;
    item_ms: number;
    ms_items: number;
    cpu_ms: number;
    cpu_items: number;
    storage: StorageKinds;
    index_estimate: Record<string, IndexShare>;
}

export interface InstallationUsage {
    period: { from: string; to: string };
    groups: GroupFigures[];
    uploads: GroupFigures;
    installation: {
        storage: StorageUsage;
        tokens: TokenRow[];
        pipeline: PipelineUsage;
    };
}

// --- The period -------------------------------------------------------------

export type PeriodChoice = "24h" | "7d" | "30d" | "custom";

export const PERIOD_CHOICES: PeriodChoice[] = ["24h", "7d", "30d", "custom"];

const HOURS: Record<Exclude<PeriodChoice, "custom">, number> = {
    "24h": 24,
    "7d": 7 * 24,
    "30d": 30 * 24,
};

/** `from`/`to` for the API. A custom period is two dates; `to` is the day
 *  after the last one asked for, so the last day counts whole. */
export function periodQuery(
    choice: PeriodChoice,
    now: Date,
    custom?: { from: string; to: string },
): { from: string; to?: string } | null {
    if (choice !== "custom") {
        const from = new Date(now.getTime() - HOURS[choice] * 3_600_000);
        return { from: from.toISOString() };
    }
    if (!custom?.from || !custom.to || custom.from > custom.to) return null;
    const after = new Date(`${custom.to}T00:00:00Z`);
    after.setUTCDate(after.getUTCDate() + 1);
    return { from: `${custom.from}T00:00:00Z`, to: after.toISOString() };
}

export function usagePath(base: string, query: { from: string; to?: string }, lang?: string): string {
    const params = new URLSearchParams({ from: query.from });
    if (query.to) params.set("to", query.to);
    if (lang) params.set("lang", lang);
    return `${base}?${params.toString()}`;
}

// --- Formatting -------------------------------------------------------------

const BYTE_UNITS = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"];

/** Bytes in binary units, one decimal below ten of a unit. */
export function formatBytes(bytes: number, locale: string): string {
    let value = Math.max(0, bytes);
    let unit = 0;
    while (value >= 1024 && unit < BYTE_UNITS.length - 1) {
        value /= 1024;
        unit += 1;
    }
    const digits = unit > 0 && value < 10 ? 1 : 0;
    const shown = new Intl.NumberFormat(locale, {
        maximumFractionDigits: digits,
        minimumFractionDigits: digits,
    }).format(value);
    return `${shown} ${BYTE_UNITS[unit]}`;
}

export interface DurationUnits {
    d: string;
    h: string;
    min: string;
    s: string;
}

/** A duration in its two largest units ("3 d 4 h", "2 h 13 min", "45 s"). */
export function formatDuration(ms: number, units: DurationUnits): string {
    const s = Math.round(Math.max(0, ms) / 1000);
    const parts: [number, string][] = [
        [Math.floor(s / 86_400), units.d],
        [Math.floor((s % 86_400) / 3600), units.h],
        [Math.floor((s % 3600) / 60), units.min],
        [s % 60, units.s],
    ];
    const first = parts.findIndex(([n]) => n > 0);
    if (first < 0) return `0 ${units.s}`;
    return parts
        .slice(first, first + 2)
        .filter(([n]) => n > 0)
        .map(([n, unit]) => `${n} ${unit}`)
        .join(" ");
}

export function formatCount(n: number, locale: string): string {
    return new Intl.NumberFormat(locale).format(n);
}

// --- Storage ----------------------------------------------------------------

/** The kinds of derived rows, in the order a table lists them. */
export const DERIVED_KINDS = [
    "items",
    "item_text",
    "file_text",
    "statements",
    "vectors",
    "visual_vectors",
    "attributes",
    "field_values",
    "renditions",
    "item_blobs",
] as const;

const NONE: Measured = { bytes: 0, rows: 0 };

export function originals(kinds: StorageKinds): { platform: Measured; agent: Measured } {
    return {
        platform: kinds.originals_platform ?? NONE,
        agent: kinds.originals_agent ?? NONE,
    };
}

/** Every derived kind there is, with zero for the ones the group has none of. */
export function derived(kinds: StorageKinds): ({ kind: string } & Measured)[] {
    return DERIVED_KINDS.map((kind) => ({ kind, ...(kinds[kind] ?? NONE) }));
}

export function derivedBytes(kinds: StorageKinds): number {
    return derived(kinds).reduce((sum, row) => sum + row.bytes, 0);
}

export function originalBytes(kinds: StorageKinds): number {
    const o = originals(kinds);
    return o.platform.bytes + o.agent.bytes;
}

// --- Tokens -----------------------------------------------------------------

export interface TokenSum {
    key: string;
    prompt: number;
    completion: number;
    calls: number;
    /** Of `prompt` and `completion` together, how many are an estimate. */
    estimated: number;
}

function summed(rows: TokenRow[], keyOf: (row: TokenRow) => string): TokenSum[] {
    const out = new Map<string, TokenSum>();
    for (const row of rows) {
        const key = keyOf(row);
        const got = out.get(key) ?? { key, prompt: 0, completion: 0, calls: 0, estimated: 0 };
        got.prompt += row.prompt;
        got.completion += row.completion;
        got.calls += row.calls;
        got.estimated += (row.estimated_prompt ?? 0) + (row.estimated_completion ?? 0);
        out.set(key, got);
    }
    return [...out.values()].sort(
        (a, b) => b.prompt + b.completion - (a.prompt + a.completion) || a.key.localeCompare(b.key),
    );
}

/** Tokens per purpose; a pipeline step and a demand per step kind, a
 *  comparison per what within it was spent (lead, subagent, stand, ...). */
export function byPurpose(rows: TokenRow[]): TokenSum[] {
    return summed(rows, (r) => (r.detail ? `${r.purpose}:${r.detail}` : r.purpose));
}

export function byModel(rows: TokenRow[]): TokenSum[] {
    return summed(rows, (r) => r.model || "?");
}

export function tokenTotal(rows: TokenRow[]): TokenSum {
    return summed(rows, () => "all")[0] ?? { key: "all", prompt: 0, completion: 0, calls: 0, estimated: 0 };
}

// --- The pipeline -----------------------------------------------------------

export function stepTotals(steps: StepRow[]): StepRow {
    const total: StepRow = {
        kind: "",
        demand: false,
        slices: 0,
        slice_ms: 0,
        items: 0,
        item_ms: 0,
        ms_items: 0,
        cpu_ms: 0,
        cpu_items: 0,
    };
    for (const s of steps) {
        total.slices += s.slices;
        total.slice_ms += s.slice_ms;
        total.items += s.items;
        total.item_ms += s.item_ms;
        total.ms_items += s.ms_items;
        total.cpu_ms += s.cpu_ms;
        total.cpu_items += s.cpu_items;
    }
    return total;
}

/** The share of a day bar, of the busiest day (0..1). */
export function dayShares(days: { day: string; wall_ms: number }[]): number[] {
    const top = Math.max(0, ...days.map((d) => d.wall_ms));
    return days.map((d) => (top > 0 ? d.wall_ms / top : 0));
}

// --- Reading ----------------------------------------------------------------

async function read<T>(path: string, method = "GET"): Promise<T> {
    const res = await fetch(path, { method, credentials: "include" });
    if (!res.ok) {
        let detail = String(res.status);
        try {
            const body = await res.json();
            if (typeof body?.detail === "string") detail = body.detail;
        } catch {
            /* the status says enough */
        }
        throw new Error(detail);
    }
    return (await res.json()) as T;
}

export type Period = { from: string; to?: string };

export function fetchGroupUsage(groupId: number, query: Period, lang: string): Promise<GroupUsage> {
    return read<GroupUsage>(usagePath(`/api/groups/${groupId}/usage`, query, lang));
}

export function fetchInstallationUsage(query: Period, lang: string): Promise<InstallationUsage> {
    return read<InstallationUsage>(usagePath("/api/admin/usage", query, lang));
}

/** Count what the groups hold again; the snapshot is taken in the background. */
export function recount(groupId: number | null, lang: string): Promise<{ started: boolean; running: boolean }> {
    const base = groupId === null ? "/api/admin/usage/recount" : `/api/groups/${groupId}/usage/recount`;
    return read(`${base}?lang=${encodeURIComponent(lang)}`, "POST");
}
