# Konfiguration

Das Backend wird über Umgebungsvariablen mit dem Präfix `MPA_` eingestellt. Diese Seite listet,
was der Kern-Prozess liest, nach Bereichen geordnet, mit der Vorgabe aus dem Code. Plugins und
Helper lesen einige eigene Variablen; sie stehen am Ende.

Woher die Variablen kommen:

- **Entwicklung:** `uv run dev` / `uv run serve` lesen eine `.env` im Repo-Stamm
  (`.env.example` erklärt sie). Was in der Shell schon gesetzt ist, gewinnt. Ohne `.env` gelten
  die Vorgaben des Codes.
- **Bereitstellung:** Das Helm-Chart setzt die Variablen, die es selbst verdrahtet (Datenbank,
  Speicher, Plugins, Anmeldung, Modell-Proxy), aus strukturierten Values und Secrets; jede andere
  `MPA_*`-Einstellung steht unter `backend.config` in der Values-Datei. Siehe
  [Bereitstellung](./deployment).
- **Die Engine liest nichts.** Das Pipeline-Paket `mpa_corpus` liest keine Umgebungsvariable; der
  Kern liest seine `MPA_*`-Werte einmal in `backend/services/corpus/__init__.py` und reicht eine
  `EngineConfig` weiter.

Schalter nehmen `1`/`0` (die meisten auch `true`/`false`). „Leer“ heißt: nicht gesetzt oder leer.

## Prozess

| Variable | Vorgabe | Bedeutung |
|---|---|---|
| `MPA_BIND_HOST` | `127.0.0.1` | Adresse, an die `uv run serve` bindet. |
| `MPA_PORT` | `8040` | Port des Backends. |
| `MPA_RELOAD` | `1` | Watch-Modus von `uv run serve`; in einer Bereitstellung `0`. |
| `MPA_API_THREADS` | `128` | Fäden für die synchronen Routen der API (Starlettes Vorgabe ist 40). Jeder kann, solange er läuft, eine Datenbankverbindung halten; `postgres.maxConnections` trägt sie also neben den Slices des Schedulers. |
| `MPA_CONTENT_TRANSFERS` | `256` | Stückweise Lesevorgänge von `/api/content`, die zugleich auf ihren Speicher warten dürfen, in einem eigenen Pool: Der Abruf eines Plugins steht nicht hinter den Routen der API an und sie nicht hinter ihm. Sie halten keine Datenbankverbindung. |
| `MPA_SHUTDOWN_TIMEOUT` | `10` | Sekunden, die ein Herunterfahren auf offene Verbindungen wartet (ein Agenten-Stream oder ein Verzeichnis-Agent hielte es sonst ewig auf). |
| `MPA_BASE_PATH` | leer | Pfad, unter dem die App ausgeliefert wird (`/mpa-corpus`). Build-Argument des Gateway-Images und Pfad des Sitzungs-Cookies. |
| `MPA_PUBLIC_URL` | leer | Öffentliche Adresse der Instanz, für Links in Mails. |
| `MPA_ANALYSIS_WORKER` | `1` | Scheduler und Analyse in diesem Prozess. Genau ein Prozess einer Bereitstellung darf planen. |
| `MPA_RECONCILE` | `1` | Regelmäßig bei den Speicher-Anbietern fragen, ob sich die Bytes hinter dem Bestand bewegt haben, und Änderungen übernehmen. Nur ein Prozess. |
| `MPA_RECONCILE_BATCH` | `25` | Dateien je Durchgang des Abgleichs. |
| `MPA_RECONCILE_INTERVAL` | `300` | Sekunden zwischen den Durchgängen. |
| `MPA_EVAL_WORKER` | `1` | Worker des Vergleichslabors (beantwortet und bewertet Fragenkataloge). |
| `MPA_IMPORT_TOKEN` | leer | Token der Import-Tür (`/api/import/*`, Header `X-Import-Token`) für Massenimporte ohne Oberfläche; ein angemeldeter Admin braucht keins. |
| `MPA_UPLOAD_MAX_MB` | `200` | Größte Datei, die als Chat-Upload angenommen wird. |
| `MPA_QUERY_TIMEOUT_S` | `10` | Statement-Timeout einer Suchabfrage; eine ausufernde Abfrage wird eine Meldung, keine hängende Seite. |
| `MPA_PFAD_PREFIX` | leer | Präfix vor dem relativen Pfad einer Datei (etwa das Netzlaufwerk, auf dem die Originale liegen). |
| `MPA_TRACE_CHARS` | `2000` | Obergrenze je Zeichenkette in MLflow-Spans. Das Tracing selbst ist nur an, wenn `MLFLOW_TRACKING_URI` gesetzt ist. |
| `MPA_LOG_LEVEL` | `INFO` | Stufe des Server-Logs für das Backend und die darin laufende Pipeline-Engine (`DEBUG`, `INFO`, `WARNING`, …). Zu den Zeilen der Engine gehören die Fortschrittsnotizen einer Plugin-Slice. |

## Datenbank und Speicher

| Variable | Vorgabe | Bedeutung |
|---|---|---|
| `MPA_DB_BACKEND` | `sqlite` | `sqlite` oder `postgres` (mit `pg_textsearch` für BM25, `deploy/Dockerfile.postgres`). |
| `MPA_SQLITE_PATH` | `data/mpa.db` | SQLite-Datei des Index. |
| `MPA_PG_DSN` | leer | Verbindungszeichenkette für Postgres. |
| `MPA_BLOB_BACKEND` | `local` | `local` oder `s3` für die Originaldateien. |
| `MPA_BLOB_DIR` | ein Verzeichnis im Checkout | Wurzel des lokalen Blob-Speichers. |
| `MPA_S3_ENDPOINT` | leer | S3-kompatibler Endpoint. |
| `MPA_S3_BUCKET` | `mpa-corpus` | Bucket. |
| `MPA_S3_REGION` | `us-east-1` | Region. |
| `MPA_S3_ACCESS_KEY`, `MPA_S3_SECRET_KEY` | leer | Zugangsdaten. |
| `MPA_AGENT_CHECKPOINT_DB` | `data/agent_checkpoints.db` | SQLite-Datei der Agenten-Checkpoints (nur mit `MPA_DB_BACKEND=sqlite`; Postgres hat einen eigenen Saver). |
| `MPA_USAGE_RETENTION_DAYS` | `400` | Tage, die die Nutzungsaufzeichnung ihre Stundenzeilen, Slice-Intervalle und Speicher-Schnappschüsse behält ([Nutzung je Gruppe](./usage)). |

Das Schema wird bei jedem Start gelegt (`ensure_schema()`, `CREATE … IF NOT EXISTS`); es gibt
keine Migrationskette und keinen Schalter, der das überspringt.

## Modelle

Jeder Modellaufruf geht über einen Modell-Proxy. Natives Ollama liegt unter `/proxy/ollama`,
OpenAI-kompatible Dienste (vLLM) unter `/proxy/<slug>/v1`. Die Wurzel des Proxys wird aus
`MPA_OLLAMA_BASE` abgeleitet.

| Variable | Vorgabe | Bedeutung |
|---|---|---|
| `MPA_OLLAMA_BASE` | `http://localhost:8080/proxy/ollama` | Ollama-Route des Modell-Proxys; ihre Wurzel ist der Proxy für jeden anderen Dienst. |
| `MPA_OLLAMA_BASES` | `MPA_OLLAMA_BASE` | Mehrere Ollama-Endpoints (kommagetrennt), über die ein Batch verteilt wird. |
| `MPA_OPENAI_COMPAT_MODELS` | leer | `modellname=dienst-slug,…`: welche Modellnamen auf welchem OpenAI-kompatiblen Dienst laufen. Ein nicht genannter Name geht an Ollama. |
| `MPA_OPENAI_COMPAT_NUM_CTX` | leer | `modellname=token,…`: das Fenster jedes kompatiblen Dienstes, damit die Kompaktierung gegen das echte Fenster misst. |
| `MPA_GPU_CONTROL_TOKEN` | leer | Bearer-Token zum Wecken eines schlafenden Modelldienstes (`POST /services/{slug}/start`). Ohne Token arbeiten bereite Dienste trotzdem. |
| `MPA_OLLAMA_CHAT_MODEL` | `qwen3.8-unsloth:27b-q8_0` | Vorgabe-Chatmodell. |
| `MPA_OLLAMA_NUM_CTX` | `16384` | Kontextfenster für Ollama-Modelle. |
| `MPA_OLLAMA_KEEP_ALIVE` | `30m` | Wie lange Ollama ein Modell geladen hält. |
| `MPA_EMBED_MODEL` | `qwen3-embedding:4b` | Einbettungsmodell eines Knotens ohne eigenes. |
| `MPA_EMBED_NUM_CTX` | `8192` | Eingabekontext je Einbettungsanfrage. |
| `MPA_RERANKER_MODEL` | `qwen3-reranker-8b` | Text-Reranker einer Pipeline, die keinen nennt, und der Belegmarkierung; nur genommen, wo `MPA_OPENAI_COMPAT_MODELS` ihn bedient; leer = keiner. |
| `MPA_RERANK_WEAK_SCORE` | `0.15` | Unter diesem besten Reranker-Wert sagt eine Suche dem Agenten, dass kein Treffer klar antwortet. |
| `MPA_META_MODEL` | `qwen3.8-unsloth:27b-q8_0` | Anfängliches Modell für Merkmalsextraktion in der ersten Konfiguration. |
| `MPA_META_NUM_CTX` | `16384` | Kontext der Merkmalsextraktion. |
| `MPA_VLM_MODEL` | `qwen3.6:35b-a3b` | Anfängliches Sehmodell in der ersten Konfiguration. |
| `MPA_LLM_TIMEOUT` | `300` | Sekunden je Modellanfrage. |
| `MPA_LLM_KALTSTART_BUDGET` | `480` | Sekunden, die ein Kaltstart eines Modelldienstes dauern darf. |
| `MPA_LLM_AWAKE_TTL` | `60` | Sekunden, die ein Dienst nach erfolgreicher Prüfung als wach gilt. |
| `MPA_LLM_LOOP_RETRIES` | `2` | Wiederholungen mit anderem Seed, wenn ein Modellaufruf sich wiederholt. |
| `MPA_TOKENIZE_TIMEOUT_S` | `2` | Frist einer Token-Zählung bei der Engine. |
| `MPA_BATCH_LANES` | leer | Spuren je Prozess für Anfrageklassen ab Priorität 5 (Evaluation, Batch). |
| `MPA_BATCH_NIGHT_HOURS` | `20-6` | Stunden, in denen die Batch-Spuren ihre Nachtgrenzen benutzen. |
| `MPA_WHISPER_BASE` | leer | Spracherkennungsdienst fürs Diktat; leer schaltet das Diktat ab. |
| `MPA_WHISPER_API` | `whisper.cpp` | Protokoll: `whisper.cpp` (`POST {base}/inference`) oder `openai` (`POST {base}/audio/transcriptions`). |
| `MPA_WHISPER_MODEL` | `whisper-large-v3-turbo` | Modellname für das `openai`-Protokoll. |
| `MPA_WHISPER_API_KEY` | leer | Bearer-Token für das `openai`-Protokoll, wo der Dienst eines verlangt. |
| `MPA_WHISPER_LANG` | `de` | Gesprochene Sprache; `auto` überlässt sie dem Modell. |
| `MPA_WHISPER_TIMEOUT` | `120` | Sekunden je Transkription. |

Das Diktat ist das Mikrofon in jedem Textfeld: in den Composern, in den Suchen und im
Rückmeldungsdialog. Ein WhisperX-Server mit OpenAI-kompatiblem Endpoint wird als
`MPA_WHISPER_API=openai` eingetragen, `MPA_WHISPER_BASE` bis einschließlich `/v1` (das Backend hängt
`/audio/transcriptions` an) und `MPA_WHISPER_MODEL`, wie der Server sein Modell nennt; im Chart ist
das `backend.speech`.

Modellnamen in den Vorgaben sind Beispiele für einstellbare Komponenten; eine Bereitstellung
bildet ihre eigenen Namen in `MPA_OPENAI_COMPAT_MODELS` ab. Namen auf `-cloud` / `:cloud` werden
immer abgelehnt.

## Scheduler und Parallelität

| Variable | Vorgabe | Bedeutung |
|---|---|---|
| `MPA_SCHEDULER_WORKERS` | `1` | Slices nebeneinander. Ein guter Wert ist einer je Modelldienst plus die CPU-Slots für den Kern und für jedes Plugin. |
| `MPA_SCHEDULER_CPU_SLOTS` | `1` | Slots für Schritte ohne Modell, für den Kern und noch einmal für jedes Plugin (jedes Plugin ist eine eigene Ressource). |
| `MPA_SCHEDULER_STEP_SLICES` | `1` | Slices eines Steps zugleich, für eine Art, die Item für Item arbeitet (jede Plugin-Art); jede hält ihre eigenen Dateien. `1` = ein Schreiber je Step. Je Step, also je Run: Zwei Pipelines, die sich den Fingerabdruck eines Nodes teilen, haben jede so viele; die Leases auf Dateien bleiben geteilt. |
| `MPA_BACKLOG_SWEEP_THREADS` | `2` | Fäden, auf denen der Rückstand kehrt (nach einem Neustart, bei einer neuen Anweisung, bei der täglichen Prüfung), je einer pro Step, jeder mit einer Datenbankverbindung. Mehr bringen Durchsatz über die Steps, kein schnelleres Stück. |
| `MPA_SCHEDULER_MODELS` | leer | Wenn gesetzt, werden nur Schritte auf diesen Modellen geplant; die anderen warten wie pausiert. |
| `MPA_SCHEDULER_RESOURCE_GROUPS` | `{}` | JSON `{"modell": "gruppe"}`: Modelle, die sich eine GPU-Ressource teilen. |
| `MPA_SCHEDULER_SERVICE_SLICES` | `{}` | JSON `{"dienst oder gruppe": n}`: Slices, die ein Modelldienst zugleich nimmt; jeder nicht genannte nimmt eine. Für einen Pooling-Dienst (Embeddings), dessen Engine die Aufrufe mehrerer Slices bündelt. |
| `MPA_SCHEDULER_FAIRNESS_SECONDS` | `0` | Modellschritte, die so lange nicht bedient wurden, kommen an der nächsten Slice-Grenze dran; `0` = aus. |
| `MPA_STEP_PARALLELISM` | `{}` | JSON `{"art": fäden}` je Schrittart innerhalb einer Slice; `"*"` für jede nicht genannte Art. |
| `MPA_STEP_BATCH_SIZES` | `{}` | JSON `{"art": items}`: Items je Slice für eine Schrittart. |
| `MPA_STEP_PRIORITIES` | `{}` | JSON `{"art": faktor}`: Gewicht einer Schrittart bei der Auswahl der Kandidaten. |
| `MPA_PRIORITY_FILE_IDS` | leer | Kommagetrennte Datei-Ids, deren offene Arbeit zuerst drankommt. |
| `MPA_BULK_COUNT_KINDS` | leer | Schrittarten, deren Gesamtzählung die schnelle Schätzung der Datenbank benutzt. |
| `MPA_EMBED_BATCH_SIZE` | `16` | Texte je Einbettungsanfrage. |
| `MPA_EMBED_PREFETCH` | `1` | Einbettungs-Batches, die im Voraus vorbereitet werden. |

Die Breite eines Modellschritts sollte der Kapazität seiner Engine folgen (etwa der Zahl
gleichzeitiger Sequenzen, die ein vLLM-Dienst annimmt), nicht der Vorsicht. Die eigene Arbeit
eines Plugins ist etwas anderes: Sie ist Python hinter einem GIL (und PDFium hinter einer Sperre),
ein Plugin-Pod rechnet also mit etwa einem Kern, wie breit seine Slices auch sind. Sein Durchsatz
ist Pods × Slices (`replicas`, `MPA_SCHEDULER_CPU_SLOTS`, `MPA_SCHEDULER_STEP_SLICES`); seine
Breite bringt nur, was den GIL verlässt — einen Modellaufruf, einen Tesseract-Prozess, eine
Übertragung — und kostet Speicher je Faden. Die `values.yaml` des Charts enthält ein
durchgerechnetes Beispiel.

## Plugins und Verzeichnis-Agenten

| Variable | Vorgabe | Bedeutung |
|---|---|---|
| `MPA_PLUGINS` | leer | Das Plugin-Inventar: `id=http://dienst:port,…`. Zur Laufzeit wird nichts registriert. |
| `MPA_PLUGIN_SECRETS` | leer | `id=secret,…`: das geteilte Secret je Plugin (und je Id eines Verzeichnis-Agenten). |
| `MPA_PLUGIN_MANIFEST_TIMEOUT` | `5` | Sekunden, die ein Start auf das Manifest eines Plugins wartet. |
| `MPA_PLUGIN_TIMEOUT` | `300` | Sekunden, die ein Plugin während eines Aufrufs **schweigen** darf. Jede Fortschrittszeile setzt sie zurück; sie ist kein Budget für die Arbeit. |
| `MPA_PLUGIN_STALL` | `3600` | Sekunden, die eine Slice ohne **Fortgang** bleiben darf: kein Item erledigt, kein Zähler weiter. Eine Meldung, dass das Plugin wartet oder rechnet, hält den Socket offen, bringt die Slice aber nicht voran. Danach wird die Slice abgebrochen und den Items angelastet, die gerade rechneten (`0` = aus). |
| `MPA_PLUGIN_DRAW_TIMEOUT` | `60` | Dasselbe für ein Bild, das der Browser angefragt hat. |
| `MPA_PLUGIN_UI_NOCACHE` | leer | Browser-Module der Plugins ohne Cache ausliefern (nur Entwicklung; `uv run dev` setzt es). |
| `MPA_CONNECT_ALLOW_UNSECURED` | `0` | Einen Verzeichnis-Agenten ohne konfiguriertes Secret annehmen (nur Tests). |
| `MPA_CONNECT_TIMEOUT` | `60` | Sekunden, die auf die Antwort eines Verzeichnis-Agenten gewartet wird. |
| `MPA_CONNECT_READ_TIMEOUT` | `600` | Sekunden, die eine Byte-Übertragung von einem Agenten insgesamt dauern darf. |
| `MPA_CONNECT_STREAM_WINDOW` | `8` | Frames (je 1 MB), die ein Agent dem Leser einer Übertragung vorausschicken darf; der Kern gewährt mehr, sobald der Leser sie abnimmt, also hält ein langsamer Leser nur seine eigene Datei auf. |
| `MPA_CONNECT_EVENT_BACKLOG` | `256` | Meldungen eines Agenten (Frames einer Bestandsliste, Änderungen), die warten dürfen, bevor der Socket aufhört zu lesen. |
| `MPA_CONNECT_KEEPALIVE` | `20` | Sekunden, die ein Agent nichts sagen darf, während der Kern liest, bevor er gefragt wird; noch einmal so lange ohne Antwort schließt den Socket. Solange der Kern den Socket anhält (voller Rückstau an Meldungen), zählt Schweigen nicht; uvicorn schickt keine eigenen Pings (`UVICORN_WS_PING_INTERVAL=0`). |

## Anmeldung und Konten

| Variable | Vorgabe | Bedeutung |
|---|---|---|
| `MPA_AUTH_LOCAL` | `1` | Anmeldung mit lokalen Konten. |
| `MPA_AUTH_NONE` | `0` | Keine Anmeldung: jede Anfrage ist das eine Konto, das `MPA_AUTH_ADMIN_USER` nennt. Nur für eine luftdicht getrennte Einzelbox, deren eigene Anmeldung am Betriebssystem das Tor ist — siehe [Zugang und Anmeldung](access-and-auth.md). |
| `MPA_AUTH_DIRECTORY` | `0` | Anmeldung mit Verzeichniskonten. |
| `MPA_AUTH_PEPPER` | leer | Serverseitiger Pepper in jedem Passwort-Hash. Als Secret setzen; eine Änderung macht alle Passwörter ungültig. |
| `MPA_AUTH_PBKDF2_ROUNDS` | `600000` | PBKDF2-Iterationen. |
| `MPA_AUTH_SESSION_DAYS` | `30` | Lebensdauer einer Sitzung. |
| `MPA_AUTH_COOKIE_NAME` | `mpa_session` | Name des Sitzungs-Cookies. |
| `MPA_AUTH_COOKIE_SECURE` | `0` | `Secure`-Flag; hinter TLS `1`. |
| `MPA_AUTH_ALLOW_REGISTRATION` | `0` | Selbstregistrierung. Das erste Konto einer leeren Instanz darf sich immer registrieren. |
| `MPA_AUTH_ADMIN_USER` | `admin` | Admin, der beim Start angelegt wird, wenn `MPA_AUTH_ADMIN_PASSWORD` gesetzt ist und es das Konto nicht gibt. |
| `MPA_AUTH_ADMIN_PASSWORD` | leer | Sein Passwort. |
| `MPA_AUTH_ALLOW_WEAK_ADMIN` | `0` | Erlaubt diesem Admin ein Passwort unter acht Zeichen (lokale Entwicklung). |

### Verzeichnis (LDAP / Active Directory)

| Variable | Vorgabe | Bedeutung |
|---|---|---|
| `MPA_DIRECTORY_URLS` | leer | Server, der Reihe nach versucht: `ldaps://dc1.example.org:636,…`. |
| `MPA_DIRECTORY_START_TLS` | `0` | Eine `ldap://`-Verbindung vor dem Bind mit StartTLS absichern. |
| `MPA_DIRECTORY_ALLOW_PLAIN` | `0` | Klartext-`ldap://` ohne StartTLS erlauben (nur Testverzeichnisse). |
| `MPA_DIRECTORY_CA_FILE` | leer | PEM-Datei der CA, die die Serverzertifikate ausstellt; leer = System-CAs. |
| `MPA_DIRECTORY_TLS_VERIFY` | `1` | Serverzertifikat prüfen. |
| `MPA_DIRECTORY_BIND` | leer | Wie ein eingetippter Name zur Bind-Identität wird: `{login}@example.org`, `EXAMPLE\{login}` oder eine DN-Vorlage. |
| `MPA_DIRECTORY_BASE_DN` | leer | Wo der Eintrag einer Person gesucht wird. |
| `MPA_DIRECTORY_GROUP_BASE_DN` | leer (= Base-DN) | Wo Verzeichnisgruppen gesucht werden; eine OU hält technische Gruppen heraus. |
| `MPA_DIRECTORY_USER_FILTER` | AD-Benutzerfilter | Filter für den Eintrag der Person. |
| `MPA_DIRECTORY_GROUP_FILTER` | AD-Filter mit Verschachtelung | Filter für die Gruppen, in denen eine Person ist. |
| `MPA_DIRECTORY_LOGIN_ATTR` | `sAMAccountName` | Attribut mit dem Login. |
| `MPA_DIRECTORY_NAME_ATTR` | `displayName` | Attribut mit dem Anzeigenamen. |
| `MPA_DIRECTORY_ID_ATTR` | `objectGUID` | Stabile Id einer Person. |
| `MPA_DIRECTORY_GROUP_ID_ATTR` | `objectGUID` | Stabile Id einer Gruppe. |
| `MPA_DIRECTORY_GROUP_NAME_ATTR` | `cn` | Name einer Gruppe. |
| `MPA_DIRECTORY_MAX_GROUPS` | `1000` | Höchstens so viele Gruppen je Anmeldung. |
| `MPA_DIRECTORY_TIMEOUT_S` | `10` | Netzwerk-Frist. |
| `MPA_DIRECTORY_LABEL` | leer | Beschriftung des Verzeichnis-Reiters auf der Anmeldekarte. |
| `MPA_DIRECTORY_SESSION_HOURS` | Sitzungstage × 24 | Lebensdauer einer Verzeichnis-Sitzung. |
| `MPA_DIRECTORY_ADMIN_LOGINS` | leer | Logins, die bei der Anmeldung globale Admins werden. |

## Mail

| Variable | Vorgabe | Bedeutung |
|---|---|---|
| `MPA_MAIL_NEW_ACCOUNTS` | `0` | Neue Konten ohne Gruppe melden. |
| `MPA_MAIL_NEW_ACCOUNTS_TO` | leer | Empfänger, kommagetrennt. |
| `MPA_MAIL_NEW_ACCOUNTS_ON` | `directory,register` | Welche Wege hinein zählen. |
| `MPA_MAIL_NEW_ACCOUNTS_DIGEST_S` | `60` | Sekunden, die nach dem ersten neuen Konto gesammelt wird, bevor eine Mail geht; `0` = sofort. |
| `MPA_MAIL_HOST` | leer | SMTP-Relay. |
| `MPA_MAIL_PORT` | `587` | Port des Relays. |
| `MPA_MAIL_SECURITY` | `starttls` | `starttls`, `tls` oder `none` (`none` nur ohne Login). |
| `MPA_MAIL_USER`, `MPA_MAIL_PASSWORD` | leer | Login am Relay. |
| `MPA_MAIL_CA_FILE` | leer | CA für das Zertifikat des Relays. |
| `MPA_MAIL_TLS_VERIFY` | `1` | Zertifikat des Relays prüfen. |
| `MPA_MAIL_TIMEOUT_S` | `10` | Netzwerk-Frist. |
| `MPA_MAIL_FROM` | leer | Absenderadresse. |
| `MPA_MAIL_FROM_NAME` | `MPA-Corpus` | Absendername. |
| `MPA_MAIL_LANG` | `de` | Sprache der Mail (`de` oder `en-US`). |

## Recherche-Agent

| Variable | Vorgabe | Bedeutung |
|---|---|---|
| `MPA_AGENT_MODEL` | `MPA_OLLAMA_CHAT_MODEL` | Modell des Leitagenten. |
| `MPA_AGENT_THINK` | `1` | Überlegung an. |
| `MPA_AGENT_MAX_STEPS` | `60` | Notbremse: Runden je Zug, bevor der Agent antworten muss; kein Aufwandsbudget. |
| `MPA_AGENT_STALLED_ROUNDS` | `2` | Runden, in denen jeder Werkzeugaufruf einen früheren wiederholt, bevor der Zug antwortet. |
| `MPA_AGENT_NUM_PREDICT` | `3000` | Ausgabebudget je Runde. |
| `MPA_AGENT_NUM_PREDICT_THINK` | das Doppelte | Ausgabebudget je Runde mit Überlegung. |
| `MPA_AGENT_ROUND_PREDICT_MIN` | `768` | Kleinstes Ausgabebudget, das das Einpassen ins Fenster übrig lässt. |
| `MPA_AGENT_WINDOW_MARGIN_TOKENS` | `256` | Sicherheitsabstand unter dem Fenster. |
| `MPA_AGENT_WINDOW_CHARS_PER_TOKEN` | `3` | Rückfall-Schätzung, wenn die Engine nicht zählen kann. |
| `MPA_AGENT_CONTEXT_FULL` | `0.97` | Anteil des Fensters, ab dem eine Runde es gefüllt hat. |
| `MPA_AGENT_COMPACT_TRIGGER` | `0.7` | Die Kompaktierung beginnt bei diesem Anteil des Fensters … |
| `MPA_AGENT_COMPACT_TARGET` | `0.5` | … und kürzt auf diesen Anteil. |
| `MPA_AGENT_COMPACT_KEEP_ROUNDS` | `2` | Jüngste Runden, die wörtlich bleiben. |
| `MPA_STAND_MODEL` | leer (= Erzähler-Modell) | Modell, das den Stand führt. |
| `MPA_STAND_TOKENS` | `1500` | Größe eines Stands. |
| `MPA_STAND_RESULT_CHARS` | `6000` | Zeichen eines Werkzeugergebnisses, die der Stand liest. |
| `MPA_STAND_INPUT_CHARS` | `30000` | Eingabegrenze einer Faltung. |
| `MPA_STAND_HISTORY` | `4` | Gehaltene Faltungen. |
| `MPA_STAND_WAIT_S` | `5` | Wie lange die Kompaktierung auf eine laufende Faltung wartet. |
| `MPA_CHAT_REBUILD_STAND_RATIO` | `0.4` | Ein wiedergeöffneter Chat über diesem Anteil des Fensters wird aus einem Stand fortgesetzt … |
| `MPA_CHAT_REBUILD_KEEP_TURNS` | `4` | … mit so vielen Nachrichten wörtlich. |
| `MPA_MEMORY_LIST_MAX` | `40` | Neueste Notizen des Arbeitsspeichers, die der Leitagent sieht. |
| `MPA_VERIFY` | `1` | Antworten prüfen. |
| `MPA_VERIFY_MODEL` | leer (= Stand-Modell) | Prüfmodell. |
| `MPA_VERIFY_BUDGET_S` | `90` | Zeitbudget einer Prüfung. |
| `MPA_VERIFY_TIMEOUT_S` | `20` | Frist je Behauptung. |
| `MPA_VERIFY_CONCURRENCY` | `3` | Gleichzeitig geprüfte Behauptungen. |
| `MPA_VERIFY_MAX_CLAIMS` | `24` | Höchstens so viele Behauptungen je Antwort. |
| `MPA_VERIFY_PAGE_CHARS` | `6000` | Seitentext je Behauptung. |
| `MPA_VERIFY_NUM_PREDICT` | `120` | Ausgabebudget eines Urteils. |
| `MPA_VERIFY_MEND_BUDGET_S` | `45` | Zeitbudget für die Korrektur nicht gestützter Sätze. |
| `MPA_VERIFY_REPAIR_ROUNDS` | `1` | Korrekturdurchgänge je Zug. |
| `MPA_LEDGER` | `1` | Fortschrittsbuch führen. |
| `MPA_LEDGER_MODEL` | leer (= Stand-Modell) | Modell des Fortschrittsbuchs. |
| `MPA_LEDGER_NUM_PREDICT` | `96` | Ausgabebudget einer Buchzeile. |
| `MPA_LEDGER_TIMEOUT_S` | `10` | Frist eines Buchaufrufs. |
| `MPA_LEDGER_STALL_ROUNDS` | `2` | Runden ohne Fortschritt, bevor der Leitagent neu planen soll. |
| `MPA_LEDGER_FORCE_ROUNDS` | `4` | Runden ohne Fortschritt, bevor der Zug antworten muss. |

## Schwarm

| Variable | Vorgabe | Bedeutung |
|---|---|---|
| `MPA_SUBAGENT_MODEL` | leer (= Leitmodell) | Worker-Modell; nie genommen, wenn extern. |
| `MPA_SUBAGENT_NUM_PREDICT` | `2500` | Ausgabebudget einer Worker-Runde. |
| `MPA_SUBAGENT_DIGEST_CHARS` | `4500` | Darüber wird die Antwort eines Workers für den Leitagenten einmal verdichtet; `0` = aus. |
| `MPA_SUBAGENT_MEMORY_NOTES` | `12` | Notizen, die ein Worker aus dem Arbeitsspeicher bekommt … |
| `MPA_SUBAGENT_MEMORY_CHARS` | `6000` | … innerhalb so vieler Zeichen. |
| `MPA_SWARM_WORKER_THINK` | `0` | Worker überlegen. |
| `MPA_SWARM_WORKER_MAX_STEPS` | `8` | Schrittbudget von Workern, denen niemand zusieht (Evaluation, Batch); an ihm ein Teilergebnis. |
| `MPA_SWARM_LIVE_MAX_STEPS` | `60` | Notbremse eines Workers einer laufenden Recherche; an ihr schreibt er seine Antwort. |
| `MPA_SWARM_MAX_ACTIVE` | `2` | Gleichzeitig laufende Schwärme; weitere warten. |
| `MPA_SWARM_CONCURRENCY_COMPAT` | `6` | Parallele Worker auf einer OpenAI-kompatiblen Engine. |
| `MPA_SWARM_CONCURRENCY_OLLAMA` | `1` | Parallele Worker auf Ollama. |
| `MPA_SWARM_FANOUT_MIN`, `MPA_SWARM_FANOUT_MAX` | `3`, `6` | Richtungen, die das Werkzeug `delegate` dem Leitagenten vorschlägt (kein Deckel). |
| `MPA_SWARM_FINISH_WAIT_S` | `120` | Wie lange eine Fortsetzung wartet, bis ein aufgegebener Schwarm steht. |
| `MPA_SWARM_REPORT_EVERY` | `4` | Worker einer laufenden Recherche melden sich alle so viele Schritte. |
| `MPA_SWARM_REPORT_CHARS` | `900` | Größe eines Zwischenberichts. |
| `MPA_SWARM_REPORT_KEEP_RESULTS` | `2` | Neueste Werkzeugergebnisse, die nach einem Bericht ganz bleiben; ältere werden Stubs. |
| `MPA_SWARM_STALL_STEPS` | `4` | Aufrufe ohne Neues, bevor ein Worker seine Antwort schreibt. |
| `MPA_SWARM_CHECKIN_STEPS` | `12` | Schritte zwischen zwei Bestandsaufnahmen eines Workers (sein Stand auf der Seite). |
| `MPA_SWARM_CHECKIN_CHARS` | `600` | Größe eines Stands. |
| `MPA_SWARM_FOLD` | `1` | Den Verlauf eines Workers bei einer Bestandsaufnahme in seinen Stand falten … |
| `MPA_SWARM_FOLD_KEEP_ROUNDS` | `2` | … und so viele Runden behalten. |
| `MPA_SWARM_BOARD` | `1` | Die Tafel. |
| `MPA_SWARM_NOTE_CHARS` | `1200` | Größe einer Notiz auf der Tafel. |
| `MPA_SWARM_NOTE_FINDS` | `12` | Fundstellen je Notiz. |
| `MPA_SWARM_BOARD_DIGEST_CHARS` | `2000` | Zusammenfassung der Tafel unter den Digests der Worker. |
| `MPA_SWARM_OUTCOME_HITS` | `12` | Treffer je Ergebnis eines Werkzeugaufrufs, die an die Seite gehen. |
| `MPA_SWARM_OUTCOME_TEXT_CHARS` | `700` | Text eines Ergebnisses ohne Treffer. |
| `MPA_SWARM_THOUGHT_CHARS` | `4000` | Eigene Worte eines Workers, die an die Seite gehen. |
| `MPA_SWARM_ANSWER_CHARS` | `16000` | Antwort eines fertigen Workers, die an die Seite geht. |
| `MPA_SWARM_NARRATOR_MODEL` | `qwen3:8b` | Erzähler im Kopf des Schwarms; leer = aus. |
| `MPA_SWARM_NARRATOR_OVERVIEW_S` | `10` | Sekunden zwischen den Überblicken des Erzählers. |
| `MPA_DELEGATE_RESULT_SHARE` | `0.35` | Anteil des Fensters des Leitagenten für ein `delegate`-Ergebnis. |
| `MPA_DELEGATE_RESULT_MIN_TOKENS` | `3000` | Seine Untergrenze. |
| `MPA_DELEGATE_WORKER_MIN_CHARS` | `800` | Untergrenze je Worker darin. |
| `MPA_EVAL_POLL_S` | `3` | Abfrage-Takt des Evaluations-Workers. |
| `MPA_EVAL_ITEM_BUDGET_S` | `900` | Zeitbudget je Evaluationsfrage. |
| `MPA_EVAL_FINALIZE_BUDGET_S` | `300` | Zeitbudget für die abschließende Antwort einer Evaluationsfrage. |

## Plugins und Helper (eigene Prozesse)

Diese Variablen lesen die Plugin-Dienste auf Basis von `mpa_plugin_sdk`, nicht das Backend.

| Variable | Vorgabe | Gelesen von | Bedeutung |
|---|---|---|---|
| `MPA_HOST` | leer | jedem Plugin | Wo das Backend dem Plugin Inhalte zurückliefert. |
| `MPA_PLUGIN_SECRET` | leer | jedem Plugin, Verzeichnis-Agent | Das geteilte Secret des Plugins. |
| `MPA_PLUGIN_PARALLEL` | `4` | SDK | Vorgabe-Breite einer Slice im Plugin. |
| `MPA_PLUGIN_FETCH_TIMEOUT` | `60` | SDK | Sekunden, die ein Lesen vom Kern still bleiben darf, bevor die Übertragung aufgegeben wird (je Lesen, nicht je Datei); die Slice geht unbelastet zurück. |
| `MPA_PLUGIN_PROGRESS_S` | `15` | SDK | Takt der Fortschrittszeilen beim Warten an einer Kern-Tür. |
| `MPA_PLUGIN_FETCH_MAX_MB` | `2048` | SDK | Größte Datei, die ein Plugin in den Speicher holt; eine größere ist der Fehler des Items, gesagt aus der angekündigten Größe, bevor der Inhalt gelesen wird. Eine abgebrochene Übertragung setzt an dem Byte fort, das sie erreicht hatte (`Range`). `0` = keine Grenze. |
| `MPA_PLUGIN_SPOOL_MB` | `8192` | SDK | Platz, den die Dateien, die ein Plugin von der Platte liest (`fetch_path`), belegen dürfen, solange kein Schritt sie hält; darüber gehen die am längsten unbenutzten. Eine Datei, die ein Schritt hält, wird nie weggenommen. |
| `MPA_PLUGIN_SPOOL_DIR` | temporäres Verzeichnis des Systems | SDK | Wohin diese Dateien gehen. Muss auf der Platte liegen: In Compose ist `/tmp` Speicher, deshalb bekommt das PDF-Plugin ein Volume unter `/scratch`. |
| `MPA_PLUGIN_DERIVED_CACHE_MB` | `256` | SDK | Prozess-Speicher für abgeleitete Ganzdatei-Formen; `0` schaltet ihn ab. |
| `MPA_OFFICE_PARSE_MB` | `512` | Office-Plugin | Quellbytes, die ein Prozess zugleich parst; ein Parse hält etwa das 3,5-Fache seiner Datei als Objekte, bis er endet, also begrenzt dies den Speicher eines Pods. Eine größere Datei wartet, bis sie allein ist. |
| `MPA_PDF_RENDER_SEATS` | `8` | PDF-Plugin | Gerenderte Seiten, die ein Prozess zugleich hält; jede ist bei Leseauflösung etwa 0,3 GiB groß, also begrenzt dies den Speicher eines Pods. |
| `MPA_PDF_OVERLAY_MB` | `4096` | PDF-Plugin | Bytes an Originalen, deren durchsuchbare Kopien ein Prozess zugleich zusammensetzt; pypdf hält dabei etwa die Größe des Originals (2,1 GB bei einem 2-GB-Scan). Die Erkennung der Seiten davor wartet auf nichts. Eine größere Datei wird allein zusammengesetzt. |
| `MPA_PDF_OCR_SEATS` | `4` | PDF-Plugin | Tesseract-Prozesse zugleich. |
| `MPA_HELPER_<NAME>` | leer | Plugins mit Helpern | Adresse eines Helper-Dienstes (etwa `MPA_HELPER_CONVERT`). |
| `MPA_HELPER_PARALLEL` | `2` | Helper | Gleichzeitige Aufträge eines Helpers. |
| `MPA_HELPER_MAX_BYTES` | 256 MiB | Helper | Größte angenommene Eingabe. |
| `MPA_CONVERT_TIMEOUT_S` | `120` | Office-Konverter | Frist einer Umwandlung. |
| `MPA_CONVERT_MEMORY_MB` | `16384` | Office-Konverter | Adressraum-Grenze einer Umwandlung. |
| `MPA_CONVERT_OUTPUT_MB` | `512` | Office-Konverter | Größte Ausgabedatei. |
| `MPA_CONVERT_SOFFICE` | aus `PATH` | Office-Konverter | Pfad des `soffice`-Programms. |
| `MPA_TESSERACT_DIR` | leer | PDF-Plugin | Verzeichnis von Tesseract-Programm und -Daten, falls nicht im `PATH`. |
| `MPA_PADDLE_PARSER_URL` | leer | PDF-Plugin | Layout-Parser-Dienst für den PaddleOCR-VL-Schritt. |

## Build- und Entwicklungswerkzeuge

| Variable | Wo | Bedeutung |
|---|---|---|
| `MPA_BASE_PATH` | Build des Gateway-Images, Vite | Basispfad des Bundles (siehe [Frontend](./frontend#basispfad)). |
| `MPA_API_UPSTREAM` | Gateway-Image | Wohin nginx `/api` weiterleitet. |
| `MPA_API_TARGET` | Vite-Dev-Server | Wohin `npm run dev` `/api` weiterleitet (Vorgabe `http://127.0.0.1:8040`). |
