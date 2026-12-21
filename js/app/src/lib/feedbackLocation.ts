/**
 * Where a person was when they wrote feedback — sent along with the note, so
 * whoever reads it can go there (`POST /api/feedback`, `backend.data.feedback`).
 *
 * Taken from the page as a whole, not from whichever component happens to be
 * in front: the route, the chat that is loaded, the document in the reader
 * and where in it, the group one reads in, the columns that are open. Any of
 * them may be absent; the route is always there. Taken ONCE, when the dialog
 * opens: the dialog covers the page, and what was underneath is the answer.
 */
export interface FeedbackLocation {
    /** The app's own path and query, below any base path — what the router
     *  takes back to open the same page. */
    path: string;
    /** The route's name, where it has one. */
    route?: string;
    /** The address bar, as the person saw it. */
    url: string;
    /** The tab's title. */
    title?: string;
    /** The group one reads in. */
    group?: { id: number; name?: string };
    /** The conversation that is loaded, wherever the page is. */
    chat?: string;
    /** The document in the reader, and the place in it the reader reports. */
    document?: { file: string; fileId?: number; place?: string };
    /** The workbench columns that are open. */
    columns?: string[];
    /** Width × height of the window, in CSS pixels. */
    viewport?: string;
    /** The interface language. */
    language?: string;
    /** The browser. */
    userAgent?: string;
}

/** What the page knows, gathered by the caller from the router and stores. */
export interface FeedbackSources {
    fullPath: string;
    routeName?: string | symbol | null;
    href: string;
    title?: string;
    group?: { id: number; name?: string } | null;
    chatId?: string | null;
    document?: { file: string; fileId?: number | null; place?: string | null } | null;
    columns?: readonly string[];
    viewport?: { width: number; height: number };
    language?: string;
    userAgent?: string;
}

/** The location object of one note: only what is known, nothing empty. */
export function feedbackLocation(s: FeedbackSources): FeedbackLocation {
    const out: FeedbackLocation = { path: s.fullPath || "/", url: s.href };
    if (typeof s.routeName === "string" && s.routeName) out.route = s.routeName;
    if (s.title) out.title = s.title;
    if (s.group) out.group = s.group.name ? { id: s.group.id, name: s.group.name } : { id: s.group.id };
    if (s.chatId) out.chat = s.chatId;
    if (s.document?.file) {
        const doc: NonNullable<FeedbackLocation["document"]> = { file: s.document.file };
        if (s.document.fileId != null) doc.fileId = s.document.fileId;
        if (s.document.place) doc.place = s.document.place;
        out.document = doc;
    }
    if (s.columns?.length) out.columns = [...s.columns];
    if (s.viewport) out.viewport = `${Math.round(s.viewport.width)}×${Math.round(s.viewport.height)}`;
    if (s.language) out.language = s.language;
    if (s.userAgent) out.userAgent = s.userAgent;
    return out;
}
