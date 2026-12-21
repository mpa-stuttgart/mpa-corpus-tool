# Bereitstellung

MPA-Corpus wird auf zwei Wegen ausgeliefert, aus denselben Images. In einem Cluster mit dem
Helm-Chart `deploy/helm/mpa-corpus`: Eine Release in einem Namespace hält das ganze Werkzeug —
Gateway, Backend, Plugins, Helper, Datenbank und Objektspeicher — hinter einer Network Policy, die
alles verbietet, was nicht ausdrücklich genannt ist. Auf einer einzelnen Maschine mit Docker
Compose (`deploy/compose`, siehe [unten](#docker-compose-eine-maschine)). Die Modelldienste gehören
zu keinem von beiden; das Werkzeug erreicht sie über den Proxy eines GPU-Orchestrators oder unter
ihrer eigenen Adresse.

## Topologie

```text
Browser ──> Gateway (nginx: UI-Bundle + /api-Proxy)          dir-agent ──> Gateway, Agenten-Port
                │                                                              │ (nur /api/connect/)
                v                                                              v
             Backend (/api; Scheduler und Analyse im Prozess) <────────────────┘
                ├──> postgres   (Postgres 18 + pg_textsearch: Index, BM25, Vektoren, Agenten-Checkpoints)
                ├──> rustfs     (S3-kompatibel: die Originaldateien)
                ├──> PDF- / Bild- / Office- / Klartext-Plugin   (je ein Dienst)
                │        office ──> convert-Helper (LibreOffice, ohne Netz)
                └──> Modell-Proxy (jeder Modellaufruf; OpenAI-kompatible Dienste und Ollama)
```

| Komponente | Image | Port | Hinweise |
|---|---|---|---|
| Gateway | `deploy/Dockerfile.gateway` | 8080 (UI), 8081 (Agenten) | nginx-unprivileged liefert den Vite-Build aus und leitet `/api` weiter (`MPA_API_UPSTREAM`). |
| Backend | `deploy/Dockerfile.backend` | 8040 | FastAPI unter uvicorn. Genau **eine** Replika: der Scheduler läuft im Prozess, offene Arbeit trägt keine Sperre. |
| PDF-Plugin | `deploy/Dockerfile.pdf-plugin` | 8091 | Mit Browser-Modul und Tesseract; PDFium kommt im Wheel von pypdfium2 mit. |
| Bild-Plugin | `deploy/Dockerfile.image-plugin` | 8092 | Pillow und resvg; Schriften Liberation und DejaVu für den Text in einem SVG. |
| Office-Plugin | `deploy/Dockerfile.office-plugin` | 8093 | |
| Office-Konverter (Helper) | `deploy/Dockerfile.office-convert` | 8094 | LibreOffice; nur vom Office-Plugin erreichbar, erreicht niemanden. |
| Klartext-Plugin | `deploy/Dockerfile.plaintext-plugin` | 8095 | Nur die Standardbibliothek; hält eine Datei beim Teilen als Ganzes (Limit 2 GiB). |
| Postgres | `deploy/Dockerfile.postgres` | 5432 | Das offizielle Postgres-18-Image (festgelegter Digest) mit eingebautem `pg_textsearch`. Optional; eigene Datenbank mit `postgres.enabled: false` — sie braucht `pg_textsearch` vorgeladen, `pg_trgm` und `unaccent`, sonst bleibt die Volltextsuche aus. |
| Objektspeicher | `rustfs/rustfs` (festgelegter Digest) | 9000 | Optional; eigenes S3 mit `rustfs.enabled: false`. |

Jedes Plugin ist ein eigener Dienst mit eigenem Image und eigener Adresse, genau wie ein Plugin
eines Dritten. Eine Abkürzung für eigene Plugins gibt es nicht.

## Images bauen

Die Images werden aus dem Repo-Stamm mit den Dockerfiles unter `deploy/` gebaut, von
`scripts/release-images.sh` (`build <tag>` baut und prüft sie am lokalen Docker-Daemon; ohne
`--push` wird nichts veröffentlicht).

Ein Release ist ein Git-Tag `v<major>.<minor>.<patch>` (wahlweise mit `-rc.1` und dergleichen)
auf `main`. Der Tag ist die einzige Stelle, an der die Version steht:
`.github/workflows/release.yml` baut die acht Images für linux/amd64 und linux/arm64,
veröffentlicht sie als `ghcr.io/<owner>/<repo>/mpa-<image>:v1.2.3` (und `:latest` für ein Release
ohne Suffix) und daneben den Chart als `oci://ghcr.io/<owner>/<repo>/charts/mpa-corpus`, Version
`1.2.3`, mit dieser Registry und den acht Digests in seinen Values. Der veröffentlichte Chart
rollt deshalb genau die Builds aus, die mit ihm veröffentlicht wurden, auch wenn ein Tag später
verschoben wird. Das GitHub-Release des Tags trägt den [Verzeichnis-Agenten](dir-agent.md), gebaut
für Linux (x86_64 und aarch64, statisch gelinkt), Windows (x86_64) und macOS (Apple Silicon und
Intel), mit einer Datei `SHA256SUMS`; ein Tag mit Suffix ergibt ein Vorab-Release.
`.github/workflows/check.yml` lässt die Test-Suiten bei jedem Push auf `main`
laufen, und ein Tag, dessen Commit nicht auf `main` liegt, wird abgelehnt.

Das Gateway-Image wird für einen Basispfad gebaut (Build-Argument `MPA_BASE_PATH`, siehe unten);
das veröffentlichte antwortet an der Wurzel.

## Installieren

```bash
helm upgrade --install mpa oci://ghcr.io/<owner>/<repo>/charts/mpa-corpus --version 1.2.3 \
  --namespace mpa-corpus --create-namespace \
  -f my-cluster.values.yaml
```

GHCR-Pakete sind anfangs privat: öffentlich stellen oder dem Cluster ein Pull-Secret mit einem
Token geben, das `read:packages` hat (`image.pullSecrets`). Aus einem Checkout statt aus dem
veröffentlichten Chart rollt `deploy/helm/mpa-corpus` mit
`--set image.registry=ghcr.io/<owner>/<repo>` und `--set image.tag=v1.2.3` dieselben Images per
Tag aus. Ein `digest` pro Image (z. B. `backend.image.digest`) legt ein Image auf einen eigenen
Build fest.

`my-cluster.values.yaml` hält, was zum eigenen Cluster gehört: Registry, Platzierung auf Knoten,
Speicherklasse, Service-Typen, den Modell-Proxy und seinen Namespace, Egress-Ziele. Die
`values.yaml` des Charts erklärt jeden Schlüssel.

**Geheimnisse.** Ohne `secrets.existingSecret` legt das Chart `<release>-mpa-corpus-secrets`
an und erzeugt beim ersten Install, was fehlt: Zugangsdaten für Postgres und S3, das
Import-Token, den Passwort-Pepper, das Admin-Passwort und ein Secret je Plugin. Ein Upgrade
behält jeden Wert; ein Uninstall löscht weder das Secret noch die Volumes
(`helm.sh/resource-policy: keep`). Das Admin-Passwort steht nach dem Install in `NOTES.txt`.

## Aufbau der Values

| Schlüssel | Inhalt |
|---|---|
| `basePath`, `publicUrl` | Pfad hinter einem geteilten Proxy; öffentliche Adresse für Links in Mails. |
| `image.registry`, `image.pullSecrets` | Woher die Images kommen. Jedes Image ist `<registry>/<repository>@<digest>` (oder `:<tag>`). |
| `secrets` | `existingSecret` oder Werte, die das Chart erzeugt. |
| `backend` | Image, Ressourcen, Persistenz von `/app/data`, `auth` (lokal, Verzeichnis), `speech` (Diktat), `mail`, `config` (schlichte `MPA_*`-Einstellungen), `extraEnv`, Sonden, `waitForDependencies`. |
| `llm` | `proxyUrl` des Modell-Proxys (standortspezifisch) und `controlToken` (Secret mit dem Token zum Wecken von Diensten). |
| `plugins.<id>` | Ein Eintrag je Plugin: Image, Port, `replicas`, Ressourcen, `env`, `egress` und `helpers.<name>` (ebenfalls mit `replicas`) für Helper-Dienste. Der Schlüssel ist die Plugin-Id, die das Backend registriert. |
| `gateway`, `ingress` | Replikas und Service des Gateways; optional ein Ingress. |
| `syncAgents` | Die Tür für Verzeichnis-Agenten (siehe unten). |
| `postgres`, `externalDatabase`, `rustfs`, `s3` | Mitgelieferter oder externer Speicher; `postgres.shmSize` bemisst das `/dev/shm` der Datenbank. |
| `networkPolicy` | Die Abschirmung (siehe unten). |

In `backend.config` gehört die Abstimmung der Anwendung — Modellzuordnung, Breite des
Schedulers, Parallelität der Schritte. Die Seite [Konfiguration](./configuration) listet jede
Variable. Schlüssel, die das Chart selbst verdrahtet (Datenbank, Blobs, Plugins, Anmeldung,
Modell-Proxy), stehen dort nicht.

Das Backend wartet vor dem Start auf jedes Gegenüber (`waitForDependencies`): es fragt jedes
Plugin einmal beim Start nach seinem Manifest, und ein Backend, das eine Sekunde zu früh startet,
läuft ohne die Schritte dieses Plugins.

## Modelldienste

Das Chart liefert keine Modelle aus. Es erwartet einen Modell-Proxy, den das Backend unter
`llm.proxyUrl` erreicht und der Folgendes bedient:

| Route | Zweck |
|---|---|
| `/proxy/<slug>/v1/chat/completions`, `/v1/embeddings`, `/v1/rerank` | OpenAI-kompatible Dienste (etwa vLLM) für Chat, Sehen, Einbettungen, Reranking, OCR. |
| `/proxy/<slug>/tokenize` | Token-Zählung bei der Engine (für das Kontext-Management). |
| `/proxy/ollama/api/*` | Natives Ollama, für Modellnamen ohne zugeordneten Dienst. |
| `POST /services/<slug>/start` (mit `Authorization: Bearer`) | Wecken eines auf null skalierten Dienstes. |

`MPA_OPENAI_COMPAT_MODELS` in `backend.config` bildet jeden Modellnamen, den eine Pipeline oder
der Agent benutzt, auf einen Dienst-Slug ab (`name=slug,…`); `MPA_OPENAI_COMPAT_NUM_CTX` nennt
das Fenster jedes Dienstes. Anfragen tragen `X-Vllm-Priority`, damit der interaktive Chat vor
Schwarm, Bitte, Evaluation und Batch-Arbeit bedient wird (siehe
[Recherche-Agent](./research-agent#prioritaten-der-anfragen)).

Jeder OpenAI-kompatible Server taugt, solange die Routen oben existieren; die Modellnamen in den
Beispiel-Values (Qwen, PaddleOCR-VL, ein Qwen3-Embedding und -Reranker) sind Beispiele, keine
Voraussetzungen. Ein Modellname, der auf einen externen Dienst führt, wird nie angenommen.

### Ohne Orchestrator

Der Orchestrator ist optional. `MPA_OPENAI_COMPAT_ENDPOINTS` gibt einem Dienst eine eigene Adresse
(`dienst=http://host:port/v1,…`); die Modellnamen zeigen weiter über `MPA_OPENAI_COMPAT_MODELS` auf
Dienstnamen, damit Batch-Spuren, Fähigkeiten und Warnungen einen Schlüssel je Engine behalten. Ein
Dienst mit eigener Adresse:

- wird nie geweckt. Nichts im Werkzeug kann ihn starten; ein Aufruf wartet bis
  `MPA_LLM_KALTSTART_BUDGET` auf ihn und scheitert sonst als Umgebungsproblem seiner Slice;
- ist bereit, wenn `GET /v1/models` antwortet. Diese Antwort sagt auch, unter welchen Namen er
  Modelle anbietet; ein Schritt, dessen Modell die Engine unter einem anderen Namen anbietet, ist
  an seiner Karte rot (`model_not_served`), statt Item für Item zu scheitern;
- zählt Token an `/tokenize` neben seinem `/v1`.

Ein leeres `MPA_OLLAMA_BASE` heißt: Es gibt kein Ollama. Ein Modell ohne zugeordneten Dienst wird
mit einem Satz abgelehnt, und der Katalog nennt nur die zugeordneten Dienste.
`MPA_GPU_ORCHESTRATOR_URL` nennt einen Orchestrator ausdrücklich; ohne die Variable ist es die
Wurzel eines `MPA_OLLAMA_BASE`, das über dessen `/proxy/` läuft. Im Chart setzt ein leeres
`llm.proxyUrl` weder Orchestrator noch Ollama; die Endpunkte gehören dann in `backend.config` und
die Engines in `networkPolicy.llmProxy`.

Was ein Dienst kann (Chat, Sehen, Werkzeuge, Überlegung, Einbettung, Reranking), wird erklärt,
weil `/v1/models` es nicht sagt. Die Dienste des Hauses stehen im Code; jeder andere gilt als
Chat-Modell, außer `MPA_OPENAI_COMPAT_CAPS` sagt anderes
(`dienst=completion+vision+tools+thinking,embed=embedding,rerank=rerank`).

Die Auswahlfelder lesen einen Katalog (`GET /api/models`), nach Fähigkeit geteilt in Sprachmodelle
(`completion`), Vision-Modelle (`completion` und `vision`) und Embedder; ein Reranker steht in
keiner Liste. Was jede Liste dann anbietet, wählt die Installation, nicht die Bereitstellung: die
Einstellung `model_offer` (`backend.data.model_offer`, `GET`/`PUT /api/admin/model-offer`), gepflegt
vom globalen Admin unter **Benutzer und Gruppen → Installation**. Eine Liste, die sie nicht nennt,
bietet alles an, was passt; eine genannte nur ihre Namen, und `withheld` sagt dem Pipeline-Editor,
welche ausgeblendeten Namen der Katalog noch hält.

**Begründung.** Ein Modellspeicher hinter dem Orchestrator wird mit anderen Werkzeugen geteilt und
hält OCR-, Extraktions- und Code-Modelle, mit denen hier niemand spricht. Keine Umgebungsvariable
konnte ihn eingrenzen: ein leeres `MPA_OLLAMA_BASE` schaltet Ollama ganz ab, und den Speicher
auszudünnen nimmt die Modelle auch den anderen Werkzeugen. Darum liegt die Wahl bei der
Installation, neben den Modell-Tags. Sie grenzt nur ein, was angeboten wird, nie, was läuft: Ein
Schritt, der ein ausgeblendetes Modell nennt, rechnet weiter, und eine geänderte Auswahl rechnet
nichts neu.

Die Engine muss mehr bieten als Chat Completions:

| Fähigkeit | Gebraucht für | vLLM |
|---|---|---|
| Tool Calling | den Recherche-Agenten | `--enable-auto-tool-choice --tool-call-parser <parser>` |
| `reasoning_content` | die Überlegung neben einer Antwort | `--reasoning-parser <parser>` |
| `/v1/embeddings` | jeden Vektor | ein Einbettungsmodell (Pooling-Runner) |
| `/v1/rerank` | das Ranking der Suchtreffer (optional) | ein Reranker-Modell |
| `/tokenize` | genaues Messen des Kontexts (sonst geschätzt) | eingebaut |
| `X-Vllm-Priority` | interaktiv vor Batch auf einer geteilten Engine | `--scheduling-policy priority` |
| `--served-model-name` | muss dem Namen in `MPA_OPENAI_COMPAT_MODELS` gleichen | — |

## Unter einem Pfad

Teilt sich das Werkzeug einen Host mit anderen Anwendungen (`https://apps.example.org/mpa-corpus/`),
steht der Pfad an zwei Stellen, und beide müssen übereinstimmen:

1. Das Gateway-Image wird für ihn **gebaut**: Build-Argument `MPA_BASE_PATH=/mpa-corpus/`, das
   zu Vites `base` wird. Jede Asset-URL und die Import-Map tragen ihn; die Seite setzt jedes
   `/api/...` darunter (`js/app/src/lib/apiBase.ts`).
2. Die Release setzt `basePath: /mpa-corpus`; das Backend legt das Sitzungs-Cookie auf diesen
   Pfad, damit der Browser es den Nachbarn nicht mitschickt.

Der Proxy davor **nimmt den Pfad ab**, bevor er ans Gateway weiterleitet: nginx im Gateway
antwortet weiter an seiner Wurzel (`/`, `/assets/`, `/api/`). Leer an beiden Stellen ist die
Wurzel.

## Anmeldung über ein Verzeichnis

`backend.auth.local` und `backend.auth.directory.enabled` schalten die beiden Wege hinein. Für ein
Verzeichnis, dessen Zertifikate eine interne CA ausstellt:

1. Das CA-Zertifikat (PEM) als Secret ablegen, etwa
   `kubectl create secret generic mpa-directory-ca --from-file=ca.crt=ca.pem`.
2. `backend.auth.directory` ausfüllen (Server, Bind-Muster, Such-Basen, Beschriftung) und eine
   Egress-Regel für die Verzeichnisserver (Port 636) unter `networkPolicy.backend.egress` eintragen.

Wie Verzeichniskonten funktionieren, steht unter [Zugriff und Anmeldung](./access-and-auth).

## Die Abschirmung

`networkPolicy.enabled` (Vorgabe an) legt eine Deny-all-Regel über jeden Pod der Release. Offen
ist nur, was genannt ist:

| Pod | Herein | Hinaus |
|---|---|---|
| Gateway | UI-Port von `networkPolicy.ingress.from` (leer = jeder); Agenten-Port von `syncAgents.from` (leer = niemand) | Backend |
| Backend | Gateway, Plugins | postgres, rustfs, Plugins, Modell-Proxy (`networkPolicy.llmProxy`), `networkPolicy.backend.egress` |
| Plugin | Backend | Backend, `plugins.<id>.egress` |
| Helper | sein Plugin | nichts, nicht einmal DNS |
| postgres, rustfs | Backend | nichts |
| alle außer Helpern | — | DNS |

Das Chart öffnet nichts von selbst: eine externe Datenbank, ein Tracing-Server, ein Diktatdienst,
ein Mail-Relay oder Verzeichnisserver werden unter `networkPolicy.backend.egress` eingetragen. Die
Regeln sind `networking.k8s.io/v1` und wirken nur, wenn das CNI sie durchsetzt.

Wächter: `test_the_release_is_shielded.py` rendert das Chart und prüft die Regeln (übersprungen
ohne `helm`).

## Härtung der Pods

Eigene Images laufen nicht als root (Backend und Plugins UID 10001, Gateway 101 auf
`nginx-unprivileged`), mit schreibgeschütztem Wurzeldateisystem (beschreibbar sind `/tmp` und
beim Backend `/app/data`), ohne Capabilities, ohne Rechteausweitung, mit `RuntimeDefault`-seccomp
und ohne ServiceAccount-Token. Postgres und rustfs laufen ohne root und ohne Capabilities, aber
mit beschreibbarer Wurzel, die ihre Entrypoints brauchen.

## Speicher

Jedes Python-Image setzt `MALLOC_ARENA_MAX=2`. glibc gibt einem Thread, der allokiert, während
ein anderer es tut, eine eigene Arena, bis zu acht je Kern, den die Maschine zeigt, und eine
Arena behält, was sie einmal gehalten hat. Ein Container sieht jeden Kern seines Knotens, und
ein Plugin öffnet für jeden Slice einen frischen Thread-Pool; auf einem Knoten mit vielen Kernen
verteilten sich die Seitenpuffer des PDF-Plugins so über Hunderte Arenen: sein Speicher stieg um
etwa ein Gigabyte pro Minute, bis der Pod wegen Speichermangel beendet wurde. Lokal
nachgestellt fand eine volle Garbage Collection nichts freizugeben; daran unterscheidet sich das von
einem Referenzzyklus (dem Fall des Office-Plugins, `ooxml.lets_go`). Lokal gemessen mit sechzehn
Slices zu 24 Threads, die Seiten rendern: 14 GiB nach fünf Runden und weiter steigend mit der
Voreinstellung, 0,8 GiB und flach mit zwei Arenen, etwa 6 % langsamer. Die Variable wird beim
Start des Prozesses gelesen und steht deshalb im Image, nicht im Code; ein Release kann sie in
der `env` eines Plugins überschreiben. Wächter `test_every_python_image_caps_its_arenas.py`.

Berichte bis 2 GB werden von der Platte gelesen, nicht aus dem Speicher. Das PDF-Plugin holt eine
Datei auf die Platte (`Step.fetch_path`, `MPA_PLUGIN_SPOOL_DIR`, `MPA_PLUGIN_SPOOL_MB`) und öffnet
sie dort, schreibt die durchsuchbare Kopie daneben und streamt sie zum Kern, der den Upload auf die
Platte zwischenlegt, bevor er in den Speicher geht. Ein Gang über die Seiten öffnet die Datei unterwegs neu, denn PDFium
behält die Bilder jeder geladenen Seite, bis das Dokument geschlossen wird (1,9 GB bei einem Gang
über einen 2-GB-Scan, seither 126 MiB). Im Speicher bleibt die durchsuchbare Kopie, solange pypdf
sie zusammensetzt, etwa die Größe des Originals, je Pod begrenzt durch `MPA_PDF_OVERLAY_MB` (4096).
Planen Sie die Platte dafür ein: Im Chart ist
`/tmp` ein `emptyDir` auf der Platte ohne Größengrenze, und der Spool eines Pods behält bis zu
8 GiB, die kein Schritt hält, dazu, was seine Slices halten; ein Knoten, dem der flüchtige
Speicher ausgeht, verdrängt den Pod. In Compose ist `/tmp` Speicher, deshalb schreiben das Backend
(`TMPDIR`) und das PDF-Plugin (`MPA_PLUGIN_SPOOL_DIR`) in Volumes unter `/scratch`. Ein
Prozess, der wegen seines Speichers beendet wurde, hinterlässt seinen Spool; der nächste räumt ihn
weg.

## Verzeichnis-Agenten

Verzeichnis-Agenten ([Verzeichnis-Agent](./dir-agent)) **rufen an**; der Kern verbindet sich nie
zu ihnen. Das Gateway hat für sie einen zweiten Port (`syncAgents.port`, Service
`<release>-mpa-corpus-agents`), der nichts außer `/api/connect/` ausliefert; der UI-Port lehnt
`/api/connect/` ab. So lässt `syncAgents.from` genau die Rechner der Agenten (oder den Proxy davor)
herein, ohne ihnen die Oberfläche zu öffnen, und umgekehrt. Mit
`externalTrafficPolicy: Local` am Service sieht die Regel die echten Absenderadressen.

`syncAgents.agents` nennt die Plugin-Ids, deren Instanzen die Agenten sind (`dir` für den
mitgelieferten Agenten). Jede bekommt ein erzeugtes Secret unter `agent-<id>`, das in
`MPA_PLUGIN_SECRETS` eingetragen wird; der Agent liest es als `MPA_PLUGIN_SECRET`. Die
Agenten-Prozesse selbst gehören nicht zur Release — sie laufen dort, wo die Dateien liegen.

## Prüfen ohne Cluster

```bash
helm lint deploy/helm/mpa-corpus
helm template mpa deploy/helm/mpa-corpus | kubeconform -strict -summary
uv run pytest python/app/tests/test_the_release_is_shielded.py
```

## Docker Compose (eine Maschine)

`deploy/compose/compose.yaml` betreibt dieselben Images auf einer Maschine ohne Kubernetes:
Postgres (`deploy/Dockerfile.postgres`, das Image, das das Chart betreibt), Backend, die Plugins für PDF, Bild, Office und Klartext,
den LibreOffice-Helper und das Gateway. Dateien liegen auf einem Volume
(`MPA_BLOB_BACKEND=local`) statt in einem Objektspeicher. Es gibt weder Orchestrator noch Ollama:
Jedes Modell läuft in einer eigenen Engine (siehe [Ohne Orchestrator](#ohne-orchestrator)),
außerhalb des Compose-Projekts, unter der Adresse, die `.env` nennt. Ein Chat-Modell macht alles,
was spricht oder sieht (den Agenten und seine Helfer, Bildbeschreibung, Extraktion), daneben ein
Einbettungsmodell; ein Reranker und PaddleOCR-VL sind optional.

```bash
cd deploy/compose
cp .env.example .env            # Geheimnisse (openssl rand -hex 32), Modelle, Adressen
docker compose build            # auf der Zielarchitektur (arm64 für eine arm64-Maschine)
docker compose up -d
```

Statt zu bauen, lassen sich die Images eines Releases ziehen (`MPA_REGISTRY=ghcr.io/<owner>/<repo>/`,
`MPA_TAG=v1.2.3` in `.env`, dann `docker compose pull`); sie werden für amd64 und arm64
veröffentlicht. Ohne Netz auf der Zielmaschine baut oder zieht man, wo es eines gibt, und trägt die
Images hinüber:
`docker save $(docker compose config --images) | gzip > mpa-images.tar.gz`, dann
`docker load < mpa-images.tar.gz` und `docker compose up -d --no-build`. Das Postgres-Image kommt
auf demselben Weg mit. Zur Laufzeit wird nichts von außen geholt: kein Modell, kein Tokenizer,
keine Schrift, kein Skript.

**Die Pipeline nach dem ersten Start.** Eine frische Instanz sät ihre Standard-Pipeline mit den
vorgegebenen Modellnamen und übernimmt ihren ersten Lauf. Sie wird einmal auf die Modelle
umgebaut, die die Maschine anbietet, sobald das Backend läuft und bevor die ersten Dateien kommen:

```bash
docker compose exec backend sh -c 'python tools/rebuild_standard_pipeline.py --save --revise \
  --embed "$MPA_EMBED_MODEL" --describe-model "$MPA_OLLAMA_CHAT_MODEL" \
  --meta-model "$MPA_OLLAMA_CHAT_MODEL" --deep-model "$MPA_OLLAMA_CHAT_MODEL" \
  --reranker "$MPA_RERANKER_MODEL" --ocr-model ""'
```

`--ocr-model ""` überlässt die Scans Tesseract. Wird PaddleOCR-VL angeboten, steht sein Name dort,
dazu `--ocr-engine tesseract_regions`, außer ein PaddleOCR-VL-Layoutparser läuft
(`MPA_PADDLE_PARSER_URL`); `tesseract_regions` nimmt die Regionen von Tesseract und braucht nichts
außer dem Modell. Ein Schritt, der noch ein Modell nennt, das niemand anbietet, ist an seiner Karte
rot.

**Breiten.** Die Schrittbreiten des Charts folgen Engines mit 48 bis 128 gleichzeitigen Sequenzen.
Die Compose-Datei beginnt mit einem Bruchteil davon (`MPA_STEP_PARALLELISM`,
`MPA_SCHEDULER_WORKERS`); erhöht werden sie, wenn die Engines gemessen sind, in einer
`compose.override.yaml` neben der Datei.

**Abschirmung.** `core` und `convert` sind interne Netze: Postgres und die Plugins haben keinen
Weg aus der Maschine, der LibreOffice-Helper erreicht nur das Office-Plugin, nur das Gateway
veröffentlicht einen Port, und nur das Backend hängt an `models`, dem Netz zu den Engines.
Container laufen mit schreibgeschützter Wurzel, ohne Capabilities und mit `no-new-privileges`.
Davor gehört ein TLS-Proxy, dazu `MPA_AUTH_COOKIE_SECURE=1`; das Diktat braucht HTTPS im Browser.

**Gemeinsamer Speicher.** Postgres bekommt `shm_size` 1 GB (`MPA_PG_SHM_SIZE`), aus demselben
Grund wie im Chart (siehe unten).

## Wechsel von ParadeDB

Bis 2026-12-16 war die Datenbank das Image von ParadeDB (Postgres 18 mit `pg_search`, AGPL-3.0);
jetzt ist es `deploy/Dockerfile.postgres`, das offizielle Postgres-18-Image mit `pg_textsearch` von
Tiger Data (PostgreSQL-Lizenz). Beide sind Postgres 18 auf Debian trixie mit demselben
Datenverzeichnis, demselben Benutzer und denselben Kollationen; das Volume bleibt, nichts wird
gesichert und zurückgespielt. Weg müssen die Extensions, die das neue Image nicht laden kann: Ein
Index, dessen Zugriffsmethode sich nicht laden lässt, macht seine Tabelle unlesbar, und
`item_text` trägt den BM25-Index von ParadeDB.

1. **Vor dem Wechsel, im ParadeDB-Pod**, als Datenbankbenutzer (`postgres.user`, ein
   Superuser):

   ```bash
   kubectl -n mpa-corpus exec deploy/<release>-mpa-corpus-postgres -- psql -U mpa -d mpa -c '\dx'
   for db in mpa template1; do
     kubectl -n mpa-corpus exec deploy/<release>-mpa-corpus-postgres -- psql -U mpa -d "$db" \
       -c 'DROP EXTENSION IF EXISTS pg_search, postgis_tiger_geocoder, postgis_topology, postgis, pg_ivm, vector CASCADE'
   done
   kubectl -n mpa-corpus exec deploy/<release>-mpa-corpus-postgres -- psql -U mpa -d postgres \
     -c 'DROP EXTENSION IF EXISTS pg_cron' -c 'DROP DATABASE IF EXISTS paradedb'
   ```

   Das Startskript von ParadeDB hat all diese in jede Datenbank gelegt; das Werkzeug nutzt keine
   davon (seine Vektoren liegen als Bytes). `CASCADE` nimmt ihre eigenen Schemata (`tiger`,
   `topology`) mit. `fuzzystrmatch` und `pg_stat_statements` sind contrib und dürfen bleiben.
2. **Bauen und ausrollen.** Ein Release baut `mpa-postgres` mit den anderen Images; es wird
   zusammen mit dem Backend ausgerollt (der veröffentlichte Chart legt beide fest). Der Pod
   entsteht neu auf demselben Volume und startet mit
   `shared_preload_libraries=pg_textsearch,pg_stat_statements` auf der Kommandozeile; das gewinnt
   gegen das `pg_search,pg_cron,pg_stat_statements`, das ParadeDB in die `postgresql.conf` des
   Datenverzeichnisses geschrieben hat. `pg_stat_statements` wird vorgeladen, damit „welche
   Anweisung kostet was“ eine Antwort hat (`SELECT … FROM pg_stat_statements`, sobald
   `CREATE EXTENSION pg_stat_statements` in der Datenbank gelaufen ist; das Tool selbst braucht
   und legt es nicht an).
3. **Erster Start des Backends.** Es legt `pg_textsearch`, `pg_trgm` und `unaccent` an, die
   Konfiguration `mpa_search`, den BM25-Index und das Vokabular `item_terms` aus `item_text`
   (etwa 3 s je zehntausend Seiten; das Log sagt „Building the BM25 index“ und „Search vocabulary
   filled with … words“; 1,25 Millionen Zeilen brauchten etwa elf Minuten, die `startupProbe`
   des Backends lässt eine Stunde). Wurde Schritt 1 ausgelassen, entfernt es `pg_search` selbst — ohne
   seine Bibliothek, indem es die alte Zugriffsmethode auf einen in Postgres eingebauten Handler
   zeigen lässt, wofür es den Superuser braucht, der der Benutzer des Images ist — und nennt jede
   andere Extension, die es nicht laden kann, in einer Warnung.
4. **Prüfen.** `\dx` listet `pg_textsearch`, `pg_trgm`, `unaccent` und `plpgsql` (und was
   Schritt 1 gelassen hat); im Log des Backends steht kein „full-text search inactive“; eine Suche
   in der Oberfläche findet und markiert.

Zurück zu ParadeDB, falls nötig: zuerst `DROP EXTENSION pg_textsearch CASCADE` auf dem neuen
Image, aus demselben Grund in die andere Richtung, dann das vorige Chart und Backend.

Mit Docker Compose laufen dieselben Schritte über `docker compose exec postgres psql -U mpa -d …`,
und `docker compose build postgres` baut das Image.

## Hinweise für den Betrieb

- **Ein Scheduler.** `backend.replicas: 1` beibehalten. Ein zweiter planender Prozess gäbe dieselbe
  Arbeit einem zweiten Modell.
- **Kapazität eines Plugins.** `plugins.<id>.replicas` (Vorgabe 1) betreibt mehrere Pods hinter
  dem Service eines Plugins; ein Plugin behält nichts zwischen zwei Anfragen, also vervielfachen
  Replikas seine Kapazität. `MPA_SCHEDULER_CPU_SLOTS` (Slices je Plugin zugleich) passend
  erweitern, sonst stehen die zusätzlichen Pods still. Eine Slice ist eine Anfrage an einen Pod,
  also erreicht ein Step mehr als einen Pod nur mit `MPA_SCHEDULER_STEP_SLICES` über 1 (Slices
  eines Plugin-Steps zugleich, jede auf eigenen Dateien). Wie viel ein Pod des PDF-Plugins
  zugleich tut, wird im Pod eingestellt (seine OCR-Plätze, `MPA_PDF_OCR_SEATS`, und seine
  Render-Plätze, `MPA_PDF_RENDER_SEATS`). Replikas begrenzen den Speicher eines Pods nicht: Der
  Service schickt jede Slice zufällig an einen Pod, bei acht Slices über acht Pods hält einer
  regelmäßig drei oder vier. Die Render-Plätze begrenzen ihn: Eine gerenderte Seite ist etwa
  0,3 GiB groß, und ein Pod hält höchstens so viele. Beim Office-Plugin tut das sein
  Parse-Budget (`MPA_OFFICE_PARSE_MB`, Vorgabe 512): Ein Parse hält etwa das 3,5-Fache seiner
  Datei als Objekte, und ein Pod parst höchstens so viele Quellbytes zugleich. Helper haben
  denselben Schlüssel (`helpers.<name>.replicas`).
- **Verbindungen zu Postgres.** Jede laufende Slice hält eine eigene Verbindung. Das Chart startet
  Postgres mit `max_connections` aus `postgres.maxConnections` (Vorgabe 200; leer = die 100 von
  Postgres selbst); mit `MPA_SCHEDULER_WORKERS` anheben.
- **Gemeinsamer Speicher von Postgres.** Eine parallele Abfrage gibt jedem Worker ein Segment von
  bis zu 16 MB in `/dev/shm`; die Vorgabe der Laufzeit von 64 MB scheitert unter Last („could not
  resize shared memory segment“). Das Chart hängt ein speichergestütztes `emptyDir` der Größe
  `postgres.shmSize` ein (Vorgabe 1Gi; leer = keines). Was darin liegt, zählt gegen das
  Speicherlimit des Containers.
- **Schema.** Wird bei jedem Start gelegt; es gibt keinen Migrationsschritt.
- **Gesundheit.** `/api/health` ist ohne Sitzung offen und das, was Sonden und Skripte fragen. Das
  PDF-Plugin hat absichtlich keine Liveness-Sonde: ein OCR-Aufruf hält den Interpreter, und eine
  Liveness-Sonde würde den Pod mitten in einer Slice beenden.
- **Was das Werkzeug liest** (welche Datenbank, welcher Bucket), entscheidet allein die Umgebung
  der Release; die Oberfläche zeigt und ändert es nicht.
