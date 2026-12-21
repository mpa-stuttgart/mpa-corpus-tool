# Suchsprache

Das Suchfeld der Bestandsspalte hat zwei Modi hinter einer Query-Zeichenkette: ein
schlichtes Feld und eine Suchsprache mit Filterklauseln, booleschen Operatoren,
Suchbereichen und Suchmodi. Diese Seite ist die Spezifikation, nach der beide Modi
gebaut sind. Code-Kommentare zitieren sie mit Abschnittsnummer (`§7.5`, `§10`,
`§12`); die Nummerierung gehört deshalb zum Vertrag und ändert sich nicht.

Implementierung: Parser, Registry, Serialisierung und UI-Logik liegen in
`js/app/src/lib/query/` (`parser.ts`, `registry.ts`, `types.ts`, `serialize.ts`,
`suggest.ts`, `interpret.ts`, `edit.ts`, `bridge.ts`, `dates.ts`), die
Feldkomponenten in `js/app/src/components/search/` (`QueryField.vue`,
`QueryBlock.vue`, `QueryNotes.vue`, `QueryHelp.vue`), die Serverseite in
`python/app/backend/data/search/lang.py`.

## 0. Umfang

Zwei Modi, ein AST:

- **Einfache Suche** (Vorgabe, solange nichts gespeichert ist): ein schlichtes
  Textfeld. Alles Getippte ist Volltext; gefiltert wird über die Filter-Badges
  daneben. Keine Operatoren, keine Analyse über die Trennung an Leerzeichen hinaus
  (`parseSimple`).
- **Suchsprache** (der erweiterte Modus): dasselbe Feld, gelesen mit der Grammatik
  aus §2 (`parse`). Klauseln erscheinen als Blöcke; boolesche Operatoren,
  Klammern, Suchbereiche und reguläre Ausdrücke stehen zur Verfügung.

Beide erzeugen **dieselbe AST-Gestalt** (§5); Interpretationszeile, URL und Backend
haben damit genau einen Vertrag.

Über die schlichte Grammatik hinaus enthalten:

- **Reguläre Ausdrücke** — `/muster/` ist ein Textterm mit Modus `regex` (§4.1).
- **Suchbereiche** — ein Term darf sagen, wo er gesucht wird: `titel:` / `title:`
  oder `inhalt:` / `content:` (§1, §4.1).

Nicht enthalten:

- Sortierung und Blättern als Teil der Query. Das bleibt Ansichtszustand (§9).
- SQL-artige Operatoren (`IN`, `LIKE`, `BETWEEN`).

## 1. Die Filter-Registry

Die Sprache kennt genau die Felder, die ein Datensatz erklärt, und sonst nichts.
Im Client ist kein Vokabular eines Bestands fest eingetragen.

- Ein Feld erklärt der Pipeline-Step, der es feststellt (`mpa_corpus.fields`).
  `GET /api/filters` veröffentlicht, was der adoptierte Datensatz erklärt:
  Schlüssel, Typ, einen Namen je Sprache, weitere akzeptierte Schreibweisen
  (`aliases`), bei einer geschlossenen Liste ihre Werte mit Dokumentzahlen, bei
  Zahlen die bekannten Grenzen.
- `declaredField()` in `registry.ts` macht aus einer solchen Erklärung einen
  Registry-Eintrag. Die Registry ist diese Liste plus zwei statische Einträge, die
  **Suchbereiche** `content` und `title`. Sie sind Syntax des Kerns (wo ein Term
  gesucht wird), keine Fakten über eine Datei; deshalb erklärt sie kein Datensatz.
- Das Backend baut denselben Katalog aus demselben Datensatz
  (`shared.field_catalog`); `lang.py` prüft also gegen das, was der Client sah.

| Eigenschaft | Bedeutung |
|---|---|
| `key` | Kanonischer Name auf dem Draht. Eine Plugin-Feld-Id `docx/author` wird `docx.author` (ein Schrägstrich begänne einen regulären Ausdruck). |
| `id` | Die Feld-Id hinter dem Schlüssel (`file_field_values`); fehlt bei den Suchbereichen. |
| `names` | Schreibweise in der Query je UI-Sprache (`jahr` / `year`): der erklärte Name, kleingeschrieben, Leerzeichen als Unterstrich (`querySpelling`). |
| `label` | Der erklärte Anzeigename je Sprache, für Badges und Blöcke (gelesen über `labelOf`). |
| `aliases` | Weitere akzeptierte Schreibweisen. Angenommen, nie geschrieben. |
| `type` | `enum` \| `text` \| `number` \| `date` \| `boolean` \| `ref` (§1.1). |
| `multi` | Ob mehr als ein Wert gewählt werden darf. |
| `operators` | Teilmenge von `:`, `:>`, `:>=`, `:<`, `:<=`, `..`. |
| `negatable` | Ob `-feld:wert` gilt (Vorgabe ja). |
| `nullable` | Ob `feld:*` / `-feld:*` gilt. |
| `values`, `min`, `max` | Zur Laufzeit aus `/api/filters` gefüllt. |
| `textScope` | Nur an `content` / `title`: der Kopf wird ein Textknoten, kein Filter. |

### 1.1 Typ → erlaubte Syntax

| Typ | Operatoren | Wertform | Mehrfach |
|---|---|---|---|
| `enum` | `:` | einer der `values` | wenn erklärt |
| `ref` | `:` | Id oder Label in Anführungszeichen, über Lookup aufgelöst | wenn erklärt |
| `boolean` | `:` | `true` \| `false` | nein |
| `number` | `:` `:>` `:>=` `:<` `:<=` `..` | Ganzzahl oder Dezimalzahl | nein |
| `date` | `:` `:>` `:>=` `:<` `:<=` `..` | siehe §4.3 | nein |
| `text` | `:` | Wort oder Phrase in Anführungszeichen, Platzhalter erlaubt | nein |

`date`, `boolean` und `ref` gehören zum Vertrag und sind durch die Test-Fixtures
abgedeckt; ein Feld dieser Typen braucht nur eine Erklärung.

### 1.2 Gestalt der Registry

Ein typisiertes Modul (`types.ts`, `FilterField`) wird von Parser und Oberfläche
importiert. Jede Schreibweise jeder Sprache wird jederzeit angenommen — ein Link
zwischen Kollegen mit verschiedener UI-Sprache bricht nie; nur die Schreibweise, die
das Feld **zurückschreibt**, folgt der UI-Sprache (`fieldName`).

### 1.3 Pseudo-Felder

`is:` / `has:` als Zucker über echte Filter sieht der Entwurf vor, benutzt wird es
nicht: kein Schalter der Oberfläche entspricht einer Filterkombination.

## 2. Grammatik

Zwischen benachbarten Klauseln steht implizit `AND`. Die booleschen Schlüsselwörter
gibt es in jeder UI-Sprache (`AND`/`OR`/`NOT`, `UND`/`ODER`/`NICHT`;
`OPERATOR_WORDS` in `registry.ts`), und alle werden in jeder Sitzung angenommen.

```text
query      = ws? or_expr? ws? ;

or_expr    = and_expr { ws ("OR" | "||") ws and_expr } ;
and_expr   = not_expr { ws [ ("AND" | "&&") ws ] not_expr } ;
not_expr   = [ ("NOT" ws) | "-" ] primary ;
primary    = group | filter | text_term ;

group      = "(" ws? or_expr ws? ")" ;

filter     = field_key op filter_value ;
field_key  = ( letter | "_" ) { letter | digit | "_" | "." } ;
           (* jeder Unicode-Buchstabe: prüfdatum *)
op         = ":>=" | ":<=" | ":>" | ":<" | ":" ;
filter_value
           = value_list | range | exists | single_value ;
value_list = single_value { "," single_value } ;      (* immer ODER, siehe §3.2 *)
range      = single_value ".." single_value ;
exists     = "*" ;
single_value
           = quoted | bare_value ;

text_term  = regex | ( quoted | exact | bare_word ) [ fuzzy ] ;
regex      = "/" pattern "/" [ "i" ] ;
exact      = "=" ( quoted | bare_word ) ;
fuzzy      = "~" [ digit ] ;

quoted     = '"' { char_no_quote | "\\" any } '"' ;
bare_word  = word_char { word_char } ;                (* darf * und ? enthalten *)
bare_value = value_char { value_char } ;
word_char  = jedes Zeichen außer Leerraum ( ) " , : und führendem -
value_char = jedes Zeichen außer Leerraum ( ) " ,
ws         = whitespace { whitespace } ;
```

Ein Bereichskopf (`titel:`, `inhalt:`) wird wie ein Filter geschrieben, ergibt aber
einen Textterm mit `scope`; als Wert nimmt er jeden Textterm, auch einen regulären
Ausdruck (`titel:/abc-\d+/`).

### 2.1 Vorrang

`NOT` (und `-`) bindet am stärksten, dann `AND`, dann `OR`. Klammern gehen vor.
`a OR b AND c` wird als `a OR (b AND c)` gelesen.

### 2.2 Groß- und Kleinschreibung

- Boolesche Schlüsselwörter sind **unabhängig von der Schreibung** und müssen allein
  stehen (`ORDER` und `ANDREAS` sind Wörter). Fließtext gehört ins schlichte Feld,
  das keine Operatoren hat; in der Suchsprache meint ein getipptes `oder` die
  Verknüpfung, und `"oder"` in Anführungszeichen sucht das Wort. Zurückgeschrieben
  werden sie in Großbuchstaben, damit sie sich abheben.
- Feldschlüssel und Enum-Werte sind bei der Eingabe unabhängig von der Schreibung
  und werden im AST auf die Schreibung der Registry gebracht.

## 3. Filterklauseln

### 3.1 Formen

```text
status:open                 Gleichheit
status:open,pending         mehrere Werte (ODER)
status:(open OR pending)    gleichwertig, ausdrücklich
assignee:"Anna Müller"      Wert in Anführungszeichen (Leerzeichen, Kommas, Doppelpunkte)
-status:closed              Verneinung, Kurzform
NOT status:closed           Verneinung, Schlüsselwort
amount:>1000                Vergleich
amount:100..500             Bereich, inklusive
created:>-7d                relatives Datum
tags:*                      Feld hat irgendeinen Wert
-tags:*                     Feld ist leer
```

Die Feldnamen folgen den Test-Fixtures (`fixtures.ts`); die echten Namen einer
Installation kommen aus ihrem Datensatz.

### 3.2 Mehrere Werte — immer ODER

- `status:open,pending` → `status ∈ {open, pending}`. Der Werteditor (§7.3) schreibt
  Kommalisten; drei angehakte Optionen heißen „eine dieser drei“.
- Die Verneinung gilt der ganzen Menge: `-status:open,pending` ist eine verneinte
  Klausel.
- Ein wiederholtes Feld (`status:open status:pending`) wäre ein UND, das meist nichts
  findet. Der Parser **fasst** doppelte Klauseln eines `multi`-Felds zu einer
  ODER-Klausel zusammen und meldet `merged_duplicate_field` in der
  Interpretationszeile — der häufigste Fehler bei dieser Art Syntax.
- Eine Kommaliste an einem Feld ohne `multi` behält den letzten Wert, mit Warnung.

### 3.3 Maskieren

- Anführungszeichen halten Leerzeichen, Kommas, Doppelpunkte und Klammern.
- In Anführungszeichen ist `\"` ein wörtliches Anführungszeichen, `\\` ein
  wörtlicher Backslash.
- `*` und `?` in Anführungszeichen sind wörtlich.

## 4. Volltextterme

### 4.1 Suchmodi

| Syntax | Modus | Verhalten |
|---|---|---|
| `rechnung` | `analyzed` | Vorgabe: so gesucht, wie geschrieben, über den Index; zählt fürs Ranking |
| `"offene rechnung"` | `phrase` | Tokens in Reihenfolge, benachbart |
| `="Rechnung"` | `exact` | wörtlicher Term; Groß-/Kleinschreibung kann der Index nicht unterscheiden, ein Hinweis sagt das (`case_sensitive_unsupported`) |
| `rechn*`, `*nung`, `re?hnung` | `wildcard` | `*` = null oder mehr Zeichen, `?` = genau eines |
| `rechnung~` / `rechnung~1` | `fuzzy` | holt die Toleranz des schlichten Felds zurück (unten) |
| `/DIN-\d+/` | `regex` | Durchsuchen des Seitentexts (unten) |

**Die Suchsprache schreibt Terme nicht um.** Schreibvarianten, Synonyme,
Übersetzungen, Werkstoff-Äquivalente und Tippfehlertoleranz gehören dem schlichten
Feld; in der Suchsprache endet die Suchleiter nach ihrer exakten Sprosse. `wort~`
holt das Umschreiben zurück — für die ganze Query, weil die Leiter eine Zeichenkette
nimmt, und der Hinweis sagt es. Stoppwörter fallen weiterhin weg (das nimmt Füllwörter,
keine Bedeutung, und nennt, was wegfiel).

**Ein Filterwert hat seine Schreibweisen.** Der Wert eines Filters mit geschlossener
Liste (`werkstoffgruppe:"AISI 304"`) wird mit jeder Schreibweise verglichen, die ihm die
Suchringe der Gruppe der Anfrage geben (seit 2026-12-04, `shared.spelled`): Ein
Ringmitglied findet Dateien, die unter dem Wert gespeichert sind, und umgekehrt. Das ist
dieselbe Erweiterung, die das Badge der Filterleiste bekommt, und ändert keinen Term des
Volltexts; die Gruppe ist die des Zugs oder der Anfrage (`compile_ast`-Scope `group`).
Siehe [Vokabularwerte](./data-model#vokabularwerte-und-ihre-schreibweisen).

**Reguläre Ausdrücke.** Ein Token in der Form `/…/` ist ein Muster; ein offener
Schrägstrich (`/offen`) oder einer mitten im Wort (`mm/s`) bleibt ein wörtlicher
Term. Groß-/Kleinschreibung wird immer ignoriert (ein angehängtes `i` ist erlaubt und
überflüssig). Muster über 200 Zeichen (`MAX_REGEX_LEN`) und solche, die nicht
kompilieren, lehnen Client und Server ab (`invalid_regex`). Ein Muster wird zum
Durchsuchen des Seitentexts, nicht zu einer Volltext-Abfrage, und dieses Durchsuchen
**zitiert Seiten**: es liefert Seitentreffer in derselben Gestalt wie die
Indexsuche (Seite, Ausschnitt mit `>>…<<`), gereiht nach Funden je Seite; Markierung
und Blättern im Leser funktionieren unverändert. Zwei Grenzen stehen im Hinweis:
unter einem `OR` können die Funde nicht die Antwort sein (ein Dokument, das nur die
andere Seite erfüllt, hat keine Seite zu zeigen, das Ergebnis bleibt eine Liste),
und neben einem indexierten Suchwort verengt das Muster nur, während die Leiter
reiht. Ob eine Antwort eine Reihung hat, sagt ihr `doc_level`; der Client bietet die
Relevanzordnung nach der Antwort an, nicht nach einer Vermutung über die Query.

**Suchbereiche.** `titel:` sucht in Dateiname und Titel-Metadaten (ein striktes
`LIKE`, nicht die Leiter); `inhalt:` sucht nur im Seitentext und schaltet die
Dateinamen-Sprosse der Leiter ab. Suchbereiche haben kein Filter-Badge.

### 4.2 Analyse

Der Index ist SQLite FTS5 (`unicode61 remove_diacritics 2`) oder auf Postgres
`pg_textsearch` mit `unaccent`, beide hinter einer Suchleiter
(`python/app/backend/data/search/`). Kleinschreibung und Umlautfaltung sind da,
Stemming und Kompositazerlegung nicht. Im schlichten Feld gleicht die Leiter das aus:
Schreibvarianten (`ue`/`ü`, `ss`/`ß`), Synonym- und Abkürzungsringe,
Werkstoff-Äquivalenzringe, Tippfehlertoleranz und ein Präfix-Platzhalter an jedem
Term. Ein Wort im Inneren eines Kompositums findet nur ein ausdrückliches `*term*`.

### 4.3 Datumswerte

Für `date`-Felder gelten alle drei Formen (`dates.ts`):

- Absolut nach ISO: `2026-01-31`, optional `2026-01-31T14:00`.
- Relativ: `-7d`, `-2w`, `-3mo`, `-1y` (und `+` für die Zukunft).
- Benannt: `today`, `yesterday`, `this_week`, `last_week`, `this_month`,
  `last_month`, `this_year`.

Relative und benannte Werte werden **bei der Ausführung** aufgelöst, nicht beim
Parsen; der AST behält das Rohtoken, damit eine geteilte Query relativ bleibt.

## 5. AST — der Vertrag

Die einzige Ausgabe des Parsers; die Oberfläche zeichnet daraus, das Backend
übersetzt daraus. Versioniert (`AST_VERSION = 1`).

```ts
type Ast = { version: 1; root: QueryNode | null; diagnostics: Diagnostic[] };

type QueryNode =
  | { kind: "and"; children: QueryNode[] }
  | { kind: "or"; children: QueryNode[] }
  | { kind: "not"; child: QueryNode }
  | { kind: "group"; child: QueryNode }               // bleibt für den Rundweg
  | { kind: "filter"; field: string;                  // Registry-Schlüssel
      op: ":" | ":>" | ":>=" | ":<" | ":<=" | ".." | "exists";
      values: Array<{ raw: string; value: string | number | boolean | null; label?: string }>;
      span: [number, number] }
  | { kind: "text";
      mode: "analyzed" | "phrase" | "exact" | "wildcard" | "fuzzy" | "regex";
      value: string; fuzziness?: 1 | 2; scope?: "content" | "title";
      span: [number, number] };

type Diagnostic = {
  severity: "error" | "warning" | "info";
  code: DiagnosticCode;                  // stabile Zeichenkette, z. B. "unknown_field"
  params?: Record<string, string | number>;
  message: string;                       // Klartext als Rückfall
  span: [number, number];
  suggestion?: { label: string; replacement: string };
};
```

`span` ist an Blättern Pflicht — Blöcke, Hervorhebung und eingebettete Hinweise
hängen daran. Die Diagnose-Codes sind der Vertrag (die Oberfläche übersetzt nach
Code); die vollständige Liste ist `DiagnosticCode` in `types.ts`.

## 6. Verhalten des Parsers

**Nie hart scheitern. Nie Ergebnisse wegen eines Parse-Problems zurückhalten.**

| Eingabeproblem | Verhalten |
|---|---|
| Unausgeglichene `(` oder `)` | Am Ende implizit schließen. `warning`. |
| Offenes `"` | Implizit schließen. `warning`. |
| `AND` / `OR` / `NOT` am Ende | Weglassen. `info`. |
| `feld:` ohne Wert | Klausel weglassen, Namen als Textterm behalten. `info`. |
| Unbekannter Feldschlüssel | Ganzes Token wird ein `analyzed`-Term. `warning` mit „Meinten Sie“ bis Editierdistanz 2. |
| Wert nicht in der `enum`-Liste | Klausel behalten, `warning`, nächste Option vorschlagen (erst, wenn die Liste bekannt ist). |
| `feld: wert` | Als `feld:wert` gelesen. `info`. |
| Kommaliste an einem Feld ohne `multi` | Letzten Wert behalten. `warning`. |
| Doppelte Klauseln an einem `multi`-Feld | Zu einer ODER-Klausel zusammenfassen. `info`. |
| Query ergibt nichts | `root: null` — keine Einschränkung, ungefilterte Ergebnisse. |

Wirft der Parser, wird die ganze Eingabe ein einziger `analyzed`-Term
(`parse_failed`). Es gibt immer Ergebnisse.

## 7. Oberfläche der Suchsprache

### 7.1 Aufbau — Blöcke und ein Eingabefeld am Ende

Kein `contenteditable` (das kämpft gegen IME-Eingabe, mobile Tastaturen, Rückgängig
und Einfügen). Stattdessen (`QueryField.vue`):

- Ein Flex-Container, der wie ein einziges Eingabefeld aussieht.
- Jede Klausel als nicht editierbarer Block, in Reihenfolge der Quelle. Filterblöcke
  zeigen `Label: Wert`, Textblöcke den Term mit einem kleinen Modus-Zeichen.
- Boolesche Operatoren zwischen den Blöcken als kleine, leise, anklickbare Elemente.
- Ein echtes `<input>` am Ende; getippt wird nur dort.

**Das Leerzeichen schließt eine Klausel** — außer ein Anführungszeichen ist noch
offen (`kunde:"Anna `) oder das Bruchstück wartet noch auf etwas (`typ:`,
`typ:Bericht,`, `jahr:>`, `jahr:2000..`); dort tut das Leerzeichen nichts. Ein Wert
mit Leerzeichen braucht Anführungszeichen. Ein angenommener Vorschlag (Enter, Tab,
Klick) wird nach derselben Regel sofort ein Block. Eine Verknüpfung, die noch nichts
zu verknüpfen hat, steht gedimmt hinter dem letzten Block, solange sie wartet;
Backspace nimmt sie zurück.

**Das Feld führt seine Auswahl selbst.** Ziehen markiert Blöcke,
Umschalt+Links/Rechts führt die Auswahl aus dem Eingabefeld in die Blöcke, Strg+A
nimmt alle, Strg+C / Strg+X kopieren oder schneiden den Query-Text hinter der
Auswahl (jeder Block kennt seinen `span`, Zeichen wie `-`, `NOT` und Klammern gehen
mit), Backspace/Entf entfernen sie. Strg+V liest eine eingefügte Query in Blöcke.

### 7.2 Blöcke löschen

- Jeder Block hat ein `×`, das den **ganzen** Block löscht.
- Backspace im leeren Eingabefeld markiert den letzten Block, ein zweites löscht ihn.
- Mit einem Block geht sein benachbarter Operator, und die Suche läuft sofort neu.
- Eine Gruppe löscht alles in ihr, ab drei Klauseln nach einer Bestätigung.
- Blöcke sind nie teilweise inline editierbar; bearbeitet wird im Popover.

### 7.3 Klick auf einen Block → Werteditor

Der Inhalt hängt vom Feldtyp ab:

- **`enum`, `ref`:** mit `multi` eine durchsuchbare Checkbox-Liste mit der Kopfzeile
  „trifft auf eines der Gewählten zu“ und den Kürzeln alle/keine; sonst eine
  Radioliste.
- **`boolean`:** ein Umschalter mit zwei Optionen.
- **`number`:** Operatorauswahl (`ist` / `>` / `≥` / `<` / `≤` / `zwischen`) und ein
  oder zwei Eingaben.
- **`date`:** Operatorauswahl, relative Vorgaben, die das **relative** Token
  schreiben (`-7d`), und ein Datumswähler.
- **`text`:** Werteingabe, Bereichswahl (überall / Inhalt / Titel) und Suchmodus
  (enthält / Phrase / exakt / Muster / unscharf / regulärer Ausdruck).

**Ein Suchmodus ist eine Umschreibung, kein Schalter.** Der Modus wird aus der
geschriebenen Form zurückgelesen; der Wechsel zu „Muster“ hängt deshalb das `*` an,
das ein Platzhalter braucht, und der Wechsel weg entfernt es. Ein Wert mit
Leerzeichen kann nur Phrase, exakter Term oder regulärer Ausdruck sein; die übrigen
Modi stehen gesperrt da.

Jedes Popover bietet **Verneinen** und **Entfernen**. Änderungen gelten sofort, die
Query wird aus dem AST neu geschrieben, die Ergebnisse folgen entprellt (~250 ms).

### 7.4 Operatoren und Gruppen

- Ein Klick auf einen Operator zwischen zwei Blöcken wechselt `AND` / `OR`.
- Gruppen erscheinen als umrandeter Block mit Kindblöcken; tiefe Schachtelung
  klappt zu einem Zusammenfassungsblock, der sich auf Klick öffnet.
- Eine eingefügte vollständige Query wird gelesen und als Blöcke neu aufgebaut.

### 7.5 Vorschlagsliste

Abhängig vom Eingabefeld am Ende (`suggest.ts`):

| Lage | Vorschlag |
|---|---|
| Leere Eingabe oder nach einer fertigen Klausel | Feldnamen aus der Registry, dazu `AND` / `OR` / `NOT`, wenn schon eine Klausel steht |
| Wortanfang, der zu einem Feldnamen oder Alias passt | Passende Felder |
| Direkt nach `feld:` | Die Werte des Felds (Enum-Liste); bei `date` / `number` Operatoren und Vorgaben |
| In einem Wert nach `,` | Die noch nicht gewählten Werte |
| Wortanfang ohne Treffer | Nichts — hier wird ein Suchwort getippt |

Tastatur: `↑` / `↓` bewegen (ohne Markierung markiert `↓` den ersten und `↑` den
letzten Eintrag, beide laufen um), Tab nimmt an, Enter sucht, Esc schließt ohne
Suche. Enter nimmt nur an, wenn die Liste ausdrücklich angesteuert wurde. Ein
angenommener `feld:`-Kopf lässt die Liste für den Wert offen, alles andere schließt
sie.

Jeder Eintrag zeigt Token, Label und bei Feldern den Typ. Höchstens acht Einträge
(`MAX_SUGGESTIONS`). Die Optionslisten kommen aus `/api/filters`; der Store holt sie
selbst, damit auch eine Sitzung, die in der Suchsprache beginnt, sie hat.

### 7.6 Interpretationszeile

Unter dem Feld, sobald die Query nicht leer ist (`interpret.ts`, `QueryNotes.vue`):
eine Klartext-Wiedergabe des AST mit der Trefferzahl, erzeugt aus dem AST, nicht aus
der Quelle. Hinweise der Stufen `warning` und `info` und die Anmerkungen des
Übersetzers stehen ebenfalls hier, ohne zu blockieren, jede vorgeschlagene Korrektur
anklickbar. Die Zeile ist das wichtigste Lehrmittel der Syntax und der wichtigste
Schutz gegen stille Fehldeutung.

### 7.7 Leerzustand und Auffindbarkeit

- Der Platzhalter zeigt ein konkretes Beispiel aus der tatsächlichen Registry.
- Ein `?` öffnet die Übersicht (`QueryHelp.vue`): Operatoren, Suchmodi, Bereiche und
  die verfügbaren Felder mit Typ, erzeugt aus der Registry.

## 8. Modusschalter und Gedächtnis

- Der Schalter ist ein **Symbol neben dem Feld**, sein Wortlaut steht im Tooltip
  („Zur Suchsprache wechseln“); eine beschriftete Zeile kostete bei jeder Suche eine
  Zeile für einen Schalter, den man einmal benutzt. Der erweiterte Modus heißt
  „Suchsprache“.
- Vorgabe: einfach. Der Modus wird je Browser unter `search.mode` gemerkt (`simple` |
  `advanced`); einen serverseitigen Speicher für Vorlieben gibt es nicht.
- Einfach → Suchsprache: verlustfrei; die Filter-Badges werden in die Query gefaltet.
- Suchsprache → einfach: verlustbehaftet. Nur schlichte Textterme bleiben; Filter,
  Terme mit Bereich und reguläre Ausdrücke fallen weg (`droppedBySimple`). Das Feld
  warnt vorher mit der Anzahl und verlangt eine Bestätigung.
- Die Query überlebt den Wechsel; das Feld wird nie nebenbei geleert.
- Eine URL mit Filterklauseln öffnet für diesen Besuch die Suchsprache, ohne die
  gespeicherte Wahl zu überschreiben (`modeOverride`).

## 9. URL und Teilen

- Die Query ist ein URL-Parameter, `?q=…` (`useSearchUrl.ts`).
- Geschrieben wird aus dem AST und kanonisch (`serialize.ts`): normalisierte
  Schlüssel und Operatoren, relative Datumstoken und ausdrückliche Gruppen bleiben.
  Parsen → Schreiben → Parsen ist stabil.
- Sortierung und Blättern sind eigene Parameter.
- Gespeicherte Suchen gibt es nicht; das Lesezeichen der URL ist die gespeicherte
  Suche.

## 10. Übersetzung im Backend und Grenzen

`GET /api/search` trägt den AST (Parameter `ast`); `lang.py` ist die eine Stelle,
die ihn übersetzt.

- Der Client ist keine Vertrauensgrenze: jeder Feldschlüssel, Operator und Wert wird
  gegen die Registry des Servers für den Datensatz geprüft (ein unbekanntes Feld oder
  ein unbekannter Operator ist ein 400, kein ignorierter Parameter); Werte reisen nur
  als gebundene Parameter.
- Filterklauseln werden SQL mit der vollen booleschen Struktur, NULL-sicher (eine
  Verneinung ist ein hartes Tor; ein Dokument ohne das Feld trifft nicht).
- Positive Volltextterme gehen gemeinsam an die Suchleiter (sie nimmt eine
  Zeichenkette und lockert UND selbst zu ODER); wo dabei Struktur verloren geht, sagt
  es die Übersetzung in `notes`. Verneinte Textterme sind ein hartes Tor (Ausschlüsse
  in der Volltext-Abfrage). `titel:`-Terme und reguläre Ausdrücke gehen an der Leiter
  vorbei und werden SQL.
- Ergebnisse sind auf das beschränkt, was die lesende Person sehen darf (die
  Bestandsklausel der aktuellen Gruppe); die Suchsprache öffnet keinen Weg daran
  vorbei.
- Schutz: ein führender Platzhalter braucht mindestens 3 wörtliche Zeichen
  (`MIN_LEADING_WILDCARD_LEN`); `~` wird unter 4 Zeichen ignoriert (`MIN_FUZZY_LEN`);
  höchstens 50 Klauseln (`MAX_CLAUSES`) und Schachteltiefe 8 (`MAX_DEPTH`) — wer
  darüber liegt, bekommt einen `error`, der die Ausführung sperrt; eine Frist je Query
  (`MPA_QUERY_TIMEOUT_S`, Vorgabe 10 s; SQLite über einen Progress-Handler, Postgres
  über `statement_timeout`) endet mit der Meldung `query_timeout`.

## 11. Mobil

Das Textfeld ist ein Werkzeug für den Schreibtisch. Auf schmalem Bildschirm sind die
Filter-Badges der Weg hinein, und der Modusschalter wird nicht angeboten
(`SourcesBrowser.vue`).

## 12. Abnahmekriterien

Die Parser-Suite (`parser.test.ts`) prüft sie einzeln:

1. `rechnung müller` → UND zweier `analyzed`-Terme.
2. `"offene rechnung"` → ein `phrase`-Term.
3. `="Rechnung"` → ein `exact`-Term, Schreibung erhalten.
4. `rechn*` → `wildcard`; `rechnung~1` → `fuzzy` mit `fuzziness: 1`.
5. `status:open,pending` → ein `filter`-Knoten, `op: ":"`, zwei Werte, ODER.
6. `-status:closed` → `not` um einen `filter`.
7. `a OR b AND c` → `or(a, and(b, c))`.
8. `(a OR b) AND c` → `and(group(or(a, b)), c)`.
9. `created:>-7d` wird bei der Ausführung aufgelöst; der AST behält `-7d`.
10. `amount:100..500` → `op: ".."`, zwei Zahlen, inklusive.
11. `tags:*` → `op: "exists"`; `-tags:*` → verneintes `exists`.
12. `bank or sparkasse` → `or(bank, sparkasse)` (Schlüsselwörter unabhängig von der
    Schreibung, §2.2); `bank "or" sparkasse` → drei Terme.
13. `status:open status:pending` → eine ODER-Klausel, Hinweis
    `merged_duplicate_field`.
14. `foo:bar` mit unbekanntem `foo` → ein `analyzed`-Term, Warnung `unknown_field`,
    mit Vorschlag, wo einer passt.
15. `status:(open` → wird gelesen, Gruppe geschlossen, eine Warnung, Ergebnisse.
16. `/rechnung/` → ein `regex`-Term mit Muster `rechnung`; `mm/s` und ein offenes
    `/offen` bleiben `analyzed`-Terme.
17. Leere Eingabe oder nur Leerraum → `root: null`, ungefilterte Ergebnisse, kein
    Fehler.
18. Für jede gültige Query ergibt `serialize(parse(q))` erneut gelesen denselben AST.

Die Oberfläche ist fertig, wenn: Blöcke als Ganzes gelöscht werden; jeder Blocktyp
einen funktionierenden Werteditor öffnet; Mehrfach-Editoren ODER sagen und tun; der
Modus über Sitzungen hinweg bleibt; der Wechsel zu einfach vor dem Verwerfen von
Filtern warnt; die Interpretationszeile für jede Query oben den AST wiedergibt; und
keine Eingabe einen blockierenden Fehlerzustand erzeugt (`ui.test.ts`,
`bridge.test.ts`, `suggest.test.ts`).
