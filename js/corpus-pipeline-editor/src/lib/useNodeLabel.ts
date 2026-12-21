import { computed, inject, provide, type ComputedRef, type InjectionKey } from "vue";
import { useI18n } from "vue-i18n";

import { contentTypeName } from "./contentTypes";
import { authoredLabel, uniqueStepTitles, type TitledNode } from "./stepTitles";
import { usePipelineStore } from "../stores/pipelines";

/** A step as any row names it: a node, a slice, a summary row, a failure. */
export interface StepRef {
    node_id?: string | null;
    kind?: string | null;
    label?: string | null;
}

/** A node with what it works on, resolved (`item_type`) or declared. */
export interface UnitNode extends TitledNode {
    item_type?: string | null;
    input_type?: string | null;
}

/** The titles of the graph on screen, provided by the page that holds it
 *  (`provideStepTitles`) — so the card, the slot strip, the run list and every
 *  panel say the same name for a step (`lib/stepTitles`). */
const STEP_TITLES: InjectionKey<ComputedRef<Map<string, string>>> =
    Symbol("mpa-step-titles");

/**
 * Display names for pipeline steps — the ONE place that knows how a node kind
 * becomes a label.
 *
 * Node kinds carry dots ("embed.items"). vue-i18n resolves message keys as
 * paths, so a literal key "embed.items" inside `pipeline.node` is never found
 * and every card silently fell back to the raw kind id. The catalogue therefore
 * stores the names under underscore keys ("embed_items") and this helper
 * translates the kind into that key. Every surface that names a step (canvas
 * card, step panel, palette, inspector, slot strip, header) goes through here,
 * so they can never disagree again.
 */
export function useNodeLabel() {
    const { t, te, locale } = useI18n();
    const store = usePipelineStore();

    /** What a CONTRIBUTED kind says about itself, in the reader's language.
     *
     *  A plugin's kind has no entry in the catalogue below and never will — a
     *  third party cannot add one — so it declares its own name in its
     *  manifest and the host passes it through. Undefined for a built-in,
     *  which is deliberate: two places naming one kind is the pair that
     *  drifts, and the catalogue wins because it is translated with the rest
     *  of the interface. */
    function contributed(kind: string, field: "name" | "description"):
        string | undefined {
        const said = store.byKind[kind]?.[field];
        if (!said) return undefined;
        return said[locale.value] ?? said.de ?? Object.values(said)[0];
    }

    /** Translated name of a node kind; what a plugin calls it; and the raw
     *  kind as the last resort (a new kind must show up, not vanish). */
    function kindLabel(kind: string): string {
        const key = `pipeline.node.${kind.replace(/\./g, "_")}`;
        return te(key) ? t(key) : (contributed(kind, "name") ?? kind);
    }

    /** What a step is called on screen: its authored label, or the translated
     *  kind — the same rule everywhere. */
    function nodeTitle(node: { kind: string; label?: string | null }): string {
        return node.label || kindLabel(node.kind);
    }

    /** ONE line: what a step does. The tooltip on every card and every palette
     *  row, so it has to read at a glance — a paragraph on hover is a wall the
     *  pointer put in front of the canvas (2026-09-02). Empty for a
     *  kind without a catalogue entry (an empty tooltip beats a raw key). */
    function kindDescription(kind: string): string {
        const key = `pipeline.desc.${kind.replace(/\./g, "_")}`;
        return te(key) ? t(key) : (contributed(kind, "description") ?? "");
    }

    /** The same step at length, with its example — for the inspector, which is
     *  open because somebody is configuring this step and has room to read.
     *  Falls back to the one-liner: a kind with nothing more to say (and every
     *  contributed kind, which declares one text) still explains itself. */
    function kindDetail(kind: string): string {
        const key = `pipeline.detail.${kind.replace(/\./g, "_")}`;
        return te(key) ? t(key) : kindDescription(kind);
    }

    const titles = inject(STEP_TITLES, null);

    /** What a step is called on screen: its title in the graph on screen,
     *  unique there; outside it (a step of another version, a page without a
     *  graph) its authored label or its kind's name — never its node id
     *  unless nothing else is known. */
    function stepTitle(step: StepRef): string {
        const known = step.node_id ? titles?.value.get(step.node_id) : undefined;
        return known || authoredLabel(step) || (step.kind ? kindLabel(step.kind) : "")
            || step.node_id || "";
    }

    return { kindLabel, nodeTitle, stepTitle, kindDescription, kindDetail };
}

/** Provide the unique titles of `nodes` to every component below. */
export function provideStepTitles(nodes: () => readonly UnitNode[]):
    ComputedRef<Map<string, string>> {
    const { kindLabel } = useNodeLabel();
    const { locale } = useI18n();
    const store = usePipelineStore();
    const titles = computed(() => uniqueStepTitles(
        nodes(),
        (n) => authoredLabel(n) || kindLabel(n.kind),
        (n) => {
            const id = n.item_type || n.input_type;
            return id ? contentTypeName(store.byContentType[id], locale.value, id) : "";
        },
    ));
    provide(STEP_TITLES, titles);
    return titles;
}
