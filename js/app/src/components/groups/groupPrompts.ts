import type { GroupPrompt, GroupPrompts, GroupPromptsBody, PromptLang } from "@/stores/groups";

/**
 * The rules of the prompt tab (2026-10-21), apart from the component so they
 * can be read and tested without a page: which text a field shows, what an
 * edit stores, and what goes to the server.
 *
 * A field shows the group's own text, or the catalogue's while there is none.
 * Typing the catalogue's text back is the same as resetting: it is stored as
 * none, so a later default reaches the group (the server does the same).
 */

/** The group's drafts: its own texts, per language. The description of its
 *  holdings is the tab Settings' (2026-12-14), and a prompt save leaves it. */
export interface PromptDrafts {
    own: Record<string, Record<PromptLang, string | null>>;
}

export function draftsOf(page: GroupPrompts): PromptDrafts {
    return {
        own: Object.fromEntries(page.prompts.map((p) => [p.key, { de: p.own.de, en: p.own.en }])),
    };
}

/** What the field of `prompt` shows in `lang`. */
export function shown(prompt: GroupPrompt, drafts: PromptDrafts, lang: PromptLang): string {
    return drafts.own[prompt.key]?.[lang] ?? prompt.default[lang];
}

/** What an edit stores: the text, or null where it is the catalogue's. */
export function edited(prompt: GroupPrompt, lang: PromptLang, value: string): string | null {
    return value.trim() === "" || value.trim() === prompt.default[lang].trim() ? null : value;
}

/** Whether `prompt` has a text of the group's own in `lang`. */
export function isOwn(prompt: GroupPrompt, drafts: PromptDrafts, lang: PromptLang): boolean {
    return drafts.own[prompt.key]?.[lang] != null;
}

/** The body of a save: every prompt, so a save is the whole state of them.
 *  Without `holdings` the server keeps the stored description. */
export function bodyOf(drafts: PromptDrafts): GroupPromptsBody {
    const prompts: GroupPromptsBody["prompts"] = {};
    for (const [key, texts] of Object.entries(drafts.own)) {
        if (texts.de != null || texts.en != null) prompts[key] = { ...texts };
    }
    return { prompts };
}

/** A placeholder as it is written in a text. */
export function placeholder(name: string): string {
    return `{${name}}`;
}

/**
 * Which prompts the tab lists (2026-12-01): those with a text of the group's
 * own in either language — a row does not vanish when the language tab
 * switches — and those picked for editing since the page opened, which stay
 * while being written even once their text is the default again. The rest
 * are behind one picker: most groups never change a prompt, and ten rows
 * saying "Default" were ten rows of nothing.
 */
export function listed(prompts: GroupPrompt[], drafts: PromptDrafts,
                       picked: ReadonlySet<string>): GroupPrompt[] {
    return prompts.filter((p) => picked.has(p.key)
        || drafts.own[p.key]?.de != null || drafts.own[p.key]?.en != null);
}
