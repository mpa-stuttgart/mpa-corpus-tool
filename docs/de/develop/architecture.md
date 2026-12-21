# Architektur

MPA-Corpus besteht aus wenigen Diensten um ein Backend herum. Das Backend hält den Bestand,
betreibt die Analyse-Engine und den Recherche-Agenten und ist die einzige Komponente, die mit
Datenbank, Blob-Speicher und Modelldiensten spricht. Alles andere — Plugins, Helper,
Verzeichnis-Agenten, der Browser — erreicht die Daten über das Backend.

## Komponenten

```text
  Browser (Vue-App)                     Verzeichnis-Agent (Rust, auf einem anderen Rechner)
        |                                        |
        | HTTPS  /  /api/...                     | WebSocket /api/connect/{plugin_id}
        v                                        v
  +------------------------------------------------------------+
  | Gateway (nginx): liefert das Bundle, leitet /api weiter    |
  |   UI-Port: alles außer /api/connect/                       |
  |   Agenten-Port: nur /api/connect/                          |
  +-----------------------------+------------------------------+
                                |
                                v
  +------------------------------------------------------------+
  | Backend (FastAPI, python/app)                              |
  |   API-Routen + Anmeldetor          Recherche-Agent         |
  |   Suche (FTS + Vektorarme)         Zähler, Verfahren       |
  |   mpa_corpus-Engine: Scheduler, Rückstand, Runner          |
  +----+---------------+--------------+-------------+----------+
       |               |              |             |
       v               v              v             v
   Datenbank       Blob-Speicher  Plugins       Modelldienste
   SQLite (Dev)    lokales Verz.  pdf, image,   vLLM (OpenAI-kompatibel),
   Postgres        oder S3        office, ...   Ollama für nicht abgebildete Namen,
                                    |           geweckt über den GPU-Steuerdienst
                                    v
                                 Helper (ohne Netz)
```

### Gateway

Das Gateway-Image (`deploy/Dockerfile.gateway`) baut die Vite-App und liefert sie mit nginx
aus; `/api/…` geht an das Backend. Wird die App unter einem Pfadpräfix ausgeliefert, ist
`MPA_BASE_PATH` zugleich Vites `base`, das Präfix der Import-Map und der Pfad des
Sitzungs-Cookies — eine Einstellung für alle drei, denn ein Bundle, eine API und ein Cookie,
die sich über den Pfad uneinig sind, brechen die Anmeldung auf schwer erkennbare Weise.
Verzeichnis-Agenten rufen über einen eigenen Port an, der nur `/api/connect/` annimmt; der
UI-Port lehnt diesen Pfad ab.

### Backend

`python/app/backend` ist eine FastAPI-Anwendung:

| Bereich | Wo |
|---|---|
| API-Routen | `backend/api/routes/*.py`; das Tor vor jeder Route ist `backend/api/gate.py` |
| Zugriff | `backend/data/access.py` (Gruppen, Mitglieder, Freigaben, aktuelle Gruppe) |
| Datenbank-Adapter | `backend/data/store/db_sqlite.py`, `db_postgres.py` |
| Blob-Speicher | `backend/data/store/blobs/` (`MPA_BLOB_BACKEND = local \| s3`) |
| Suche | `backend/data/search/` (Stichwortleiter, FTS-Adapter), `backend/data/embeddings.py` (Vektorarme, Fusion) |
| Recherche-Agent | `backend/services/agentgraph/` (LangGraph) |
| Verdrahtung der Engine | `backend/services/corpus/` (Ports, Plugins, Spiegel, Uploads) |
| Zählen | `backend/data/counts.py` (ein Faden beantwortet jede Zahl, die eine Seite zeigt) |

Alles verlangt eine Anmeldung. Das Tor weist jede Anfrage ohne Sitzung ab, außer die Route ist
ausdrücklich offen (Health, Anmeldung, Plugin-Module, Anfragen mit Plugin-Secret, Import mit
eigenem Token). Ein Test läuft jede Route ab, damit das so bleibt
(`test_everything_needs_a_sign_in.py`). Siehe [Zugriff und Anmeldung](./access-and-auth).

### Datenbank

| Einstellung | Entwicklung | Betrieb |
|---|---|---|
| `MPA_DB_BACKEND` | `sqlite` (`data/mpa.db`, FTS5) | `postgres` (Volltext über `pg_textsearch`) |

Beide sind gleichrangig: Die Suchleiter ist einmal geschrieben (`search/shared.py`) und ruft die
backend-spezifischen Primitive über einen Adapter (`search/adapters/sqlite.py`,
`search/adapters/postgres.py`). Eine Migrationskette gibt es nicht; `ensure_schema()` legt bei
jedem Start an, was fehlt. Siehe [Datenmodell](./data-model).

### Blob-Speicher

Originaldateien und jedes abgeleitete Byte (Renditions wie eine durchsuchbare PDF-Kopie,
bei Bedarf gezeichnete Crops) liegen in einem Blob-Speicher: einem lokalen Verzeichnis
(`MPA_BLOB_DIR`) oder einem S3-kompatiblen Bucket (`MPA_S3_*`). Bereiche werden als Bereiche
gelesen (`stream_range`), damit ein Leser eine große Datei öffnen kann, ohne sie ganz zu laden.
Welche Datenbank und welchen Speicher eine Installation liest, ist Sache ihrer Umgebung; die
Oberfläche zeigt und ändert es nicht.

### Plugins und Helper

Ein Plugin ist ein HTTP-Dienst mit einem Manifest. Es erklärt die Dateitypen, die es
beansprucht, die Content-Types, die es erzeugt, Node-Typen (Analyseschritte), Renditions,
Felder und optional ein Browser-Modul. Das Backend liest jedes Manifest beim Start
(`MPA_PLUGINS="pdf=http://…"`, geteilte Secrets in `MPA_PLUGIN_SECRETS`) und ruft das Plugin mit
`POST /run` für eine Slice Arbeit auf; das Plugin holt die Bytes einer Datei über den Kern, wie
es ein fremdes Plugin auch täte. Die eigenen Plugins nehmen denselben Weg — eingebaut zu sein
ist keine Abkürzung, damit kein Fehler nur Dritten begegnet.

Ein *Helper* ist ein Programm, das ein Plugin braucht, dem man den Bestand aber nicht anvertraut
(etwa LibreOffice). Er läuft als eigener Dienst neben seinem Plugin, ohne Netzausgang und ohne
DNS, erreichbar nur von diesem Plugin. Siehe [Plugins](../plugins/) und [Helper](../plugins/helpers).

### Modelldienste

Das Werkzeug rechnet auf geteilten, OpenAI-kompatiblen Modelldiensten (vLLM):

- `MPA_OPENAI_COMPAT_MODELS` bildet jeden Modellnamen einer Pipeline auf einen Dienst ab, etwa
  `qwen3-embedding:8b-fp16=rag-text-embed`. Ein abgebildeter Embedder nimmt `/v1/embeddings`,
  ein Reranker `/v1/rerank`.
- Nicht abgebildete Namen gehen an Ollama.
- Ein schlafender Dienst wird über den GPU-Steuerdienst mit einem Bearer-Token geweckt
  (`MPA_GPU_CONTROL_TOKEN`); ein bereiter Dienst wird nicht noch einmal geweckt.
- Modelle gibt nur der Kern aus. Plugins fragen den Kern (`step.chat()` →
  `/api/plugins/model/chat`), der die Modellbremse (`models_paused`) und Größengrenzen anwendet.
- Anfragen tragen eine Priorität (`X-Vllm-Priority`): interaktiv 0, Schwarm 1, Bitte 2,
  Evaluation 5, Batch 10 — wer wartet, steht nie hinter dem Rückstand an.

Jedes Modell, das das Backend wählt, geht zuerst durch `llm.is_external`; alles außer Haus wird
abgelehnt. Nichts verlässt die Installation (`test_nothing_leaves_the_house.py`).

### Scheduler und Engine

Genau ein Backend-Prozess plant Analysearbeit (`MPA_ANALYSIS_WORKER`). Der Scheduler lässt
Slices offener Arbeit je (Run, Step) laufen, bis zu `MPA_SCHEDULER_WORKERS` gleichzeitig, mit
je einer Ressource pro Modelldienst, für die CPU des Kerns und für jedes Plugin. Offene Arbeit
führt der Rückstand-Faden aus Änderungs-Triggern, statt sie bei jedem Durchgang zu zählen.
Einzelheiten unter [Pipeline-Engine](./pipeline-engine).

### Recherche-Agent

Der Agent (`backend/services/agentgraph`) ist eine LangGraph-Zustandsmaschine: ein Leitmodell
mit Werkzeugen (`search`, `search_document`, `read_page`, `find_figures`, `document_info`,
`request_analysis`, …), optionale Schwärme aus Subagents, ein im Hintergrund geführter *Stand*,
der lange Verläufe faltet, ein Fortschrittsbuch und eine Belegprüfung, die jeden zitierenden
Satz gegen die zitierte Seite prüft. Siehe [Recherche-Agent](./research-agent).

## Der Weg einer Frage

```text
 1. Browser   POST /api/agent  {Frage, Einstellungen, Gruppe}     (SSE-Strom zurück)
 2. Tor       Sitzung? -> Viewer (Person, aktuelle Gruppe, sichtbare Projekte)
 3. Engine    Datensatz auflösen: adoptierter Run der Gruppe (oder angehefteter Run / as_if)
 4. Agent     Runde des Leitmodells (vLLM, interaktive Priorität)
 5. Werkzeug  search -> Stichwortleiter + Vektorarme -> RRF-Fusion -> Cross-Encoder
              (alles auf die Projekte maskiert, die der Viewer sehen darf)
 6. Werkzeug  read_page / search_document -> item_text der zitierten Items
 7. Agent     Antwort mit [Quelle N]-Marken, gestreamt, sobald sie eine Antwort ist
 8. Prüfung   ein zweites Modell prüft jeden zitierenden Satz gegen seine Seite;
              nicht gestützte Sätze werden an Ort und Stelle korrigiert (answer/patch)
 9. Browser   Klick auf eine Ziffer -> POST /api/evidence -> Sätze zum Hervorheben
              -> GET /api/content/{id} (Bereichslesen) -> der Plugin-Leser zeichnet die Seite
```

Jedes Lesen in den Schritten 3 bis 6 geht durch die Bestandsklausel (`shared.holdings_sql`):
die Projekte der aktuellen Gruppe, die in sie geteilten Projekte und die eigenen Chat-Uploads
der Person — sonst nichts.

## Bereitstellung in einem Absatz

Im Betrieb läuft das Werkzeug auf Kubernetes aus einem Helm-Chart,
`deploy/helm/mpa-corpus`: ein Gateway, das Backend, je Plugin und je Helper ein Deployment,
Postgres und ein S3-kompatibler Speicher. Die Images baut ein CI-Workflow aus den Dockerfiles
in `deploy/`. Eine Deny-all-Netzwerkregel liegt über jedem Pod; offen sind nur die gelisteten
Wege (Backend zu Datenbank, Speicher, Plugins und Modell-Proxy; jedes Plugin nur zum Backend;
Speicher nirgendwohin). Die Images laufen ohne root, mit schreibgeschütztem Wurzeldateisystem
und ohne Capabilities. Siehe [Bereitstellung](./deployment).
