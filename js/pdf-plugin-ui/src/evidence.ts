import { findLoose, normalizeLoose, type LooseMatch } from "./looseMatch";

/**
 * Where the sentences a claim rests on stand on one page.
 *
 * The host sends them verbatim from the cited item's text
 * (`PluginFocus.passages`, ui_sdk 2.3). They were read out of the report by
 * whichever step published that text, not typed against this text layer, so a
 * sentence may differ from the layer in a character or two — a ligature the
 * reading spelled out, a line-break hyphen it repaired, a word the OCR misread.
 * The loose match absorbs the first kinds; for the rest a sentence that does
 * not match whole is tried in runs of {@link RUN_WORDS} words, and every run
 * found is painted. Most of the sentence lit is still the sentence.
 *
 * Each needle is taken ONCE, at its first place on the page: a sentence stands
 * in a report once, and a run that also turns up elsewhere is not evidence
 * there.
 */

/** Words per run when a sentence does not match whole. */
export const RUN_WORDS = 6;
/** A run shorter than this (compared loosely) is too common to paint alone. */
export const RUN_MIN_CHARS = 20;

function runsOf(sentence: string): string[] {
    const words = sentence.split(/\s+/).filter(Boolean);
    const out: string[] = [];
    for (let i = 0; i < words.length; i += RUN_WORDS) {
        let run = words.slice(i, i + RUN_WORDS);
        // A short tail joins the run before it rather than standing alone.
        if (run.length < RUN_WORDS / 2 && out.length) {
            out[out.length - 1] = `${out[out.length - 1]} ${run.join(" ")}`;
            break;
        }
        out.push(run.join(" "));
        run = [];
    }
    return out.filter((r) => normalizeLoose(r).norm.length >= RUN_MIN_CHARS);
}

/** The ranges of `text` to paint for `sentences`, in page order. Empty when
 *  none of them stands on this page. */
export function findEvidence(text: string, sentences: readonly string[]): LooseMatch[] {
    const found: LooseMatch[] = [];
    for (const sentence of sentences) {
        const whole = findLoose(text, sentence)[0];
        if (whole) {
            found.push(whole);
            continue;
        }
        for (const run of runsOf(sentence)) {
            const at = findLoose(text, run)[0];
            if (at) found.push(at);
        }
    }
    found.sort((a, b) => a.start - b.start);
    // Neighbouring runs of one sentence overlap nothing but may touch; merge so
    // one sentence paints as one stretch.
    const merged: LooseMatch[] = [];
    for (const m of found) {
        const last = merged[merged.length - 1];
        if (last && m.start <= last.end + 2) last.end = Math.max(last.end, m.end);
        else merged.push({ ...m });
    }
    return merged;
}
