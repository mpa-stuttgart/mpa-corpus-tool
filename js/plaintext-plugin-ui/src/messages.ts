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
        loading: "Datei wird geladen …",
        loadingMore: "Weitere Zeilen werden geladen …",
        empty: "Die Datei ist leer.",
        unsupported: "Dieses Format zeigt der Textleser nicht an.",
        notDivided: "Noch nicht in Abschnitte geteilt — die Datei wird von vorn"
            + " gelesen.",
        line: "Z. {n}",
        of: "von {total}",
        lines: "Z. {first}–{last}",
        goToLine: "Zu Zeile springen",
        goToLinePlaceholder: "Zeile",
        source: "Quelltext zeigen",
        rendered: "Gerendert zeigen",
        download: "Herunterladen",
        continued: "Fortsetzung der Zeile",
        errors: {
            notfound: "Datei nicht gefunden.",
            unavailable: "Der Bestand ist auf diesem System nicht verfügbar.",
            auth: "Zugriff verweigert — dieser Host gibt die Datei nicht heraus.",
            stale: "Die Datei wurde seit diesem Zitat neu eingelesen — die"
                + " zitierte Fassung ist ersetzt.",
            openCurrent: "Aktuelle Fassung öffnen",
            stalled: "Die Datei kommt gerade nicht an.",
            retry: "Erneut laden",
            generic: "Die Datei konnte nicht geladen werden.",
        },
    },
    "en-US": {
        loading: "Loading file …",
        loadingMore: "Loading more lines …",
        empty: "The file is empty.",
        unsupported: "The text reader does not show this format.",
        notDivided: "Not divided into sections yet — the file is read from the"
            + " start.",
        line: "line {n}",
        of: "of {total}",
        lines: "lines {first}–{last}",
        goToLine: "Go to line",
        goToLinePlaceholder: "Line",
        source: "Show source",
        rendered: "Show rendered",
        download: "Download",
        continued: "Continuation of the line",
        errors: {
            notfound: "File not found.",
            unavailable: "The holdings are not available on this system.",
            auth: "Access denied — this host does not release the file.",
            stale: "The file was re-imported since this citation — the cited"
                + " version has been replaced.",
            openCurrent: "Open the current version",
            stalled: "The file is not arriving right now.",
            retry: "Load again",
            generic: "The file could not be loaded.",
        },
    },
};

/** Why a load failed, in the reader's words — by the status the host's
 *  content door answered with. */
export type LoadError = "notfound" | "unavailable" | "auth" | "stale" | "stalled" | "generic";

export function loadErrorOf(status: number): LoadError {
    if (status === 404) return "notfound";
    if (status === 503) return "unavailable";
    if (status === 401 || status === 403) return "auth";
    if (status === 409) return "stale";
    return "generic";
}

/** Whether loading again can change the outcome. */
export function retries(why: LoadError): boolean {
    return !["notfound", "auth", "stale"].includes(why);
}
