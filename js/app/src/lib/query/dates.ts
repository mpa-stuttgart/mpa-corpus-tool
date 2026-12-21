/**
 * Date values of the query language (docs/develop/query-language.md §4.3).
 *
 * Three accepted forms — absolute ISO, relative offset and named period. The
 * parser only *validates* a token and keeps it verbatim in the AST; resolving
 * happens at query execution time (`resolveDateToken`), so a saved or shared
 * query stays relative: `created:>-7d` means "the last seven days" forever, not
 * "since the day I saved this".
 *
 * The current registry has no `date` field (the year badge is an integer year —
 * see `registry.ts`), but the type is part of the contract, so this module is
 * complete and tested: adding a date control later needs a registry entry only.
 */

/** `-7d`, `+2w`, `-3mo`, `-1y` — sign, amount, unit. */
const RELATIVE_RE = /^([+-])(\d+)(d|w|mo|y)$/;
/** `2026-01-31` optionally with `T14:00` / `T14:00:00`. */
const ISO_RE = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?)?$/;

export const NAMED_PERIODS = [
    "today",
    "yesterday",
    "this_week",
    "last_week",
    "this_month",
    "last_month",
    "this_year",
] as const;

export type NamedPeriod = (typeof NAMED_PERIODS)[number];

export type DateTokenKind = "iso" | "relative" | "named";

/** A resolved date value: an inclusive [from, to] interval in ISO form. */
export interface DateRange {
    from: string;
    to: string;
}

/** Whether a token is a well-formed date value of any of the three forms. */
export function isDateToken(raw: string): boolean {
    return dateTokenKind(raw) !== null;
}

export function dateTokenKind(raw: string): DateTokenKind | null {
    const token = raw.trim();
    if (ISO_RE.test(token)) return "iso";
    if (RELATIVE_RE.test(token)) return "relative";
    if ((NAMED_PERIODS as readonly string[]).includes(token.toLowerCase())) return "named";
    return null;
}

function iso(date: Date): string {
    const y = date.getFullYear();
    const m = String(date.getMonth() + 1).padStart(2, "0");
    const d = String(date.getDate()).padStart(2, "0");
    return `${y}-${m}-${d}`;
}

function startOfWeek(date: Date): Date {
    // ISO week: Monday is the first day.
    const d = new Date(date);
    const shift = (d.getDay() + 6) % 7;
    d.setDate(d.getDate() - shift);
    return d;
}

function addDays(date: Date, days: number): Date {
    const d = new Date(date);
    d.setDate(d.getDate() + days);
    return d;
}

/**
 * Resolve a date token against `now` (the *execution* time) to an inclusive
 * day interval. Returns null for a token that is not a date value.
 *
 * Relative offsets span from the shifted day to today (`-7d` = the last seven
 * days), which is what a user means by "created:>-7d"; named periods span their
 * whole calendar period.
 */
export function resolveDateToken(raw: string, now: Date = new Date()): DateRange | null {
    const token = raw.trim();
    const isoMatch = ISO_RE.exec(token);
    if (isoMatch) {
        const day = `${isoMatch[1]}-${isoMatch[2]}-${isoMatch[3]}`;
        return { from: day, to: day };
    }
    const rel = RELATIVE_RE.exec(token);
    if (rel) return resolveRelative(rel, now);
    return resolveNamedPeriod(token, now);
}

/** `-7d`, `+2w`, `-3mo`, `-1y`: from the shifted day to today, or back. */
function resolveRelative(rel: RegExpExecArray, now: Date): DateRange {
    const sign = rel[1] === "-" ? -1 : 1;
    const amount = Number(rel[2]) * sign;
    const shifted = new Date(now);
    if (rel[3] === "d") shifted.setDate(shifted.getDate() + amount);
    else if (rel[3] === "w") shifted.setDate(shifted.getDate() + amount * 7);
    else if (rel[3] === "mo") shifted.setMonth(shifted.getMonth() + amount);
    else shifted.setFullYear(shifted.getFullYear() + amount);
    return sign < 0 ? { from: iso(shifted), to: iso(now) } : { from: iso(now), to: iso(shifted) };
}

/** A named calendar period, whole; null for a token that names none. */
function resolveNamedPeriod(token: string, now: Date): DateRange | null {
    switch (token.toLowerCase() as NamedPeriod) {
        case "today":
            return { from: iso(now), to: iso(now) };
        case "yesterday": {
            const d = addDays(now, -1);
            return { from: iso(d), to: iso(d) };
        }
        case "this_week": {
            const start = startOfWeek(now);
            return { from: iso(start), to: iso(addDays(start, 6)) };
        }
        case "last_week": {
            const start = addDays(startOfWeek(now), -7);
            return { from: iso(start), to: iso(addDays(start, 6)) };
        }
        case "this_month": {
            const start = new Date(now.getFullYear(), now.getMonth(), 1);
            const end = new Date(now.getFullYear(), now.getMonth() + 1, 0);
            return { from: iso(start), to: iso(end) };
        }
        case "last_month": {
            const start = new Date(now.getFullYear(), now.getMonth() - 1, 1);
            const end = new Date(now.getFullYear(), now.getMonth(), 0);
            return { from: iso(start), to: iso(end) };
        }
        case "this_year":
            return {
                from: iso(new Date(now.getFullYear(), 0, 1)),
                to: iso(new Date(now.getFullYear(), 11, 31)),
            };
        default:
            return null;
    }
}

/** Preset list of the date value editor (§7.3) — writes the *relative* token. */
export const DATE_PRESETS: Array<{ token: string; labelKey: string }> = [
    { token: "today", labelKey: "query.date.today" },
    { token: "yesterday", labelKey: "query.date.yesterday" },
    { token: "-7d", labelKey: "query.date.last7d" },
    { token: "-30d", labelKey: "query.date.last30d" },
    { token: "this_month", labelKey: "query.date.thisMonth" },
    { token: "last_month", labelKey: "query.date.lastMonth" },
    { token: "this_year", labelKey: "query.date.thisYear" },
    { token: "-1y", labelKey: "query.date.lastYear" },
];
