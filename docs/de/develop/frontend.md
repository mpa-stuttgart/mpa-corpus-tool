# Frontend

Die Browserseite ist ein npm-Workspace unter `js/`. Diese Seite beschreibt die Web-App
(`js/app`), das Paket des Pipeline-Editors, wie Plugin-UIs in die Seite geladen werden, den
Basispfad, den Browser-Speicher und die Regeln für Bewegung.

| Paket | Pfad | Was es ist |
|---|---|---|
| `app` | `js/app` | Die Single-Page-Application. |
| `@mpa/corpus-pipeline-editor` | `js/corpus-pipeline-editor` | Pipeline-Editor und Laufansicht, eingehängt von der App. |
| `@mpa/plugin-sdk` | `js/plugin-sdk` | Typen und Helfer für Plugin-UIs (siehe [Plugin-UIs](../plugins/ui)). |
| `*-plugin-ui` | `js/pdf-plugin-ui`, `js/image-plugin-ui`, `js/office-plugin-ui`, `js/plaintext-plugin-ui` | Browser-Module der eigenen Plugins. |

```bash
cd js
npm install
npm run dev          # Vite-Dev-Server der App; /api geht an MPA_API_TARGET
npm test             # Vitest in jedem Workspace
npm run typecheck
```

Der Dev-Server leitet `/api` in der Vorgabe an `http://127.0.0.1:8040` weiter (`uv run dev`);
umbiegen lässt sich das mit `MPA_API_TARGET`.

## Stack

Vue 3 mit `<script setup>` und TypeScript, Pinia für Stores, vue-router, vue-i18n, Tailwind CSS 4,
reka-ui für barrierefreie Grundbausteine, Vue Flow für die Pipeline-Leinwand, KaTeX für Formeln in
Antworten, pdf.js im Leser des PDF-Plugins. Getestet wird mit Vitest; viele Tests sind
*Oberflächentests*, die eine sichtbare Regel festhalten (etwa `composerSubmit.test.ts`: eine Frage
geht mit der Eingabetaste ab, es gibt keinen Senden-Knopf).

### Aufbau von `js/app/src`

| Pfad | Inhalt |
|---|---|
| `main.ts` | Aufbau der App: Pinia, Router, i18n, der `fetch`-Wrapper für den Basispfad, das Kern-Objekt für den Editor (`EditorHost`), das Laden der Plugins nach der Anmeldung. |
| `router/index.ts` | Routen; `meta.corpus` markiert Seiten, die den Bestand in einer Gruppe lesen. |
| `stores/` | Pinia-Stores: `auth`, `agent`, `swarm`, `sources`, `viewer`, `workbench`, `projects`, `groups`, `plugins`, `settings`, `comparison`, … |
| `composables/` | `useAgent` (der Zug im Chat), `useProjectTree`, `useStreamReveal`, … |
| `lib/` | Logik ohne Framework, mit Unit-Tests: Reducer des Streams (`agentStream*`), Zitate, Markdown und Formeln, Einpassen von Ausschnitten, Ausblick, Speicherschlüssel, `apiBase`. |
| `components/` | Ordner je Funktion: `agent`, `swarm`, `sources`, `workbench`, `projects`, `groups`, `users`, `compare`, `eval`, `methods`, `auth`, `ui` (Grundbausteine). |
| `plugins/` | Der Plugin-Loader, das Kern-Objekt für Plugins (`host` im Code), die geteilte Laufzeit für die Import-Map. |
| `i18n/` | `locales/de.ts` und `locales/en-US.ts`. Jeder Schlüssel steht in beiden; keine sichtbaren Literale in Komponenten. |
| `motion.css` | Die Rollen für Bewegung (siehe unten). |

## Die Bereiche

### Die Werkbank (`/`, `/agent`, `/chat/:id`)

Die Rechercheseite ist eine Reihe verstellbarer Spalten (`components/workbench`): **sources**
(der Bestand und die Quellen einer Antwort), **agent** (das Gespräch), **swarm** (ein laufender
Schwarm, öffnet sich einmal je Welle) und **document** (der Leser).

- Die Agent-Spalte zeichnet den Event-Stream (siehe
  [Recherche-Agent](./research-agent#der-event-stream)): Rechercheschritte, Werkzeugzeilen mit
  ihren Treffern, Überlegung, den Antworttext im Takt von `lib/streamReveal`, damit man mitlesen
  kann, Prüfmarken an den Zitaten.
- Die Quellen-Spalte hat neben einer Antwort zwei Reiter: „Quellen dieser Antwort“ (je Dokument,
  seine Fundstellen eingeklappt darunter) und „Bestand“ (der Projektbaum, `sources/ProjectTree`,
  eine Ordnerebene je Anfrage).
- Jede Quelle öffnet durch eine Tür, `viewer.openCited(source, claim?)`: der Leser öffnet am
  zitierten Item und markiert den Satz, auf dem die Aussage steht (`POST /api/evidence`).
- Spalten werden an ihrer Kante gezogen; zu schmal gezogen klappen sie ein (`layoutStorage.ts`
  merkt Breiten je Kombination, nie ein Layout mit eingeklappter Spalte). Eine Gruppe von Spalten
  ist nach ihrer Stelle geschlüsselt, damit eine neue Spalte ihre Nachbarn nicht neu baut.

### Projekte (`/projects`)

Die Projektseite der aktuellen Gruppe: Dateibaum (eine Ebene je Anfrage, Ordner zu, bis man sie
öffnet), Hochladen durch Ablegen, die Aufteilung einer Datei in Items mit ihren Texten und
Vektoren, der Analyse-Umfang (`AspectScopeButton`), Teilen (`ShareDialog`) und für die Admins einer
Gruppe die Reiter „Mitglieder“, „Analyse“ (eigene Pipeline und Datensatz) und „Recherche“
(Prompts).

### Verwaltung

| Route | Wer | Was |
|---|---|---|
| `/admin/users`, `/admin/groups`, `/admin/feedback` | Globaler Admin | Konten, Verzeichniskonten, Gruppen, Rückmeldungen (`PeopleTabs`). |
| `/admin/pipelines/:pipeline?` | Pipeline-Admins | Der Pipeline-Editor (aus dem Editor-Paket). |
| `/runs/:pipeline?/:run?` | Pipeline-Admins | Die Laufansicht; was man ansieht, steht im Pfad, wo darin in der Query (`?step=&results=1&item=<art>:<id>`). |
| `/compare`, `/compare/:id` | Wer in der Gruppe vergleichen darf (`canCompare`) | Direktvergleich. |
| `/compare/catalogs…`, `/compare/methods` | Globaler Admin | Auswertung der Fragenkataloge, Verfahrensbericht. |

### Rückmeldung

Die untere Gruppe der Leiste trägt für alle einen Knopf für Rückmeldungen (`FeedbackDialog`). Der
Dialog nimmt die Stelle einmal, beim Öffnen, von der ganzen Seite statt von der Komponente davor
(`lib/feedbackLocation.ts`: Pfad und Name der Route, das geladene Gespräch, das Dokument im Viewer
und die Stelle, die sein Viewer meldet, die Gruppe, offene Spalten, Fenstergröße, Browser), zeigt,
was er mitschickt, und sendet es mit dem Text an `POST /api/feedback`. Diktiert wird mit dem
geteilten `DictationButton`, den jedes Prosafeld nutzt: die Composer, die Suche im Verlauf, die
Recherche-Prompts einer Gruppe und, übergeben als `EditorHost.dictation` (Knopf und
`appendDictation`), der Prompt eines Schritts im Pipeline-Editor (Wächter
`dictationSurfaces.test.ts`). Der globale Admin liest die Rückmeldungen im dritten Reiter der
Personenseite (`FeedbackView`, `GET/PUT/DELETE /api/admin/feedback…`, Tabelle `feedback`); der
Pfad einer Rückmeldung öffnet dieselbe Seite über den Router. Wächter `feedbackSurfaces.test.ts`,
im Backend `test_feedback_carries_its_place.py`.

### Gruppenwechsel

Der geroutete Bereich hängt an `auth.place`; `PUT /api/auth/group` wechselt ohne Neuladen, und
`lib/groupSwitch.forgetGroup` verwirft, was außerhalb einer Komponente unter der alten Gruppe
gelesen wurde (Wächter `groupSwitch.test.ts`). Wer in keiner Gruppe ist, sieht `NoGroupNotice`
statt der Seiten mit `meta.corpus`.

## Das Paket des Pipeline-Editors

`@mpa/corpus-pipeline-editor` exportiert **Views, keine Routen**: `PipelineEditorView` und
`RunsView`. Pfade, Namen und vor allem die Wächter gehören dem Kern. Alles, was das Paket nicht
wissen kann, kommt über ein injiziertes Kern-Objekt, den `EditorHost` (`src/host.ts`):

```ts
const editorHost = {
    user,                 // die angemeldete Person; `isAdmin` = darf die Maschine steuern
    analysis: { status, watchAnalysis },   // der eine Live-Stream des Hosts
    models: useModels,    // der Modellkatalog für die Auswahlfelder
    onDataStateChanged,   // ein Run wurde übernommen
    openResult,           // wo der Host ein gespeichertes Ergebnis zeigt
    fileLink, revealItem, // wo der Host eine Datei oder ein Item öffnet
    dictation,            // das Mikrofon des Hosts neben dem Prompt eines Schritts
};
configureEditor(editorHost);          // für die Stores des Editors (dort gibt es kein inject)
app.provide(EDITOR_HOST, editorHost); // für seine Komponenten
```

Einmal übergeben heißt: eine angemeldete Person, ein Event-Stream und ein Modellkatalog in der
Anwendung, nicht ein zweiter Satz im Editor. Die Texte des Pakets gehen in den Katalog des Kerns,
seine Klassen in den Tailwind-Build des Kerns (`@source` in `index.css`), seine Farben kommen aus
den CSS-Variablen des Kerns.

## Plugin-UIs in der Seite

Ein Plugin darf ein Browser-Modul mitbringen, das Leser für seine Dateitypen und Darstellungen
für seine Item-Typen beiträgt. Der Kern lädt es zur Laufzeit von `/api/plugins/{id}/ui.js`
(`js/app/src/plugins/loader.ts`), nach der Anmeldung und ohne den ersten Aufbau der Seite
aufzuhalten.

**Ein Vue in der Seite.** Ein Plugin-Modul wird woanders gebaut, seine Importe löst der Browser
auf. Brächte es ein eigenes Vue mit, zerfielen `provide`/`inject`, Reaktivität, die aktive
Pinia-Instanz und der Router still in zwei Welten. Deshalb baut die App einen Einstieg je geteilter
Bibliothek (`plugins/runtime/vue.ts`, `pinia.ts`, `vue-i18n.ts`, `vue-router.ts` — eine Datei je
Bibliothek, weil `export *` über mehrere Module kollidierende Namen verliert) und schreibt eine
Import-Map, die die nackten Spezifizierer darauf zeigen lässt. Die Liste `SHARED` in
`plugins/runtime/importmap.ts` lesen sowohl der Build als auch `@mpa/plugin-sdk`, das genau diese
als extern markiert.

```bash
npm run verify:plugin-runtime --workspace app
```

**Ein Stylesheet je Bereich.** Jeder Selektor eines Plugin-Stylesheets trägt die Scope-Klasse
`UI_SCOPE` (`mpa-plugin-ui`, aus `@mpa/plugin-sdk`, dessen Vite-Plugin `scopedStyles()` sie beim
Bauen voranstellt); der Loader legt jede Plugin-Komponente in ein Element mit dieser Klasse. Das
CSS eines Plugins erreicht den Kern nicht, das Theme des Kerns erreicht das Plugin über
CSS-Variablen.

Den Contract einer Plugin-UI (`ui_sdk`, die Prop `view`, `ViewerContext`) beschreibt die Seite
[Plugin-UIs](../plugins/ui).

## Basispfad

Das Werkzeug lässt sich unter einem Pfad auf einem geteilten Host ausliefern
(`https://apps.example.org/mpa-corpus/`).

- Beim Bauen wird `MPA_BASE_PATH` zu Vites `base`: jede Asset-URL und die Import-Map tragen ihn.
- Im Code bleibt `/api/...` die eine Schreibweise. `lib/apiBase.ts` setzt sie dort unter den
  Basispfad, wo der Browser sie benutzt: im `fetch`-Wrapper aus `main.ts` (`installApiBase`), mit
  `apiUrl()` für `EventSource`, für das `import()` eines Plugins und für jede Adresse, die in `src`
  oder `href` landet. Plugins bekommen dasselbe über `host.apiUrl`.
- Das Backend setzt das Sitzungs-Cookie auf denselben Pfad (siehe
  [Zugriff und Anmeldung](./access-and-auth#sitzungen-und-das-cookie)).

Wächter: `apiBase.test.ts`. Die Seite der Bereitstellung steht unter
[Bereitstellung](./deployment#unter-einem-pfad).

## Browser-Speicher

Jeder Name, den die App in `localStorage` oder `sessionStorage` hält, steht in
`lib/storageKeys.ts`, alle mit dem Präfix `mpa-` (`mpa-theme`, `mpa-language`,
`mpa-chat-measure`, …). Gespeichert wird je Browser, nicht je Konto, und nur Bequemes: Theme,
Sprache, gesehene Touren, Spaltenbreiten, die Breite des Gesprächs. Alte Namen werden nicht
übernommen. Wächter: `storageKeys.test.ts`.

## Tooltips

Ein Hinweis neben dem Zeiger ist der Tooltip von reka, nie das `title` des Browsers. Ein nativer
Tooltip erscheint nach dem Zeitplan des Browsers, lässt sich nicht gestalten, zeigt sich auf
Touch nie und steht an anderer Stelle in anderer Schrift; eine Seite, auf der die Hälfte der
Hinweise so aussieht und die andere Hälfte anders, wirkt unfertig.

- `TooltipButton` für ein Bedienelement, das nur ein Symbol zeigt (der Hinweis ist auch sein
  zugänglicher Name), `TooltipHint` um alles andere: ein abgeschnittenes Label, ein Badge, eine
  Schaltfläche mit Worten. Mit `overflow` öffnet ein Hinweis, der sein Label wiederholt, nur
  solange das Label abgeschnitten ist. Ein leerer Text zeichnet das Element ohne Hinweis.
- Ein Hinweis je Stelle. Ein Hinweis im Trigger eines anderen kämpft mit ihm um denselben
  Zeiger; der äußere sagt beides.
- Ein Tooltip um den Trigger eines Popovers, Menüs oder Selects nimmt diesen Trigger als eigenen
  Anker (jeder Trigger von reka verankert die nächste Popper-Wurzel), also bekommt der schwebende
  Inhalt den Trigger als `:reference`. Wächter: `tooltipAroundTrigger.test.ts`.
- Ein Tooltip-Trigger setzt `data-state` an sein Element. Wo ein Element sich aus seinem eigenen
  `data-state` zeichnet (ein Griff zum Ziehen), hängt der Hinweis an einem Streifen darin
  (`ResizableHandle` `hint`).
- Auch das HTML einer Antwort trägt kein `title`: Titel von Markdown-Links und der Parse-Fehler
  von KaTeX fallen weg (`lib/markdown.ts`).
- Ein Plugin-Viewer bringt seine eigene Kopie mit (siehe [Plugin-UIs](../plugins/ui)).

Wächter: `noNativeTitle.test.ts` liest jede `.vue`-Datei der App, des Editors und der Plugin-UIs;
ein `title` geht nur als Prop durch, die seine Komponente erklärt.

## Bewegung

Bewegung steht an einer Stelle, `src/motion.css`, als Rollen. Eine Oberfläche nennt ihre Rolle und
sagt nichts über Dauer, Kurve oder Strecke:

| Rolle | Benutzt von |
|---|---|
| `motion-veil` | Der Schleier hinter einem Modal |
| `motion-panel` | Dialoge, die Lightbox |
| `motion-anchored` | Popover, Auswahlfelder, Menüs, die aus ihrem Bedienelement wachsen |
| `motion-hint` | Tooltips |
| `motion-column` | Eine Spalte, die in die Werkbank kommt oder sie verlässt |
| `motion-stream` | Eine Zeile, die zu einer laufenden Antwort hinzukommt |

Der Antworttext wird nicht per CSS animiert; ihn taktet `lib/streamReveal`. Wächter:
`motion.test.ts`.

Weitere Regeln, die Oberflächentests festhalten: die Oberfläche zeigt keine Dauern (außer
Pipeline-Editor, Vergleichslabor und der Nutzungsansicht, deren Gegenstand ist, wie lange die
Pipeline lief — siehe [Nutzung je Gruppe](./usage)), eine Markierung bietet keinen Knopf an (ein Zitat wird ins
Eingabefeld gezogen), ein Dokument kommt durch Ziehen in den Chat, nicht durch einen Knopf.
