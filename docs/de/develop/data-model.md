# Datenmodell

Im Zentrum des Datenmodells steht das Inhaltsmodell, und es hat eine Idee: **Alles ist ein
Item.** Eine Datei, eine Seite, eine Folie, eine ausgeschnittene Abbildung, ein Layoutblock, eine
Passage, eine Belegstelle, die tiefe Lesung einer Seite — jedes ist eine Zeile in `items` mit Typ,
Elternteil und Adresse. Text, Vektoren, Aussagen und Verknüpfungen hängen in eigenen Tabellen
an Items, jeweils geschlüsselt nach dem Step, der sie geschrieben hat.

## Das Inhaltsmodell: Items und Content-Types {#items-und-content-types}

Ein **Content-Type** (`mpa_corpus.content`) erklärt, welche Art Item es gibt: seine Id, seinen
Eltern-Typ, ob es zitierbar ist, ob es indexierbar ist, und die Form seines Locators (seiner
Adresse in der Datei). Plugins steuern Content-Types bei (`pdf/figure`, `office/section`,
`image/picture`, …); die Engine bringt einige eigene mit:

| Typ | Eltern | Zitierbar | Indexierbar | Was es ist |
|---|---|---|---|---|
| `mpa/file` | — | ja | ja | die Datei selbst |
| `mpa/page` | Datei | ja | ja | eine Seite eines geteilten Dokuments |
| `mpa/passage` | jeder Teil (`*part`) | nein | ja | ein überlappendes Textfenster; trägt in einer Text-RAG-Pipeline den Vektor |
| `mpa/evidence` | jeder Teil | nein | nein | eine Belegstelle, zusammengesetzt vom Dokumentgraphen |
| `mpa/analysis` | jeder Teil | nein | ja | die tiefe Lesung einer Seite durch ein Sehmodell |

Zwei abgeleitete Begriffe sind für die Suche wichtig:

- **Wo ein Item sitzt, sagt sein Typ.** Der Locator (`place`) ist typisiert; es gibt kein
  allgemeines `page_no` und kein `#page=`-Fragment. Eine Datei misst sich nicht in Seiten: Ihre
  Teile (`files.parts`, `part_type`, `native_chars`) sind das, wozu ihr Plugin sie teilt.
- **Die Trefferebene ist abgeleitet.** `content.is_passage(type)` sagt, ob ein Item als eigener
  Treffer angeboten wird: die flachste indexierbare Ebene einer Datei, nichts darunter. Eine
  Seite ist eine; ein Crop auf dieser Seite nicht — dieselbe Aussage wird nicht zweimal
  angeboten.

### Eine Tür: `items.make`

Items entstehen nur über `items.make`. Ein Satz Teile wird als Ganzes ersetzt; eine vorhandene
Teilung wird über ihre Adressen übernommen, sodass Item-Ids (an denen Zitate hängen) einen
erneuten Lauf überstehen. Ein Step, der eine Teilung übernimmt, schreibt trotzdem seine eigene
Lesung unter seinem eigenen Schlüssel (`items._adopt`) — sonst komponierten Leser still den
Leerstring.

## Tabellen

```text
 files ──< items ──< item_text          (Text eines Items, je Step)
   │        │  ├──< item_statements     (was ein Step über ein Item sagt)
   │        │  ├──< item_vectors        (Text-Embedding, je Step)
   │        │  ├──< item_visual_vectors (Bild-Embedding, je Step)
   │        │  └──< item_links          (caption_of, refers_to, interprets)
   │        └── parent_id -> items
   ├──< file_text           (zusammengesetzter Volltext, je Projektion)
   ├──< file_renditions     (die ganze Datei in anderer Form)
   ├──< file_attributes     (Fakten, die ein Step abgeleitet hat)
   ├──< file_field_values   (durchsuchbare Feldwerte, je Projektion)
   └──< file_aspects        (welche Aspects gewollt sind)
```

| Tabelle | Schlüssel | Zweck |
|---|---|---|
| `files` | `id` | eine Zeile je Datei (oder Ordner) eines Projekts: `project_id`, `parent_id`, `path_in_project`, `content_type`, `content_revision`, `aspects`, `source_aspects` (der Umfang, den eine Regel ihrer Quelle gesetzt hat, siehe [Pipeline-Engine](./pipeline-engine#eine-quelle-legt-den-umfang-ihrer-dateien-fest)), `parts`, `part_type`, `native_chars`, `file_size` |
| `items` | `id` | Typ, `file_id`, `file_version`, `parent_id`, `ordinal`, `locator` (JSON), erzeugender `step_key` (NULL = strukturell), `blob_ref` |
| `item_text` | `(item_type, item_id, step_key)` | der Text eines Items, wie ein Step ihn veröffentlicht hat; `label` (was sein Erzeuger schon wusste, etwa eine Kontextzeile), `indexed` (steht die Zeile im FTS), `source_step` (wessen Lesung es ist), `text_key` |
| `item_statements` | `(item_type, item_id, step_key)` | Lesungen, Beschreibungen, strukturierte Extraktionen, Prüfurteile; `role`, `verdict`, `detail` |
| `item_vectors` | `(item_type, item_id, step_key)` | Text-Embedding mit `model` und `dim` |
| `item_visual_vectors` | `(item_type, item_id, step_key)` | Bild-Embedding |
| `item_links` | `(step_key, from, to, kind)` | Beziehungen zwischen Items: `caption_of`, `refers_to`, `interprets` |
| `file_text` | `(file_id, file_version, step_key)` | der zusammengesetzte Text einer ganzen Datei |
| `file_renditions` | `(file_id, file_version, kind, step_key)` | etwa eine durchsuchbare PDF-Kopie oder eine aus `.doc` erzeugte `.docx`; `live` markiert die, die der Leser bekommt |
| `file_digests` | `(file_id, file_version)` | der blake2b der Bytes einer Datei, einmal je Generation gehasht und nur für eine Datei mit einer Kandidaten-Kopie: was zwei Dateien als Kopien beweist (siehe [Pipeline-Engine](./pipeline-engine#eine-kopie-wird-einmal-analysiert-innerhalb-ihrer-gruppe)) |
| `file_attributes` | `(file_id, step_key, key, ordinal)` | Fakten, die ein Step über eine Datei abgeleitet hat (Kunde, Datum, Jahr …) |
| `file_field_values` | `(file_id, field, step_key, ordinal)` | die projizierten, filterbaren Werte; `num` für numerisches Sortieren und Bereiche |
| `step_results` | `(step_key, target_kind, target_id)` | eine Zeile je Item, das ein Step abgeschlossen hat, mit dem `outcome`-Port, durch den es ging; `ms` seine Wanduhrzeit, `cpu_ms` die CPU-Zeit, die es gekostet hat (was ein Plugin meldet plus was der Kern dafür aufwendet, NULL, wo nichts gemessen wurde; nie Teil eines Schlüssels); `file_id` die Datei, um die es in der Zeile geht, von der Datenbank eingetragen (siehe unten) |
| `pipelines`, `pipeline_nodes`, `pipeline_edges`, `pipeline_runs` | | die Graphen und ihre Versionen, siehe [Pipeline-Engine](./pipeline-engine) |
| `file_changes` | `id` | Änderungsstrom für den Rückstand, vergessen, sobald angewandt |
| `backlog_clean` | `(run_id, node_id)` | ein Step eines fertigen Runs, ohne offene Arbeit gekehrt: Digest seiner Anweisung und wann; ein Neustart stellt ihn daraus her, statt zu kehren |
| `item_exclusions` | | abgeschalteter Kanal `text`, `vector` oder `visual` eines Items |
| `demands`, `item_demands` | | Analyse-Bitten und die Zeilen, die sie markiert haben |

`retention.sweep` hält von allem rund um ein Item zwei Generationen; ältere Generationen fallen
je Datei weg. Die vorige Generation bleibt unter ihrer Adresse lesbar, damit ein Zitat, das auf
sie zeigt, noch aufgelöst wird; die Suche antwortet aber nur aus der aktuellen Generation einer
Datei: ändern sich die Bytes auf der Freigabe, hat die Datei keine Treffer, bis ihre neue Fassung
geteilt ist.

### Texte über ihren Schlüssel vergleichen

`item_text` und `item_statements` tragen eine erzeugte Spalte `text_key` (Postgres: `md5` des
Textes; SQLite: der Text; leer = NULL). „Ist dieser Merge noch aktuell?“ wird über Schlüssel
beantwortet, nie über das Lesen von Texten (`pick_sql(keyed=True)`); eine Zählung liest keinen
Text.

### Ein Step-Ergebnis kennt seine Datei {#result-file}

Jede Seite, die Ergebnisse einer Pipeline zeigt, bleibt bei den Dateien der Domäne ihrer
Gruppe, und eine Zeile in `step_results` nennt ein Item, keine Datei. Bis Dezember 2026 wurde
die Datei je Zeile nachgeschlagen, eine korrelierte Unterabfrage in `items` für jede Zeile, die
eine Zählung berührte. Die Kantenzahlen eines offenen Editors zählen je Ausgangsport alle fünf
Sekunden, und auf einem Produktionskorpus (3,7 Millionen Ergebnisse, 4,7 Millionen Items) war
diese eine Anweisung 70 % der gesamten Zeit, die die Datenbank in 52 Tagen aufgewendet hat.

Die Datei ist jetzt eine Spalte, `step_results.file_id`, hinter dem Index `(step_key, outcome,
file_id)`. Ein Item wechselt nie seine Datei, und ein Ergebnis wird mit seinem Item gelöscht,
also steht die Antwort fest, wenn die Zeile geschrieben wird. **Die Datenbank trägt sie ein,
nicht die Schreiber**: ein Trigger füllt sie bei jedem Insert, der sie leer lässt
(`mpa_corpus.result_files`; Postgres, bevor die Zeile geschrieben wird, auch beim Upsert über
eine ältere Zeile, SQLite gleich danach), so wie der Änderungsstrom die Datei einer Zeile
nennt. Der Kern hat viele Schreiber, und einer, der die Spalte vergäße, ließe seine Ergebnisse
still von jeder Seite verschwinden. Der Trigger des Änderungsstroms auf `step_results` nennt die
Spalten, auf die er feuert, und lässt `file_id` aus, sodass das Eintragen dem Rückstand keine
Datei nennt.

Zeilen von vor der Spalte werden einmal im Hintergrund gefüllt, von dem Prozess, der plant: in
Stapeln entlang des Primärschlüssels, jeder für sich committet, und auf Postgres an Zeilen
vorbei, die ein Slice gesperrt hält (`SKIP LOCKED`), sodass das Nachtragen nie auf einen Slice
wartet. Eine Zeile, deren Item fort ist, behält NULL, das kein Scope enthält, wie zuvor.

Die Indexschleife stellt jedem Blob-Schlüssel, den sie auflistet, eine ähnliche Frage: Gehört
er einer Datei, einer Rendition oder einem Item? Früher las sie dafür alle drei Spalten ganz,
bei jedem Durchgang (5,1 Millionen Zeilen alle zwanzig Sekunden); jetzt fragt sie je
Schlüssel, über partielle Indizes auf `files.storage_ref`, `file_renditions.blob_ref` und
`items.blob_ref`, und nur nach Schlüsseln, die sie in der letzten Stunde nicht schon als
vergeben gesehen hat (`mpa_corpus.blob_refs`).

### Eine Schreibweise für jeden Text {#one-spelling}

Dasselbe Zeichen erreicht den Speicher in mehreren Gestalten, und eine
Stichwortsuche findet nur die Gestalt, die man ihr gibt. Gemessen an einem
Produktivbestand im Dezember 2026 gibt es fünf Klassen; das gemeldete
Umlautproblem ist eine davon:

| Klasse | Wie sie ankommt | Gespeichert als |
| --- | --- | --- |
| Symbol-Schriften (Word, viele PDF-Erzeuger) | `U+F073`, `U+F065`, `U+F044` | σ, ε, Δ |
| Ligaturen | `Einﬂuss`, `Oberﬂäche` | Einfluss, Oberfläche |
| Die freistehenden Akzente von pdfTeX | `K¨uhl` | Kühl |
| Doppelgänger | `∆K`, `µm`, `ϕ`, `℃`, `𝜎` | ΔK, μm, φ, °C, σ |
| Schäden | `PrÃ¼fung`, C1-Steuerzeichen, weiche Trennstriche, eine als Shift-JIS gelesene Arbeitsmappe (`ｵm`) | Prüfung, entfernt, μm |

`mpa_corpus.spelling.spell` repariert alle fünf: ftfy für die
Kodierungsschäden, ausdrückliche Tabellen für den Rest, am Ende NFC. Die
Funktion ist idempotent.

**Eine als Shift-JIS gelesene Arbeitsmappe.** Manche Arbeitsmappen enthalten
Zellen, die ein Programm in Windows-1252 schrieb und etwas als Shift-JIS las,
neben korrekt getippten Zellen. Ein einzelnes Byte wurde zu einem
Halbbreiten-Katakana (µ→ｵ, °→ｰ, Ä→ﾄ, ß→ﾟ); ein kleiner Buchstabe mit Akzent
verband sich mit dem Byte danach zu einem Kanji oder einem Private-Use-Code
(`ä`+`n`→舅). Beides wird rückgängig gemacht, aber nur in einem Text mit einem
Halbbreiten-Katakana, dessen sämtliche Kana und Kanji sich in einen
Akzentbuchstaben und das Zeichen danach zurückführen lassen. Echtes Japanisch
besteht diese Probe nicht: Kana und die gängigen Kanji beginnen mit anderen
Bytes. Ein ü begann ein Paar, das Shift-JIS nicht kennt, und ging als U+FFFD
verloren; das lässt sich nicht rückgängig machen.

**Wo Text geschrieben wird.** Dort, wo die eigenen Worte eines Schritts
hereinkommen: `items.make` (Text und Label jedes erzeugten Items), die Lesung
eines Plugins zu einem bestehenden Item (`executors/remote.py`) und die Aussage
eines Modells (die Sehschritte, die Tiefenlesung). Eine Kopie wird nie noch
einmal geschrieben. Ein Merge und eine Projektion sind fertig, wenn ihr
`text_key` dem ihrer Eingabe gleicht; eine anders geschriebene Kopie wäre also
nie fertig. Aus demselben Grund bleibt Text, der vor dieser Schreibweise
gespeichert wurde, wie er ist, bis sein Schritt neu rechnet. PDF- und
Office-Plugin haben mit dieser Änderung ihre Versionen erhöht, ihre Seiten,
Abschnitte, Folien und Blätter werden also neu berechnet.

**Was der Text allein nicht entscheidet.** Ein ´ vor einem Buchstaben ist so
oft ein Apostroph (`t´s`) oder ein Strich (`γ´`) wie ein Akzent. Ein `£` ist
ein Pfundzeichen, außer seine Schrift ist Symbol, dann ist es ≤. Solche Fälle
entscheidet das Plugin, das die Glyphen sieht
([PDF-Plugin](../plugins/reference-plugins.md#pdf-plugin),
[Office-Plugin](../plugins/reference-plugins.md#office-plugin)). Die eigenen
Regeln des Kerns sind nur die, denen keine andere Lesart widerspricht: ein
freistehendes ¨ vor einem Vokal und Codes aus dem privaten Bereich von Symbol
(U+F0A7 ist der Wingdings-Punkt, mit dem Word seine Listen zeichnet).

**Die Seite der Anfrage.** Eine Anfrage wird von derselben Funktion geschrieben,
bevor sie auf den Bestand trifft
([Suche und Retrieval](retrieval.md#die-stichwortleiter)). Der lose Abgleich der
Leser faltet dieselben Doppelgänger, der PDF-Leser zusätzlich die privaten Codes
von Symbol. `test_text_is_spelled_one_way.py` hält die Tabellen in Engine,
Plugin-SDK und Leser gleich.

## Lesungen, Elementtexte und Projektionen

Ein Step, der ein Item liest, schreibt eine **Lesung** (Elementtext) unter seinem eigenen
`step_key`. Ein Merge (`text.compose`) wählt unter Lesungen; unter gleich weiten gewinnt die,
deren Kante den höheren `pipeline_edges.precedence` hat. Ein Merge ist aktuell, wenn er zu
seinen Eingängen passt (`C_COMPOSED`, verglichen über `text_key`).

Eine **Projektion** ist das Ende eines Zweigs: `store.item` veröffentlicht Text und Vektor eines
Item-Typs für eine Pipeline. Jede Pipeline hält ihre eigene Projektion — der `step_key` gehört
zum Schlüssel von `item_text`, `file_text` und `file_field_values` (`work.projection_step`) —,
sodass sich zwei Pipelines auf denselben Dateien nebeneinander vergleichen lassen. Text
veröffentlichen **ist** der Volltextindex; einen eigenen Indexschritt für Fundstellen gibt es
nicht.

Die **Live**-Projektion (Zeilen mit leerem `step_key`, `live`-Renditions, Spalten an `files`)
schreibt nur der adoptierte Run der eigenen Gruppe einer Datei. Wer lesen will, ohne einen
Datensatz zu nennen, liest die Live-Projektion.

## Was über eine Datei bekannt ist

Fakten über eine Datei werden abgeleitet, nicht von Hand gepflegt: Steps schreiben
`file_attributes`; `store.attributes` projiziert sie in `file_field_values` und Spalten. Ein
Feld entsteht auf drei Wegen — als Erklärung (`declares_fields`), als Frage (`ask`), als
Ableitung (`attr.derive`) —, und Felder gehören dem Datensatz (`fields.catalog(pipeline)`, Typen
`string | text | int | date | enum | multi`, Plugin-Felder mit Namensraum). `/api/filters` ist
die Registry, die der Browser liest; sortiert wird nach `name`, `length` oder `field:<id>`.

### Vokabularwerte und ihre Schreibweisen

Eine geschlossene Werteliste steht in der Tabelle `vocabulary` (`group_name`, `abbreviation` =
der Wert, `label`, `icon`); ein Feld nennt die Gruppen, aus denen es Werte nimmt (Zelle
`vocabulary`, `fields.vocabulary_groups`). Der Wert ist die kanonische Schreibweise.

Die Referenzdateien laden die Werte: `PUT /api/import/reference/mdb_<gruppe>.json`, dann `POST
/api/import/reference-reload`. Eine Zeile ist Wert und Bezeichnung nach Position.
`GET /api/import/reference/mdb_<gruppe>.json` exportiert eine Gruppe in derselben Form, die
Liste lässt sich also außerhalb des Werkzeugs bearbeiten und wieder laden.

Andere Schreibweisen eines Werts (eine Werkstoffnummer neben dem Kurznamen, ein Handelsname)
stehen an einer Stelle, in den [Suchringen](./retrieval#suchringe) der Gruppe, in deren Kontext
eine Anfrage läuft (seit 2026-12-04): Ein Ring mit einem Mitglied, das einem Wert einer
Vokabulargruppe gleicht, macht jedes Mitglied dieses Rings zu einer Schreibweise dieses Werts.
Rollen spielen für diesen exakten Vergleich keine Rolle; für die Suchleiter behalten sie ihre
Bedeutung. Ein Resolver liest sie, `mpa_corpus.vocabulary` (`canonical`, `aliases`,
`spellings`); er vergleicht Schreibweisen gefaltet und ohne Trennzeichen (`wnorm`, derselbe
Schlüssel wie bei den Werkstoffringen) und hält je Gruppe und Vokabulargruppe, bis ein Ring
gespeichert oder das Vokabular neu geladen wird. Die Engine bekommt die Ringe vom Host
(`runtime.Runtime.rings`): die eigenen der Gruppe, sonst die der Installation, sonst die
mitgelieferten. Schreibweisen wirken nur zur Anfragezeit, kein Step-Key bewegt sich:

- ein Filter (Badge der Leiste und Abfragesprache) erweitert einen angefragten Wert um alle seine
  Schreibweisen, ein Ringmitglied findet also Dateien, die unter dem Wert gespeichert sind, und
  umgekehrt (`shared.spelled`, das auch die gespeicherten Schreibweisen desselben Schlüssels
  nimmt, weil Ringmitglieder kleingeschrieben sind);
- Facettenzählungen fassen gespeicherte Schreibweisen unter ihrem Wert zusammen, ein Eintrag je
  Wert;
- `llm.extract` nennt die anderen Mitglieder des Rings eines Werts neben ihm nur, wenn der
  Knotenparameter `show_aliases` an ist, aus den Ringen der Gruppe der Pipeline. Das Einschalten
  ändert den Prompt und damit den Step-Key; aus (die Vorgabe) bleibt der Parameter außerhalb des
  Fingerprints (`Param.keyed_when_set`). Die Mitglieder werden zur Laufzeit gelesen und gehen
  nicht in den Schlüssel ein: eine Änderung an einem Ring rechnet keine Extraktion neu.

Ein Ring, der zwei Werte derselben Vokabulargruppe enthält, gilt für diese Gruppe nicht, sonst
würden seine Zählungen zwei Werte zusammenlegen. Der Ring-Editor markiert einen solchen Ring beim
Speichern (`rings.clashes`, `warnings` von `GET/PUT .../search-rings`); gespeichert wird er
trotzdem.

Vom 2026-11-30 bis 2026-12-04 waren die Schreibweisen Vokabular-Aliasse, eine Tabelle
`vocabulary_aliases`, geladen aus einer Liste `aliases` in den Referenzdateien. Die Tabelle ist
weg: Beim ersten Start nach der Änderung verschiebt jede Datenbank ihre Zeilen in die Ringe der
Installation (je Wert mit seinen Aliassen ein `synonym`-Ring, jedes Mitglied `both`, an einen
dortigen Ring mit gemeinsamem Begriff angefügt), loggt, wie viele es waren, und löscht die
Tabelle (`rings.move_vocabulary_aliases`, SQLite und Postgres). Eine Referenzdatei, die noch einen
Schlüssel `aliases` hat, lädt ohne ihn und loggt eine Warnung.

Die Vokabularwerte selbst gelten für die ganze Installation.

## Die drei Pflegestellen des Schemas

Das Schema wird an drei Stellen gepflegt, mit Absicht:

| Datei | Rolle |
|---|---|
| `python/app/backend/data/store/db_sqlite.py` (`SCHEMA`) | das vollständige SQLite-Schema des Kerns, samt Zugangstabellen und `HOST_WATCHES` |
| `python/app/backend/data/store/db_postgres.py` (`PG_SCHEMA`) | dasselbe für Postgres; jede `INSERT OR REPLACE`-Tabelle braucht einen Eintrag in `_UPSERT_PK`; Spalten mit Bytes oder Datei-Ids sind `BIGINT` (`WIDENED_COLUMNS`) |
| `python/corpus-pipeline/src/mpa_corpus/store/schema_sqlite.sql` | das Schema der Engine: eine echte Teilmenge des Kern-Schemas, für einen Kern ohne eigenes |

Die Zugangstabellen (`access_groups`, `group_members`, `project_shares`, `projects.group_id`)
gibt es nur in den Kern-Schemata; die Engine weiß nichts über Personen.

Eine **Migrationskette gibt es nicht.** `ensure_schema()` läuft bei jedem Start und legt an, was
fehlt; es ist idempotent. Eine bestehende Postgres-Datenbank wird beim Start nach dem Katalog
verbreitert. Kommt je wieder eine Migrationskette, braucht eine neue Spalte einen
`PRAGMA table_info`-Wächter.

::: warning
Wer eine Tabelle hinzufügt, die die Ableitung offener Arbeit liest, legt dafür einen `Watch` an
(`mpa_corpus.changes`, `db_sqlite.HOST_WATCHES` für Kern-Tabellen). Sonst erreichen Änderungen
an ihr den Rückstand nicht, und Arbeit bleibt bis zur täglichen Prüfung unsichtbar.
:::

## Datendateien in der Entwicklung

| Pfad | Inhalt |
|---|---|
| `data/mpa.db` | der SQLite-Index; erzeugt und reproduzierbar (`python tools/corpus_cli.py ingest`) |
| `data/agent_checkpoints.db` | LangGraph-Checkpoints, getrennt vom Index |
| `.env` | Secrets wie `MPA_AUTH_PEPPER` (gitignoriert) |
