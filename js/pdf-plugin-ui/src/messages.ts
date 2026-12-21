/**
 * The reader's own texts.
 *
 * A plugin brings its catalogue and picks from it — the host's messages are
 * not a plugin's to reach into, and a key that exists today is not a promise.
 * What IS shared is the machinery: `vue-i18n` is one of the specifiers the
 * host's import map resolves, so these messages are loaded into a LOCAL scope
 * of the application's own i18n instance and follow the language switch
 * without this module subscribing to anything.
 *
 * These used to live in the host's German catalogue under `pdf.*`. They moved
 * here with the reader, which is where they belong: the words a viewer needs
 * are the viewer's, and a host that carried them would carry them for every
 * plugin that ever ships one.
 */
export const messages = {
    de: {
        empty: "Ein Dokument aus der Liste öffnen, um es hier anzuzeigen.",
        loading: "Dokument wird geladen …",
        loadingShare: "Dokument wird geladen … {pct} %",
        pageOf: "von {total}",
        pageInput: "Seitenzahl",
        prevPage: "Vorherige Seite",
        nextPage: "Nächste Seite",
        zoomIn: "Vergrößern",
        zoomOut: "Verkleinern",
        fitWidth: "Breite anpassen",
        openSearch: "Im Dokument suchen",
        download: "Herunterladen",
        errors: {
            notfound: "Dokument nicht gefunden.",
            unavailable: "Der Bestand ist auf diesem System nicht verfügbar.",
            auth: "Zugriff verweigert — dieser Host gibt den Bericht nicht"
                + " heraus. Falls dafür eine Anmeldung nötig ist: anmelden"
                + " und den Bericht erneut öffnen.",
            stale: "Der Bericht wurde seit diesem Zitat neu eingelesen — die"
                + " zitierte Fassung ist ersetzt.",
            openCurrent: "Aktuelle Fassung öffnen",
            stalled: "Das Dokument kam nicht vollständig an: 30 Sekunden lang ist kein"
                + " Byte eingetroffen, auch nicht beim zweiten Versuch.",
            retry: "Erneut laden",
            generic: "Das Dokument konnte nicht geladen werden.",
        },
        search: {
            placeholder: "Im Dokument suchen …",
            prev: "Vorheriger Treffer",
            next: "Nächster Treffer",
            close: "Suche schließen",
            none: "Keine Treffer",
            reading: "Liest den Text …",
            noTextLayer:
                "Im Index durchsuchbar, aber nicht im PDF selbst — dieser Scan"
                + " hat noch keinen Textlayer (OCR ausstehend).",
        },
        quote: {
            page: "{doc}, S. {page}",
            pages: "{doc}, S. {from}–{to}",
        },
    },
    "en-US": {
        empty: "Open a document from the list to show it here.",
        loading: "Loading document …",
        loadingShare: "Loading document … {pct} %",
        pageOf: "of {total}",
        pageInput: "Page number",
        prevPage: "Previous page",
        nextPage: "Next page",
        zoomIn: "Zoom in",
        zoomOut: "Zoom out",
        fitWidth: "Fit width",
        openSearch: "Search in document",
        download: "Download",
        errors: {
            notfound: "Document not found.",
            unavailable: "The corpus is not available on this system.",
            auth: "Access refused — this host will not serve the report. If a"
                + " sign-in is required for that, sign in and open it again.",
            stale: "The report has been re-ingested since this citation — the"
                + " cited generation is replaced.",
            openCurrent: "Open the current generation",
            stalled: "The document did not arrive in full: no byte came in for 30"
                + " seconds, not on the second try either.",
            retry: "Load again",
            generic: "The document could not be loaded.",
        },
        search: {
            placeholder: "Search in document …",
            prev: "Previous hit",
            next: "Next hit",
            close: "Close search",
            none: "No hits",
            reading: "Reading the text …",
            noTextLayer:
                "Searchable in the index, but not in the PDF itself — this scan"
                + " has no text layer yet (OCR pending).",
        },
        quote: {
            page: "{doc}, p. {page}",
            pages: "{doc}, pp. {from}–{to}",
        },
    },
};
