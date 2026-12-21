# Query language

The search field of the sources column has two modes behind one query string: a
plain field and a query language with filter clauses, boolean operators, scopes
and match modes. This page is the specification both modes are built against.
Code comments cite it by section number (`§7.5`, `§10`, `§12`), so the numbering
is part of the contract and does not change.

Implementation: the parser, registry, serializer and UI logic live in
`js/app/src/lib/query/` (`parser.ts`, `registry.ts`, `types.ts`, `serialize.ts`,
`suggest.ts`, `interpret.ts`, `edit.ts`, `bridge.ts`, `dates.ts`); the field
components in `js/app/src/components/search/` (`QueryField.vue`, `QueryBlock.vue`,
`QueryNotes.vue`, `QueryHelp.vue`); the server side in
`python/app/backend/data/search/lang.py`.

## 0. Scope

Two modes, one AST:

- **Simple search** (default for a user with no stored preference): a plain text
  field. Everything typed is full text; filtering happens through the filter
  badges next to it. No operators, no parsing beyond whitespace tokenization
  (`parseSimple`).
- **Query language** (the advanced mode): the same field, parsed with the grammar
  of §2 (`parse`). Clauses render as blocks; boolean operators, grouping, text
  scopes and regular expressions are available.

Both produce the **same AST shape** (§5), so the interpretation line, the URL and
the backend have exactly one contract.

Included beyond the original plain grammar:

- **Regular expressions** — `/pattern/` is a text term with mode `regex` (§4.1).
- **Text scopes** — a term may say where it is searched: `title:` / `titel:` or
  `content:` / `inhalt:` (§1, §4.1).

Out of scope:

- Sorting and pagination as part of the query string. They stay view state (§9).
- SQL-like operators (`IN`, `LIKE`, `BETWEEN`).

## 1. The filter registry

The language exposes exactly the fields a data set declares, and nothing else.
No corpus vocabulary is hard-coded in the client.

- A field is declared by the pipeline step that states it (`mpa_corpus.fields`).
  `GET /api/filters` publishes what the adopted data set declares: key, type, a
  name per language, further accepted spellings (`aliases`), and for a closed
  list its values with document counts; for numbers the known bounds.
- `declaredField()` in `registry.ts` turns one such declaration into a registry
  entry. The registry is that list plus two static entries, the **text scopes**
  `content` and `title`. They are core syntax (where a term is looked for), not
  facts about a file, so no data set declares them.
- The backend builds the same catalogue from the same data state
  (`shared.field_catalog`), so `lang.py` validates against what the client saw.

| Property | Meaning |
|---|---|
| `key` | Canonical wire name. A plugin field id `docx/author` becomes `docx.author` (a slash would start a regular expression). |
| `id` | The field id the key stands for (`file_field_values`); absent for the text scopes. |
| `names` | Query spelling per UI language (`jahr` / `year`): the declared name, lowercased, spaces to underscores (`querySpelling`). |
| `label` | The declared display name per language, used on badges and blocks (read through `labelOf`). |
| `aliases` | Further accepted spellings. Accepted, never emitted. |
| `type` | `enum` \| `text` \| `number` \| `date` \| `boolean` \| `ref` (§1.1). |
| `multi` | Whether more than one value may be selected. |
| `operators` | Subset of `:`, `:>`, `:>=`, `:<`, `:<=`, `..`. |
| `negatable` | Whether `-field:value` applies (default true). |
| `nullable` | Whether `field:*` / `-field:*` applies. |
| `values`, `min`, `max` | Filled at runtime from `/api/filters`. |
| `textScope` | Only on `content` / `title`: the head parses to a text node, not a filter. |

### 1.1 Type → allowed syntax

| Type | Operators | Value form | Multi |
|---|---|---|---|
| `enum` | `:` | one of `values` | if declared |
| `ref` | `:` | id or quoted label, resolved via lookup | if declared |
| `boolean` | `:` | `true` \| `false` | no |
| `number` | `:` `:>` `:>=` `:<` `:<=` `..` | integer or decimal | no |
| `date` | `:` `:>` `:>=` `:<` `:<=` `..` | see §4.3 | no |
| `text` | `:` | word or quoted phrase, wildcards allowed | no |

`date`, `boolean` and `ref` are part of the contract and covered by the test
fixtures; a field of those types needs only a declaration.

### 1.2 Registry shape

One typed module (`types.ts`, `FilterField`) is imported by the parser and the UI.
Every spelling of every language is accepted at all times — a link shared between
colleagues with different UI languages never breaks; only the spelling the field
**writes back** follows the UI language (`fieldName`).

### 1.3 Pseudo-fields

`is:` / `has:` sugar over real filters is allowed by the design but not used: no
toggle of the UI maps to a filter combination.

## 2. Grammar

Implicit operator between adjacent clauses is `AND`. Boolean keywords exist in
every UI language (`AND`/`OR`/`NOT`, `UND`/`ODER`/`NICHT`; `OPERATOR_WORDS` in
`registry.ts`) and are all accepted in every session.

```text
query      = ws? or_expr? ws? ;

or_expr    = and_expr { ws ("OR" | "||") ws and_expr } ;
and_expr   = not_expr { ws [ ("AND" | "&&") ws ] not_expr } ;
not_expr   = [ ("NOT" ws) | "-" ] primary ;
primary    = group | filter | text_term ;

group      = "(" ws? or_expr ws? ")" ;

filter     = field_key op filter_value ;
field_key  = ( letter | "_" ) { letter | digit | "_" | "." } ;
           (* any Unicode letter: prüfdatum *)
op         = ":>=" | ":<=" | ":>" | ":<" | ":" ;
filter_value
           = value_list | range | exists | single_value ;
value_list = single_value { "," single_value } ;      (* always OR, see §3.2 *)
range      = single_value ".." single_value ;
exists     = "*" ;
single_value
           = quoted | bare_value ;

text_term  = regex | ( quoted | exact | bare_word ) [ fuzzy ] ;
regex      = "/" pattern "/" [ "i" ] ;
exact      = "=" ( quoted | bare_word ) ;
fuzzy      = "~" [ digit ] ;

quoted     = '"' { char_no_quote | "\\" any } '"' ;
bare_word  = word_char { word_char } ;                (* may contain * and ? *)
bare_value = value_char { value_char } ;
word_char  = any char except whitespace ( ) " , : and leading -
value_char = any char except whitespace ( ) " ,
ws         = whitespace { whitespace } ;
```

A scope head (`title:`, `content:`) is written like a filter but produces a text
term carrying `scope`; it accepts any text term as its value, including a regular
expression (`titel:/abc-\d+/`).

### 2.1 Precedence

`NOT` (and `-`) binds tightest, then `AND`, then `OR`. Parentheses override.
`a OR b AND c` parses as `a OR (b AND c)`.

### 2.2 Case rules

- Boolean keywords are **case-insensitive** and must stand alone (`ORDER` and
  `ANDREAS` are words). Prose belongs in the plain field, which has no operators;
  inside the query language a typed `oder` means the connective, and `"oder"` in
  quotes searches for the word. Keywords are written back capitalized so they stand
  out.
- Field keys and enum values are case-insensitive on input, normalized to the
  registry casing in the AST.

## 3. Filter clauses

### 3.1 Forms

```text
status:open                 equality
status:open,pending         multi value (OR)
status:(open OR pending)    equivalent, explicit
assignee:"Anna Müller"      quoted value (spaces, commas, colons)
-status:closed              negation, shorthand
NOT status:closed           negation, keyword
amount:>1000                comparison
amount:100..500             inclusive range
created:>-7d                relative date
tags:*                      field has any value
-tags:*                     field is empty / null
```

The field names follow the test fixtures (`fixtures.ts`); a deployment's real names
come from its data set.

### 3.2 Multi-value semantics — always OR

- `status:open,pending` → `status ∈ {open, pending}`. The value editor (§7.3) writes
  comma lists; ticking three options means "any of these three".
- Negation applies to the whole set: `-status:open,pending` is one negated clause.
- Repeating a field (`status:open status:pending`) would be an AND that usually
  yields nothing. The parser **merges** duplicate clauses on a `multi` field into one
  OR clause and reports `merged_duplicate_field` in the interpretation line — the
  most common user error with this kind of syntax.
- A comma list on a non-`multi` field keeps the last value with a warning.

### 3.3 Escaping

- Double quotes hold spaces, commas, colons and parens.
- Inside quotes, `\"` is a literal quote and `\\` a literal backslash.
- `*` and `?` inside quotes are literal.

## 4. Full-text terms

### 4.1 Match modes

| Syntax | Mode | Behaviour |
|---|---|---|
| `rechnung` | `analyzed` | default: searched as written through the index, contributes to ranking |
| `"offene rechnung"` | `phrase` | tokens in order, adjacent |
| `="Rechnung"` | `exact` | literal term; case sensitivity is not available on the index and a hint says so (`case_sensitive_unsupported`) |
| `rechn*`, `*nung`, `re?hnung` | `wildcard` | `*` = zero or more chars, `?` = exactly one |
| `rechnung~` / `rechnung~1` | `fuzzy` | asks for the plain field's tolerance back (below) |
| `/DIN-\d+/` | `regex` | scan over the page text (below) |

**The query language does not rewrite terms.** Spelling variants, synonyms,
translations, material equivalences and typo tolerance belong to the plain field;
in the query language the search ladder stops after its exact rung. `word~` asks
for the rewriting back — for the whole query, because the ladder takes one query
string, and the hint says so. Stopword removal still runs (it drops filler, not
meaning, and names what it dropped).

**A filter value has its spellings.** The value of a closed-list filter
(`material_group:"AISI 304"`) is compared with every spelling the search rings of
the query's group give it (since 2026-12-04, `shared.spelled`): a ring member finds
files stored under the value and the reverse. This is the same expansion the
filter bar's badge gets and changes no term of the full text; the group is the
turn's or the request's (`compile_ast` scope `group`). See
[vocabulary values](./data-model#vocabulary-values-and-their-spellings).

**Regular expressions.** A `/…/`-shaped token is a pattern; an unclosed slash
(`/offen`) or a slash inside a word (`mm/s`) stays a literal term. Case is always
ignored (a trailing `i` is accepted and redundant). Patterns longer than 200
characters (`MAX_REGEX_LEN`) or that do not compile are refused by client and
server (`invalid_regex`). A pattern compiles to a scan over the page text, not to
a full-text query, and the scan **cites pages**: it returns page hits in the same
shape as the index search (page, `>>…<<` snippet), ranked by finds per page, so
the viewer's marking and pagination work unchanged. Two limits are stated in the
hint: under an `OR` the finds cannot be the answer (a document satisfying only the
other side has no page to show, so the result stays a listing), and next to an
indexed search word the pattern only narrows while the ladder ranks. Whether an
answer has a ranking is what the response's `doc_level` says; the client offers
relevance order by the answer, not by guessing from the query.

**Text scopes.** `title:` searches filename and title metadata (a strict
`LIKE`, not the ladder); `content:` searches page text only and switches the
ladder's filename rung off. Scopes have no filter badge.

### 4.2 Analyzer

The index is SQLite FTS5 (`unicode61 remove_diacritics 2`) or, on Postgres,
`pg_textsearch` with `unaccent`, both behind one search ladder
(`python/app/backend/data/search/`). Lowercasing and umlaut folding are provided;
stemming and decompounding are not. The ladder compensates in the plain field with
spelling variants (`ue`/`ü`, `ss`/`ß`), synonym and abbreviation rings, material
equivalence rings, typo tolerance and a prefix wildcard on every term. Infix
compounds are found only with an explicit `*term*`.

### 4.3 Date values

All three forms are accepted for `date` fields (`dates.ts`):

- Absolute ISO: `2026-01-31`, optionally `2026-01-31T14:00`.
- Relative offsets: `-7d`, `-2w`, `-3mo`, `-1y` (and `+` for the future).
- Named: `today`, `yesterday`, `this_week`, `last_week`, `this_month`,
  `last_month`, `this_year`.

Relative and named values resolve **at execution time**, not at parse time; the
AST keeps the raw token so a shared query stays relative.

## 5. AST — the contract

The parser's only output; the UI renders from it, the backend compiles from it.
Versioned (`AST_VERSION = 1`).

```ts
type Ast = { version: 1; root: QueryNode | null; diagnostics: Diagnostic[] };

type QueryNode =
  | { kind: "and"; children: QueryNode[] }
  | { kind: "or"; children: QueryNode[] }
  | { kind: "not"; child: QueryNode }
  | { kind: "group"; child: QueryNode }               // kept for round-tripping
  | { kind: "filter"; field: string;                  // registry key
      op: ":" | ":>" | ":>=" | ":<" | ":<=" | ".." | "exists";
      values: Array<{ raw: string; value: string | number | boolean | null; label?: string }>;
      span: [number, number] }
  | { kind: "text";
      mode: "analyzed" | "phrase" | "exact" | "wildcard" | "fuzzy" | "regex";
      value: string; fuzziness?: 1 | 2; scope?: "content" | "title";
      span: [number, number] };

type Diagnostic = {
  severity: "error" | "warning" | "info";
  code: DiagnosticCode;                  // stable string, e.g. "unknown_field"
  params?: Record<string, string | number>;
  message: string;                       // plain-language fallback
  span: [number, number];
  suggestion?: { label: string; replacement: string };
};
```

`span` is required on leaves — blocks, highlighting and inline diagnostics key off
it. Diagnostic codes are the contract (the UI translates by code); the full list is
`DiagnosticCode` in `types.ts`.

## 6. Parser behaviour

**Never hard-fail. Never block results on a parse problem.**

| Input problem | Behaviour |
|---|---|
| Unbalanced `(` or `)` | Close implicitly at end of input. `warning`. |
| Unterminated `"` | Close implicitly. `warning`. |
| Trailing `AND` / `OR` / `NOT` | Drop it. `info`. |
| `field:` with empty value | Drop the clause, keep the name as a text term. `info`. |
| Unknown field key | Whole token becomes an analyzed text term. `warning` with "did you mean" within edit distance 2. |
| Value not in an `enum` list | Keep the clause, `warning`, suggest the nearest option (only once the option list is known). |
| `field: value` | Parsed as `field:value`. `info`. |
| Comma list on a non-`multi` field | Keep the last value. `warning`. |
| Duplicate clauses on a `multi` field | Merge into one OR clause. `info`. |
| Query parses to nothing | `root: null` — no constraints, unfiltered results. |

If the parser throws, the whole raw input becomes one `analyzed` term
(`parse_failed`). A user always gets results.

## 7. Advanced search UI

### 7.1 Structure — blocks plus a trailing input

Not `contenteditable` (it fights IME input, mobile keyboards, undo and paste).
Instead (`QueryField.vue`):

- A flex container styled as one input field.
- Each clause rendered as a non-editable block, in source order. Filter blocks show
  `label: value`; text blocks show the term plus a small mode indicator.
- Boolean operators between blocks as small, low-contrast, clickable elements.
- One real `<input>` at the end; all typing happens there.

**The space closes a clause** — unless a quote is still open (`kunde:"Anna `) or
the fragment is still waiting for something (`typ:`, `typ:Bericht,`, `jahr:>`,
`jahr:2000..`), where the space does nothing. A value that needs a space needs
quotes. Accepting a suggestion (Enter, Tab, click) closes it into a block by the
same rule. A connective with nothing to connect yet is drawn dimmed after the last
block while it waits; Backspace takes it back.

**The field owns its selection.** Drag to select blocks, Shift+Left/Right to walk the
selection out of the input into the blocks, Ctrl+A for all, Ctrl+C / Ctrl+X copy or
cut the query text behind the selection (each block knows its span, and marks like
`-`, `NOT` and brackets are copied with it), Backspace/Delete remove it. Ctrl+V
parses a pasted query into blocks.

### 7.2 Block deletion

- Each block has a `×` that deletes the **whole** block.
- Backspace in an empty input selects the last block; a second Backspace deletes it.
- Deleting a block removes its adjacent operator and re-searches immediately.
- Deleting a group deletes everything in it, after a confirm step above two clauses.
- Blocks are never partially editable inline; editing goes through the popover.

### 7.3 Click a block → value editor popover

Contents depend on the field type:

- **`enum`, `ref`:** `multi` → a searchable checkbox list with the header "matches
  any of the selected" and all/none shortcuts; otherwise a radio list.
- **`boolean`:** a two-option toggle.
- **`number`:** operator dropdown (`is` / `>` / `≥` / `<` / `≤` / `between`) plus one
  or two inputs.
- **`date`:** operator dropdown, relative presets that write the **relative** token
  (`-7d`), and an absolute picker.
- **`text`:** value input, scope selector (anywhere / content / title) and match
  mode (contains / phrase / exact / pattern / fuzzy / regex).

**A match mode is a rewrite, not a flag.** The mode is read back from the written
form, so switching to the pattern mode appends the `*` a wildcard needs and
switching away strips it. A value with a space can only be a phrase, an exact term
or a regular expression; the other modes are shown disabled.

Every popover offers **Negate** and **Remove**. Changes apply immediately, the query
re-serializes from the AST, results refresh debounced (~250 ms).

### 7.4 Operators and grouping

- Clicking an operator between two blocks switches `AND` / `OR`.
- Groups render as a bordered block with child blocks; deep nesting collapses to a
  summary block that expands on click.
- Pasting a full query string parses it and rebuilds the blocks.

### 7.5 Suggestion dropdown

Context-aware on the trailing input (`suggest.ts`):

| Context | Suggest |
|---|---|
| Empty input, or after a completed clause | Field names from the registry, plus `AND` / `OR` / `NOT` if a clause exists |
| Partial word prefix-matching a field name or alias | Matching fields |
| Immediately after `field:` | The field's values (enum list); for `date` / `number` operators and presets |
| Inside a value, after `,` | Remaining unselected values |
| Partial word matching nothing | Nothing — the user is typing a search term |

Keyboard: `↑` / `↓` move (from nothing, `↓` highlights the first entry and `↑` the
last; both wrap), Tab accepts, Enter submits, Esc closes without submitting. Enter
accepts only when the list was opened by explicit navigation. Accepting a `field:`
head keeps the list open for the value; accepting anything else closes it.

Each entry shows the token, the label and, for fields, the type. At most eight
entries (`MAX_SUGGESTIONS`). The option lists arrive from `/api/filters`; the store
fetches them itself so a session that starts in the query language has them.

### 7.6 Interpretation line

Below the field, whenever the query is non-empty (`interpret.ts`,
`QueryNotes.vue`): a plain-language restatement of the AST plus the result count,
generated from the AST, not the source. `warning` and `info` diagnostics and the
compiler's notes appear here too, non-blocking, each suggested fix clickable. It is
the main teaching mechanism and the main defence against silent misinterpretation.

### 7.7 Empty state and discoverability

- The placeholder shows a concrete example built from the actual registry.
- A `?` opens the cheat sheet (`QueryHelp.vue`): operators, match modes, scopes and
  the available fields with their types, generated from the registry.

## 8. Mode toggle and persistence

- The toggle is an **icon next to the field**, with its wording in the tooltip ("Switch
  to the query language"); a labelled row would cost a line on every search for a
  control used once. The advanced mode is called "query language".
- Default: simple. The mode is remembered per browser under `search.mode`
  (`simple` | `advanced`); there is no server-side preference store.
- Simple → advanced: lossless; the filter badges are folded into the query.
- Advanced → simple: lossy. Only plain text terms survive; filters, scoped terms and
  regular expressions are dropped (`droppedBySimple`). The field warns inline with
  the count and requires a confirm click.
- The query survives a mode switch; the field is never cleared as a side effect.
- A URL with filter clauses opens the query language for that visit without
  overwriting the stored preference (`modeOverride`).

## 9. URL and sharing

- The query is one URL parameter, `?q=…` (`useSearchUrl.ts`).
- Serialization is from the AST and canonical (`serialize.ts`): normalized keys,
  operators, relative date tokens and explicit groups preserved. Parse → serialize
  → parse is stable.
- Sort order and paging are separate parameters.
- Saved searches do not exist; a bookmark of the URL is the saved search.

## 10. Backend compilation and limits

`GET /api/search` carries the AST (parameter `ast`); `lang.py` is the one place that compiles it.

- The client is not a trust boundary: every field key, operator and value is
  validated against the server's registry for the data state (an unknown field or
  operator is a 400, not an ignored parameter); values travel only as
  bound parameters.
- Filter clauses compile to SQL with the full boolean structure, NULL-safe (a
  negation is a hard gate; a document without the field does not match).
- Positive full-text terms go to the search ladder together (the ladder takes one
  string and relaxes AND to OR itself); when that loses structure, the compilation
  says so in `notes`. Negated text terms are a hard gate (exclusions in the
  full-text query). `title:` terms and regular expressions bypass the ladder and
  become SQL.
- Results are limited to what the reader may see (the holdings clause of the
  current group); the query language adds no way around it.
- Guards: a leading wildcard needs at least 3 literal characters
  (`MIN_LEADING_WILDCARD_LEN`); `~` is ignored below 4 characters (`MIN_FUZZY_LEN`);
  at most 50 clauses (`MAX_CLAUSES`) and nesting depth 8 (`MAX_DEPTH`) — exceeding
  either is an `error`, which blocks execution; a per-query timeout
  (`MPA_QUERY_TIMEOUT_S`, default 10 s; SQLite progress handler, Postgres
  `statement_timeout`) degrades to a `query_timeout` message.

## 11. Mobile

The text field is a desktop power-user affordance. On a narrow viewport the filter
badges are the way in and the mode toggle is not offered (`SourcesBrowser.vue`).

## 12. Acceptance criteria

The parser suite (`parser.test.ts`) checks these one by one:

1. `rechnung müller` → AND of two `analyzed` terms.
2. `"offene rechnung"` → one `phrase` term.
3. `="Rechnung"` → one `exact` term, case preserved.
4. `rechn*` → `wildcard`; `rechnung~1` → `fuzzy` with `fuzziness: 1`.
5. `status:open,pending` → one `filter` node, `op: ":"`, two values, OR semantics.
6. `-status:closed` → `not` wrapping a `filter`.
7. `a OR b AND c` → `or(a, and(b, c))`.
8. `(a OR b) AND c` → `and(group(or(a, b)), c)`.
9. `created:>-7d` resolves at execution time; the AST keeps `-7d`.
10. `amount:100..500` → `op: ".."`, two numbers, inclusive.
11. `tags:*` → `op: "exists"`; `-tags:*` → negated exists.
12. `bank or sparkasse` → `or(bank, sparkasse)` (keywords are case-insensitive, §2.2);
    `bank "or" sparkasse` → three terms.
13. `status:open status:pending` → one OR clause, `merged_duplicate_field` info.
14. `foo:bar` with unknown `foo` → one `analyzed` term, `unknown_field` warning with a
    suggestion where applicable.
15. `status:(open` → parses, closes the group, one warning, results returned.
16. `/rechnung/` → one `regex` term with pattern `rechnung`; `mm/s` and an unclosed
    `/offen` stay analyzed terms.
17. Empty or whitespace-only input → `root: null`, unfiltered results, no error.
18. For any valid query, `serialize(parse(q))` parsed again yields an identical AST.

The UI holds when: blocks delete atomically; every block type opens a working value
editor; multi-value editors state and implement OR; the mode persists across
sessions; advanced → simple warns before dropping filters; the interpretation line
reflects the AST for every query above; and no typed input produces a blocking
error state (`ui.test.ts`, `bridge.test.ts`, `suggest.test.ts`).
