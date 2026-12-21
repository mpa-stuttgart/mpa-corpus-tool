# Überblick über die Kernplattform

Dieser Abschnitt richtet sich an alle, die an der Plattform selbst arbeiten: an der
Analyse-Engine, am Backend, an der Web-App und an den Diensten darum herum. Wer einen Dateityp
oder einen neuen Analyseschritt hinzufügen will, ohne den Kern anzufassen, beginnt besser bei
der [Plugin-Entwicklung](../plugins/).

MPA-Corpus ist ein Recherche-Assistent über einen Bestand von Dokumenten (Prüfberichte,
Office-Dateien, Bilder). Er teilt jede Datei in adressierbare Stücke, liest und beschreibt sie
mit lokalen Modellen, indexiert die Ergebnisse für Stichwort- und Vektorsuche und lässt einen
Recherche-Agenten Fragen mit seitengenauen Belegen beantworten. Alles läuft im Haus: kein
Modellaufruf, keine Suchanfrage und kein Byte eines Dokuments verlässt die Installation.

## Ein Repository, mehrere Pakete

| Paket | Pfad | Import- / Paketname | Was es ist |
|---|---|---|---|
| Analyse-Engine | `python/corpus-pipeline` | `mpa_corpus` | Node-Katalog, Fingerprints, Ableitung offener Arbeit, Runner, Executors, Run-Register, Scheduler. Öffnet kein Dateiformat. |
| Anwendungs-Backend | `python/app` | `backend` | FastAPI-App: API-Routen, Anmeldung und Zugriff, Suche, der Recherche-Agent (`backend.services.agentgraph`), die Verdrahtung der Engine (`backend.services.corpus`). |
| Web-App | `js/app` | `app` (npm-Workspace) | Vue-3-Single-Page-App: Werkbank, Chat, Quellen, Projektseiten, Verwaltung. |
| Pipeline-Editor | `js/corpus-pipeline-editor` | `@mpa/corpus-pipeline-editor` | Graph-Editor, Laufansicht und ihre Stores. Der Kern wird injiziert (`EditorHost`), das Paket hat keine eigenen Routen. |
| Plugin-SDKs | `python/plugin-sdk`, `js/plugin-sdk` | `mpa_plugin_sdk`, `@mpa/plugin-sdk` | Was Dritte brauchen, um ein Plugin zu schreiben. Hängen weder von `mpa_corpus` noch von `backend` ab. |
| Eigene Plugins | `python/pdf-plugin`, `python/image-plugin`, `python/office-plugin`, `python/plaintext-plugin` (+ `js/*-plugin-ui`) | `mpa_pdf_plugin`, … | PDF-, Bild-, Office- und Klartext-Unterstützung, jedes ein eigener HTTP-Dienst mit optionalem Browser-Modul. |
| Office-Konverter | `python/office-convert` | `mpa_office_convert` | Ein *Helper* des Office-Plugins: LibreOffice hinter `POST /doc-to-docx`, `/ppt-to-pptx`, `/xls-to-xlsx`, ohne Netz. |
| Verzeichnis-Agent | `rust/dir-agent` | `dir-agent` | Spiegelt Verzeichnisse auf einem anderen Rechner in den Bestand; ruft den Kern über einen WebSocket an. Siehe [Verzeichnis-Agent](./dir-agent). |

Die Python-Pakete bilden einen uv-Workspace (`pyproject.toml` im Stamm, Mitglieder
`python/*`), die JavaScript-Pakete einen npm-Workspace unter `js/`.

## Wie sie voneinander abhängen

```text
                 +------------------+        +---------------------------+
   Browser  ---> |  js/app          | -----> | js/corpus-pipeline-editor |
                 |  (Vue, Vite)     |        |  (EditorHost injiziert)   |
                 +--------+---------+        +---------------------------+
                          | HTTP /api, SSE
                          v
                 +------------------+  Ports (Store, Blobs, Chat, Embed, ...)
                 |  python/app      | ----------------------------+
                 |  backend         |                             v
                 +--------+---------+                  +--------------------+
                          |                            | python/corpus-     |
                          |  HTTP (POST /run, ...)     | pipeline mpa_corpus|
                          v                            +--------------------+
     +----------------------------------------------+
     | Plugins (pdf, image, office, Dritte)         |  gebaut auf mpa_plugin_sdk
     |   -> Helper (office-convert), ohne Netz      |
     +----------------------------------------------+
```

Die Pfeile zeigen vom Nutzer eines Pakets zum genutzten Paket. Drei Regeln halten das Bild so
einfach:

1. **Kein `backend`-Import in der Engine.** `mpa_corpus` importiert die Anwendung nie. Alles
   außerhalb der Engine (Datenbank, Blob-Speicher, Chat- und Einbettungsmodelle,
   Einstellungen, Tracing, der Plugin-Transport) kommt als Protokoll aus `mpa_corpus.ports` und
   wird einmal verdrahtet, in `python/app/backend/services/corpus/`, über
   `runtime.configure()`. Probe: `grep -rn "backend" python/corpus-pipeline/`.
2. **Keine Umgebungsvariablen in der Engine.** Der Kern (`host` im Code) liest seine
   `MPA_*`-Variablen und reicht der Engine eine `EngineConfig` (`mpa_corpus.config`). Dadurch
   lässt sich die Engine einbetten, testen und verstehen, ohne eine Prozessumgebung
   vorauszusetzen.
3. **Die Engine öffnet kein Dateiformat.** Eine Datei in Seiten, Folien oder Abschnitte zu
   teilen ist Sache des Plugins, das den Dateityp beansprucht. Der Wächter
   `tests/test_the_engine_reads_no_format.py` schlägt an, sobald sich eine Formatbibliothek in
   die Engine schleicht.

Die Plugin-SDKs hängen weder von der Engine noch vom Backend ab; ein Plugin lässt sich ohne den
Quellcode der Plattform schreiben, testen und ausliefern.

```python
from mpa_corpus import runtime
from mpa_corpus.store import SqliteStore

store = SqliteStore("corpus.db")
store.ensure_schema()
runtime.configure(runtime.Runtime(
    store=store, blobs=my_blobs, chat=my_chat, embed=my_embedder,
    settings=my_settings, tracer=my_tracing, config=EngineConfig(...)))
```

## Wo man zu lesen beginnt

| Wer verstehen will … | liest |
|---|---|
| wie die Teile miteinander sprechen | [Architektur](./architecture) |
| wie Analyse beschrieben und ausgeführt wird | [Pipeline-Engine](./pipeline-engine), dann `mpa_corpus/graph.py`, `nodes.py`, `work.py`, `scheduler.py` |
| was wo gespeichert ist | [Datenmodell](./data-model), dann `mpa_corpus/store/schema_sqlite.sql` |
| wie eine Frage ihre Seiten findet | [Suche und Retrieval](./retrieval), dann `backend/data/embeddings.py`, `backend/data/search/shared.py` |
| wie der Agent recherchiert | [Recherche-Agent](./research-agent), dann `backend/services/agentgraph/graph.py` |
| wie Tests Invarianten bewachen | [Tests und Codequalität](./testing) |

Viele Module beginnen mit einem langen Docstring, der erklärt, *warum* sie so gebaut sind. Den
liest man zuerst: Er ist die Begründung des Entwurfs an der Stelle, an der sie gilt.

## Eine Entwicklungsinstanz starten

Eine Entwicklungsinstanz läuft direkt auf dem eigenen Rechner, ohne Container:

```bash
scripts/dev.sh        # starten oder an die laufende tmux-Sitzung anhängen
scripts/dev-stop.sh   # anhalten
```

`scripts/dev.sh` braucht `tmux`, `uv`, `npm`, `node` und `cargo` im `PATH`. Beim ersten Start

- ergänzt es in `.env`, was fehlt (gitignoriert; vorhandene Schlüssel bleiben unberührt),
- erfindet es einen Beispielbestand zum Ansehen (`tools/fabricate_corpus.py`),
- baut es die Browser-Module der Plugins einmal,
- und startet dann in einem tmux-Fenster: die vier Plugins als eigene Dienste, das Backend
  (`uv run dev`), den Vite-Dev-Server, je Plugin-UI einen Watcher und einen Verzeichnis-Agenten.

Die Reihenfolge ist fest, weil der Kern das Manifest jedes Plugins genau einmal liest, beim
Start: Plugins kommen vor dem Backend hoch. Ist ein LibreOffice vorhanden (`soffice` im `PATH`
oder `MPA_CONVERT_SOFFICE`), startet auch der Office-Konverter; ohne ihn wird eine alte
`.doc` zu einem Fehler-Item, das genau das sagt.

Anmelden mit `admin` / `admin` (ein schwaches Passwort, das nur für dieses eine
vorbereitete Konto auf einer Entwicklungsinstanz akzeptiert wird).

| Variable | Bedeutung | Vorgabe |
|---|---|---|
| `MPA_PORT` | API-Port des Backends | `8040` |
| `MPA_WEB_PORT` | Port des Vite-Dev-Servers | `5173` |
| `MPA_WEB_HOST` | Bind-Adresse von Vite | nur localhost |
| `MPA_PDF_PLUGIN_PORT`, `MPA_IMAGE_PLUGIN_PORT`, `MPA_OFFICE_PLUGIN_PORT`, `MPA_OFFICE_CONVERT_PORT` | Ports der Plugins und des Helpers (nur beim ersten Start; danach zählt `.env`) | `8091`–`8094` |
| `MPA_DEV_SESSION` | Name der tmux-Sitzung | `mpa-dev` |

`uv run dev` erzwingt lokales SQLite und dateibasierten Blob-Speicher, auch wenn eine
Betriebsumgebung gesetzt ist; `uv run serve` respektiert `MPA_DB_BACKEND` und Verwandte.

::: tip
Ein Plugin, das direkt nach dem Start als „nicht erreichbar“ erscheint, hat meist das Rennen
gegen das Backend verloren. Dann nur den Backend-Bereich neu starten; der Kern liest die
Manifeste neu.
:::

## Sprache im Code

Code ist Englisch: Bezeichner, Kommentare, Docstrings, Tests, Commit-Nachrichten, SQL, Logs,
ebenso die READMEs und jede andere Markdown-Datei außerhalb dieser Doku, die es in beiden
Sprachen gibt. Deutsch erscheint nur als Inhalt: in den Lokalisierungskatalogen, den
LLM-Prompts, dem Korpus-Vokabular und den deutschen Schlüsselwörtern der Abfragesprache. Welche Konventionen
Tests durchsetzen, steht unter [Tests und Codequalität](./testing).
