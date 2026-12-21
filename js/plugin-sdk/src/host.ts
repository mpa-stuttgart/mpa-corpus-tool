/**
 * What the host hands a plugin's browser module.
 *
 * A plugin's module runs INSIDE the application — same page, same session, same
 * Vue. That is what makes a contributed viewer feel like part of the tool
 * rather than an iframe bolted to it, and it is also why this object is
 * deliberately small. Everything on it is something a plugin cannot work out
 * for itself and would otherwise reinvent badly: who is signed in, which
 * language and theme the page is in, and how to address a byte.
 *
 * What is NOT here is as deliberate. There is no database handle, no direct
 * address of another plugin, no way to fetch bytes except through the host's
 * one door. A plugin that wants its own data asks its own service — and it
 * does that server-side, where the host can see the hop.
 *
 * Nor is anything about WHERE a viewer is drawn. `focus`, `showing` and `cite`
 * used to hang here and were wrong here: they are answers about one surface —
 * the workbench column with its header and its chat — and a viewer opened in
 * the admin preview got them anyway, reporting its scroll position into a
 * header that was not on screen. They live on `ViewerContext` now, which the
 * host passes to each mount (`./viewer`).
 */
import type { Ref } from "vue";
import type { ItemRef } from "./contribution";

/** The signed-in user, as far as a plugin is concerned. */
export interface PluginUser {
    username?: string;
    isAdmin?: boolean;
}

/**
 * A place in the corpus worth quoting, handed back to whatever is listening.
 *
 * `fileId` is what the platform addresses a file by and what a citation is
 * resolved through; `file` is the name a person reads and what a citation has
 * always shown. Both, because a viewer knows both and the host should not have
 * to look either up. `page` is 1-based as in the viewer, and absent for a
 * whole-file citation and for anything that has no pages.
 */
export interface PluginCitation {
    fileId?: number;
    file: string;
    page?: number;
    /** The content type of the part being cited, when it is not the file
     *  itself — a plugin's own type id, e.g. `sheets/sheet`. */
    itemType?: string;
    /** WHICH part, where the viewer knows — the id the host gave it in
     *  `focus.item`, or the one it rendered the passage from. Without it the
     *  citation still opens (the locator says where), but two citations into
     *  the same place cannot be told apart from two into different ones, and
     *  the sources list has no key to merge them on. */
    itemId?: number;
    /** The address inside the file, in the shape the content type declared.
     *  The host stores it and never parses it; the viewer that declared the
     *  shape is the one that reads it back. */
    locator?: Record<string, unknown>;
    /** What was quoted, for the sources list to show. */
    text?: string;
}

/**
 * What the host would like the viewer to show, and to paint while showing it.
 *
 * The half of a reader that is not "draw the bytes". An agent's citation opens
 * a viewer AT a place, and the terms behind that citation are highlighted so a
 * person can see why this passage was offered. Without them a contributed
 * viewer is strictly worse than a built-in one at exactly the thing the tool
 * is for — which is how the platform came to have a built-in PDF reader that
 * no plugin could replace.
 *
 * `item` is an address in the shape the content type declared. The host does
 * not parse it; the viewer that declared the shape reads it back.
 */
export interface PluginFocus {
    /** Where to go. Absent means "no particular place" — the file was opened,
     *  not a passage within it. */
    item?: ItemRef;
    /** What to paint. The words behind the search or the citation that led
     *  here, already normalised by the host; empty when nothing led here. */
    terms: readonly string[];
    /** The sentences a clicked claim rests on, verbatim from the cited item's
     *  text (ui_sdk 2.3). Paint them INSTEAD of `terms` where they stand at
     *  `item`; where none does — a reading that differs from what you draw —
     *  fall back to `terms`. Absent from a host older than 2.3, and whenever
     *  nothing was cited or no sentence carried the claim. */
    passages?: readonly string[];
}

/**
 * What the viewer is showing now, handed back to the host.
 *
 * The other direction, and the one that is easy to forget: the column header
 * names the open place and the citation composer offers "quote what I am
 * looking at", and both of those are questions only the viewer can answer. A
 * surface around a viewer that cannot say anything shows the file and nothing
 * else, however deep into it a person has navigated.
 *
 * Call it when what is on screen changes, not on every frame — it feeds a
 * header and a composer, and neither wants sixty updates a second.
 */
export interface PluginPosition {
    /** The part in view, where the viewer can name one. */
    item?: ItemRef;
    /** How it reads to a person, if the viewer would put it differently from
     *  the type's own label template — "Blatt Zugversuch", "Folie 4". */
    label?: string;
}

export interface PluginHost {
    /** This plugin, as the host knows it. A plugin that contributes several
     *  things namespaces them with this rather than with a literal, so a
     *  deployment that registers it under another id still works. */
    plugin: { id: string; version: string };
    /** The UI contract major this host speaks. A module is only ever loaded
     *  when its declared `ui_sdk` matches, so this is for logging and for a
     *  plugin that wants to light up an optional newer feature. */
    uiSdk: string;

    user: Readonly<Ref<PluginUser | undefined>>;
    /** `de` or `en-US`. A plugin brings its own catalogue and picks from it —
     *  the host's messages are not a plugin's to reach into. */
    locale: Readonly<Ref<string>>;
    theme: Readonly<Ref<"light" | "dark">>;

    /**
     * The address of a file's bytes. Always through the host: it is the one
     * place where access to a confidential corpus is decided, and it is the
     * only address that works for a plugin's viewer, the browser and another
     * plugin alike.
     *
     * Pass `version` to pin a generation. A pinned request for bytes that have
     * since been replaced is REFUSED rather than quietly answered with the new
     * ones, which is what makes a stale view fail loudly.
     *
     * `rendition` asks for the file said AGAIN, in the form some step made of
     * it — `searchable` for the OCR'd copy of a scan, or whatever word the
     * plugin that derived it chose. A kind nothing has produced answers with
     * the FILE rather than a 404, so a scan nobody has read yet still shows;
     * the response says which it was in `X-Content-Rendition`.
     *
     * `make` (ui_sdk 2.4), beside a `rendition`, asks the host to have it made
     * NOW where nothing has made it yet — by the plugin that claims the file,
     * if its manifest says it can (`presentation.renditions`). For a viewer
     * that cannot draw the file as it is: a Word 97–2003 file the browser
     * does not read. Answered the same way, `X-Content-Rendition` included; a
     * plugin that refuses the file is a 422. A host older than 2.4 ignores it.
     *
     * `download` asks for it as an attachment — the same bytes with a
     * different intention, and the caller is the one who knows which it wants.
     */
    contentUrl(fileId: number, options?: {
        version?: number; rendition?: string; make?: boolean; download?: boolean;
    }): string;

    /**
     * Where an API path of the host (`/api/...`) is from this page (ui_sdk
     * 2.5). The host may be served under a path (`https://host/tool/`), and
     * then `/api/...` is somebody else's address. Every `fetch` of your module
     * is placed there by the host already; what no wrapper sees is an address
     * you write into the page yourself — an `<img src>`, an `<a href>` — so
     * pass those through here. Anything that is not an API path comes back
     * unchanged. A host older than 2.5 has none: `host.apiUrl?.(p) ?? p`.
     */
    apiUrl?(path: string): string;
}
