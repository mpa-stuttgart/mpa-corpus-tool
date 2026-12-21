/**
 * `@mpa/plugin-sdk` — writing a browser module for the corpus platform.
 *
 *     import { SHARED_EXTERNALS, type PluginHost } from "@mpa/plugin-sdk";
 *
 *     export function register(host: PluginHost) {
 *         return { viewers: [{ contentTypes: ["application/vnd.ms-excel"],
 *                              component: SheetViewer }] };
 *     }
 *
 * The module is fetched by the host from your service and served from the
 * host's own origin, so it runs in the application's page with the
 * application's Vue. Build with `SHARED_EXTERNALS` external — see the README
 * for why bundling your own Vue is not a size problem but a correctness one.
 */
export type { PluginHost, PluginUser, PluginCitation,
              PluginFocus, PluginPosition } from "./host";
export type { PluginModule, PluginContribution, FileViewer, ItemRef } from "./contribution";
export type { ItemEmbed, EmbedItem } from "./embed";
export type { ViewerContext, ViewerFile, ViewerProps } from "./viewer";

/**
 * The specifiers the host's page resolves through its import map. Mark exactly
 * these external in your bundle and you get the host's instances; bundle one
 * and you get your own, which breaks injection, reactivity and pinia in ways
 * that read as bugs in your plugin.
 *
 * This list is the host's (`js/app/src/plugins/runtime/importmap.ts`) — it is
 * repeated here because a plugin builds without the host's source, and it is
 * checked against the host's list by the application's test suite.
 */
export const SHARED_EXTERNALS = ["vue", "pinia", "vue-i18n", "vue-router"] as const;

/**
 * The UI contract this SDK is written against. Put it in your manifest as
 *  `presentation.ui.ui_sdk`; a host that speaks a different major refuses the
 *  module visibly rather than loading it and failing later.
 *
 * **2** (2026-08-23) is what a viewer needs to be a real reader rather than a
 * demonstration that one could exist. Three changes, all of them things the
 * built-in PDF reader had and no plugin could reach:
 *
 *   * a viewer component is handed ONE prop, `view: ViewerContext`, carrying
 *     the file, where to go, what to paint, whether it owns the keyboard, and
 *     where a quote goes — per MOUNT, because the workbench and the admin
 *     preview are not the same surface. `focus`, `showing` and `cite` are off
 *     `PluginHost`, where they answered for the workbench whoever asked.
 *   * `contentUrl` takes a `rendition`, so a viewer can ask for the searchable
 *     copy of a scan instead of the scan.
 *   * a module may ship FILES beside itself (`presentation.ui.assets`), served
 *     next to it under the host's origin. One file is not enough for a viewer
 *     that decodes a format: the decoder runs off the main thread, and a
 *     thread is a second file.
 *
 * **2.1** (2026-08-24) adds `PluginContribution.embeds`: how ONE of your items
 * looks enlarged and on its own, in an answer in the chat. The host drew that
 * itself, as an `<img>`, which was right for exactly as long as the only
 * embeddable thing on the platform was a crop of a PDF page. Additive, so the
 * major does not move: a module written against 2 loads unchanged and simply
 * contributes none, and the host draws a picture as it always did. Read
 * `host.uiSdk` to light it up conditionally.
 *
 * **2.2** (2026-09-01) adds `ViewerContext.dragQuote`: quoting a passage by
 * DRAGGING it, next to the button that was the only way to. A selection drags
 * without anyone asking for it, so that gesture happens whether a viewer serves
 * it or not — and unserved it carries `text/plain` and nothing else, so the
 * wording arrived in the chat and the file and page it came from did not.
 * Additive like 2.1: a module written against 2 never calls it, and a
 * selection dragged out of such a viewer stays what the browser makes of it.
 *
 * **2.3** (2026-09-26) adds `PluginFocus.passages`: the sentences a clicked
 * claim rests on, so a citation lights the evidence and not every search word
 * on the page. Additive: a viewer written against 2.2 paints `terms` as it
 * always did, and a host older than 2.3 simply sends none.
 *
 * **2.4** (2026-10-24) adds `contentUrl({ rendition, make })`: a rendition
 * nothing has made yet, made now by the plugin that claims the file, for a
 * viewer that cannot draw the file itself. Additive: a host older than 2.4
 * answers with the file, as for any rendition it does not have.
 *
 * **2.5** (2026-11-06) adds `host.apiUrl(path)`: the host may be served under
 * a path, and an address a module writes into an `<img src>` or `<a href>`
 * itself has to be placed under it. `fetch` and `contentUrl` already are.
 * Additive: at the root it returns the path unchanged, and a module written
 * against 2.4 that draws only through `contentUrl` needs nothing.
 *
 * **3.0** (2026-12-21) drops `host.desktop`: there is no desktop shell any
 * more. Breaking only for a module that used it; any other loads unchanged
 * once its manifest declares 3.
 */
export const UI_SDK = "3.0";

/**
 * The class the host puts on the element a contributed viewer is mounted in,
 * and which every selector of your stylesheet must sit under.
 *
 * Your module's CSS is attached to the HOST's document, after the
 * application's own, and both are built with Tailwind — so both ship `.px-3`,
 * `.flex`, `.absolute`, in the same layer, and the later sheet wins on the
 * other one's markup. Scoping is what keeps the two apart; `scopedStyles()`
 * from `@mpa/plugin-sdk/build` does it to your emitted CSS, and there is
 * nothing to change in your components.
 *
 * The host applies this itself, around every viewer, in one place — so a
 * plugin never has to put it anywhere, and cannot forget to. The exception is
 * what a viewer teleports out of that element (a tooltip, a popover, into
 * `<body>`): it carries this class itself, or the scoped sheet does not reach
 * it. The reference plugins do it in `ui/Tooltip.vue`.
 */
export const UI_SCOPE = "mpa-plugin-ui";
