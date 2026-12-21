import type { Component } from "vue";
import { File } from "@lucide/vue";

/**
 * The generic document glyph, for a row whose facts carry no icon of their own.
 *
 * There was a table here: seven of this archive's German document types
 * (`Bericht`, `Abschlussbericht`, `Studienarbeit`, `Diplomarbeit` …) mapped to
 * lucide components, so a department filing `Vertrag` and `Gutachten` got this
 * fallback on every row and had nowhere to say otherwise.
 *
 * An icon per VALUE has had a home since the vocabulary got one
 * (`vocabulary.icon`, sanitised by the host and published beside every facet
 * value by `/api/filters`), and a row asks that same table now — see
 * `lib/facts.factIcon`. What is left here is the answer for a report nothing
 * has said anything about, which is a real state and not a missing entry.
 */
export const GENERIC_DOC_ICON: Component = File;
