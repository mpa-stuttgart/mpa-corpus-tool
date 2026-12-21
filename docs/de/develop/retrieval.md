# Suche und Retrieval

Die Suche bedient zwei Kunden: Menschen (Suchfeld und Filter in der Bestandsansicht,
`GET /api/search`) und den Recherche-Agenten (seine Werkzeuge `search` und `search_document`).
Beide lesen dieselbe Projektion desselben Datensatzes, durch dieselbe Maskierung nach Gruppe und
Projekt. Der Agent bekommt zusätzlich **hybrides Retrieval**: einen Stichwortarm und je Kanal,
den die Pipeline erklärt, einen Vektorarm, fusioniert und von einem Cross-Encoder neu
geordnet.

## Überblick

```text
 Anfrage
   |
   +--> Stichwortleiter (FTS)         BM25 über item_text der Items auf Trefferebene
   +--> keyword:<typ>-Arme            FTS über Typen, die nach oben gemeldet werden (Tiefenlesungen)
   +--> items:<typ>-Vektorarme        einer je Vektorkanal, den der Graph erklärt
   +--> Bildarm                       Bildvektoren von Seiten / Crops, wenn erklärt
   |
   v
 RRF-Fusion nach Adresse und Signalfamilie (k = 60)  ->  Pool (z. B. 30, das Beste jedes Arms bleibt)
   |
   v
 Cross-Encoder-Reranking (der der Pipeline, sonst die Vorgabe des Hauses)  ->  beste Treffer für den Agenten
```

Die Suchart ist ein Pipeline-Parameter (`pipelines.retrieval`): `hybrid` (Vorgabe), `bm25` oder
`dense`. Fällt die Vektorseite aus — kaltes Einbettungsmodell, noch keine Vektoren —, fällt das
Retrieval auf die Stichwortleiter zurück und sagt das in seinen Hinweisen; eine Recherche
scheitert daran nicht.

## Die Stichwortleiter

Die Volltextsuche ist einmal und backend-neutral geschrieben, in
`backend/data/search/shared.py` (`run_ladder`), und ruft die backend-spezifischen Primitive über
einen Adapter:

| Backend | Adapter | Engine |
|---|---|---|
| SQLite | `search/adapters/sqlite.py` | FTS5 (`MATCH`, `bm25()`, `snippet()`), `unicode61 remove_diacritics 2` |
| Postgres | `search/adapters/postgres.py` | `pg_textsearch` von Tiger Data (BM25 `<@>`), Filter als `tsquery`, `ts_headline`, Vokabular `item_terms` ([unten](#der-postgres-index)) |

Die Leiter: Stoppwörter heraus → Stufe für Dateinamen und Auftragsnummern → entweder der
Platzhalter-Pfad (wenn die Anfrage `*` enthält) oder exakt → Sprachvarianten mit UND →
Varianten mit ODER. Die Variantenstufe läuft immer, denn Synonyme und Schreibvarianten stehen in
einem echten Korpus nebeneinander, und wer nur eine Schreibweise sucht, bekäme sonst nur deren
Teilmenge. Jede Stufe wird in einer Spur festgehalten, aus der die Oberfläche die Erklärung der
Suche zeichnet.

**Eine Anfrage wird geschrieben wie der Bestand.** `run_ladder`,
`search_pages`, `search_hybrid` und `embed_query` schreiben die Anfrage (und die
ausgeschlossenen Begriffe) vor allem anderen mit `mpa_corpus.spelling.spell`.
Mit derselben Funktion wurde der gespeicherte Text geschrieben
([Datenmodell](data-model.md#one-spelling)), daher findet ein eingefügtes `∆K`
das `ΔK` des Bestands und ein mit AltGr+M getipptes `µm` das `μm`. Die Aussage
einer Beleg-Suche, die Zahlen und Einheiten der Wertprüfung und die Faltung des
Vokabulars (`vocabulary.fold`) werden genauso geschrieben.

Die Leiter durchsucht nur Items auf **Trefferebene** (`content.is_passage`): Seiten, Folien,
Abschnitte — keine Crops oder Passagen darunter. Zeilen mit `item_text.indexed` falsch stehen
nicht im Index; ob eine Zeile im FTS steht, weiß die Zeile.

### Der Postgres-Index

Postgres sucht mit `pg_textsearch` (PostgreSQL-Lizenz), das im Datenbank-Image steckt
(`deploy/Dockerfile.postgres`); bis 2026-12-16 war es `pg_search` von ParadeDB, das unter der
AGPL steht. `backend/data/store/pg_fulltext.py` legt alles bei jedem Start an, wie das Schema:

- `item_text_bm25`, ein BM25-Index über `translate(text, '/', ' ')` der Zeilen mit
  `indexed = 1` — die Zeilen, die `items_fts` von FTS5 hält. Der Schrägstrich fällt weg, weil
  der Parser von Postgres `12.5/13.5` als Zahl und Pfad `/13.5` liest; FTS5 trennt dort.
- die Textsuch-Konfiguration `mpa_search`: `simple` (Kleinschreibung, kein Stemming, keine
  Stoppwörter) mit `unaccent` aus contrib davor, so dass der Index `schweissnahte` für
  „Schweißnähte“ hält, wie unicode61 `schweißnahte` hält. Anders als FTS5 schreibt es ß auch
  als ss, „Riß“ und „Riss“ sind also ein Wort. Jede Anfrage nennt die Konfiguration selbst.
- `item_terms`, jedes indizierte Wort einmal (ein Zeilen-Trigger fügt hinzu, nichts nimmt weg):
  was `fts5vocab` für SQLite ist — Tippfehler-Korrektur (`pg_trgm`, dann höchstens eine
  Änderung), Platzhalter im Wortinneren und die Wörter, für die ein Präfix steht.

Eine Stufe ist eine `tsquery` (`adapters/pg_query.py`). `<@>` bewertet Wörter und kennt kein
Präfix, und sein geordneter Gang durch den Index (Top-k, Block-Max WAND) ist nur schnell,
solange nichts anderes filtert. Darum plant `adapters/pg_vocabulary.py` jede Stufe: ein Präfix
geht als jedes indizierte Wort, für das es steht, in die bewerteten Wörter ein (höchstens 1.000,
dann die kürzesten, auch im Filter), die getippten Wörter zählen dreifach, und die `tsquery`
wird an den Zeilen geprüft, die der Gang liefert. Muss ein Treffer mehrere Teile erfüllen, führt
der Teil, den die wenigsten Zeilen halten (unter 2.000): nur seine Zeilen werden zerlegt. Eine
Sortierung, die nicht Relevanz ist, zählt jeden Treffer auf demselben Gang auf. Der Ausschnitt
ist `ts_headline` mit denselben Marken `>>`/`<<` wie `snippet()` von FTS5.

Gemessen gegen FTS5 auf denselben Seiten (42 Anfragen: Wörter, Komposita, Bezeichner,
UND-Anfragen): Die Trefferzahlen sind gleich, außer wo ß zu ss wurde; die ersten 10 überlappen
im Mittel zu 0,68 (Median 0,8), die ersten 20 zu 0,74 (0,8). Der Rest ist meist Reihenfolge
unter fast Gleichen: FTS5 bewertet ein Präfix als einen Begriff, BM25 hier summiert die Wörter,
für die es steht. Eine Anfrage braucht etwa 7 ms (Median) und höchstens rund 30 ms auf
zehntausend Seiten; eine Sortierung, die nicht Relevanz ist, braucht über Tausende Treffer eine
Sekunde und mehr, weil sie jeden Treffer zerlegt.

### Suchringe

Die Variantenstufe erweitert jeden Begriff um seine Schreibvarianten (ue/ü, ss/ß, die gefaltete
Form) und um **Suchringe**: Mengen austauschbarer Schreibweisen derselben Sache
(`backend/data/search/rings.py`, Tabelle `search_rings`). Ein Ring der Art `synonym` hält einen
Fachbegriff in seinen Sprachen und Kürzeln; ein Ring der Art `material` hält einen Werkstoff
unter seinen Normen und Ländern und wird ohne Leer- und Trennzeichen verglichen. Jedes Mitglied
hat eine Rolle: `both` löst den Ring aus und wird ergänzt, `input` löst nur aus (ein mehrdeutiges
Kürzel, das als Präfix-Platzhalter die Treffer fluten würde), `target` wird nur ergänzt. Ein
Mitglied aus mehreren Wörtern geht in einem Synonymring als Phrase in die Anfrage und löst nie
aus. Angewandte Erweiterungen stehen in den Hinweisen und in der Spur der Leiter.

Ringe sind eine Einstellung der Gruppe, aufgelöst wie die Stufen und die Recherche-Prompts: die
eigenen Ringe einer Gruppe, sobald sie welche gespeichert hat, sonst die der Installation; die
eigenen der Installation, sobald der globale Admin sie gespeichert hat, sonst die mitgelieferten
aus `python/app/seed/search_rings.json`. Ob ein Bereich eigene hat, sagt die Einstellung
`search_rings[@<gruppe>]`; eine leere eigene Liste bleibt also leer. Die Gruppe kommt aus dem
Zug (`access.GROUP`) oder der Anfrage, Agent und Oberfläche suchen also mit denselben Ringen.
Die Admins einer Gruppe bearbeiten sie im Reiter „Recherche“ der Gruppenseite (mit CSV-Import und
-Export), der globale Admin die der Installation im Reiter „Installation“ der Verwaltung (`GET/PUT
/api/groups/{id}/search-rings`, `GET/PUT /api/search-rings`). Ein übersetzter Bereich wird
`CACHE_S` lang gehalten und beim Speichern vergessen.

Ein Ring schreibt auch Vokabularwerte (seit 2026-12-04): Ein Ring mit einem Mitglied, das einem
Wert einer Vokabulargruppe gleicht, macht jedes Mitglied zu einer Schreibweise dieses Werts; ein
Filter auf irgendein Mitglied findet also Dateien, die unter dem Wert gespeichert sind,
Facettenzählungen fassen sie zusammen, und `llm.extract` kann sie nennen (siehe
[Vokabularwerte](./data-model#vokabularwerte-und-ihre-schreibweisen)). Rollen zählen dabei nicht.
Ein Ring, der zwei Werte einer Vokabulargruppe enthält, gilt für keinen von ihnen; der Editor
zeigt nach dem Speichern eine Warnung an ihm, gespeichert wird trotzdem. Die Vokabular-Aliasse,
die das vorher sagten (2026-11-30), sind in die Ringe der Installation gewandert.

**Designbegründung.** Die Ringe wirken zur Anfragezeit und berühren den Index nie: kein
Step-Key bewegt sich, nichts wird neu gerechnet; sie sind deshalb eine Einstellung und kein
Pipeline-Parameter. Bis 2026-11-30 waren sie Python-Literale in `shared.py` mit den
Fügeverfahren und Legierungen einer Abteilung, und genau hier war die Regel gebrochen, dass der
Kern kein Wissen einer Disziplin enthält. Der Code der Suche nennt keinen davon mehr (Wächter
`test_the_search_knows_no_material.py`); die mitgelieferte Datei gibt die alten Literale genau
wieder, eine Installation sucht also wie bisher, bis jemand ihre Ringe ändert.

Eine Abfragesprache mit Feldpräfixen (etwa `titel:` oder `verfahren:`) wird im Browser geparst
(`js/app/src/lib/query/registry.ts`) und in Filter übersetzt.

## Vektorarme

`backend/data/embeddings.py` baut einen dichten Arm je **Vektorkanal**, den die Pipeline erklärt
(`graph.vector_channels`): einen je Item-Typ, den ein `store.item`-Node einbettet, dazu
Belegstellen und Bildvektoren, wo vorhanden. Die Anfrage wird einmal mit demselben Modell
eingebettet wie der Kanal (`prefetch_query` läuft, während die Stichwortleiter den Index fragt).
Vektormatrizen werden je (Typ, Step-Key) geladen und zwischengespeichert; maskiert nach Projekt
wird nach dem Skoren.

Ein Kanal nennt den Step, der seine Art erzeugt (`work._produced_by`); ein Vektorarm liest also
genau die Items, die dieser Step gemacht hat, und die Spur kann sagen, welcher es war.

### Passagen statt Seiten

Eine Text-RAG-Pipeline bettet keine Seiten ein. `text.chunk` schneidet den Elementtext eines
Teils deterministisch in überlappende Passagen (`mpa/passage`), und `store.item` bettet jede
Passage zusammen mit ihrer Kontextzeile ein (Dokument, Seite, Abschnitt — das `label`). Seiten
behalten den Volltext für die Stichwortsuche und `read_page`, aber keinen Vektor
(`embed: false`).

Eine Passage ist indexierbar, aber nicht zitierbar und steht nie im Volltextindex. Findet ein
Vektorarm eine Passage, wird der Treffer **an ihrer Seite gemeldet** (`_at_passage`,
`_passage_arms`): Der Zitiervertrag bleibt auf Seitenebene, und dieselbe Seite, gefunden von der
Stichwortleiter und von drei Passagen, ist ein Treffer.

### Tiefenlesungen werden an ihrer Seite gemeldet

Eine Tiefenlesung (`mpa/analysis`, geschrieben von `vision.analyze`) ist ein eigenes Item neben
dem Text der Seite, nie ihre Lesart. Sie ist unter ihrem eigenen Typ indexiert, den die
Stichwortleiter nicht durchsucht. Deshalb fügt das Retrieval je solchem Typ einen Stichwortarm
hinzu (`keyword:<typ>`, `embeddings.reported_upward`) und führt jeden Treffer zu seiner Seite
hinauf. Eine Zahl, die nur ein Diagramm trägt, ist so auch über die Zahl auffindbar, nicht nur
über die Bedeutung. Der Treffer trägt `matched_type`, damit der Reranker die getroffenen Wörter
zuerst liest — auch dann, wenn die Stichwortleiter dieselbe Seite über ihren Text fand und dieser
Treffer zuerst kam (`found_below`, siehe unten).

## Fusion

Die Arme werden mit Reciprocal Rank Fusion zusammengeführt (`embeddings.rrf`, `K_RRF = 60`),
und zwar **nach Adresse**: Dasselbe Item, gefunden von mehreren Armen, ist ein Treffer
(`_fuse_key`). Jeder Arm meldet `count` und `ms` (und `error`, wenn er scheiterte — ein kaputter
Arm verschlechtert die Suche, er legt sie nicht lahm); diese Einträge gehen in die Spur und in
den Live-Strom des Agenten.

Drei Regeln halten die Analysestufe einer Datei davon ab, sich als Relevanz auszugeben:

- **Ein Item zählt je Arm einmal, auf seinem besten Rang.** Drei Passagen einer Seite im
  Passagenarm sind eine Stimme für die Seite, nicht drei.
- **Arme fusionieren nach Signalfamilie** (`embeddings.arm_family`): `lexical` (die
  Stichwortleiter und die `keyword:<typ>`-Arme), `dense` (die Textvektorarme), `visual`.
  Innerhalb einer Familie nimmt ein Item seinen besten Rang; RRF summiert über die Familien.
  Je Arm summiert, stand eine Seite, die auf jeder Stufe analysiert war, in vier Armen und eine
  auf der untersten Stufe nur in BM25.
- **Jeder Arm behält sein Bestes im Pool des Rerankers** (`rrf(reserve=)`, `RERANK_RESERVE` je
  Arm, nur wenn ein Reranker läuft). Eine Seite, die nur BM25 sieht — eine Datei auf der
  untersten Stufe hat keine Vektoren, eine auf Bitte analysierte nur ihre Texthälfte, solange
  sie außerhalb ihres Umfangs liegt —, wird so vom Cross-Encoder beurteilt, statt ihren Platz an
  Seiten zu verlieren, auf die sich mehrere Arme einigen.

Was andere Arme *unter* einem Item fanden (eine Passage, eine an ihrer Seite gemeldete
Tiefenlesung), reist am fusionierten Treffer als `found_below` mit.

## Reranking

Der fusionierte Pool geht an einen Cross-Encoder (`backend/services/rerank.py`, `/v1/rerank` am
Modelldienst): den aus `retrieval_params.reranker_model` der Pipeline oder — wo die Pipeline
keinen nennt — die Vorgabe des Hauses `MPA_RERANKER_MODEL` (`qwen3-reranker-8b`), genommen nur,
wo `MPA_OPENAI_COMPAT_MODELS` ihn bedient (`configs.reranker_of`). Eine Pipeline mit
`reranker_model: ""` rankt mit keinem. Der Cross-Encoder ist der eine Richter, der jeden
Kandidaten gleich liest, gleich auf welcher Stufe seine Datei analysiert ist.

Je Kandidat liest er höchstens `EXCERPT_CHARS` (1.200): eine Kontextzeile (Bericht und Stelle),
die Wörter, die unter dem Kandidaten trafen (`found_below`, `matched_type`), dann den eigenen
Text des Kandidaten um die Stelle, an der die Suchbegriffe stehen (`rerank.window`), nicht den
Kopf der Seite. Die Grenze gilt je Paar — ein Cross-Encoder bewertet jedes Paar für sich; die
früheren 400 Zeichen waren für ein listenweises LLM-Reranking bemessen, das dreißig Kandidaten
in einem Fenster las. Der Dienst setzt Anfrage und Dokument selbst in die Vorlage des Modells;
eine Frage geht nackt hinaus (`rerank.instructed` setzt eine Anweisung davor, wo die Aufgabe
nicht „beantwortet das die Frage“ ist, siehe [Belege](#belege-auf-welchem-satz-ein-zitat-steht)).

Die Werte von Qwen3-Reranker sind Wahrscheinlichkeiten. Liegt der beste Kandidat einer Suche
unter `MPA_RERANK_WEAK_SCORE` (0,15), sagt das Werkzeugergebnis, dass kein Treffer klar
antwortet (`search.rerank_weak`), damit der Agent andere Begriffe versucht oder eine Lücke
benennt — womöglich einen nur oberflächlich analysierten Bericht, den der Leitagent analysieren
lassen kann (`request_analysis`) —, statt aus dem am wenigsten schlechten Treffer zu antworten.
Der beste Wert steht im Retrieval-Eintrag (`rerank.best`).

Bei Abbildungen bekommt ein multimodaler Reranker das Bild des Crops (`rerank_figure_hits`,
gezeichnet über `visuals.png`). Scheitert der Reranker, bleibt die Reihenfolge der Fusion, und
ein Hinweis sagt es.

## Maskierung: wer einen Treffer sehen darf

Jeder Leser geht durch eine Klausel, `shared.holdings_sql`: die Projekte der aktuellen Gruppe,
die in sie geteilten Projekte und die eigenen Chat-Uploads der Person. Vektorarme maskieren nach
dem Skoren; Türen über die Id (`/api/content`, Item-Medien, `/api/doc`, `/api/evidence`)
antworten 404 für alles, was der Viewer nicht sehen darf. Siehe
[Zugriff und Anmeldung](./access-and-auth).

## Welcher Datensatz gelesen wird

`configs.resolve_data_state` entscheidet, wessen Projektion eine Suche liest; der erste Treffer
gewinnt:

1. ein Run, den die Anfrage nennt (seine Anheftung adressiert genau die Zeilen dieses Runs),
2. eine Pipeline, die eine Vergleichsspalte nennt (ihr Kopf),
3. der adoptierte Run der Gruppe der fragenden Person,
4. der Kopf der Primärpipeline.

`shared.with_state` löst das einmal auf und trägt es in den Filtern mit, damit Stichwort- und
Vektorarme nie zwei verschiedene Pipelines lesen.

### Lesen, als ob

Ein Datensatz lässt sich lesen, **als ob** weniger Aspects berechnet wären
(`resolve_data_state(as_if=)`, `seen_as_if`, `shared.as_if_sql`). Das nimmt nur weg: Zeilen,
deren erzeugender Step — oder der Step, dessen Wörter sie sind, `item_text.source_step` — einen
Aspect außerhalb der gewählten Stufen braucht, verschwinden, ebenso Zeilen, die es nur wegen
einer Bitte gibt. Das Vergleichslabor nutzt das als dritte Achse: Eine Spalte antwortet „auf
minimal“, eine andere „auf standard“, über derselben Datenbank (`AgentRequest.as_if`). Jedes
Werkzeug und jeder Worker dieser Spalte liest als ob.

## Belege: auf welchem Satz ein Zitat steht

Klickt eine Person auf eine Belegziffer, schickt der Browser den Satz um sie herum (die Aussage,
`lib/claim.ts`) an `POST /api/evidence`. `backend/services/evidence.py` liest jede Lesung des
zitierten Items, zerlegt sie in Sätze und rankt sie gegen die Aussage:

1. **Cross-Encoder** (`method: rerank`): Ein Aufruf des Rerankers des Hauses bewertet jeden
   Satz, mit der Anweisung zu prüfen, ob der Satz die Aussage mit demselben Wert belegt
   (`RERANK_INSTRUCTION`). Nackt gefragt, beurteilt das Modell, ob ein Satz zum Thema einer
   Aussage gehört; gemessen am Reranker des Hauses bekam ein Satz über einen anderen Wert
   derselben Eigenschaft nackt 0,67 und mit der Anweisung 0,10, während der Satz, der die
   Aussage belegt, bei 0,99 blieb. Unter `SUPPORT_MIN` (0,5) trägt kein Satz die Aussage: nichts
   wird gemalt, und die Antwort sagt `unsupported`. Ein Anteil des lexikalischen Bonus
   entscheidet Gleichstände (`RERANK_TIE_WEIGHT`). Der Aufruf bekommt `RERANK_TIMEOUT_S` und
   wartet nie auf einen kalten Dienst.
2. **Dense** (`method: dense`), wo kein Reranker antwortet: Kosinus-Ähnlichkeit über den
   Embedder des Korpus, dazu ein Bonus für jede Zahl der Aussage, die ein Satz wiederholt
   (`NUMBER_WEIGHT`) — ein Messwert ist das, worum es in einer Aussage über einen Prüfbericht
   geht —, und ein kleinerer für gemeinsame Wortstämme (`STEM_WEIGHT`).
3. **Lexikalisch** (`method: lexical`), wo der Embedder nicht rechtzeitig antwortet
   (`EMBED_TIMEOUT_S`): der Bonus allein.

Bis zu `MAX_SENTENCES` wörtliche Sätze kommen zurück; der Leser malt sie auf der zitierten Seite
(`PluginFocus.passages`) und fällt auf die Suchwörter zurück, wo er keinen findet. Ob die
Aussage stimmt, entscheidet hier nichts — das ist Aufgabe der [Belegprüfung](./research-agent)
und am Ende der lesenden Person; `unsupported` sagt nur, dass diese Stelle sie nicht belegt.

## Der Verfahrensbericht

Der Reiter **Verfahren** im Vergleichsbereich (`/compare/methods?runs=`,
`GET /api/admin/methods`, `backend/data/methods.py`; ohne Browser `tools/methods_report.py`)
beantwortet zwei Fragen, bevor ein Ranking von Antworten etwas bedeutet:

- **Ist ein Run wirklich durch?** Items im Umfang, noch offen, endgültig gescheitert, tatsächlich
  gespeicherte Vektoren, Items ohne Text, gekürzte Eingaben — je Einbettungsschritt, aus den
  Zeilen gelesen.
- **Woraus besteht er?** Aus wessen Text ein Vektor gemacht ist, welches Modell einbettet,
  welche Vektorkanäle es gibt, welche Vektoren sich Runs teilen, was die Fragenkataloge lesen
  und welche Merkmale sich unterscheiden.

Er liest nur, funktioniert auch auf einer leeren Instanz, zählt im Hintergrund (antwortet
`computing`, bis er fertig ist) und lässt einen unlesbaren Run nur seine eigene Zeile kosten.

## Die fertigen Pipelines

Zwei Pipelines beschreiben vollständige Retrieval-Verfahren und werden aus Saat-Skripten erzeugt:

- [Text-RAG](./pipelines/text-rag) — Passagen mit Kontextzeile, hybride Suche,
  Cross-Encoder-Reranking.
- [Tiefes multimodales RAG](./pipelines/deep-multimodal) — dieselbe Suche über einem Korpus, den
  ein großes Sehmodell gründlich gelesen hat.

Beide Seiten sind generierte Exporte (`--export` der Saat-Skripte) mit Knotentabellen,
Parametern und einem importierbaren JSON-Block.
