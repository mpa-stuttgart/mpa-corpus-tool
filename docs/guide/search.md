# Searching the holdings

The **Holdings** column is where the documents are. It lists the projects of
your current group and the projects shared into it, and it is also a search:
what you type narrows the list as you type.

## The list

- Each **project** is a row; the chevron in front of it unfolds the project and
  shows its files and folders. Folders stay closed until you open them.
- When you search, hits stand **under the project they belong to**. A row says
  what the dataset declares about the file — title, a line of facts (customer,
  year …), an icon.
- **Show {n} more** expands a project with many hits; **name matches** marks a
  file found by its name rather than its text.
- Above the list, counters say how many documents, projects and hits there are.

## Simple search

Type keywords into the field (**Keywords, e.g. material, process, component …**).
The simple search:

- ignores case and umlauts;
- matches the start of a word — `korros` finds *Korrosionsschutz*;
- searches the page text and the file names together;
- combines several words with AND.

To turn a search into a question for the agent, use the button
**Send to the agent as a research task**: the typed text goes to the agent and
does not need to be typed again.

## The query language

The button beside the field (**Switch to the query language**) turns the box
into the advanced search. A query is written as text but shown as blocks — a
field, a value, AND or OR between them. A click on a block edits it; typing
suggests the fields and values the dataset knows. **Edit as text** shows the
whole query as plain text, e.g. to paste it from an e-mail.

Underneath, one sentence says what is actually being searched for ("Material is
aluminium and “crack” in the content"). If something was not understood, a note
stands beside it, often with a suggestion you can accept with one click. The
query is never rejected: whatever cannot be read as a filter is searched as
text.

Switching back (**Switch to the standard search**) asks first if conditions
would be lost, because the simple field knows no fields.

The **?** next to the field (**Search syntax help**) lists the syntax and the
filters available in the current dataset.

### Search terms and match modes

| Write | Mode | Finds |
| --- | --- | --- |
| `crack` | contains | the word, ignoring case and umlauts; the start of a word is enough |
| `"offene naht"` | phrase | the words in this order, next to each other |
| `=Riss` | exact | the literal wording, no rewriting (case is still not distinguished) |
| `korros*`, `*schutz` | pattern | `*` for any number of characters, `?` for one; a leading `*` needs at least three letters |
| `rechnung~`, `rechnung~1` | similar | adds spelling variants, synonyms (German/English), material equivalents and typos; `~1` or `~2` sets the allowed distance; words of four letters or more |
| `/1\.4\d{3}/` | regex | a regular expression between slashes; finds places a word search cannot (e.g. material numbers); slower, because every page is read |

### Where to search

| Write (English / German) | Searches |
| --- | --- |
| `content:riss` / `inhalt:riss` | the page text only; file name matches do not count |
| `title:zugversuch` / `titel:zugversuch` | file name and title only |

Both scopes combine with every match mode: `title:"tensile test"`,
`content:/DIN \d+/`. The German aliases `bericht:`, `datei:`, `dateiname:`
(for title) and `text:`, `volltext:`, `seite:` (for content) work too.

### Filters

A filter is `field:value`. Which fields exist is not fixed by the tool: they
are the facts your dataset declares about files. A typical installation has
fields such as these (field names are accepted in both languages):

| English | German | Kind |
| --- | --- | --- |
| `year` | `jahr` | number |
| `customer` | `kunde` | text |
| `test_date` | `prüfdatum` | date |
| `material` | `werkstoff` | choice, several values |
| `material_group` | `werkstoffgruppe` | choice, several values |
| `process` | `verfahren` | choice, several values |
| `topic` | `thema` | choice, several values |
| `standard` | `norm` | choice, several values |

The help (**?**) lists the fields of your dataset under **Available filters**.

| Write | Meaning |
| --- | --- |
| `year:2004` | one value |
| `material:steel,aluminium` | several values — any of them matches |
| `material:(steel OR aluminium)` | the same, spelled out |
| `-standard:"DIN 50125"` | exclude a value |
| `year:>2010` | greater than; also `:<`, `:>=` (≥), `:<=` (≤) |
| `year:2000..2010` | a range, bounds included |
| `standard:*` | the field has any value |
| `-standard:*` | the field is empty |
| `customer:"Muster GmbH"` | quotes for spaces and commas |

A value of a choice field may be written in any spelling the group's search
rings give it: if a ring holds `1.4301` and `AISI 304`, then
`material_group:"AISI 304"` also finds the files stored under `1.4301`, and the
reverse. The filter buttons count such spellings as one value.

### Connectives

Terms and filters separated by a space must all match (AND). Write `OR` / `ODER`
for alternatives, `NOT` / `NICHT` or a leading `-` to exclude, and brackets to
group:

```text
corrosion (material:steel OR material:aluminium) year:>2010 -topic:concrete
```

Connectives are accepted in either language and either case; `"or"` in quotes
searches for the word. A query may hold up to 50 conditions and 8 bracket
levels.

## Filter buttons

**Filters** shows a row of buttons above the list. Each one stands for a fact
the analysis attached to the files; a selection narrows the list, and several
filters combine with each other and with the keyword search. A number field
offers a range (**from** / **to**), a text field free text. **Reset filters**
clears them all.

## Sorting

The **Sort order** menu offers **Relevance**, **File name**, **Length** and every
field the dataset declares sortable (for example a year or a test date).

## Opening a document

A click on a file opens it in the **File** column on the right, in the viewer
of the plugin that handles its type: a PDF reader, an image viewer, a Word,
PowerPoint or Excel view. A hit opens at its own place.

The PDF reader zooms at the mouse pointer (the buttons zoom at the centre). In
the head of the file column:

- **Reveal in file tree** opens the project and folders down to the file in the
  holdings and scrolls to it.
- **Open in its project** goes to the project page with this file — for those
  who manage the project.

::: info Old scans
For documents without a text layer, the recognised text exists only in the
index. They are found and cited through it, but nothing can be highlighted in
the original until a searchable copy has been made.
:::

## Bringing a document into the chat

**Drag** a report from the holdings into the question field. It arrives as a
reference: the question then already knows the report, and the agent reads it
first. In the question field you can also type `#` to pick a document
(**Cited sources** or **All documents**).

To quote a **passage** rather than a whole document, mark the text in the file
viewer and drag the marking into the question field. It arrives as an excerpt
with file and page. You can trim it in the field; what stands there is exactly
what is sent.
