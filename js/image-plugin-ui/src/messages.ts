/**
 * The viewer's own texts.
 *
 * A plugin brings its catalogue and picks from it — the host's messages are
 * not a plugin's to reach into, and a key that exists today is not a promise.
 * What IS shared is the machinery: `vue-i18n` is one of the specifiers the
 * host's import map resolves, so these messages are loaded into a LOCAL scope
 * of the application's own i18n instance (`ImagePictures.vue`) and follow the
 * language switch without this module subscribing to anything.
 */
export const messages = {
    de: {
        loading: "Bild wird geladen …",
        failed: "Bild nicht lesbar",
        notAnalysed: "Gespeichert, aber noch nicht analysiert — gezeigt wird"
            + " die Datei selbst. Eine Beschreibung entsteht, sobald die"
            + " Analyse sie gelesen hat.",
        rawFailed: "Gespeichert, aber der Browser kann dieses Format nicht"
            + " anzeigen. Gezeichnet wird es, sobald die Analyse es gelesen"
            + " hat.",
        undescribed: "Noch nicht beschrieben.",
        noPicture: "Das Bild-Plugin ist gerade nicht erreichbar.",
        picture: "Bild",
        drawing: "Vektorgrafik",
        unreadDrawing: "Noch nicht gelesen.",
        cite: "Zitieren",
        zoomIn: "Größer",
        zoomOut: "Kleiner",
        cameFrom: "Zitierte Stelle",
    },
    "en-US": {
        loading: "Loading picture …",
        failed: "Picture not readable",
        notAnalysed: "Stored, but not analysed yet — this is the file itself."
            + " A description appears once the analysis has read it.",
        rawFailed: "Stored, but the browser cannot display this format. It is"
            + " drawn here once the analysis has read it.",
        undescribed: "Not described yet.",
        noPicture: "The image plugin is not reachable right now.",
        picture: "Picture",
        drawing: "Vector graphic",
        unreadDrawing: "Not read yet.",
        cite: "Quote",
        zoomIn: "Larger",
        zoomOut: "Smaller",
        cameFrom: "Cited passage",
    },
};
