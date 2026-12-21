import { editorMessages } from "@mpa/corpus-pipeline-editor";

import de from "./locales/de";
import enUS from "./locales/en-US";

/**
 * The catalogue the interface renders from: this application's strings plus
 * those of every package it mounts.
 *
 * The editor keeps its own (500 keys for the canvas, the inspector and the run
 * ledger) and they are merged here rather than copied into `locales/`: a key
 * belongs to whoever renders it, and the two files stay reviewable. The merge is
 * shallow because the namespaces are disjoint — `pipeline.*`, `runs.*` and
 * `items.*` are the editor's alone, and `locales.test.ts` would notice if that
 * ever stopped being true.
 */
export const messages = {
    "de": { ...de, ...editorMessages["de"] },
    "en-US": { ...enUS, ...editorMessages["en-US"] },
};
