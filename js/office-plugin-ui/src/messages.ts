/**
 * The viewer's own texts.
 *
 * A plugin brings its catalogue and picks from it — the host's messages are
 * not a plugin's to reach into. `vue-i18n` is one of the specifiers the host's
 * import map resolves, so these are loaded into a LOCAL scope of the
 * application's own i18n instance and follow the language switch.
 */
export const messages = {
    de: {
        loading: "Dokument wird geladen …",
        converting: "Dokument wird für die Anzeige umgewandelt …",
        unsupported: "Dieses Format zeigt der Office-Leser nicht an.",
        position: {
            docx: "S. {n}",
            pptx: "Folie {n}",
            xlsx: "Blatt {name}",
        },
        of: "von {total}",
        prev: { docx: "Vorherige Seite", pptx: "Vorherige Folie", xlsx: "Vorheriges Blatt" },
        next: { docx: "Nächste Seite", pptx: "Nächste Folie", xlsx: "Nächstes Blatt" },
        zoomIn: "Vergrößern",
        zoomOut: "Verkleinern",
        fitWidth: "Breite anpassen",
        openSearch: "Im Dokument suchen",
        download: "Herunterladen",
        search: {
            placeholder: "Im Dokument suchen …",
            prev: "Vorheriger Treffer",
            next: "Nächster Treffer",
            close: "Suche schließen",
            none: "Keine Treffer",
            count: "{n} Treffer",
        },
        quote: {
            docx: "{doc}, S. {n}",
            pptx: "{doc}, Folie {n}",
        },
        errors: {
            notfound: "Dokument nicht gefunden.",
            unavailable: "Der Bestand ist auf diesem System nicht verfügbar.",
            auth: "Zugriff verweigert — dieser Host gibt das Dokument nicht heraus.",
            stale: "Das Dokument wurde seit diesem Zitat neu eingelesen — die"
                + " zitierte Fassung ist ersetzt.",
            openCurrent: "Aktuelle Fassung öffnen",
            unreadable: "Das Dokument ließ sich nicht darstellen.",
            unconvertible: "Diese Datei im Office-Format 97–2003 lässt sich hier"
                + " weder direkt anzeigen noch umwandeln. Herunterladen lässt sie"
                + " sich.",
            converterAway: "Die Umwandlung für die Anzeige ist gerade nicht"
                + " erreichbar.",
            encrypted: "Das Dokument ist verschlüsselt und lässt sich hier nicht"
                + " anzeigen. Herunterladen lässt es sich.",
            retry: "Erneut laden",
            generic: "Das Dokument konnte nicht geladen werden.",
        },
    },
    "en-US": {
        loading: "Loading document …",
        converting: "Converting the document for display …",
        unsupported: "The office reader does not show this format.",
        position: {
            docx: "p. {n}",
            pptx: "Slide {n}",
            xlsx: "Sheet {name}",
        },
        of: "of {total}",
        prev: { docx: "Previous page", pptx: "Previous slide", xlsx: "Previous sheet" },
        next: { docx: "Next page", pptx: "Next slide", xlsx: "Next sheet" },
        zoomIn: "Zoom in",
        zoomOut: "Zoom out",
        fitWidth: "Fit width",
        openSearch: "Search in document",
        download: "Download",
        search: {
            placeholder: "Search in document …",
            prev: "Previous match",
            next: "Next match",
            close: "Close search",
            none: "No matches",
            count: "{n} matches",
        },
        quote: {
            docx: "{doc}, p. {n}",
            pptx: "{doc}, slide {n}",
        },
        errors: {
            notfound: "Document not found.",
            unavailable: "The holdings are not available on this system.",
            auth: "Access denied — this host does not release the document.",
            stale: "The document was re-imported since this citation — the cited"
                + " version has been replaced.",
            openCurrent: "Open the current version",
            unreadable: "The document could not be drawn.",
            unconvertible: "This Office 97–2003 file can neither be shown directly"
                + " nor converted here. It can be downloaded.",
            converterAway: "The conversion for display is not reachable right now.",
            encrypted: "The document is encrypted and cannot be shown here. It"
                + " can be downloaded.",
            retry: "Load again",
            generic: "The document could not be loaded.",
        },
    },
};

/** Why a load failed, in the reader's words — by the status the host's
 *  content door answered with. */
export type LoadError = "notfound" | "unavailable" | "auth" | "stale"
    | "unreadable" | "unconvertible" | "converterAway" | "encrypted" | "generic";

export function loadErrorOf(status: number): LoadError {
    if (status === 404) return "notfound";
    if (status === 503) return "unavailable";
    if (status === 401 || status === 403) return "auth";
    if (status === 409) return "stale";
    return "generic";
}

/** Why converting an Office 97–2003 file for display failed: the converter
 *  refused the file (422), or could not be reached. */
export function conversionErrorOf(status: number): LoadError {
    if (status === 422) return "unconvertible";
    if (status === 502 || status === 503 || status === 504) return "converterAway";
    return loadErrorOf(status);
}

/** Whether the library refused the file for its encryption. Converting does
 *  not help with that: LibreOffice cannot open it without the password either. */
export function isEncrypted(error: unknown): boolean {
    const code = (error as { code?: unknown } | null)?.code;
    return code === "encrypted" || code === "invalid-password" || code === "unsupported-encryption";
}

/** Whether loading again can change the outcome. */
export function retries(why: LoadError): boolean {
    return !["notfound", "auth", "stale", "unconvertible", "encrypted"].includes(why);
}
