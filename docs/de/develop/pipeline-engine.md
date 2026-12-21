# Pipeline-Engine

Die Analyse-Engine (`python/corpus-pipeline`, Importname `mpa_corpus`) macht aus Dateien einen
durchsuchbaren, eingebetteten Korpus. Was mit einer Datei geschieht, ist keine feste Kette,
sondern ein **Graph aus Steps**, den eine Administratorin im Pipeline-Editor bearbeitet. Die
Engine rechnet diesen Graphen inkrementell, teilt Ergebnisse zwischen Pipelines, die einen Step
gemeinsam haben, und verliert bei einem Absturz höchstens die Slice, die gerade lief.

## Nodes, Node-Typen und der Graph

Eine **Pipeline** (`pipelines`) ist ein gerichteter Graph aus **Nodes** (`pipeline_nodes`),
verbunden durch **Kanten** (`pipeline_edges`). Jeder Node hat eine stabile `node_id`, eine
`kind` (seinen Node-Typ), Parameter und optional eine Aspect-Annotation (siehe
[Aspects](#aspects-und-stufen)).

Ein **Node-Typ** (`mpa_corpus.nodes`) beschreibt, was eine Art Step tut: welche Item-Typen er
annimmt, welche Ports er hat, welche Parameter seine Ausgabe ändern, was er schreibt. Eingebaut
sind unter anderem:

| Familie | Arten |
|---|---|
| Quellen und Weichen | `source.documents`, `route.file`, `route.rule` |
| Text | `text.compose`, `text.chunk`, `read.pair` |
| Sehen | `vision.describe`, `vision.analyze`, `vision.structure` |
| Sprachmodelle | `llm.extract`, `llm.classify`, `llm.review`, `llm.crosscheck` |
| Attribute | `attr.regex`, `attr.lookup`, `attr.derive`, `store.attributes` |
| Dokumentgraph | `docgraph.link`, `docgraph.assemble`, `embed.evidence` |
| Veröffentlichen | `store.item` (Text und Vektor eines Item-Typs), `embed.visual` |
| Menschliche Prüfung | `human.review`, `human.attributes` |

Plugins steuern weitere Arten in ihrem Namensraum bei (`pdf:extract`, `pdf:blocks_ocr`,
`office:sections`, `image:extract`, …). Einmal registriert, unterscheidet die Engine sie nicht
von eingebauten; sie ruft sie über `POST /run` am Plugin auf.

Seh-Steps lesen **Eigenschaften, keine Typen**: Ihr Eingang ist als `ANY_VISUAL`,
`ANY_DESCRIBED`, `ANY_PART` oder `ANY_ITEM` erklärt, der konkrete Typ ergibt sich aus der
Topologie. Ein Crop aus einer PDF und ein Foto aus dem Bild-Plugin beschreibt derselbe Step.

### Ports: der Gegenstand oder seine Wörter

Eine Kante sagt, was sie bringt:

| Port | Konstante | Bedeutung |
|---|---|---|
| `in` | `nodes.P_IN` | das Item selbst (seine Bytes, seine Adresse) |
| `items` | `nodes.P_ITEMS` | Items eines Typs, den der vorige Step erzeugt hat |
| `text` | `nodes.P_TEXT` | der **Elementtext** des Items: sein Text unter dem Schlüssel des vorigen Steps |

Ein Elementtext (im Code `reading`) ist der Text eines Items, wie ein bestimmter Step es gelesen
hat. Eine Seite kann drei haben: die Textebene der PDF, eine Tesseract-Lesung und eine
VLM-Lesung. `text.compose` führt Lesungen zu einer zusammen; `read.pair` verbindet Wörter und
Dinge, die von verschiedenen Steps kommen. Unter gleich weiten Lesungen nimmt ein Merge die,
deren Kante zuerst rangiert (`pipeline_edges.precedence`, Gleichstand nach Kantenordnung). So
lässt sich „die VLM-Lesung gewinnt auf Seiten, die Tesseract schwach las“ ohne Code ausdrücken.

Beide Textarme einer Zusammensetzung kommen als Lesung an (`text`), nie als Gegenstand (`in`).
Sonst wartete jede Seite auf das Ergebnis eines Arms, in den die Weiche sie nie geschickt hat.

Eine Dateiart-Weiche ist eine Tabelle über einen Fakt (`plugin | content_type | extension`,
`mpa_corpus.file_routes`), und ein Step darunter ist nach seinem Ausgang geschlüsselt
(`port_key`). Kommt in einem Zweig eine Dateiart hinzu, rechnet kein anderer Zweig neu.

### Prüfung und Warnungen

`graph.validate()` lehnt Graphen ab, die die Engine nicht rechnen kann; `graph.warnings()`
markiert Graphen, die zwar laufen, aber vermutlich nicht wie gemeint (ein unverbundener Ausgang,
zwei rivalisierende Teilungen, ein Sehmodell auf der untersten Stufe). Ein Problem steht an der
Karte, die es betrifft (`graph.problem_nodes`), und ein Modellname, den kein Dienst anbietet,
färbt die Karte rot (`models.model_warnings`) — das warnt, es lehnt nicht ab.

## Step-Keys und Fingerprints

Jeder Node bekommt einen Fingerprint:

```text
step_key = sha256(kind, ausgabewirksame Parameter, sortierte step_keys der Vorgänger
                  [, plugin_id@Knotenversion])[:16]
```

(`graph.step_key`). Jede abgeleitete Zeile trägt den `step_key` des Nodes, der sie erzeugt hat.
Daraus folgt:

- Zwei Pipelines, die sich einen Step teilen, teilen sein Ergebnis.
- Ein geänderter Prompt oder Standardwert ergibt einen **neuen** Step; die alten Ergebnisse
  bleiben, ein Rückweg kostet nichts.
- Einen Node verschieben, umbenennen oder seine Batch-Größe ändern kostet nichts: Diese
  Parameter sind nicht ausgabewirksam.

Bei einer Plugin-Art geht `plugin_id@version` in den Fingerprint ein, denn der Code eines Steps
bestimmt seine Ausgabe so sehr wie sein Prompt. Die Version ist die **eigene des Nodes**
(`plugin.node(version=)`, `NodeType.version`), wenn er eine nennt, sonst die des Plugins. Die
Plugin-Version bewegt sich mit jeder Manifeständerung; eine Version je Node verhindert, dass
unbeteiligte Steps neu rechnen. Wer den Code eines Steps ändert — auch in einem geteilten
Helfer —, setzt dessen Version (`test_a_node_is_keyed_by_its_own_version.py`).

`tests/test_step_contract.py` friert die Fingerprints aller Node-Arten ein. Ein geänderter
Prompt, Standardwert oder eine geänderte Hash-Regel macht ihn rot, die neue Konstante steht im
Diff. Das ist wichtig, weil ein stilles Umschlüsseln unsichtbar ist: Die Zeilen bleiben, die
Abfragen suchen unter neuen Schlüsseln, und der Korpus liest sich leer, ohne dass irgendwo ein
Fehler entsteht.

Modell-Tags (`@name`, `mpa_corpus.model_tags`) erlauben einem Node, statt eines Modells einen
Tag zu nennen. Aufgelöst wird beim Rechnen (`runner.Ctx.params`), nie im `step_key`; einen Tag
umzustellen rechnet also nichts neu. Einbettungsmodelle lassen sich nicht taggen: Ein
Vektorraum darf sich nicht unter seinem Index ändern.

### `{holdings}`: ein Prompt sagt, wessen Dokumente er liest

Jeder Prompt-Parameter darf `{holdings}` tragen, die Beschreibung des Bestands seiner Gruppe, die
auch die Recherche-Prompts tragen (`mpa_corpus.holdings`). Die mitgelieferten Vorgaben tun es,
und seit 2026-11-30 nennt keine mehr ein Institut oder eine Dokumentart („Du liest eine Seite
eines Dokuments.{holdings} …“). Anders als ein Modell-Tag gehört der Text zum Step-Key:

- `graph.save_graph` fragt den Kern nach dem Satz der Domäne (Port `holdings`; der Kern setzt
  die deutsche Beschreibung der Gruppe, sonst die englische, als „ Zum Bestand: ….“), rechnet
  die Schlüssel über den eingesetzten Prompt und legt den Text neben den Entwurf
  (`pipelines.holdings`). Der Node-Parameter behält den Platzhalter zum Bearbeiten.
- Ein Run übernimmt diesen Text mit seinem Graphen (`runs.snapshot`), und `runner.Ctx` setzt
  genau ihn ein; ein Schritt rechnet also mit dem, was sein Schlüssel sagt.
- Eine geänderte Beschreibung schlüsselt die Pipelines der Gruppe um (`holdings.rekey_domain`):
  jeder Entwurf wird neu gespeichert, der adoptierte Run der Domäne und der Run, den „Speichern“
  trifft, übernehmen den neu geschlüsselten Graphen. Es bewegen sich nur Schritte, deren Prompt
  den Platzhalter trägt; ein ohne ihn festgeschriebener Prompt behält seinen Schlüssel. Der
  Bestands-Editor zeigt vor dem Speichern, welche Schritte neu rechnen
  (`POST /api/groups/{id}/holdings/preview`, `PUT …/holdings`; den der Installation, den die
  Standard-Pipeline liest, unter `/api/holdings` beim globalen Admin, im Reiter „Installation“).
- `{holdings}` nimmt jeder Prompt an; jeder andere unbekannte Platzhalter hält den Graphen
  weiter auf. Geschweifte Klammern in einer Beschreibung werden runde, sie kann also nie als
  Platzhalter gelesen werden.

**Designbegründung.** Ein Einsetzen erst beim Rechnen, wie bei Modell-Tags, würde unter einem
Schlüssel still Ergebnisse aus verschiedenen Texten mischen. Eine geänderte Vorgabe schlüsselt
jeden Node um, der sich auf sie verlässt; bevor die neutralen Vorgaben ausgeliefert wurden,
haben Installationen deshalb die alten Texte in ihre Nodes geschrieben
(`tools/pin_prompt_defaults.py`, das beweist, dass sich kein Schlüssel bewegt). Der
Transkriptions-Node des PDF-Plugins hat aus demselben Grund seine Version behalten: seine
Vorgabe ist ein Parameter, und eine neue Version hätte die festgeschriebenen Nodes
umgeschlüsselt.

### Eine Kopie wird einmal analysiert, innerhalb ihrer Gruppe

Die Antwort eines Steps für ein Item ist eine Funktion seines Keys und dessen, was er liest. Ein
Step, der nichts als die Bytes der Datei liest, sagt das (`NodeType.answers_the_bytes`); jede
beigetragene Art tut es kraft des Vertrags, denn ein Plugin erfährt Adresse und Medientyp eines
Items und holt nur die Bytes und die Renditions des Kerns davon, nie einen Namen oder einen Pfad.
Für einen solchen Step fragt der Runner vor dem Executor `mpa_corpus.copies`
(`runner._with_copies`):

- **Zwillinge.** Die Kopien einer Datei sind die anderen Dateien mit demselben Eigentümer,
  derselben `content_revision`, demselben Medientyp und demselben vollen Digest. Das Item an
  derselben Adresse in einer Kopie ist der Zwilling des Items; eine Adresse ist die Kette aus
  (Typ, Position, Locator) von der Datei bis zum Item.
- **Abruf.** Ein Item, dessen Zwilling unter demselben Step-Key eine Antwort hat (jedes Outcome
  außer `attempt` und `error`), geht nicht an das Plugin. Die Antwort des Zwillings wird aus
  seinen Zeilen zu der Ergebniszeile zurückgebaut, die das Plugin geschickt hat, und durch
  `remote.apply_result` geschrieben, dieselbe Tür, durch die eine frische Antwort geht
  (`remote.recall`). Jede Datei behält ihre eigenen Items, Ids, Lesungen, Attribute und
  Renditions; ein Zitat in eine Kopie löst in die Kopie auf. Die Bytes einer Rendition werden
  unter dem eigenen Schlüssel der Kopie kopiert, nie geteilt, denn die Blobs einer Datei gehen mit
  ihrer Generation. Die abgerufene Zeile sagt, woher ihre Antwort kam (`detail.copy_of`), und
  trägt keine CPU des Plugins. Wo die Zeilen die Antwort nicht ganz sagen (mehr als eine
  Rendition, ein Item mit eigenen Bytes, eine Teilung, die der Step weder gemacht noch gelesen
  hat), wird das Item berechnet.
- **Ein Slice, zwei Kopien.** Zwei Kopien in einem Slice werden einmal berechnet; die zweite
  wird abgerufen, nachdem die erste geschrieben ist.
- **Vektoren.** `store.item` liest Namen (die Kontextzeile einer Passage nennt ihren Bericht) und
  ist darum kein solcher Step. Es übernimmt den Vektor eines Zwillings nur, wenn dessen
  veröffentlichter Text und Label genau den String ergeben, den dieses Item einbetten würde,
  unter demselben Modell (`runner._vectors_of_copies`).

Zwei Regeln machen es sicher:

- **Innerhalb eines Eigentümers, nie darüber hinweg.** Welche Dateien eine Antwort teilen dürfen,
  sagt der Kern (der Port `owner`: SQL, das den Eigentümer eines Projekts nennt,
  `projects.group_id`). Eine Kopie, die eine andere Gruppe hält, wird neu berechnet, auch wenn es
  dieselben Bytes sind, denn eine Antwort, die sofort da ist, verriete einer Gruppe in der
  Run-Ansicht und in ihrer Nutzung, dass eine andere Gruppe die Datei hält. Ein Chat-Upload (ohne
  Gruppe) hat keinen Zwilling, und eine Engine, deren Host keinen Eigentümer nennt, teilt nichts.
- **Eine Revision ist ein Kandidat, nie ein Beweis.** `content_revision` ist das Wort des
  Halters, und der Verzeichnis-Agent liest in seiner Voreinstellung nur die Größe und die ersten
  und letzten 64 KiB. Kandidaten werden ganz gehasht (blake2b, einmal je Generation,
  `file_digests`), und erst ein gleicher Digest macht zwei Dateien zu Kopien. Eine Datei, die
  niemand kopiert hat, wird dafür nie gelesen. Ein Digest wird für sich festgeschrieben, sobald er
  bekannt ist, und keine Transaktion ist offen, während die Bytes gelesen werden. *Warum
  (2026-12-18):* Ein Zwilling ist eine Datei, die eine andere Slice desselben Steps halten kann;
  in einer Transaktion mit der eigenen Datei der Slice gehasht, schrieben zwei Slices, deren
  Dateien einander Zwillinge waren, die beiden Digest-Zeilen in umgekehrter Reihenfolge, und
  Postgres brach eine von ihnen ab (sechs Deadlocks in zehn Minuten bei 99 Slices).

Guards: `test_a_copy_is_analysed_once_per_group.py`,
`test_two_slices_of_one_step_do_not_deadlock.py` (der Deadlock selbst auf Postgres).

**Begründung.** Ein Archiv, das aus Dateifreigaben gespiegelt wird, hält viele byte-gleiche
Kopien (ein Bericht abgelegt unter dem Auftrag, dem Kunden und dem Jahr), und jede Kopie bezahlte
die ganze Pipeline noch einmal. Die
Dateien zusammenzulegen hätte umnummeriert, worauf Zitate und abgeleitete Zeilen zeigen; der
Abruf je Step behält jede Id und spart nur die Berechnung. Der Medientyp gehört dazu, weil er
nicht in den Bytes steht und ein Plugin nach ihm teilt (derselbe Text ist als `.md` Markdown und
als `.txt` reiner Text).

## Runs: ein Run ist eine Version

Ein **Run** (`pipeline_runs`) ist eine Version einer Pipeline: Er speichert den Graphen, den er
rechnet (`graph`), und einen `graph_key` über Nodes, Kanten, Ports, Vorrang und Aspects. Der
Editor speichert einen Entwurf selbst; erst eine von zwei Aktionen lässt ihn rechnen:

| Aktion | Funktion | Wirkung |
|---|---|---|
| **Speichern** | `runs.revise` | schreibt den Entwurf in den Run der Pipeline (`runs.save_target`: der adoptierte Run, sonst der neueste). Was nur der alte Graph hielt, wird sofort aufgeräumt. |
| **Neuer Run** | `runs.start` | startet den Entwurf als Run neben den vorhandenen, zum Vergleich. |

Der adoptierte Run einer Gruppe ist ihr **Datensatz**: das, was Suche und Agent lesen. Er hält
sich selbst aktuell — er öffnet sich aus `stopped` wieder, wenn neue Dateien kommen, und lässt
sich nicht anhalten (die Bremse ist die Pause). Ein Run ist **durch**, wenn in seinem ganzen
Graphen nichts offen und nichts endgültig gescheitert ist, gezählt aus den Zeilen, nicht aus
`status`.

## Offene Arbeit wird geführt, nicht gezählt

Offene Arbeit wird **abgeleitet**: Ein Paar (Step, Item) ist offen, wenn unter dem Schlüssel des
Steps noch keine Ergebniszeile dafür existiert. Es gibt keine Warteschlange, die aus dem Takt
geraten könnte.

Das bei jedem Durchgang mit einer Abfrage nachzurechnen skaliert nicht, also führt die Engine
Buch:

1. Trigger auf jeder Tabelle, die die Ableitung liest, schreiben die betroffene Datei in
   `file_changes` (`mpa_corpus.changes`; `0` heißt „alles“). Eine neue Tabelle, die die
   Ableitung liest, braucht ihren eigenen `Watch`.
2. Der Rückstand-Faden (`mpa_corpus.backlog`) hält je (Run, Step) die offenen Items je Datei:
   Er wendet Deltas für geänderte Dateien an, kehrt in wachsenden Bereichen von Datei-Ids
   (`SWEEP_START`, `SWEEP_TARGET_S`) auf eigenen Fäden (`MPA_BACKLOG_SWEEP_THREADS`) und prüft
   täglich alles (`AUDIT_S`). Eine Änderung wird erst vergessen (`changes.ack`), wenn sie
   angewandt ist; ein Neustart übernimmt also, was der letzte Prozess gesehen, aber nicht mehr
   angewandt hat. Eine Entnahme, die `RESWEEP_FILES` (5.000) Dateien oder mehr nennt, wird nicht
   Datei für Datei erfragt: Jeder Step wird von seiner neuesten Datei an neu gekehrt und ist erst
   vollständig, wenn dieser Durchgang durch ist (ein laufender Durchgang beginnt von vorn).
   *Warum (2026-12-18):* Eine Neuberechnung von 12.128 Dateien war eine solche Entnahme, und ihre
   Deltas, ein Step nach dem anderen auf dem Faden des Stroms, ließen die Flotte zwanzig Minuten
   lang anlaufen; ein ganzer Durchgang über alle 86 Steps dauerte 221 s.
3. Der Scheduler liest nur Speicher. Eine Slice beansprucht ihre Dateien (`backlog.claim`) und
   schreibt auch ein leeres Ergebnis mit `settle` auf.

Ein **fertiger** Run (der übernommene, `done` oder `stopped`) wird mitgelesen, damit eine Datei,
die nach ihm ankommt, ihn wieder öffnet. Ein Neustart kehrt seine Steps nicht noch einmal: Ein
Step, der vollständig und ohne offene Arbeit war, hinterlässt eine Marke (`backlog_clean`: der
Digest seiner Anweisung und wann sein Kehren endete), und der nächste Prozess stellt ihn daraus
wieder her. Ein Step ohne Marke, mit anderer Anweisung oder mit einem Kehren, das älter als
`AUDIT_S` ist, wird gekehrt, und zwar nach jedem Step eines laufenden Runs. Der Strom nimmt
nichts, bevor der erste Durchgang des Planers jeden Step gelesen hat, und die Marken werden vor
jeder Quittung neu geschrieben: Ein Step, der Arbeit bekam, fallen gelassen wurde oder seine
Anweisung änderte, hat seine Marke verloren, bevor die Änderung vergessen wird.
*Warum (2026-12-18):* Auf der Installation im Haus waren die Steps des fertigen Runs die Hälfte
jeder Neuzählung nach einem Neustart, die beiden langsamsten Anweisungen darunter, rund 30
Minuten je Rollout, nur um zu erfahren, dass nichts offen war. Das Kehren einfach auszulassen
wäre falsch gewesen: Der Strom vergaß eine Änderung, sobald er sie nahm, und eine Datei, die ein
Prozess nahm und vor dem Anwenden starb, oder die genommen wurde, bevor die Steps des fertigen
Runs angemeldet waren, hätte den Run nie wieder geöffnet.

Was geschieht, wird gesagt: `backlog.status` steht in `scheduler.status`, mit Lebenszeichen,
langsamen Stücken samt Anweisung, langen Slices und neu gestarteten Fäden. Jede Zahl, die eine
Seite zeigt, kommt vom Zähler `backend.data.counts`, der aus einer frischen Zählung antwortet und
im Hintergrund neu zählt — eine Seite wartet nie auf ihre Zahlen.

## Der Scheduler

`mpa_corpus.scheduler` wählt Kandidaten (Run, Step) nach Priorität und lässt **Slices** laufen:
einen Stapel Items eines Steps.

- **Ressourcen.** Jeder Modelldienst, die CPU des Kerns und jedes Plugin ist eine Ressource
  (`scheduler._resource_of`). `MPA_SCHEDULER_WORKERS` Slices laufen nebeneinander;
  `MPA_SCHEDULER_CPU_SLOTS` begrenzt die eigenen Steps des Kerns und jedes Plugin.
- **Mehr als eine Slice je Step.** Eine Slice beansprucht die Dateien, aus denen sie ihre Arbeit
  nimmt (`backlog.claim`, ein Lease je Datei und je Fingerprint, zurückgegeben, wenn die Slice
  endet; `LEASE_S` fängt eine ab, die es nie tut). Eine Art, die Item für Item arbeitet
  (`NodeType.item_wise`: jede Plugin-Art, die kein Singleton ist, und die eingebauten `store.item`,
  `text.compose`, `route.file`, `attr.regex` und `attr.lookup`), darf
  dann bis zu `MPA_SCHEDULER_STEP_SLICES` Slices zugleich haben, jede auf Dateien, die keine andere
  hält; jeder Step bekommt seine erste Slice, bevor irgendein Step seine zweite bekommt. Die
  Obergrenze gilt je Step, also je Run: Zwei Pipelines, die sich den Fingerprint eines Nodes
  teilen (jeder Teiler, seit der Umbau sie behält), haben jede ihre eigene, die Leases bleiben
  geteilt, denn ein Fingerprint hat je Datei ein Ergebnis. *Warum (2026-12-20):* Je Fingerprint
  gezählt, nahm der Run, der zuerst begann, die ganze Obergrenze. Jede andere Art behält einen
  Schreiber je Fingerprint. Die Planungszeile des Steps
  (`sched.step_slices`) sagt, wie viele er hat und was die nächste verweigert hat (`ceiling`,
  `no_spare_work` mit dem Stand der Leases, `workers_full`, `resource_full`, `held`); das Log sagt
  es, wenn es sich ändert. Einer Slice werden Dateien für mehrere Stapel angeboten
  (`OFFER_FACTOR`), damit eine, deren erste Dateien sich als erledigt erweisen, ihren Stapel
  trotzdem füllt; sobald ihre Items gewählt sind, gibt sie jede Datei zurück, aus der sie keines
  nahm (`backlog.narrow`). *Warum (2026-12-18):* Bis zum Ende der Slice gehalten, zählten diese
  Dateien als gehaltene Arbeit, und `spare` verweigerte eine weitere Slice bei 453 offenen Items
  in 70 gehaltenen Dateien und 32 erlaubten Slices. *Warum:* Ohne Lease wurden zwei Slices eines
  Steps dieselben neuesten Dateien angeboten, und sie wählten dieselben Items; „ein Schreiber je
  Fingerprint“ stand dafür ein — und band die Zahl der Slices an die Zahl der Steps mit Arbeit,
  während Plugin-Pods und Slots stillstanden. Je Datei und nicht je Item, weil ein Plugin ein
  gelesenes Dokument je Prozess zwischenspeichert: Eine auf zwei Slices verteilte Präsentation
  würde zweimal geholt und gelesen. Zwei Slices, die an einer Ursache scheitern, werden einmal
  belastet (ein Fehler, der nach der Zulassung einer Slice angerechnet wurde, wird von ihr weder
  noch einmal angerechnet noch aufgehoben).
  *Warum diese eingebauten (2026-12-18):* Jede schreibt nichts über die Items und Dateien ihrer
  eigenen Slice hinaus, und was eine je Datei hält (`store.item` baut den Text einer Datei neu),
  baut die eine Slice neu, die die Datei hält. Auf der Installation im Haus warteten 383.000 Items
  hinter fünf Projektionen und einer Zusammenführung mit je einem Schreiber, und ein neu
  geschlüsseltes `route.file` leitete jede Datei in 3.045 Slices nacheinander neu. `attr.derive`,
  `store.attributes`, `docgraph.assemble` und `merge` setzen über Items hinweg zusammen und
  behalten einen Schreiber.
- **Ein Modelldienst nimmt eine Slice**, außer `MPA_SCHEDULER_SERVICE_SLICES` nennt ihn (als
  Dienst oder als GPU-Gruppe). Eine ist richtig für einen generativen Dienst, dessen Engine schon
  eine Slice füllt. Für einen Pooling-Dienst ist sie falsch: Die Embedding-Engine stand in 42 %
  ihrer Zehn-Sekunden-Fenster still, während vier Projektionen sich an ihrem einen Platz
  abwechselten.
- **Fäden in einer Slice.** `mpa_corpus.parallel.compute` bereitet auf dem aufrufenden Faden vor
  und schreibt dort, nur der Modellaufruf läuft im Pool; `MPA_STEP_PARALLELISM` setzt die Breite
  je Art (`{"*": 8, "vision.describe": 48, "store.item": 4, …}`). Ein Plugin bekommt eine
  Anfrage je Slice mit der Breite als `parallel`, und seine Fäden holen jede Datei einmal.
- **Die Breite folgt der Kapazität.** Die Breite eines Modellschritts entspricht dem, was seine
  Engine bündeln kann, nicht der Vorsicht. Einbettungen gehen in Stapeln zu `MPA_EMBED_BATCH_SIZE`
  mit `MPA_EMBED_PREFETCH` Stapeln Vorlauf. Die eigene Arbeit eines Plugins ist Python hinter einem
  GIL (PDFium zudem hinter einer Sperre), ein Plugin-Pod rechnet also mit etwa einem Kern, wie
  breit seine Slices auch sind: Sein Durchsatz ist Pods × Slices, und seine Breite bleibt schmal
  (pdf 4, office 2 im Chart) und bringt nur, was den GIL verlässt. *Warum (2026-12-18):* Bei
  Breiten von 24–48 und 99 Slices saß jeder beschäftigte pdf-Pod bei einem Kern, und die Abrufe
  der Fäden ertränkten die Inhaltstür.
- **Die Inhaltstür hat eigene Fäden.** `/api/content` ist asynchron; das Nachschlagen läuft im
  Pool der API (`MPA_API_THREADS`, Starlettes Vorgabe von 40 beim Start angehoben), die
  Übertragung in einem eigenen Pool (`MPA_CONTENT_TRANSFERS`). *Warum (2026-12-18):* Jedes Stück
  jedes Abrufs ging durch die 40, neben jeder synchronen Route; bei 99 Slices saßen die Plugins bei
  3 Millicores und warteten auf Bytes, und 64 Abrufe liefen in zehn Minuten in die Zeitgrenze.
- **Ein Planer.** Genau ein Prozess plant (`MPA_ANALYSIS_WORKER`).
- **Sichtbarkeit.** Der Streifen „Slot-Belegung“ der Laufansicht zeigt jede laufende Slice; der
  Knopf „Schritte laufen“ in der Kopfzeile listet die Schritte im Rechner hinter einem Popover, so
  behält die Kopfzeile ihre Breite. Ein Schritt hat auf jeder Fläche denselben Namen (Karte,
  Streifen, Laufliste, Panels): sein Label oder den Namen seiner Art, und wo dieser im Graphen
  mehrfach vorkommt, dahinter, woran er arbeitet, und wenn er sich dann noch wiederholt, eine
  Nummer (`lib/stepTitles`); nie seine Node-ID. Der Poll (`GET /api/pipelines/runs?pipeline=`)
  zeichnet nur die Pipeline auf dem Schirm, die anderen sind Zeilen der Auswahl; er trägt keine
  Slot-Historie und keine Live-Zusammenfassung eines Laufs. Der Streifen fragt
  `/api/pipelines/runs/{id}/slots` nach seinem Fenster, zusammengefasst auf etwa ein Pixel je Spalte
  (`binned_slots`, 800 Spalten), wenn Lauf oder Zoom wechseln, wenn eine laufende Slice endet und
  alle 30 s, und zeichnet einen Tooltip für alle Balken; die Zahlen eines Laufs kommen von
  `/api/pipelines/runs/{id}/summary`, wenn seine Zeile aufgeklappt wird.

### Fehlschläge und Warten

| Lage | Behandlung |
|---|---|
| Ein Step scheitert an einem Item | das Item bekommt ein Ergebnis mit `outcome="error"`; der Fehler ist eine Seite in der Laufansicht (`RunResultPanel`) und führt zu seiner Datei |
| Ein Step scheitert wiederholt | er geht nach hinten (`_failure_streak`, Wartezeit `STEP_BACKOFF_S` bis 30 min; eine Serie älter als `STREAK_STALE_S` wird vergessen) |
| Die Umgebung fällt aus (Dienst weg) | die Wartezeit wächst, nicht der Platz (`ENV_BACKOFF_S`, endet bei 5 min) |
| Ein Plugin ist nicht erreichbar | der Step wird ohne Item-Zeilen gehalten und meldet `cause`, `since`, `plugin` — nie `error` |
| Der Prozess eines Plugins endet unter einer Slice | die Verbindung ist abgerissen, nicht still geworden (`SliceCut.died`): Geliefertes wird geschrieben, die unfertigen Items werden Verdächtige (eine `attempt`-Zeile, nichts angerechnet), ein Verdächtiger geht in einer eigenen Anfrage an das Plugin, und ein Item, unter dem der Prozess `FATAL_DEATHS` (2) Mal endete, während es allein war, bekommt ein endgültiges `error`, das genau das sagt (`_SliceGuard.died`) |
| Der Einbettungsdienst lehnt einen Text ab | `store.item` teilt den abgelehnten Batch bis zum einzelnen Text (`embed.embed_each`), speichert die Vektoren, die zurückkamen, und erledigt das abgelehnte Item mit einem endgültigen `error` mit dem Satz des Dienstes; ein neuer Text des Items nimmt die Zeile wieder weg. Ein Batch, aus dem sich gar nichts einbetten ließ, wird mit einem Kontrolltext geprüft, und wird auch der abgelehnt, scheitert die Slice wie bisher |
| Ein Step wartet auf einen Eingang | `runner.NotReady`: kein Fehlschlag, keine Serie; gehalten für `WAIT_HOLD_S`, angezeigt als `waiting_for_input` |
| Ein Step braucht etwas Installiertes | `node(requires=)` nennt eine Fähigkeit; der Scheduler hält ihn mit `not_ready`, bis `capabilities.available` sie meldet |
| Ein Bild, das kein Sehmodell annimmt | kein Modell-Step fragt: bei einem PNG, dessen lange Seite mehr als `visuals.SLIVER_RATIO` (200) mal so lang ist wie die kurze, oder mit einer Seite 0, wirft `runner._png` `Unseeable`, und der Step erledigt das Item mit `unseen` (`"433x1"`) auf seine Weise: eine leere Aussage (describe, structure, review, link), `conflict` (crosscheck), `other` (classify), keine Tiefenlesung (analyze), Ergebnis `unseen` (`embed.visual`, das keinen Vektor zu speichern hat). Es zählt nicht als Antwort des Modells |

**Designbegründung.** Ein Bild, das größtenteils über den Rand seiner PDF-Seite hinaus platziert
ist, wird beim Zeichnen auf das Papier zugeschnitten, und übrig bleibt ein Streifen wie 433 × 1
Pixel. Der Bildprozessor der Qwen-VL-Familie lehnt jedes Bild jenseits von 200:1 ab (vLLM antwortet
400 „Failed to apply Qwen3VLProcessor“), bei jedem Versuch; das Item endete als endgültiger Fehler,
und der Lauf wurde nie fertig. Die Engine liest deshalb die Größe aus dem PNG-Kopf
(`visuals.unseeable`, ohne Bildbibliothek: die Engine öffnet kein Format), bevor irgendein Step einem
Modell ein Bild zeigt, und erledigt das Item ohne Modell. Jeder Step erledigt es so, wie er schon eine
Antwort erledigt, die nichts sagt: eine ungeprüfte Gegenprüfung ist ein Widerspruch, nie ein
Bestehen; eine Einstufung ohne Urteil geht über `other`. Ein solches Item setzt die Serie toter Antworten des Wächters nicht zurück
(`_SliceGuard.ok(answered=False)`): es sagt nichts darüber, ob das Modell antwortet. Die Abhilfe
sitzt in der Engine und nicht in der Messung des PDF-Plugins, weil dort nur den sichtbaren Teil zu
messen `V_FIGURES` bewegen und jede Abbildung neu beschreiben ließe.

**Designbegründung.** Ein Fehlschlag wird dem angerechnet, der ihn verursacht, nicht seinen
Nachbarn. Am 2026-12-17 lief ein Einbettungsdienst in float16 bei zwei von 128 Texten über und
beantwortete die Batches, in denen sie lagen, mit 400; `store.item` warf auf den Batch, der
Scheduler wartete und zog denselben Batch wieder, und neun Stunden lang wurde kein Vektor
geschrieben, während 126 gute Texte mit den zweien weggeworfen wurden. In derselben Nacht kam eine
Datei, die den Prozess des Plugins beendete, in jeder Slice wieder, weil ein Transportfehler mit
Absicht nie den Items angerechnet wird. Beides wird jetzt auf das Item eingegrenzt: eine Ablehnung,
indem der Batch halbiert wird, ein Prozessende, indem ein Verdächtiger allein gefragt wird. Keins von
beiden wird beim ersten Zeichen geglaubt. Eine Ablehnung zählt nur neben einer Antwort — ließ sich
kein Text eines Batches einbetten, entscheidet ein Kontrolltext, ob die Anfrage oder die Texte schuld
sind, sonst würde ein falsch eingerichteter Dienst jedes Item, das er sieht, als gescheitert
markieren. Ein Prozessende zählt nur, wenn das Item allein war, und zweimal: ein Prozess endet auch
aus Gründen seiner Maschine (eine Speicherspitze einer anderen Slice, ein Rollout), und die treffen,
was gerade läuft — dieselbe Überlegung, die `ocr_seats` eine Ebene tiefer bei einem abgestürzten
Tesseract anstellt. Eine Verbindung, die nur still wird, zählt nie: Stille ist ein langsames Item,
kein toter Prozess.

Eine menschliche Prüfung hält nichts an: `human.review` und `human.attributes` wenden eine
`default_decision` an und machen ungültig, was darunter liegt, wenn eine Person anders
entscheidet.

## Aufbewahrung und Aufräumen

- Steps, die aus jedem Graphen verschwinden, werden **in Ruhestand** versetzt, nicht gelöscht
  (`retired_steps`); nach `RETIRED_GRACE_S` (24 h) entfernt `graph.sweep_retired` ihre Zeilen.
  Gespeicherte Runs behalten ihre Zwischenstände.
- `retention.sweep` hält zwei Generationen der Items einer Datei.
- Was an einem Item hängt, geht **mit dem Item**, welcher Art es auch sei: Statements, Vektoren
  und visuelle Vektoren einer Art, die der löschende Prozess gerade nicht kennt, liegen ebenfalls
  in den allgemeinen Tabellen und werden mitgenommen (bis 2026-12-20 wurden sie übersprungen,
  und ein Löschen während der Abwesenheit eines Plugins ließ 1,1 Millionen Statements und
  0,6 Millionen Vektoren gelöschter Items zurück, unter IDs, die wiederkommen). Eine Datei mit
  beliebig vielen Items lässt sich löschen: Jede ID-Liste wird gestückelt, denn ein
  Postgres-Statement nimmt höchstens 65.535 Parameter. Zeilen, deren Item ohne sie gegangen ist,
  erreicht sonst nichts; `retention.orphans` (`tools/drop_orphaned_rows.py
  --dry-run|--apply`) zählt sie und nimmt sie weg.
- Die Teilung einer Datei bleibt, solange ein lebender Step sie hält. Ein Teiler, der eine
  Teilung übernimmt, lässt die Zeilen dem Step, der sie zuerst gemacht hat; deshalb löschte das
  Aufräumen eine übernommene Teilung mit ihrem stillgelegten Urheber und ließ das `out` des
  lebenden Teilers stehen: eine Datei, die als geteilt zählt und keine Teile hat (1.521 Dateien
  am 2026-12-20, nach einer Neuverschlüsselung des Plaintext-Steps). Jetzt gibt `gc` solche Teile
  an einen lebenden Teiler ihres Typs mit einer Antwort für die Datei weiter, bevor die Items
  gehen, und prüft unmittelbar vor dem Löschen noch einmal, denn das Entfernen der Texte dauert
  auf einem lebenden Bestand Minuten. Ein Zwilling ohne verbliebene Teile ist keine Antwort für
  eine Kopie. `retention.hollow_divisions` (im selben Werkzeug) findet, was so zurückblieb, und
  nimmt die Antwort weg, sodass der Step die Datei neu teilt.
- Ein Entwurf, der in seinen Run gespeichert wird, räumt sofort ab, was nur der alte Graph hielt,
  und Schlüssel verketten sich abwärts, sodass die neue Node-Version eines Plugins ihren ganzen
  Zweig neu verschlüsselt. Ein gespeicherter Entwurf behält die Schlüssel, mit denen er
  geschrieben wurde, sodass das Upgrade wirkungslos bleibt, bis er erneut gespeichert wird.
  `runs.revise_preview` (`tools/revise_pipelines.py --dry-run|--apply`) nennt jede Node, deren
  Schlüssel sich bewegt, und zählt, was die Überarbeitung abräumen würde, bevor etwas geschrieben
  wird.
- Beide Werkzeuge laden den Kern und die Plugins wie das Backend und verweigern, solange ein
  Graph eine Node-Art nennt, die der Prozess nicht auflösen kann (`graph.unknown_kinds`). Ohne
  die Plugins ist jeder Step eines Plugins unsichtbar, und eine Reparatur zählte eine
  zuversichtliche Null.
- Abschalten geht vor Löschen: `item_exclusions` schaltet den Kanal `text`, `vector` oder
  `visual` eines Items ab.
- Neu berechnet wird über die Pipeline (`…/recompute`); eine eigene Analyse-Einstellungsseite
  gibt es nicht.

## Aspects und Stufen

Ein **Aspect** ist etwas, das ein Step über eine Datei erschließt („wofür wird eine Datei
analysiert“). Steps erklären den Aspect, den sie bedienen (`plugin.node(aspects=)`, je Node
überschreibbar); Projekte, Ordner und Dateien sagen, welche Aspects sie wollen
(`projects.aspects`, `files.aspects`, aufgelöst in `file_aspects`).

- Eine Annotation ist ein **Deckel**: Ein Node rechnet für eine Datei nur, wenn einer seiner
  Aspects gewollt ist. Ohne eigene Erklärung erbt ein Node die Vereinigung seiner Abnehmer
  (`aspects.gates`).
- Die gespeicherte Spalte `pipeline_nodes.aspects` ist die **Erklärung**, nicht das Gate. Eine
  leere heißt nicht „rechnet immer“: In einem verdrahteten Graphen übernimmt der Node das Gate
  dessen, was er speist, und nur ein Node, den stromabwärts nichts begrenzt, ist ALWAYS. Das
  wirksame Gate ist `aspects.gates` (je Kanal `aspects.gates_for`), je Node als `gate` im Payload
  des Editors ausgeliefert; das ist zu lesen, nicht die Spalte.
- Die Kostenvorschau eines Entwurfs (`graph.cost_preview`, „Was kostet das?“ im Editor) zählt
  mit derselben Klausel: je verschobenem Schritt die Schätzung im Analyse-Umfang (`recompute`)
  und daneben die Obergrenze über jedes Element des Typs, als wäre kein Umfang gewählt
  (`recompute_ungated`). Keine der beiden folgt den Zweigen eines Routers; beide kommen vom
  Zähler (`backend.data.counts`, `counting`, solange eine Anweisung aussteht).
- Aspects stehen nie im `step_key` (einen Umfang zu ändern rechnet nichts neu), wohl aber im
  `graph_key`.
- Eine Klausel (`work._aspect_clause`) dient Zähler und Nenner; der Vektor-Kanal verengt den
  Text-Kanal.
- **Stufen** sind geordnete Aspects: `minimal < minimal-plus < standard < full`. Sie sind eine Einstellung der
  Installation (`aspects.LEVELS_SETTING`, bearbeitet im Stufen-Dialog), kein Code. `*` („Alles“)
  ist keine Stufe, sondern ein Platzhalter, den jeder Picker anbietet.

Die Standard-Pipeline nutzt vier Stufen:

| Stufe | Bringt hinzu |
|---|---|
| `minimal` | Textebene, Scans über Tesseract gelesen, jeder andere Text, den eine Datei trägt, Attribute; kein Sehmodell sieht ein Bild, kein Text wird eingebettet |
| `minimal-plus` | den Vektor jedes Textes, den `minimal` veröffentlicht, Seiten eingeschlossen; sonst nichts |
| `standard` | Passagen mit Vektoren, VLM-Lesung der Scan-Seiten, die Tesseract schwach las, Beschreibung eigenständiger Bilder |
| `full` | tiefe Lesung jeder Seite (`vision.analyze` → `mpa/analysis`) |

Auf der untersten Stufe sieht kein Modell ein Bild: Ein Node mit `vision_model`-Parameter darf
dort nicht laufen (`graph.vision_at`; Wächter
`test_no_model_looks_at_a_picture_at_the_lowest_level.py`). `tools/rebuild_standard_pipeline.py`
hält `minimal-plus` an dasselbe Versprechen.

**Warum `minimal-plus` eine Stufe ist und kein Schalter.** Ob eine Projektion einbettet, entscheidet
ihr `vector`-Aspect, nie ihr Parameter `embed`. Ein Parameter steht im `step_key`, ein Aspect
nicht: Mit dem Aspect behält eine Datei, die von `minimal` auf `minimal-plus` gehoben wird, den
Step, der sie veröffentlicht hat, und der zweite Durchgang rechnet die Vektoren und veröffentlicht
nichts erneut (Wächter `test_raising_minimal_embeds_and_publishes_nothing_again.py`). Bis
2026-12-19 trug die Seitenprojektion der Standard-Pipeline `embed: false`, das keine Stufe
erreichte, und eine flache Annotation an anderen Projektionen ließ deren Vektor dem Text bis
`minimal` folgen. So bettete `minimal` Abschnitte und Klartext ein, Seiten und Tabellenblätter
aber nicht. Der Umbau entfernt den Parameter und gibt jeder Projektion, die auf `minimal`
veröffentlicht, ihren Vektor ab `minimal-plus`. Den Parameter wegzunehmen gibt der
Seitenprojektion einmal einen neuen Schlüssel. Seiten sind etwa vier von fünf der Vektoren, die dazukommen.

Eine Dateiart, die ein Plugin teilt und für die die Standard-Pipeline keinen Zweig hat (Klartext
in einem Graphen, der vor dem Klartext-Plugin gezeichnet wurde), bekommt beim Umbau den Zweig,
den der Seed zeichnet, an einem eigenen Port des Datei-Routers. Einen neuen Schlüssel bekommen nur
der Router, der neue Zweig und die Attribut-Ableitung, die er speist.

Ein Projekt lässt sich ganz aus den Läufen nehmen (`projects.analysis_enabled`, in derselben
Klausel über `aspects.paused_sql`); gelöscht wird nichts.

### Eine Quelle legt den Umfang ihrer Dateien fest

Der Umfang einer Datei beginnt bei einer **Basis**, und Ordner fügen hinzu. Die Basis ist die des
Projekts (`projects.aspects`) — außer die Quelle der Datei hat eine gesetzt: die `files:`-Regeln
eines Verzeichnis-Agenten können sagen, wofür eine Datei analysiert wird (siehe
[Verzeichnis-Agent](./dir-agent#welche-dateien-und-wofur)), gespeichert als `files.source_aspects`
und nur vom Mirror geschrieben. Eine Funktion entscheidet (`aspects.base_of`), und `resolve_file`
wie die Vorschau (`preview_change`) lesen sie:

| Die Datei hat | Ihre Basis | Der eigene Umfang der Datei |
|---|---|---|
| keinen Umfang der Quelle | die des Projekts | fügt hinzu (wie immer; `[]` fügt nichts hinzu) |
| einen Umfang der Quelle, nichts Eigenes | die der Quelle (Label `source` in `file_aspects`) | — |
| einen Umfang der Quelle und einen eigenen | den eigenen (niedriger oder höher, `[]` = nichts) | ersetzt den der Quelle |

Ordner fügen in jeder Zeile hinzu. Der Umfang eines Projekts erreicht eine Datei mit Umfang der
Quelle also nicht, und eine Änderung daran zählt eine solche Datei in der Vorschau nicht mit; die
Projektseite sagt, wie viele es sind. „Wieder der Quelle folgen“ speichert `NULL` als eigenen Umfang
der Datei, deshalb unterscheidet `files.aspects` bei einer solchen Datei (und nur dort) `NULL` von
`[]`. Der Umfang der Quelle ist eine Vorgabe und keine Obergrenze: ein leerer verhält sich wie jeder
leere Umfang — ein nicht annotierter Schritt läuft trotzdem, eine Bitte geht trotzdem vorbei —, und
in der Ableitung ist nichts daran besonders; sie liest `file_aspects` wie zuvor.

## Bitten: eine Anfrage für ein Ding geht vor

Das Agenten-Werkzeug `request_analysis` (und der Bitte-Dialog) fragt nach einem Item oder einer
Datei (`mpa_corpus.demand`). Eine Bitte

- rechnet die Kette genau für dieses Ding und verbreitert sich nie
  (`work.pending_sql(ungated=True)`; die Vektor-Hälfte bleibt gegatet);
- hat keinen zweiten Ausführungsweg — sie rechnet dieselben Steps;
- geht vor, auch wenn die Pipeline pausiert (nur `models_paused` lehnt ab): Der Hintergrund
  tritt zurück (`scheduler.giving_way`), und ihre Aufrufe reisen in der Prioritätsklasse
  `demand`;
- wird neben ihren Zeilen vermerkt (`demands`, `item_demands`); der reguläre Run nimmt die Marke
  später zurück (`demand.release`).

## Domänen: eine Pipeline je Gruppe

Jede Gruppe kann ihren Bestand selbst analysieren. Eine Pipeline gehört einer **Domäne**
(`pipelines.domain`, `mpa_corpus.domains`): einer Gruppen-Id oder `None` für die Installation.
Je Domäne gibt es eine Primärpipeline, einen adoptierten Run und eigene Stufen (Einstellungen
mit Suffix `@<gruppe>`).

- Eine Pipeline rechnet nur die Projekte ihrer Gruppe und die in sie geteilten
  (`Runtime.domain_scope`).
- Live-Spalten und ungeschlüsselte Zeilen schreibt nur der adoptierte Run der eigenen Gruppe
  einer Datei (`domains.owns_file`).
- Eine Gruppe ohne eigene Pipeline **erbt** die Standard-Pipeline der Installationsdomäne. Eine
  eigene anzulegen (`POST /api/groups/{id}/pipeline`) kopiert die Primärpipeline, startet und
  adoptiert sie; `DELETE` führt zurück zur Standard-Pipeline.
- Die Standard-Pipeline bearbeitet nur der globale Admin.

## Weiterlesen

- `mpa_corpus/graph.py`, `nodes.py`, `work.py`, `runs.py`, `scheduler.py`, `backlog.py`
- [Datenmodell](./data-model) für das, was die Steps schreiben
- [Der Plugin-Contract](../plugins/contract) für die Art, wie Plugin-Steps aufgerufen werden
