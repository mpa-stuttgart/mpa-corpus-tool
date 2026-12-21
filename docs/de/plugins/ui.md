# Plugin-UIs

Ein Plugin darf ein **Browser-Modul** mitbringen: einen Viewer, der seine
Dateien in der Recherche-Werkbank zeichnet, und wahlweise ein Embed, das eines
seiner Items mitten in einer Chat-Antwort zeichnet. Das Modul ist schlichter
ES-Modul-Code, den der Kern (im SDK: Host) zur Laufzeit in seine eigene Seite
lädt. Diese Seite behandelt den Contract, gegen den es geschrieben wird,
`ui_sdk 3.x`, und wie man eines baut.

Zwei Beispiele auf zwei Höhen, dazwischen ein drittes:

- `python/plugin-sdk/examples/wordcount/ui.js` — schlichtes ESM, ohne
  Bauschritt, eine Datei. Der Boden dessen, was der Contract verlangt.
- `js/image-plugin-ui` — die kleinste *nützliche* Plugin-UI: ein Bild, vom
  Plugin gezeichnet, die Beschreibung der Plattform darunter, ein
  Zitier-Knopf.
- `js/pdf-plugin-ui` — der vollständige Leser (pdf.js, Worker,
  WASM-Decoder, Suche, Zoom am Zeiger, Markierung der Belegsätze, Zitieren
  durch Ziehen). Die Vorlage, sobald eine UI mehr als eine Liste ist: kopieren
  und streichen.

## Wie ein Modul in die Seite kommt

```text
 Browser                     Kern                          Plugin
 -------                     ----                          ------
 GET /api/plugins            Inventar aus den Manifesten
 GET /api/plugins/{id}/ui.js ----- GET /ui.js (Secret) --->  Datei auf der Platte
 GET /api/plugins/{id}/ui/x  ----- GET /ui/x ------------>   Asset-Verzeichnis
 import(modul).register(host)
```

Der Kern holt das Modul serverseitig und liefert es unter **seiner eigenen
Origin** aus. Der Browser spricht nie mit einem Plugin und sieht nie ein
Secret; das Modul eines Dritten ist damit genau so privilegiert wie ein
eigenes — nicht mehr.

Im Plugin anmelden:

```python
plugin.ui("ui/module.js", styles="ui/styles.css", assets="ui/ui", ui_sdk="3.0")
```

- `module` und `styles` sind Dateien auf der Platte; das Manifest trägt
  `presentation.ui = {module: "/ui.js", styles: "/ui.css", ui_sdk, assets: true}`.
- `assets` ist ein **Verzeichnis** mit allem, was das Modul zur Laufzeit
  sonst braucht: Worker, WASM, Schriften, Bilder. Der Kern liefert es neben
  dem Modul aus (`/api/plugins/{id}/ui/…`), sodass ein Bündel, das Dateien
  relativ zu `import.meta.url` adressiert, richtig auflöst, ohne seine
  Plugin-Id oder den Basispfad des Kerns zu kennen. Ausgeliefert wird nur
  eine Erlaubnisliste von Dateiarten (`.js`, `.wasm`, `.css`, Schriften,
  Bilder — kein `.html`, kein `.env`), und ein Pfad, der das Verzeichnis
  verlässt, wird abgelehnt, an beiden Enden.
- `ui_sdk` ist die Version des Contracts, gegen die das Modul geschrieben
  ist. Pinnen Sie sie im Plugin, statt die Vorgabe des SDK zu übernehmen: Der
  String steht im Manifest, und das Manifest bewegt Ihre Plugin-Version. Ein
  Kern mit einer anderen **Hauptversion** lehnt das Modul sichtbar ab, statt
  es zu laden und auf halbem Weg zu scheitern.

## `register(host)`

Das Modul braucht einen **benannten Export** `register`. Er bekommt den
`PluginHost` und gibt zurück, was er beiträgt:

```ts
import type { PluginHost, PluginContribution } from "@mpa/plugin-sdk";

export function register(host: PluginHost): PluginContribution {
    return {
        viewers: [{ contentTypes: ["text/plain", `${host.plugin.id}/paragraph`],
                    name: { de: "Absätze", "en-US": "Paragraphs" },
                    component: ParagraphView }],
        embeds: [ /* optional, ui_sdk 2.1 */ ],
    };
}
```

`PluginHost` trägt nur, was ein Plugin nicht selbst herausfinden kann:

| Mitglied | Bedeutung |
| --- | --- |
| `plugin` | `{ id, version }`, wie in dieser Bereitstellung registriert |
| `uiSdk` | Die Version des Contracts, die der Kern spricht — neuere Möglichkeiten bedingt einschalten |
| `user`, `locale`, `theme` | Reaktive Refs |
| `contentUrl(fileId, { version?, rendition?, make?, download? })` | Die **eine** Adresse für die Bytes einer Datei |
| `apiUrl(path)` | (`ui_sdk 2.5`) Setzt einen API-Pfad des Kerns unter den Basispfad der Bereitstellung |

Kein Datenbankzugriff, keine Adresse eines anderen Plugins, kein Weg zu Bytes
an der Inhaltstür vorbei. Wer eigene Daten braucht, fragt seinen eigenen
Dienst, serverseitig, wo der Kern den Sprung sieht.

Ein Modul, das beim Import wirft, kein `register` hat oder darin wirft, wird
mit Grund als kaputt vermerkt; die Anwendung und die übrigen Plugins laufen
weiter, und die Symbole des Plugins zeichnen weiter, denn sie kommen aus dem
Manifest.

## Ein Viewer: eine Prop, `view`

Eine Viewer-Komponente bekommt genau eine Prop, `view: ViewerContext`, und
sie gilt für **diese Einbettung**. Die Spalte der Werkbank hat einen Chat zum
Zitieren, eine Kopfzeile, die die offene Stelle nennt, und einen Begriff
davon, welcher Spalte die Tastatur gehört; die Dateivorschau der Verwaltung
hat nichts davon. Ein Viewer, der eines davon annähme, meldete die Hälfte der
Zeit ins Leere.

| Mitglied | Richtung | Bedeutung |
| --- | --- | --- |
| `file` | herein | `{ id, version?, name, mediaType }` — nicht der Baumknoten des Kerns |
| `focus` | herein, reaktiv | Wohin der Kern den Viewer haben möchte (`item`: ein `ItemRef` mit Ihrem Locator) und was dort zu markieren ist (`terms`, seit 2.3 `passages`) |
| `active` | herein, reaktiv | Ob die Tastatur dieser Einbettung gehört — nur dann `Strg+F` greifen |
| `showing(at)` | hinaus | Was gerade zu sehen ist (`{ item?, label? }`); `undefined` ist eine Antwort — zwischen zwei Teilen ist man ehrlich an keinem. Bei Änderung rufen, nicht je Einzelbild |
| `cite(citation)` | hinaus | Eine Fundstelle an das Eingabefeld übergeben |
| `dragQuote(event, citation)` | hinaus | (2.2) Dasselbe, gezogen: im `dragstart` über einer Markierung rufen, die Sie verorten können |
| `quotable` | herein | Ob hier überhaupt etwas ein Zitat annimmt — fragen, bevor Sie einen Zitier-Knopf anbieten |

Beobachten Sie `focus`, statt es einmal zu lesen: Ein zweites Zitat in die
schon offene Datei ändert `focus`, ohne den Viewer neu einzuhängen.

### Fokus und Markierung der Belegsätze

Ein Zitat öffnet eine Stelle **und** zeigt, warum sie angeboten wurde. Seit
2.3 trägt `focus.passages` die Sätze, auf denen eine angeklickte Aussage
steht — vom Kern gegen den Text des Items gerankt —, und ein Viewer malt diese
statt jedes Suchworts auf der Seite. Wo Sie keinen Satz finden, fallen Sie auf
`terms` zurück; ein Viewer gegen 2.2 malt weiter `terms`, und ein älterer Kern
schickt einfach keine Sätze.

### Zitieren: Klicken und Ziehen gehen durch eine Umwandlung

Ein `PluginCitation` ist `{ fileId?, file, page?, itemType?, itemId?,
locator?, text? }`. Ihr Viewer hat die Stelle gefunden, also kann er sagen, wo
sie war — samt Locator, dessen Form nur Ihr Inhaltstyp erklärt. `cite()` und
`dragQuote()` gehen im Kern durch **eine** Umwandlung (`quoteFrom`), damit
Klicken und Ziehen nie uneins darüber sein können, was eine Stelle ist; die
Bezeichnung der Stelle kommt aus der `label`-Vorlage Ihres Inhaltstyps.

Die Leser der Plattform zeichnen keinen Knopf mehr an eine Markierung: Eine
Stelle wird zitiert, indem man sie ins Eingabefeld zieht. Eine Markierung
lässt sich im Browser ziehen, ob ein Viewer die Geste bedient oder nicht —
unbedient trägt sie nur `text/plain`, und Datei und Seite gehen verloren.
Bedienen Sie also `dragstart`. `cite()` bleibt für einen Viewer, der einen
eigenen Knopf zeichnet (das „Zitieren" des Bild-Plugins).

## Embeds: Ein Item zeichnet, wem sein Typ gehört

Ein Viewer zeichnet eine **Datei** in einer Spalte. Ein Embed (`ui_sdk 2.1`)
zeichnet ein einzelnes **Item**, vergrößert, mitten in einer Chat-Antwort:

```js
embeds: [{
    contentTypes: [`${host.plugin.id}/range`],
    component: {
        props: { item: Object },
        setup: (props) => () => h(Grid, { cells: props.item.locator.cells }),
    },
}],
```

Die Komponente bekommt eine Prop, `item: EmbedItem` — die Adresse (`fileId`,
`type`, `id`, `locator`), die `caption` des Korpus und die `mediaUrl` des
Kerns für ein Bild davon (hängen Sie eigene Zeichenparameter an, etwa
`&dpi=220`, aber schreiben Sie die Route nicht aus). Der Rahmen — Hintergrund,
Zähler, Bildunterschrift, der Weg zurück zur Quelle, die Pfeiltasten zwischen
den Items — gehört dem Kern. Sie schulden die Mitte, und die darf keine Größe
beanspruchen: `max-height: 100%` ist die ganze Anforderung.

Tragen Sie keines bei, zeichnet der Kern ein Bild des Items — richtig für
alles, was ein Bild *ist*. Tragen Sie eines bei für eine Tabelle, eine
Messreihe oder wenn nur Sie wissen, wie das Bild zu holen ist. Nicht für
Seiten: Eine Seite ist zum Lesen da, in einer Spalte.

## Bytes: `contentUrl`

```js
fetch(host.contentUrl(view.file.id, { version: view.file.version }))
```

- `version` legt eine Generation fest: Seither ersetzte Bytes antworten `409`.
- `rendition: "searchable"` fragt nach einer Form der ganzen Datei, die ein
  Schritt gemacht hat. Eine Art, die niemand gemacht hat, wird mit der Datei
  beantwortet, und `X-Content-Rendition` sagt, welche (`original` oder die
  Art).
- `make: true` (2.4) lässt den Beansprucher die Rendition **jetzt** machen,
  wenn noch kein Schritt sie gemacht hat (`plugin.rendition` auf der
  Python-Seite). `422`: Diese Datei lässt sich nicht umwandeln; `503`: gerade
  nicht erreichbar. Fragen Sie es nur, wenn Sie die Datei sonst nicht zeigen
  können — es kostet eine Umwandlung.
- `download: true` bittet um dieselben Bytes als Anhang.

Für jede andere Adresse des Kerns, die Sie selbst in `src` oder `href`
schreiben, nehmen Sie `host.apiUrl(path)` (2.5): Der Kern kann unter einem
Pfad ausgeliefert werden, und `fetch` und `contentUrl` berücksichtigen das
schon.

## Ein Vue in der Seite

Bauen Sie mit `vue`, `pinia`, `vue-i18n` und `vue-router` als **external**.
Die Seite des Kerns erklärt eine Import-Map, die genau diese Bezeichner auf
die Instanzen der Anwendung auflöst:

```js
// vite.config.js
import { SHARED_EXTERNALS } from "@mpa/plugin-sdk";
export default { build: { rollupOptions: { external: [...SHARED_EXTERNALS] } } };
```

Ein mitgebündeltes zweites Vue ist kein Größen-, sondern ein
Korrektheitsproblem: `provide`/`inject` hängen an der Runtime, die die
Anwendung erzeugt hat, Effekte gehören dem Scheduler, der sie erzeugt hat, und
„die aktive Pinia" ist eine Modulvariable. Jeder dieser Fehler sieht aus wie
einer in Ihrem Plugin. Alles andere (`clsx`, Symbolpakete, pdf.js) wird ganz
normal gebündelt. Bringen Sie eigene kleine Bausteine und einen eigenen
Textkatalog mit (in einen lokalen Bereich der i18n-Instanz des Kerns
geladen), statt nach denen der Anwendung zu greifen.

Prüfen:

```bash
npm run build --workspace app
npm run verify:plugin-runtime --workspace app -- pfad/zu/module.js
```

Das Skript liest die Import-Map aus der gebauten Seite, schreibt die nackten
Importe Ihres Moduls so um, wie der Browser es täte, und vergleicht `h`,
`inject`, `provide`, `onMounted` und `defineComponent` mit denen der
Anwendung.

## Styles: eigene, im eigenen Bereich

Ein zur Laufzeit geladenes Bündel kann an der Tailwind-Abtastung des Kerns
nicht teilnehmen; liefern Sie also übersetztes CSS aus
(`presentation.ui.styles`) und nehmen Sie die **Farbe** aus den
CSS-Variablen des Kerns (`var(--foreground)`, `var(--muted-foreground)`,
`var(--border)`, `var(--card)`, …). Dann folgt der Viewer dem Thema, statt ein
helles Rechteck in einer dunklen Seite zu sein.

Ihr Stylesheet landet im Dokument des Kerns, hinter dem der Anwendung. Beide
sind mit Tailwind gebaut, beide enthalten `.px-3` in derselben Layer, und das
spätere Blatt gewinnt — ein zweites Blatt, das `.px-3` enthält, aber nicht
`.pl-8`, nimmt still jedem `class="px-3 pl-8"`-Eingabefeld der Anwendung den
linken Innenabstand. Deshalb trägt jeder Selektor eines Plugin-Blatts
`UI_SCOPE` (`mpa-plugin-ui`) davor, die Klasse, die der Kern an das Element
setzt, in dem er jeden Viewer einhängt:

```js
// vite.config.js
import { scopedStyles } from "@mpa/plugin-sdk/build";
export default { plugins: [vue(), tailwind(), scopedStyles()] };
```

An Ihren Komponenten ändert sich nichts. Die Layer umzuordnen hilft in keiner
Richtung; der Bereich ist der einzige Schnitt, der beide Seiten trennt. Ein
handgeschriebenes Blatt ohne Bau (wie im Beispiel `wordcount`) setzt
stattdessen ein eigenes Präfix vor seine Klassennamen.

Was ein Viewer nach `<body>` teleportiert, verlässt dieses Element und damit
den Bereich: ein Tooltip, ein Popover. Solcher Inhalt trägt `UI_SCOPE` selbst,
an einer Hülle mit `display: contents`. Die Referenz-Plugins haben das in
`ui/Tooltip.vue`, und das ist auch der Grund, warum keines ein natives `title`
schreibt (der Kern zeichnet keine nativen Tooltips, und ein Viewer soll nicht
die eine Stelle sein, die es doch tut): der Tooltip von reka, mit einem eigenen
`TooltipProvider`, weil das Modul sein eigenes reka-ui bündelt und das des
Kerns nicht sieht. `ui/Button.vue` nimmt den Hinweis als `tooltip`, der bei
einer Symbol-Schaltfläche auch ihr zugänglicher Name ist.

## In das Python-Paket bauen

Das Erzeugnis ist das, was ein Plugin ausliefert, und ein Plugin wird als
Wheel auf einer Maschine ohne Node installiert. Also baut das UI-Paket **in
das Python-Paket hinein**:

```text
js/pdf-plugin-ui  --npm run build-->  python/pdf-plugin/src/mpa_pdf_plugin/ui/
                                        module.js      (Zeile 1: Quell-Hash)
                                        styles.css     (Zeile 1: Quell-Hash)
                                        ui/            Worker, WASM, Chunks
```

- Die Vite-Einstellungen, die die Anordnung tragen: `external` aus
  `SHARED_EXTERNALS`, `outDir` im Python-Paket und `base: "./"` mit
  `assetsDir: "ui"`, damit Assets relativ zu `import.meta.url` auflösen.
- Das Erzeugnis ist **gitignoriert**: Ein Bündel im Diff lässt sich nicht
  prüfen. Gebaut wird es im Image und im Entwicklungsskript.
- Das Plugin meldet die UI nur an, wenn die Dateien da sind. Ohne Bau ist es
  ein Plugin **ohne** Browser-Modul — ein Zustand, den der Contract erlaubt:
  gelistet, seine Schritte laufen, kein Viewer bietet sich an.
- Der Bau schreibt einen Hash seiner Quellen in die erste Zeile jedes
  Erzeugnisses, und ein Test (`src/build.test.ts`) rechnet ihn nach; ein
  veralteter lokaler Bau fällt so auf, statt still ausgeliefert zu werden.

Für eine Plugin-UI gibt es keinen Dev-Server: Das Modul lebt nur in der
Seite des Kerns. Bauen Sie im Watch-Modus und laden Sie die Seite neu; weder
Plugin noch Backend brauchen einen Neustart, denn das Plugin liest die Datei
je Anfrage.

## Wo anfangen

| Sie wollen | Beginnen Sie mit |
| --- | --- |
| das Minimum verstehen | `examples/wordcount/ui.js` |
| einen Viewer, der ein Bild und seine Beschreibung zeigt | `js/image-plugin-ui` |
| einen Leser mit Seiten, Suche, Zoom, Fokus und Zitieren durch Ziehen | `js/pdf-plugin-ui` (der Zoom hält die Stelle unter dem Zeiger: `zoomAnchor.ts`) |
| einen Viewer für Formate, die in WASM dekodiert werden, ein Chunk je Format | `js/office-plugin-ui` |
| einen Leser, der eine große Datei nach Bytebereichen holt und Markdown sicher zeichnet | `js/plaintext-plugin-ui` (`ranges.ts`, `markdown.ts`) |
