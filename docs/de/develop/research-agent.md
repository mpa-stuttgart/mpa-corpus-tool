# Recherche-Agent

Der Recherche-Agent beantwortet Fragen über den Bestand mit seitengenauen Belegen. Er liegt in
`python/app/backend/services/agentgraph/` und baut auf LangGraph auf. Diese Seite beschreibt den
Graphen, die Werkzeuge, den Event-Stream, den der Browser liest, wie der Agent in seinem
Kontextfenster bleibt, den Schwarm aus Subagents und die Prüfungen, die jede Antwort durchläuft.

Wie eine Suche innerhalb eines Werkzeugaufrufs arbeitet (Stichwort- und Vektor-Arme, Reranking),
steht unter [Suche und Retrieval](./retrieval). Dieselben Funktionen aus Sicht der Nutzer
beschreibt das [Benutzerhandbuch](../guide/research-agent).

## Aufbau des Pakets

| Modul | Aufgabe |
|---|---|
| `__init__.py` | Schaltet die Telemetrie von LangChain/LangSmith beim Import ab; öffentliche Einstiegspunkte. |
| `config.py` | Grenzen und Schalter (`MPA_AGENT_*`, `MPA_SWARM_*`, …) und die lokalisierten Texte der Engine. |
| `model.py` | `make_llm()`: das Chat-Modell eines Zugs; weckt vorher einen schlafenden Modelldienst. |
| `graph.py` | Der `State`, die vier Nodes, das Routing, die Fabrik des Checkpointers. |
| `engine.py` | `run_turn_events` / `resume_turn_events` / `resume_from_chat_events`: Züge als Event-Generatoren. |
| `tools.py` | Schemata und Handler der Werkzeuge für Leitagent und Worker. |
| `sources.py` | Die Quellen-Registry: jede zitierte Stelle bekommt eine stabile Nummer `[Quelle N]`. |
| `subagents.py` | Die Schleife eines Workers, Digests, Check-ins, Faltung. |
| `swarm_control.py` | Die Registry einer laufenden Recherche und ihrer Schwärme im Prozess: die Event-Warteschlange, das Beenden, das ein verlassener Stream auslöst, die Tafel. |
| `stand.py` | Der „Stand“: eine laufende Zusammenfassung der Recherche, geführt von einem kleinen Modell. |
| `ledger.py` | Das Fortschrittsbuch des Leitagenten. |
| `verify.py` | Prüfung einer Antwort Behauptung für Behauptung und Korrektur an Ort und Stelle. |
| `progress.py`, `narrator.py` | Kurze Nebenaufrufe, die der Person sagen, wo die Recherche steht. |
| `research_prompts.py` | Das Register der Prompts, die eine Gruppe umschreiben darf. |

Importe von LangGraph und LangChain stehen in Funktionen, nicht auf Modulebene: das Backend
lässt sich auch ohne die Abhängigkeitsgruppe `agent` importieren.

## Der Graph

```text
                          keine Werkzeugaufrufe
START --> compact --> agent ------------------> verify --> END
  |          ^          |
  |          |          | Werkzeugaufrufe
             +------- tools ------------------> END   (eine Frage an die Person steht offen)
```

- **compact** läuft vor jeder `agent`-Runde und tut unterhalb der Schwelle nichts. Er hält das
  Transkript im Fenster des Modells (siehe [Kontext-Management](#kontext-management)).
- **agent** ist ein Modellaufruf mit den Werkzeugen der Runde. Er hängt die Antwort des Modells
  an, zählt die Runde und schreibt die Überlegung in den Trace.
- **tools** führt alle Werkzeugaufrufe der Runde nacheinander aus. Als einziger Schreiber von
  Quellen-Registry und Arbeitsspeicher innerhalb eines Schritts darf er diese Kanäle
  überschreiben. `delegate` fächert *innerhalb* dieses Nodes auf die Worker auf.
- **verify** prüft die Antwort gegen die zitierten Seiten, bevor der Zug endet.


### State und Checkpoints

Der State (`graph.State`, gespeichert je `thread_id`) hält die Nachrichten, die
Quellen-Registry, den Arbeitsspeicher, den Rundenzähler, den Trace, eine offene Frage
(`pending`), Stufe und Worker-Modell des Schwarms, den Stand, das Fortschrittsbuch, die Urteile
und die Korrektur-Marken. Jedes Feld muss auch in `graph._state_schema()` stehen: LangGraph legt
je Eintrag einen Kanal an und verwirft stillschweigend, wofür es keinen gibt.

Der Checkpointer ist ein `PostgresSaver`, wenn `MPA_DB_BACKEND=postgres` gilt, sonst ein
`SqliteSaver` auf einer eigenen Datei (`MPA_AGENT_CHECKPOINT_DB`, Vorgabe
`data/agent_checkpoints.db`), nie die Index-Datenbank. Ein Thread ist ein Chat: ein neuer Thread
beginnt über `run_turn_events`; jede Fortsetzung — Antwort auf eine Rückfrage, Folgefrage,
Zwischenruf, „Jetzt antworten“ — geht über `resume_turn_events`, das den Thread in jedem Prozess
wiederherstellt. Ein neuer Zug auf einem bestehenden Thread würde Rundenzähler und Registry
zurücksetzen; die Engine tut das deshalb nie.

Die Einstellungen eines Zugs (Sprache, Modell, Filter, Datensatz, `as_if`-Stufen) reisen in
`RunnableConfig.configurable`, nicht im State: sie beschreiben den Rahmen eines Zugs, nicht
seinen Verlauf.

## Werkzeuge

| Werkzeug | Leitagent | Worker | Zweck |
|---|:-:|:-:|---|
| `search` | ja | ja | Retrieval über den Bestand in der Suchart des Datensatzes (Stichwort, Vektor oder beides fusioniert), mit den Filterargumenten, die der aktuelle Katalog erklärt. |
| `search_document` | ja | ja | Dasselbe innerhalb eines genannten Dokuments. |
| `filter_reports` | ja | nein | Liste auf Dokumentebene nach Merkmalen. |
| `find_figures` | ja | ja | Bilder und Abbildungen eines Dokuments. |
| `read_page` | ja | ja | Volltext einer Seite (oder eines anderen Teils). |
| `document_info` | ja | ja | Merkmale eines Dokuments. |
| `request_analysis` | ja | nein | Bittet die Pipeline, eine Datei oder ein Item *jetzt* zu analysieren (eine Bitte, siehe [Pipeline-Engine](./pipeline-engine)). |
| `ask_user` | ja | nein | Eine Rückfrage an die Person; hält den Zug an. |
| `memory_write` / `memory_read` | ja | ja | Arbeitsspeicher des Threads. |
| `delegate` | Subagents an | nein | Schickt eine Welle von Workern. Nur in einem Zug angeboten, der mit eingeschalteten Subagents gefragt wurde; ob und wie, entscheidet der Leitagent. |
| `share` | nein | ja (Tafel) | Schreibt eine Notiz an die Tafel des Schwarms. |

Die Werkzeugliste entsteht je Zug (`tools.tools_for`, `tools.subagent_tools`), weil die
Filterargumente aus dem Merkmalskatalog des übernommenen Runs kommen, der sich ändern kann,
während der Prozess läuft. Schemata und Beschreibungen der Werkzeuge sind absichtlich deutsch:
sie sind Prompt-Text, und eine Übersetzung änderte das Verhalten des Modells.

Jedes Werkzeugergebnis, das Stellen nennt, liefert Anzeigezeilen (`results`) an seinem
`done`-Event; die Seite zeichnet sie als anklickbare Treffer. Der Arbeitsspeicher gilt je
Thread: ein Worker bekommt eine Kopie der Notizen, die mit seiner Aufgabe die meisten Wortstämme
teilen (`SUBAGENT_MEMORY_NOTES` in `SUBAGENT_MEMORY_CHARS`), und seine neuen Notizen fließen
zurück.

Jede Stelle, die ein Werkzeug zeigt, wird in `sources.py` registriert und bekommt eine Nummer,
die für den ganzen Thread gilt, auch über Prozesse hinweg. Die Antwort zitiert `[Quelle N]`; die
Seite löst die Nummer zu Dokument und Adresse auf und öffnet den zitierten Satz.

## Der Event-Stream

`POST /api/agent` mit `stream: true` antwortet mit Server-Sent Events, ein JSON-Objekt je
`data:`-Frame, abgeschlossen mit `[DONE]`. Die Formen stehen in
`js/app/src/lib/agentStreamEvents.ts`, der Reducer in `lib/agentStream.ts`.

| `type` | Bedeutung |
|---|---|
| `session` | Erster Frame: die Thread-Id, damit die Seite den Lauf lenken kann, bevor er endet. |
| `phase` | Ein Schritt des Zugs: `node` sagt welcher Teil, `status` was geschah. |
| `result` | Ende des Zugs: `status` `done` (eine Antwort) oder `followup` (eine Rückfrage), Antworttext und Quellen. |
| `error` | Ein gescheiterter Zug mit lokalisiertem `detail`. |

`phase`-Nodes: `model` (Modell wecken/wählen), `llm` (eine Runde), `thought` (Überlegung;
`delta`-Token, `settle`, sobald das Modell schreibt, `done` mit `said` für Worte neben einem
Werkzeugaufruf), `answer` (`delta`, und `patch` mit `edits` nach einem korrigierten Satz),
`tool` (`active`/`done` mit `count`, `results`, Retrieval-Metadaten), `progress` (wo die
Recherche steht), `compact`, `verify` (`active`, `claim`, `mending`, `done`), `ledger`, `swarm`
und `subagent` (siehe unten), `followup`.

Eine Aufnahme jeder Event-Form, die das Backend sendet, liegt in
`js/app/src/lib/stagedStreamRecording.json`. `test_the_page_reads_the_stream_it_is_sent.py` fährt
echte Szenen durch den Graphen und vergleicht, `stagedStreamRecording.test.ts` spielt die
Aufnahme durch den Reducer der Seite. Nach einer beabsichtigten Änderung:

```bash
RECORD_STAGED_STREAM=1 uv run pytest python/app/tests/test_the_page_reads_the_stream_it_is_sent.py
npm test --workspace app -- stagedStreamRecording
```

### Zwischenruf, „Jetzt antworten“, Verlassen

Was während eines Zugs in den Composer getippt wird, ist ein Zwischenruf: die Seite bricht den
Stream ab und setzt denselben Thread mit `steer: true` fort; der Text erreicht das Modell als
Kurskorrektur, der Rundenzähler bleibt stehen. „Jetzt antworten“ setzt mit `finalize: true`
fort: die nächste Runde läuft ohne Werkzeuge und antwortet mit dem, was da ist. Verlässt der
Client einen Stream, wird genau dieser Lauf aufgegeben (`swarm_control.let_go`): der
Agent-Node legt auf, offene Werkzeugaufrufe bekommen Stubs, ein laufender Schwarm führt
zusammen. Die Fortsetzung wartet, bis der alte Lauf steht (`MPA_SWARM_FINISH_WAIT_S`), und
übernimmt, was er fertig hatte.

## Kontext-Management

Der Agent arbeitet gegen das tatsächliche Fenster des Modells, mit dem er spricht.

- **Gezählt wird bei der Engine.** Token zählt die ausführende Engine (`llm.count_tokens` über
  `/proxy/<slug>/tokenize`, mit den Werkzeug-Schemata, gecacht, Frist 2 s); das Fenster kommt aus
  `MPA_OPENAI_COMPAT_NUM_CTX` oder aus `max_model_len` der Engine. Eine Schätzung über Zeichen
  je Token ist nur der Rückfall.
- **Einpassen ins Fenster.** Das Ausgabebudget einer Runde wird auf das geklemmt, was übrig ist
  (`fit()`, `MPA_AGENT_ROUND_PREDICT_MIN`, `MPA_AGENT_WINDOW_MARGIN_TOKENS`). Weist die Engine
  eine Anfrage trotzdem als zu lang ab, wird die Runde einmal wiederholt — mit einem Budget aus
  der Fehlermeldung oder mit dem größten jüngsten Werkzeugergebnis gekürzt; die echte Zählung
  wird Kalibrieranker.
- **Kompaktierung.** Ab `MPA_AGENT_COMPACT_TRIGGER` × Fenster kürzt `compact_node` das
  Transkript auf `MPA_AGENT_COMPACT_TARGET` × Fenster; die letzten
  `MPA_AGENT_COMPACT_KEEP_ROUNDS` Runden bleiben wörtlich. Ganze jüngste Runden zu behalten
  zählt für das Prefix-Caching der Engine und verhindert, dass der Agent eben gemachte Suchen
  wiederholt.
- **Der Stand.** Ein kleines Modell (`MPA_STAND_MODEL`, nie extern) faltet jede abgeschlossene
  Runde im Hintergrund in eine gegliederte Zusammenfassung: Frage, Erkenntnisse, Belege, Offen,
  Hinweise, Nicht gefunden — mit `[Quelle N]` nur aus dem Transkript. Bei der Kompaktierung
  ersetzt er die alten Nachrichten als *ein* Block hinter der Frage; Stubs bekommt nur der Rest.
  Die Seite zeigt eine Zeile „Verlauf verdichtet“ (`compact`-Event mit Token vorher/nachher).
- **Wiedergeöffnete Chats.** Ein gespeicherter Chat, dessen Transkript mehr als
  `MPA_CHAT_REBUILD_STAND_RATIO` des Fensters füllt, wird aus einem Stand fortgesetzt, die
  letzten `MPA_CHAT_REBUILD_KEEP_TURNS` Nachrichten wörtlich.

## Der Schwarm

Ein Schwarm ist eine Recherche mit mehreren Workern nebeneinander, und er gehört dem
Leitagenten (2026-11-29). Der Knopf **Subagents** im Composer ist ein Schalter: Ist er an, läuft
ein Zug in der Stufe `swarm` (`AgentRequest.subagents`), der Leitagent bekommt `delegate`
angeboten, und eine Notiz unter der Frage sagt ihm, dass er selbst entscheidet, ob sich eine
Aufteilung lohnt (`swarm.offered`). Er wählt, wie viele Richtungen eine Welle hat und ob er eine
weitere schickt, wo etwas fehlt. Ist der Schalter aus, ist ein Zug `manual` und hat kein
`delegate`; einen Aufruf, den das Modell trotzdem nennt, beantwortet der Graph als unbekanntes
Werkzeug. Der Schalter gilt je Zug: Eine Folgefrage mit ihm ist ein Schwarm, gleich was davor
war, eine ohne ihn nicht. Ein Zwischenruf und „Jetzt antworten“ behalten die Stufe des Zugs, zu
dem sie gehören.

Niemand plant, gibt frei oder lenkt eine Welle von der Seite aus: Es gibt keine Plan-Tür, keine
Freigabe einer Welle, kein Stoppen, keinen Hinweis, kein Umlenken und keine Antwort für einen
einzelnen Worker, und die Person schreibt nicht an die Tafel. Die Seite sieht zu — die
Schwarm-Spalte zeigt jeden Worker, seine Schritte, seine Funde, seine Antwort und die Tafel.
„Jetzt antworten“, ein Zwischenruf oder das Verlassen des Streams beenden den Schwarm als Ganzes
(siehe [Zwischenruf](#zwischenruf-jetzt-antworten-verlassen)).

Worker rechnen auf `MPA_SUBAGENT_MODEL` (oder dem Modell des Leitagenten), in der Vorgabe ohne
Überlegung (`MPA_SWARM_WORKER_THINK`). Höchstens `MPA_SWARM_MAX_ACTIVE` Schwärme laufen
gleichzeitig; ein weiterer wartet (`swarm`/`waiting`). Ein `delegate`-Aufruf führt höchstens
`subagents.WAVE_MAX_TASKS` Aufgaben aus; `MPA_SWARM_FANOUT_MIN/MAX` ist nur der Vorschlag des
Werkzeugs.

### Worker

- **Events.** `subagent` `active` → `progress` / `thought` / `outcome` / `found` / `report` /
  `stand` / `stalled` / `ceiling` → `done` | `stopped` | `error`. `outcome` sagt, was ein
  Werkzeugaufruf brachte (Treffer, wie viele neu, oder `repeat_of` eines früheren Aufrufs);
  `found` meldet Stellen mit einem `find_key`, nie mit einer Nummer.
- **Berichte.** Ein Worker einer laufenden Recherche (Klasse `interactive` oder `swarm`) meldet
  sich alle `MPA_SWARM_REPORT_EVERY` Schritte; der Bericht steht in seinem Gespräch für die
  älteren Werkzeugergebnisse. Eval- und Batch-Worker behalten ein Budget
  (`MPA_SWARM_WORKER_MAX_STEPS`) und geben an ihm ein Teilergebnis zurück.
- **Bestandsaufnahme.** Nach `MPA_SWARM_STALL_STEPS` Aufrufen in Folge ohne Neues (keine neue
  Quelle; eine Gedächtnisnotiz oder eine Notiz an der Tafel zählt wie beim Fortschrittsbuch des
  Leitagenten in keine Richtung) schreibt ein Worker seine Antwort aus dem, was er hat
  (`stalled`); alle `MPA_SWARM_CHECKIN_STEPS` Schritte
  sagt er in drei Zeilen, wo er steht, was offen ist und was er als Nächstes versuchen würde
  (`stand`, auf der Seite zu sehen), und sucht von diesem Stand aus weiter; bei
  `MPA_SWARM_LIVE_MAX_STEPS` schreibt er seine Antwort (`ceiling`). Niemand wird gefragt, nichts
  wartet.
- **Faltung.** Ein Worker, der nach einer Bestandsaufnahme weitermacht, trägt seinen Stand,
  nicht seinen Verlauf (`subagents.fold_conversation`, `MPA_SWARM_FOLD_KEEP_ROUNDS`).
- **Digest.** Ein fertiger Worker gibt Ergebnis / Belege / Nicht gefunden / Offen mit
  `[Quelle N]` zurück. Über `MPA_SUBAGENT_DIGEST_CHARS` verdichtet dasselbe Modell einmal; die
  ganze Antwort (bis `MPA_SWARM_ANSWER_CHARS`) geht trotzdem an die Seite.
- **Die Registry** lebt im Prozess (`swarm_control`); eine Bereitstellung mit mehreren
  Backend-Prozessen bräuchte für die Fortsetzung eines Streams Sticky-Routing je Thread.

### Die Tafel

Ab zwei Workern hat der Schwarm eine Tafel (`swarm_control.Board`, `MPA_SWARM_BOARD`). Ein
Worker schreibt mit `share` — einen Befund, einen Widerspruch oder eine offene Frage, markiert als
beobachtet oder gedeutet, an alle oder an einen Worker. Jeder Worker liest vor seinem nächsten
Modellaufruf, was für ihn neu ist. Die Seite zeigt die Tafel; an sie schreiben nur Worker.
Widersprüche und offene Fragen gehen unter den Digests an den Leitagenten.

### Zusammenführen und Nummerieren

Die Digests kommen im Ergebnis von `delegate` zum Leitagenten zurück; dessen Größe wird aus dem
Fenster des Leitagenten budgetiert (`MPA_DELEGATE_RESULT_SHARE`, mindestens
`MPA_DELEGATE_RESULT_MIN_TOKENS`; jeder Worker bekommt mindestens
`MPA_DELEGATE_WORKER_MIN_CHARS`, geschnitten an einer Wortgrenze mit Hinweis). Worker zitieren
mit eigenen Markern; das Zusammenführen bildet jeden `find_key` auf eine Nummer der
Eltern-Registry ab, und das Event `swarm`/`done` trägt diese Zuordnung (`numbers`). So sagen
Trefferzeile, Ziffer in der Antwort und Quelle in der Liste immer dasselbe. Die Funde, die zwei
oder mehr Worker unabhängig zitieren, stehen vorn im zusammengeführten Ergebnis, fusioniert nach
dem Rang, auf dem jeder Worker sie zitiert (`subagents.agreed_finds`, Reciprocal Rank Fusion wie
im Retrieval): Sie sind der stärkste Beleg des Schwarms und die billigste Prüfung.

## Fortschrittsbuch

Nach jeder Werkzeugrunde wird der Fortschritt des Leitagenten in einer vorbelegten Zeile
festgehalten (`ledger.py`, `MPA_LEDGER_MODEL`): `fortschritt= | schleife= | fehlt= |
nächstes=`. Vorgabe ist das Stand-Modell; in der Bereitstellung ist das dasselbe 27B-Modell, auf
dem der Agent läuft (`qwen3.8-27b-int4` in den Helm-Werten), kein eigenes kleines Modell. Runden
ohne Fortschritt zählen als `dry_rounds`. Bei `MPA_LEDGER_STALL_ROUNDS` bekommt der Leitagent
eine Notiz, neu zu planen (im Schwarm: eine anders angesetzte Welle für genau das Fehlende); bei
`MPA_LEDGER_FORCE_ROUNDS` muss der Zug antworten.

**Eine leere Runde braucht keinen Richter.** Nach dem Vorbild des Stuck-Detektors von OpenHands
werden die offensichtlichen Fälle ohne Modellaufruf entschieden (`ledger.mechanical`). Eine
Runde, deren Aufrufe alle wörtliche Wiederholungen früherer Aufrufe waren oder keine neue Quelle
brachten (das Quellenregister wuchs nicht), zählt direkt als Runde ohne Fortschritt, mit einem
mechanischen Eintrag (`mechanical: true` am Ereignis `ledger`, kein Modell) und der Logzeile
`ledger round N: settled mechanically`. Eine Runde, die neue Quellen registriert hat, beurteilt
weiter das Modell, denn neue Quellen sind noch kein Fortschritt. Ein Aufruf, der keine Quelle
bringen kann (`memory_write`, `memory_read`, `request_analysis`, `ask_user`, das `share` eines
Workers), zählt in keine Richtung; eine Runde nur aus solchen Aufrufen geht wie bisher an das
Modell. Nach mechanischen Runden nennt die Notiz an den Leitagenten, was das Modell zuletzt als
fehlend angab. Schwellen und Wiederholungsbremse bleiben, wie sie sind.

### Was einen Zug beendet

Die Rundengrenzen sind Notbremsen, keine Aufwandsbudgets: `MPA_AGENT_MAX_STEPS` für den
Leitagenten und `MPA_SWARM_LIVE_MAX_STEPS` für einen Worker einer laufenden Recherche, beide 60.
Was einen Zug tatsächlich beendet, ist die eigene Antwort des Modells, das Fortschrittsbuch (ein
anderer Ansatz nach `MPA_LEDGER_STALL_ROUNDS` Runden ohne Fortschritt, eine erzwungene Antwort
nach `MPA_LEDGER_FORCE_ROUNDS`), die Stillstandsregel eines Workers (`MPA_SWARM_STALL_STEPS`),
„Jetzt antworten“ und die Person. Leitagent und Worker meinen dasselbe mit „neu“
(`ledger.dry_call`): ein Aufruf, der das Quellenregister wachsen ließ, brachte Neues, einer, der
es nicht tat, war trocken, und ein Aufruf, der keine Quelle bringen kann, zählt in keine
Richtung. Eine Runde des Leitagenten ohne neue Quelle ist trocken, ohne dass das Modell des
Fortschrittsbuchs gefragt wird; ein Worker antwortet nach `MPA_SWARM_STALL_STEPS` trockenen
Aufrufen in Folge. Die Wiederholungsbremse (`graph.STALLED_ROUNDS`, zwei Runden nur aus
wiederholten Aufrufen) erzwingt die Antwort wie bisher; die Kompaktierung hält einen langen Zug im Fenster. Die
Notbremse fängt nur eine Schleife, die nichts davon angehalten hat. Greift sie, läuft dieselbe
Abschlussrunde wie bei „Jetzt antworten“ (ohne Werkzeuge, eine Antwort aus dem, was da ist), und
das Log sagt `agent guard reached` bzw. `worker guard reached`, damit das Vergleichslabor es
zählen kann.

Wie viel Aufwand eine Frage verdient, sagt der Standard-Prompt des Leitagenten, den eine Gruppe
umschreiben darf: ein einzelner Wert braucht wenige Suchen und keine Subagenten, ein Vergleich
mehr Runden und mit eingeschalteten Subagenten zwei bis vier Teilfragen, eine breite Übersicht
eine Teilfrage je Aspekt und eine zweite Welle nur für offene Punkte. Ein Worker soll antworten,
sobald seine Teilfrage belegt beantwortet ist. Wellen, denen niemand zusieht (Eval, Batch),
behalten ihr Budget, `MPA_SWARM_WORKER_MAX_STEPS`.

**Designbegründung.** Allgemeine Agenten laufen, bis das Modell antwortet; eine kleine feste
Grenze (bis 2026-11-30 20 Runden) schnitt Recherchen ab, die noch vorankamen, und nahm die
Entscheidung übers Aufhören den Teilen, die sie beurteilen können. Laufen Fragen jetzt ohne
Nutzen lang, werden die Schwellen des Fortschrittsbuchs gesenkt, nicht die Notbremse.

## Prüfung und Korrektur

Jede Runde, die in einer Antwort endet, geht durch `verify`:

1. `claims_of` zerlegt die Antwort in Behauptungen: ein Satz und eine Nummer; eine
   Tabellenzeile in ihre Zellen mit Zeilenlabel; ein Satz mit mehreren Belegklammern an den
   Klammern.
2. **Ein Wert wird nachgeschlagen, bevor das Modell gefragt wird** (`value_check`,
   `missing_values`). Jede Zahl im Text der Behauptung, mit ihrer Einheit, wo eine direkt
   folgt, muss im Text der zitierten Stelle stehen. Beide Seiten werden normalisiert:
   Dezimalkomma und -punkt, Tausendertrenner und schmale Leerzeichen, Unicode-Minus, `±`,
   Bereiche mit Strich, „bis“ oder „to“ (die erste Zahl eines Bereichs nimmt die Einheit der
   zweiten), `N/mm²` als `MPa`. Gefunden ist eine Zahl, wo die Stelle sie mit derselben Einheit
   oder ohne Einheit daneben trägt, denn eine Tabelle nennt ihre Einheit im Kopf. Nicht als Zahl
   gesucht werden eine Stelle im Bericht (`S. 4`, `Tabelle 3`), der Name der zitierten Datei
   und eine Bezeichnung, die die Stelle wörtlich trägt (`1.4301`, `EN ISO 6892-1`, `S355J2`);
   sie wird als Zeichenkette verglichen. Eine Zahl, die die Stelle nicht trägt, macht die
   Behauptung ohne Modellaufruf `unsupported` mit dem Grund `value_missing`; der Korrektur wird
   gesagt, welche Werte fehlen. Steht jede Zahl da, wird das Modell gefragt wie bisher: das
   Nachschlagen wertet nie ein Urteil auf. Eine Klammer, die sich mehrere Seiten teilen, und ein
   Satz, der ganz gelesen wird, weil sein eigener Teil zu kurz war, bleiben dem Modell; eine
   Abbildung bleibt ungeprüft. Die abschließende Logzeile (`… settled by value`) und die
   Trace-Zeile (`by_value`) zählen die so entschiedenen Behauptungen.
3. Ein Modell, das die Antwort nicht geschrieben hat (`MPA_VERIFY_MODEL`, Vorgabe das
   Stand-Modell, nie extern), beurteilt jede Behauptung gegen den Text der zitierten Seite:
   gestützt, teilweise gestützt, nicht gestützt — oder ungeprüft mit Grund, was nie als gestützt
   zählt. Budget `MPA_VERIFY_BUDGET_S`, `MPA_VERIFY_CONCURRENCY`, `MPA_VERIFY_MAX_CLAIMS`.
4. Ein nicht gestützter Satz wird **dort korrigiert, wo er steht**: ein kurzer Aufruf je Satz
   gegen die Seite, die die Prüfung las (`verify.mend`, `MPA_VERIFY_MEND_BUDGET_S`). Als
   Korrektur zählt nur eine Zeile, die mindestens eine Nummer behält und keine neue hinzufügt;
   `STREICHEN` nimmt den Satz weg. Die Antwort bleibt stehen (`verify`/`mending`), kommt als
   `answer`/`patch` mit `edits`, und nur die korrigierten Sätze werden noch einmal geprüft.

Die Ziffern der Antwort tragen ihr Urteil (`data-verdict`). Nach „Jetzt antworten“ wird nichts
geprüft.

## Prioritäten der Anfragen

Jede Modellanfrage trägt eine Klasse, die an vLLM als `X-Vllm-Priority` geht (kleiner wird
zuerst bedient; `llm.REQUEST_PRIORITY`):

| Klasse | Priorität | Wer |
|---|---|---|
| `interactive` | 0 | Der Leitagent eines Chats |
| `swarm` | 1 | Worker eines Schwarms |
| `demand` | 2 | Eine erbetene Analyse eines Dings |
| `eval` | 5 | Evaluationsläufe |
| `batch` | 10 | Pipeline-Arbeit |

Klassen ab Priorität 5 gehen zusätzlich durch Spuren je Prozess (`MPA_BATCH_LANES`,
`MPA_BATCH_NIGHT_HOURS`). Nebenaufrufe auf eigenen Threads (Fortschritt, Stand) nennen die Klasse
des Zugs ausdrücklich, weil Kontextvariablen keine Threads überqueren.

## Prompts je Gruppe

Die Recherche-Prompts sind keine Konstanten: jede Gruppe darf sie je Sprache umschreiben
(`research_prompts.PROMPTS`): den Systemprompt des Leitagenten, den Worker-Prompt, den
Stand, Prüfung und Korrektur, das Fortschrittsbuch, die Statuszeile, beide Erzähler-Prompts und
den Bild-Prompt. Dazu darf eine Gruppe ihren Bestand in einem Satz beschreiben, den jede Vorgabe
als `{holdings}` trägt. Gefüllt werden nur erklärte Platzhalter; ein unbekannter wird mit 422
abgelehnt, eine Fassung gleich der Vorgabe wird nicht gespeichert. Gelesen wird beim Senden aus
der Gruppe des Zugs (`access.GROUP`), auch auf den Threads von Stand, Prüfung, Erzähler und
Workern. Die Vorgaben nennen keine Abteilung und kein Fachgebiet (Wächter
`test_no_prompt_names_a_department.py`). Die Admins einer Gruppe bearbeiten sie über
`GET/PUT /api/groups/{id}/prompts`.

## Nichts verlässt das Haus

Jeder Modellaufruf geht über den Modell-Proxy an Dienste im Haus. Es gibt keine externen
Modelle, keine Websuche und keinen Freigabedialog. Was bleibt, sind Ablehnungen, wo Bytes sonst
hinausgingen: `llm.is_external` wird vor jedem Modell geprüft, das das Backend selbst wählt, vor
dem Wecken eines Modells für einen Zug, an `/api/agent` und im
Vergleichslabor (`err.model.external`), und `/api/models` listet kein Cloud-Modell. Das Tracing
von LangChain ist beim Import abgeschaltet. Wächter: `test_nothing_leaves_the_house.py`.

## Ohne Browser ausführen

```bash
uv run python -m backend.services.agentgraph.engine "Welche Prüfungen nutzten eine gekerbte Probe?"
uv run python -m backend.services.agentgraph.engine --thread <id> "Und bei welcher Temperatur?"
```

Die CLI gibt Thread-Id, Antwort, Arbeitsspeicher und Quellen aus und fragt im Terminal zurück,
wenn der Agent eine Rückfrage stellt. Ein Aufruf mit `--thread` eines bestehenden Threads setzt
ihn fort. Sie liest dieselbe Umgebung wie das Backend (Datenbank, Modell-Proxy).
