/**
 *  The analysis levels as an operator edits them.
 *
 *  A level IS an aspect — its id is the name steps are annotated with — and
 *  adds what a person reads: a name and a description in both languages, and
 *  the place in the order the pickers offer it
 *  (`mpa_corpus.aspects.LEVELS_SETTING`). "Everything" is not one of them; every
 *  picker offers it on its own. The rules are here once: which words a level
 *  shows in which language, what a new aspect may be called, and when a list
 *  is simply the seed's again (then nothing is stored, and a later release's
 *  seed applies).
 *
 *  The server checks the same things (`aspects.clean_levels`) and is the one
 *  that refuses; this only keeps the form from offering what it would refuse.
 */
import { ALL } from "./aspects"

export interface AspectLevelLabels {
    name_de: string
    name_en: string
    hint_de: string
    hint_en: string
}

export interface EditableLevel extends AspectLevelLabels {
    /** The aspect this level is. */
    id: string
    /** Whether a step of the graph the dialog was opened from serves the
     *  aspect — the picker hides a level for which none does. From the
     *  server, read-only. */
    served?: boolean
}

function german(locale: string): boolean {
    return locale.toLowerCase().startsWith("de")
}

/** The name in the interface's language, else the other one, else the id. */
export function levelName(level: Partial<AspectLevelLabels> & { id: string },
                          locale: string): string {
    const [first, second] = german(locale)
        ? [level.name_de, level.name_en] : [level.name_en, level.name_de]
    return (first || second || level.id).trim()
}

/** The description in the interface's language, else the other one. */
export function levelHint(level: Partial<AspectLevelLabels>, locale: string): string {
    const [first, second] = german(locale)
        ? [level.hint_de, level.hint_en] : [level.hint_en, level.hint_de]
    return (first || second || "").trim()
}

/** The list with one entry taken from `from` and put down at `to`, the index
 *  it ends up at. Out of range is no move. */
export function moveTo<T>(list: readonly T[], from: number, to: number): T[] {
    if (from < 0 || from >= list.length || to < 0 || to >= list.length) return [...list]
    const next = [...list]
    const [item] = next.splice(from, 1)
    next.splice(to, 0, item)
    return next
}

/** The picker's own choices, which no aspect may be called. */
const RESERVED = new Set(["none", "custom", ALL])

/** Whether `name` can be an aspect: what the seed and plugins write
 *  (`semantic-search`, `pdf/figures`), and nothing that needs quoting. */
export function validAspectName(name: string): boolean {
    return name.length > 0 && name.length <= 80 && !RESERVED.has(name)
        && /^[\p{L}\p{N}\-_./:]+$/u.test(name)
}

/** What is stored for a level — without the flags the server adds. */
export function stripped(level: EditableLevel): EditableLevel {
    return {
        id: level.id,
        name_de: level.name_de.trim(),
        name_en: level.name_en.trim(),
        hint_de: level.hint_de.trim(),
        hint_en: level.hint_en.trim(),
    }
}

/** Whether two lists say the same thing, order included. */
export function sameLevels(a: readonly EditableLevel[], b: readonly EditableLevel[]): boolean {
    return JSON.stringify(a.map(stripped)) === JSON.stringify(b.map(stripped))
}

/** What keeps a list from being saved, as i18n keys with the level's index —
 *  the same refusals the server makes, caught before the round trip. */
export function problems(levels: readonly EditableLevel[]): { index: number; key: string }[] {
    const out: { index: number; key: string }[] = []
    const seen = new Set<string>()
    levels.forEach((level, index) => {
        if (!validAspectName(level.id)) out.push({ index, key: "badName" })
        else if (seen.has(level.id)) out.push({ index, key: "twice" })
        seen.add(level.id)
    })
    return out
}
