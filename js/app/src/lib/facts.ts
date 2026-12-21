import type { HitFact } from "@/composables/usePdfList";

/**
 * What a row says about the report it came from.
 *
 * WHICH facts is the data set's declaration (`mpa_corpus.fields`,
 * `display="line"`), resolved on the server, so a fact arrives with its name
 * beside its value and nothing here looks one up. It was five fields of the
 * MPA's — `mpa_no`, `doc_type`, `project`, `year`, `customer` — typed into the
 * hit shape and rendered by four components that each picked a different
 * subset, with the German label baked into the template.
 *
 * Two renderings, because there are two media and they do not want the same
 * thing. A LINE under a report's name joins the values: the list is the
 * context, and a subline of "Nummer: 1234 · Jahr: 2013" spends half its width
 * saying what the reader can see. A text a MODEL reads labels each one,
 * because a model has no column headers. The backend renders its own labelled
 * form for the same reason (`tools._fact_line`).
 */

/** The values, joined — the subline under a report's name. */
export function factLine(facts: readonly HitFact[] | undefined): string {
    return (facts ?? [])
        .map((f) => f.value)
        .filter(Boolean)
        .join(" · ");
}

/** What one fact is CALLED, in this locale. The id where the declaration named
 *  no language: unmistakable, and better than a guess at a translation. */
export function factName(fact: HitFact, locale: string): string {
    return fact.name?.[locale] || fact.name?.["en-US"] || fact.name?.de || fact.id;
}

/** `Name: Wert`, joined — for the surfaces with room for the words. */
export function factLabels(
    facts: readonly HitFact[] | undefined,
    locale: string,
): string {
    return (facts ?? [])
        .filter((f) => f.value)
        .map((f) => `${factName(f, locale)}: ${f.value}`)
        .join(" · ");
}

/** One fact by id, for the rare caller that genuinely wants a named one. */
export function factOf(
    facts: readonly HitFact[] | undefined,
    id: string,
): HitFact | undefined {
    return (facts ?? []).find((f) => f.id === id);
}

/**
 * The inline SVG configured for one of a row's facts, or "".
 *
 * A row's leading glyph was `docTypeIcon(hit.doc_type)`: seven German strings
 * of this archive's (`Bericht`, `Studienarbeit`, `Diplomarbeit` …) mapped to
 * lucide components in the browser. A department that files `Vertrag` and
 * `Gutachten` got the generic page on every row, and there was nowhere to say
 * otherwise.
 *
 * The icon is the VALUE's, and it has had a home since the vocabulary got one:
 * `vocabulary.icon`, sanitised by the host and published by `/api/filters`
 * beside every facet value. So the row asks the same table the filter menu
 * asks. The first fact that has one wins — declaration order, which is the
 * order a deployment wrote its rules in.
 */
export function factIcon(
    facts: readonly HitFact[] | undefined,
    fields: readonly {
        id: string;
        values?: readonly { value: string; icon?: string | null }[];
    }[] | undefined,
): string {
    for (const fact of facts ?? []) {
        const field = (fields ?? []).find((f) => f.id === fact.id);
        const icon = field?.values?.find((v) => v.value === fact.value)?.icon;
        if (icon) return icon;
    }
    return "";
}
