"""Tool schemas + handlers for the LangGraph engine.

The report tools (search, filter_reports, read_page, document_info) share the
report index's search ladder and source numbering, writing into the state-dict
registry (sources.py). Two further tools: working memory (memory_write/
memory_read, shared with subagents) and delegate (a wave of subagents, with
subagents switched on; handled in graph.py).

Retrieval runs against a MODEL CONFIGURATION (backend.data.configs): the turn
carries one (the primary one, or the one a comparison column selected), and it
decides which VLM model's figure descriptions are searched, which embedding
model's vectors are used and how the arms are combined (hybrid | bm25 | dense).
This is the ONLY live path that uses the vectors — the UI's full-text search
(/api/search) stays BM25/FTS on purpose. The agent may override the mode per
call (`mode`), because an identifier query ("DIN EN ISO 5817", an MPA number)
is a keyword job, not a semantic one.

The schema descriptions stay German on purpose (model-internal config; qwen3 is
bilingual). Handlers return (text, count).
"""
from __future__ import annotations

import contextvars
import logging
import os
import re
import threading

from mpa_corpus import attributes, content, projection, visuals

from backend.data import access, app_settings, configs, connect
from backend.data.search import (STOPWORDS, list_documents,
                                  search_pages_tolerant, snippet_hits)
from backend.data.search import shared as search_shared
from backend.i18n import DEFAULT as DEFAULT_LANG, t
from backend.services.agentgraph import sources
from backend.services.agentgraph.config import (FIGURE_BROWSE_LIMIT,
                                                 MEMORY_LIST_MAX,
                                                 MEMORY_MAX_NOTES,
                                                 MEMORY_NOTE_CHARS, PAGE_CHARS,
                                                 REPORT_LIMIT, S, SNIPPET_LIMIT)

_log = logging.getLogger("backend.agent.tools")

# Candidates per arm before the rank fusion (RRF). More generous than the
# output: the fusion lives off both arms contributing enough ranks.
FUSION_CANDIDATES = 30
# Of each arm, this many reach the reranker's pool whatever the fused sums say
# (`embeddings.rrf(reserve=)`, 2026-11-29): a page only BM25 can see — a file
# analysed at the lowest level has no vectors — is judged by the
# cross-encoder instead of losing its place to pages four arms agree on.
RERANK_RESERVE = 3
# Below this, the best cross-encoder score of a search says that no candidate
# clearly answers (2026-11-29). Qwen3-Reranker scores are probabilities: a
# passage that answers sits near 1, one on another subject near 0. The tool
# result then says so, so the agent tries other terms or reports a gap
# instead of answering from the least bad page.
RERANK_WEAK_SCORE = float(os.environ.get("MPA_RERANK_WEAK_SCORE", "0.15"))

# Search kind the model may pick -> internal mode. "auto" leaves the decision to
# the configuration. The VALUES stay German: they are part of the German schema
# descriptions below and are what the model emits.
_MODES = {"exakt": "bm25", "bm25": "bm25", "stichwort": "bm25",
          "semantisch": "dense", "dense": "dense", "vektor": "dense",
          "hybrid": "hybrid", "auto": None}

# ---- tool schemas (native Ollama tool-calling; args arrive as dicts) --------
_MODE_SCHEMA = {
    "type": "string", "enum": ["auto", "exakt", "semantisch"],
    "description": "Suchart. 'auto' (Standard) lässt die eingestellte"
                   " Kombination aus Stichwort- und Bedeutungssuche laufen."
                   " 'exakt' sucht NUR nach den Wörtern selbst — nimm das, wenn"
                   " genau diese Zeichenfolge vorkommen muss (Norm,"
                   " MPA-/Auftragsnummer, Kurzbezeichnung, Eigenname)."
                   " 'semantisch' sucht NUR nach Bedeutung — für"
                   " Umschreibungen ohne feststehenden Fachbegriff."}

#: The filter arguments of `search` and `filter_reports`, built from WHAT THIS
#: CORPUS KNOWS (`mpa_corpus.fields`). They were eight hand-written properties
#: with the MPA's vocabulary in their descriptions — "Verfahrens-Kürzel: WPS,
#: FSW, USS, …", "grober Werkstoff-Kürzel-Tag (Al, Cu, Zn, AUS …)" — so the
#: model of a deployment that reads contracts was offered welding processes to
#: filter by, and its own `mandant` not at all.
#:
#: Only the FACETS. A field with no facet is reachable through the query
#: language and is not worth an argument in a schema the model re-reads every
#: round; that is the same line `/api/filters` draws for the badges.


def _filter_args(conn, catalog: list[dict]) -> dict:
    """Declared facets -> JSON-schema properties, in the archive's own words.

    Three sources per field and each was already there: the name the
    declaration gives it, the sentence it describes itself with, and — for a
    closed list — the abbreviations `_valid_filter_values` reads out of the
    corpus. A comparable field contributes its two bounds instead of itself,
    which is the shape `year_from`/`year_to` had and the reason it is now
    every `int` field's shape.
    """
    out: dict = {}
    for f in sorted(catalog, key=lambda f: f["id"]):
        if not f.get("facet") or f.get("plugin"):
            continue
        key, kind = f["id"], f.get("type") or "string"
        label = (f.get("name") or {}).get("de") or key
        if kind == "int":
            hint = f"{label} (Zahl)"
            out[f"{key}_from"] = {"type": "integer",
                                  "description": f"{hint}, ab"}
            out[f"{key}_to"] = {"type": "integer",
                                "description": f"{hint}, bis"}
            continue
        parts = [label]
        if f.get("describe"):
            parts.append(f["describe"])
        if kind in ("enum", "multi"):
            values = _valid_filter_values(conn, key)
            if values:
                parts.append(f"gültige Werte: {values}")
            parts.append("nur setzen, wenn der Nutzer ausdrücklich danach"
                         " eingrenzt — sonst fallen passende Treffer weg")
        else:
            parts.append("Teilstring reicht")
        out[key] = {"type": "string", "description": " — ".join(parts)}
    return out


def _search_schema(filters: dict) -> dict:
    return {"type": "function", "function": {
        "name": "search",
        "description": "Suche über alle Berichtsseiten. Stichwortsuche"
                       " (BM25-Suchleiter) und Bedeutungssuche (Vektoren) werden"
                       " standardmäßig zusammengeführt; über 'mode' kannst du das"
                       " auf eine der beiden Arten einschränken. Die Stichwortsuche"
                       " erweitert automatisch um Schreibvarianten,"
                       " Deutsch/Englisch-Synonyme, gängige Kürzel und"
                       " fachliche Äquivalenzen; angewandte"
                       " Erweiterungen stehen im Ergebnis. Liefert Snippets mit"
                       " Quellen-Nummern. Kurze Begriffe suchen besser als Sätze.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "Suchbegriffe, 1-4 Wörter"},
            "mode": _MODE_SCHEMA,
            **filters,
        }, "required": ["query"]}}}


def _reports_schema(filters: dict) -> dict:
    return {"type": "function", "function": {
        "name": "filter_reports",
        "description": "Berichte nach Metadaten auflisten (Dokumentebene, ohne"
                       " Volltextsuche) — für 'welche Berichte gibt es zu Kunde X"
                       " oder aus Zeitraum T' und die Gesamtzahl. Die Kategorie-Tags"
                       " sind grob und oft UNVOLLSTÄNDIG: ein passender Bericht"
                       " ohne gesetztes Tag fällt still heraus. Für inhaltliche"
                       " Fragen daher lieber search; Kategorie-Filter nur, wenn"
                       " der Nutzer ausdrücklich eingrenzt. Mindestens ein Filter.",
        "parameters": {"type": "object", "properties": dict(filters)}}}


_SEARCH_DOC = {"type": "function", "function": {
    "name": "search_document",
    "description": "Suche INNERHALB EINES einzelnen Berichts — findet die"
                   " relevanten Seiten in genau dieser Datei, ohne sie von vorne"
                   " bis hinten durchlesen zu müssen. Dafür gedacht, gezielt eine"
                   " Stelle in einem bekannten Bericht zu finden (Dateiname aus"
                   " einer vorigen Suche/filter_reports). Gleiche Suchart und"
                   " Suchleiter wie search (Schreibvarianten, Synonyme,"
                   " Äquivalenzen, 'mode'); liefert Snippets mit"
                   " Quellen-Nummern und Seitenzahl.",
    "parameters": {"type": "object", "properties": {
        "file": {"type": "string", "description":
                 "Dateiname des Berichts (exakt, wie in den Quellen angezeigt)"},
        "query": {"type": "string", "description": "Suchbegriffe, 1-4 Wörter"},
        "mode": _MODE_SCHEMA,
    }, "required": ["file", "query"]}}}

_FIND_FIGURES = {"type": "function", "function": {
    "name": "find_figures",
    "description": "Abbildungen UND Tabellen im Bildbestand finden (Diagramme,"
                   " Fotos, Zeichnungen, Datentabellen) — gesucht"
                   " wird über ihre Beschreibung, Bildunterschrift und"
                   " Tabelleninhalt. Nutze das, wenn eine Grafik oder Tabelle die"
                   " Frage direkt beantwortet oder den Beleg anschaulich macht. Jede"
                   " Fundstelle bekommt eine Quellennummer; zum ANZEIGEN im"
                   " Antworttext schreibe sie als Markdown-Bild"
                   " ![kurze Bildunterschrift](quelle:N) in eine eigene Zeile (N ="
                   " Quellennummer), dann erscheint sie eingebettet. Als bloßer Beleg"
                   " ist auch [Quelle N] möglich. Optional auf einen Bericht (file)"
                   " eingrenzen. Um die Abbildungen EINES Berichts zu zeigen ('zeig"
                   " mir Grafiken aus Bericht X'), file setzen und query weglassen —"
                   " dann werden die Abbildungen/Tabellen des Berichts der Reihe nach"
                   " aufgelistet.",
    "parameters": {"type": "object", "properties": {
        "query": {"type": "string", "description":
                  "Suchbegriffe, 1-4 Wörter (z.B. 'Foto Probe Bruchfläche'"
                  " oder 'Kennwerte Tabelle'). Weglassen, um die"
                  " Abbildungen eines Berichts (file) zu durchstöbern."},
        "file": {"type": "string", "description":
                 "optional: nur in diesem Bericht suchen; ohne query die"
                 " Abbildungen dieses Berichts auflisten (Dateiname)"},
    }, "required": []}}}

#: What the agent may ask to have COMPUTED. The engine's vocabulary, not a
#: second one beside it (`mpa_corpus.demand.WHATS`): the button on the project
#: page speaks the same three words, and the resolution to content types is one
#: function against the graph. A short allowlist on purpose — this is the one
#: tool that spends GPU, and "whatever the graph can do" is not a thing to hand
#: a model.
from mpa_corpus import demand as _demand

DEMAND_FIGURES = _demand.WHAT_FIGURES
DEMAND_FIGURE_TEXTS = _demand.WHAT_FIGURE_TEXTS
DEMAND_PAGE_TEXTS = _demand.WHAT_PAGE_TEXTS
DEMANDS = _demand.WHATS

#: How many demands one turn may put GPU behind. A budget and not a rate limit:
#: the point is that a model which decides everything needs analysing cannot
#: spend an afternoon of the cluster on one question. Held in the turn's own
#: registry, so it resets with the turn and nothing is remembered between them.
DEMAND_BUDGET = 3
_DEMAND_SPENT = "_demands_spent"

_REQUEST_ANALYSIS = {"type": "function", "function": {
    "name": "request_analysis",
    "description": "Fehlende Analyse für EINEN Bericht (oder eine Seite davon)"
                   " nachrechnen lassen, wenn ein anderes Werkzeug nichts"
                   " gefunden hat, obwohl es etwas geben müsste — z.B."
                   " find_figures liefert keine Abbildungen, oder read_page"
                   " gibt keinen Text. Rechnet nur das Genannte, nichts"
                   " darüber hinaus, und braucht je Aufruf Sekunden bis"
                   " Minuten. Nicht vorsorglich aufrufen und nicht, um eine"
                   " Suche zu wiederholen: erst suchen, und nur wenn dabei"
                   " nachweislich etwas fehlt, hier nachfragen. Danach das"
                   " ursprüngliche Werkzeug noch einmal aufrufen. Ausnahme:"
                   " eine in den Chat gelegte Datei, die als „noch nicht"
                   " analysiert“ genannt ist — die wird hiermit zuerst"
                   " gelesen, so weit die Frage es braucht.",
    "parameters": {"type": "object", "properties": {
        "what": {"type": "string", "enum": list(DEMANDS), "description":
                 "figures = die Abbildungen/Tabellen heraustrennen;"
                 " figure_texts = Beschreibungen dieser Abbildungen;"
                 " page_texts = den Text der Seiten"},
        "file": {"type": "string", "description":
                 "der Bericht (Dateiname), verbindlich"},
        "page": {"type": "integer", "description":
                 "optional: nur diese Seite, Zahl wie im PDF (1-basiert)."
                 " Weglassen heisst der ganze Bericht und kostet"
                 " entsprechend mehr."},
        "confirm": {"type": "boolean", "description":
                    "nur setzen, nachdem der Nutzer der genannten Wartezeit"
                    " ausdrücklich zugestimmt hat (ask_user)"},
    }, "required": ["what", "file"]}}}

_READ = {"type": "function", "function": {
    "name": "read_page",
    "description": "Volltext einer Berichtsseite lesen (Kontext einer"
                   " Fundstelle). Seitenzahlen wie im PDF, 1-basiert. Bei einer"
                   " Datei ohne Seiten (Tabellenblatt, Messreihe) ist es der"
                   " n-te Abschnitt, ebenfalls ab 1.",
    "parameters": {"type": "object", "properties": {
        "file": {"type": "string"}, "page": {"type": "integer"},
    }, "required": ["file", "page"]}}}

_DOCINFO = {"type": "function", "function": {
    "name": "document_info",
    "description": "Was über einen Bericht bekannt ist: die Merkmale, die der"
                   " Datensatz erklärt (etwa Kunde, Datum, Gegenstand),"
                   " Zusammenfassung, Vorhaben.",
    "parameters": {"type": "object", "properties": {
        "file": {"type": "string"}}, "required": ["file"]}}}

_ASK_USER = {"type": "function", "function": {
    "name": "ask_user",
    "description": "EINE gezielte Rückfrage an den Nutzer, wenn der Auftrag"
                   " mehrdeutig ist oder eine Richtungsentscheidung ansteht. Die"
                   " Recherche pausiert; die Antwort kommt als Werkzeug-Ergebnis"
                   " zurück. Sparsam einsetzen.",
    "parameters": {"type": "object", "properties": {
        "question": {"type": "string", "description": "die Rückfrage, kurz"},
        "options": {"type": "array", "items": {"type": "string"},
                    "description": "optional 2-4 kurze Antwortmöglichkeiten"},
    }, "required": ["question"]}}}

_MEMORY_WRITE = {"type": "function", "function": {
    "name": "memory_write",
    "description": "Eine kurze Notiz in deinen Arbeitsspeicher schreiben"
                   " (Zwischenergebnis, Merkposten für diese Recherche). Wird mit"
                   " deinen Subagenten geteilt. KEINE Beleg-Ersatz — belege"
                   " Aussagen weiter mit [Quelle N].",
    "parameters": {"type": "object", "properties": {
        "note": {"type": "string", "description": "die Notiz, ein bis zwei Sätze"},
    }, "required": ["note"]}}}

_MEMORY_READ = {"type": "function", "function": {
    "name": "memory_read",
    "description": "Die neuesten Notizen deines Arbeitsspeichers lesen;"
                   " ältere werden gezählt.",
    "parameters": {"type": "object", "properties": {}}}}

def _delegate_schema() -> dict:
    """The delegate tool — offered only with subagents switched on (the
    swarm tier, 2026-11-29): the lead decides itself whether to fan out, into
    how many directions, and whether to send another wave. It suggests
    SWARM_FANOUT_MIN..MAX subtasks; a wave has no cap."""
    from backend.services.agentgraph.config import SWARM_FANOUT_MAX
    return {"type": "function", "function": {
        "name": "delegate",
        "description": "Eng umrissene Teilaufgaben an Subagenten geben, die"
                       " parallel recherchieren und dir je einen Digest mit"
                       " Belegen zurückgeben. Jede Teilaufgabe ist eine"
                       " eigenständige, konkrete Anweisung, ohne Überschneidung"
                       " mit den anderen (nenne den Bericht/Dateinamen, wenn"
                       " bekannt). Lohnt sich, wenn die Frage in unabhängige"
                       " Richtungen zerfällt; für eine einzelne Suche NICHT"
                       " delegieren.",
        "parameters": {"type": "object", "properties": {
            "tasks": {"type": "array", "items": {"type": "string"},
                      "description": f"2-{max(2, int(SWARM_FANOUT_MAX))} konkrete"
                                     " Teilaufgaben, je ein Satz (mehr, wenn"
                                     " die Frage mehr Richtungen hat)"},
        }, "required": ["tasks"]}}}


_DELEGATE = _delegate_schema()

def _live_filters(conn=None) -> dict:
    """The filter arguments of the corpus as it is served.

    Resolved per turn rather than at import, because which facts exist is a
    property of the adopted run since 2026-08-29 — a constant here would
    describe whatever graph was primary when the process started.
    """
    from backend.data import connect
    from backend.data.search import shared as search_shared

    own = conn is None
    conn = conn or connect()
    try:
        state = search_shared.with_state(conn, None)
        catalog = (state[search_shared.STATE] or {}).get("fields") or []
        return _filter_args(conn, catalog)
    finally:
        if own:
            conn.close()


# Main agent: the report tools. `delegate` only with subagents switched on
# (`swarm`). Subagent: no delegate (no recursion), no ask_user.
def _base_tools(filters: dict, swarm: bool = False) -> list[dict]:
    return [_search_schema(filters), _SEARCH_DOC, _reports_schema(filters),
            _FIND_FIGURES, _READ, _DOCINFO, _REQUEST_ANALYSIS, _ASK_USER,
            _MEMORY_WRITE, _MEMORY_READ] + ([_DELEGATE] if swarm else [])


def subagent_tools(conn=None) -> list[dict]:
    filters = _live_filters(conn)
    return [_search_schema(filters), _SEARCH_DOC, _FIND_FIGURES, _READ,
            _DOCINFO, _MEMORY_WRITE, _MEMORY_READ]


def tools_for(conn=None, swarm: bool = False) -> list[dict]:
    """The main agent's tool list for ONE turn: the report tools.

    `swarm`: the person switched subagents on for the turn (the tier
    `swarm`), and only then is `delegate` offered — the lead decides itself
    whether and how to use it. Every other turn has no way to fan out
    (2026-11-29, "The lead agent runs the subagents").
    """
    return _base_tools(_live_filters(conn), swarm)


_SNIPPET_CHARS = 240   # display snippet cap for the UI result rows


def _stem(name: str) -> str:
    """The name without its extension, case-folded. The extension of the LAST
    segment only: a folder with a dot in it is not an extension."""
    head, _, leaf = (name or "").strip().rpartition("/")
    leaf = leaf.rsplit(".", 1)[0] if "." in leaf.lstrip(".") else leaf
    return f"{head}/{leaf}".casefold() if head else leaf.casefold()


def _resolve_file(conn, file: str) -> str:
    """Map a model-supplied report name to the exact stored name.

    The file-scoped tools (find_figures/read_page/document_info/search_document)
    match on the name exactly, but the LLM does not reliably reproduce the
    stored one — between runs it drops or adds the .pdf extension and varies
    case — so a near-miss silently returns nothing (the retry that finds no
    figures although the first run did). Match exactly first, then tolerantly on
    the extension-stripped, case-folded stem; only a UNIQUE tolerant match
    counts. Falls back to the input unchanged when there is no unique match, so
    genuinely unknown files keep their existing 'not found' messaging.

    Both names are looked at, and one of them can be missing. `filename` is what
    a report imported through the bulk path has and what the search ladder
    filters on; `name` is what a file is called in the TREE, and a file a plugin
    put there has only that. Reading `filename` alone raised on the NULL as soon
    as one such file existed — the whole turn, not the one tool.

    And the PATH in its project, because that is how a person names a file in a
    tree and how the projects page shows it: "Scans/DGUV-209-077_Scan.pdf" was
    no name of anything, so the agent told the person the file did not exist
    and read the other copy of the leaflet instead (2026-10-06). The project's
    name in front of the path names a file across projects ("Vorhaben/Scans/
    X.pdf"), which is how two reports of one name are told apart. A path that
    has more in front than that (a folder the model made up) is matched by its
    longest tail that names exactly one file.
    """
    file = (file or "").strip().strip("/")
    if not file:
        return file
    seen, seen_params = _seen_sql()
    names = {n for r in conn.execute(
                 f"SELECT d.filename, d.name, d.path_in_project,"
                 f" {_QUALIFIED} AS qualified FROM files d WHERE 1=1{seen}",
                 seen_params)
             for n in (r["filename"], r["name"], r["path_in_project"],
                       r["qualified"]) if n}
    if file in names:
        return file
    segments = file.split("/")
    for start in range(len(segments)):
        tail = "/".join(segments[start:])
        if tail in names:
            return tail
        want = _stem(tail)
        matches = sorted({n for n in names if _stem(n) == want})
        if len(matches) == 1:
            return matches[0]
    return file


def _file_rows(conn, name: str, columns: str = "*") -> list:
    """Every file a model-supplied name answers to.

    By either name for the reason `_resolve_file` looks at both: `filename` is
    what a report imported through the bulk path has, `name` is what a file is
    called in the TREE, and a file a plugin put there has only the second.

    More than one is a real answer and not an error. A name in a tree of
    projects is not an identity, and a caller that wants one file has to decide
    what to do about two rather than take the lower id — which would answer
    about a report nobody asked for."""
    # Aliased `d`, because a caller may splice in the expression a hit row
    # builds its declared facts with (`shared.facts_sql`), and that is written
    # against `d` like every other SELECT in the search layer.
    seen, seen_params = _seen_sql()
    return conn.execute(
        f"SELECT {columns} FROM files d WHERE (d.filename = ? OR d.name = ?"
        f" OR d.path_in_project = ? OR {_QUALIFIED} = ?){seen}",
        (name, name, name, name, *seen_params)).fetchall()


#: What the conversation a tool runs for may see: the files put into this chat
#: that are not holdings (`shared.CHAT_FILES`) and the projects its person
#: reads (`access.VISIBLE`). Set for the length of one tool call by
#: `dispatch_readonly`, out of the turn's filters, so the tools that name a
#: file without searching (`read_page`, `document_info`, a picture's label)
#: see what the searches see and no more.
_SEEN: contextvars.ContextVar[dict] = contextvars.ContextVar(
    "agent_seen", default={})


def _seen_sql() -> tuple[str, list]:
    """What this conversation may read, as an `AND` over `d`."""
    return search_shared.holdings_sql(_SEEN.get())


#: A file's name across projects: its project's name, then its path there.
#: `||` concatenates in both dialects; a file without a project has none.
_QUALIFIED = ("(SELECT p.name FROM projects p WHERE p.id = d.project_id)"
              " || '/' || d.path_in_project")


def _one_file(conn, name: str, lang: str, columns: str = "*"):
    """(row, refusal): the ONE file a name means, or what to tell the model.

    No file is (None, None) — each tool words "unknown" its own way. More than
    one is a refusal that lists them by the names that DO tell them apart. It
    used to send the model off to "name the project or the MPA number", which
    no tool takes: two projects holding one report name made that report
    unreachable, and the agent went round for twenty-two calls (2026-10-06)."""
    rows = _file_rows(conn, name, f"{columns}, {_QUALIFIED} AS _qualified")
    if len(rows) == 1:
        return rows[0], None
    if not rows:
        return None, None
    choices = ", ".join(f"„{r['_qualified']}“" for r in rows if r["_qualified"])
    return None, t("agent.file.ambiguous", lang, file=name, choices=choices)


def _file_row(conn, name: str, columns: str = "*"):
    """The ONE file a name means, or None where there is no such file or more
    than one."""
    rows = _file_rows(conn, name, columns)
    return rows[0] if len(rows) == 1 else None


def _query_terms(query: str) -> list[str]:
    """Search terms as substitute highlights for hits without FTS markers
    (vector hits). Short words and filler drop out, so the viewer does not paint
    half a page yellow."""
    terms = [w for w in re.findall(r"[\wÄÖÜäöüß.\-/]{3,}", query or "")
             if w.lower() not in STOPWORDS]
    return terms[:6]


def _address(hit: dict) -> dict:
    """The citation address out of a retrieval hit: file, generation, item,
    locator. Whatever the hit does not carry is left out rather than guessed —
    a source without an address falls back to the report-and-page citation it
    has always been, and one WITH an address can be resolved by whoever owns
    the type of thing it points at."""
    keys = ("file_id", "file_version", "item_type", "item_id", "locator")
    return {k: hit[k] for k in keys if hit.get(k) is not None}


def _result_row(no: int | None, file: str, hit: dict | None = None,
                snippet: str | None = None,
                matches: list[str] | None = None,
                place: str | None = None,
                lang: str | None = None) -> dict:
    """A clickable result row for the frontend tool step (open what was found,
    highlight the matched terms). Kept small — a display aid, not state.

    It carries the ADDRESS where the hit has one, so a row into a plugin's kind
    of part opens in that plugin's viewer instead of trying to be a page of a
    PDF, and `place` says how that address reads. It used to be `page`, copied
    off the locator here — which meant a row into a sheet said page `undefined`
    and the browser had to keep a second way of labelling the same find."""
    row: dict = {"file": file}
    if hit is not None:
        row.update(_address(hit))
        place = search_shared.place_of(hit, lang) or place
    if place:
        row["place"] = place
    if no is not None:
        row["no"] = no
    if snippet:
        clean = re.sub(r"\s+", " ", snippet).strip()
        row["snippet"] = clean[:_SNIPPET_CHARS] + ("…" if len(clean) > _SNIPPET_CHARS else "")
    if matches:
        row["matches"] = matches
    return row


# ---- handlers (faithful ports of backend.services.agent._tool_*) ------------
# Handlers return (text, count, results): `text` is the tool message the model
# reads, `results` the clickable rows the frontend renders under the tool step.
#: The structured record of the LAST page retrieval on this thread — which
#: channels ran (BM25 / vectors), their counts and timings, and the reranker.
#: Same facts as the text hints the model reads, but machine-shaped: graph.py
#: hands it out on the tool's done event so the agent feed can DRAW the search
#: instead of describing it. Thread-local because subagents dispatch in
#: parallel threads; handed out once per take.
_retrieval_meta = threading.local()


def take_retrieval_meta() -> dict | None:
    """The last retrieval's channel/rerank record on this thread, once."""
    meta = getattr(_retrieval_meta, "value", None)
    _retrieval_meta.value = None
    return meta


def _note_retrieval(mode: str, channels: list[dict],
                    rerank: dict | None = None,
                    config: dict | None = None,
                    embed_ms: int | None = None) -> None:
    meta: dict = {"mode": mode, "channels": channels}
    if rerank:
        meta["rerank"] = rerank
    model = (config or {}).get("embed_model")
    if model:
        meta["embed_model"] = model
    if embed_ms is not None:
        # The query's embedding, once: it runs beside the keyword arm since
        # `embeddings.prefetch_query`, so no vector arm's `ms` holds it any
        # more — measured, and shown nowhere, it was a step without a time.
        meta["embed_ms"] = int(embed_ms)
    _retrieval_meta.value = meta


def _channels_hint(channels: list[dict], lang: str) -> str | None:
    """The transparency line of a multi-channel retrieval: every arm with its
    hit count and timing, failed arms named — no phase is hidden."""
    if len(channels) <= 1:
        return None
    parts = []
    for ch in channels:
        name = S(f"search.channel.{ch['id']}", lang)
        if ch.get("error"):
            # The reason travels along: "unavailable" alone left a dead arm
            # unexplained for a day (2026-08-27).
            reason = str(ch["error"])[:80]
            parts.append(f"{name} {S('search.channel.failed', lang)} ({reason})")
        else:
            parts.append(f"{name} {ch['count']} ({ch['ms']} ms)")
    return S("search.channels", lang, parts=", ".join(parts))


def _rerank_settings(config: dict) -> tuple[str, int]:
    """(reranker model, fused candidate pool before the cut) of a data state —
    empty model = no reranking (`configs.reranker_of`: the pipeline's, else
    the house default)."""
    rp = config.get("retrieval_params") or {}
    model = configs.reranker_of(rp)
    try:
        pool = int(rp.get("rerank_candidates") or 24)
    except (TypeError, ValueError):
        pool = 24
    return model, max(SNIPPET_LIMIT, min(pool, FUSION_CANDIDATES))


def _retrieve_pages(conn, query: str, filters: dict | None, lang: str,
                    config: dict,
                    mode: str | None) -> tuple[list[dict], list[str], str]:
    """Page retrieval in the kind of the configuration (or the one the model
    asked for): bm25 = search ladder, dense = vectors, hybrid = every channel
    the data state carries (BM25, page vectors, evidence-unit vectors, visual
    page vectors) fused over RRF — and, when the pipeline configures one, a
    cross-encoder reranker BEHIND the fusion. Returns (hits, hints, kind hint);
    the hints carry the per-channel counts and timings.

    Falls back to the search ladder when the vector arm errors (embedding model
    cold, Ollama gone) — a piece of research must not fail on that; the kind
    hint names the fallback so it stays visible."""
    # Whose projection this research reads. The turn already resolved a data
    # state — a pinned run, a named pipeline, the adopted run, the primary
    # pipeline — and until 2026-08-26 that state could scope the dense arms and
    # not the keyword one, because there was only ever one projected text. Now
    # every pipeline publishes its own, so the state has to say which, or two
    # comparison columns answer with byte-identical keyword hits.
    filters = search_shared.with_state(conn, filters or None,
                                       configs.search_state(config))
    mode = mode or config.get("retrieval") or "hybrid"
    if mode == "bm25":
        hits, hints, _ = search_pages_tolerant(conn, query, limit=SNIPPET_LIMIT,
                                               filters=filters or None, lang=lang)
        _note_retrieval("bm25", [{"id": "bm25", "count": len(hits)}])
        return hits, hints, ""
    try:
        if mode == "dense":
            return _retrieve_dense(conn, query, filters, lang, config)
        return _retrieve_hybrid(conn, query, filters, lang, config)
    except Exception as exc:   # noqa: BLE001
        _log.warning("vector search failed (%s) — falling back to BM25", exc)
        hits, hints, _ = search_pages_tolerant(conn, query, limit=SNIPPET_LIMIT,
                                               filters=filters or None, lang=lang)
        _note_retrieval("dense_failed", [{"id": "bm25", "count": len(hits)}])
        return hits, hints, S("search.dense_failed", lang)


def _retrieve_dense(conn, query: str, filters: dict | None, lang: str,
                    config: dict) -> tuple[list[dict], list[str], str]:
    """The vector arm alone; keyword hits where no vectors are present."""
    from backend.data import embeddings

    hits = embeddings.search_dense(
        conn, query, limit=SNIPPET_LIMIT, filters=filters or None,
        model=config["embed_model"],
        channels_declared=config.get("vector_channels") or None)
    if hits:
        _note_retrieval("dense", [{"id": "dense", "count": len(hits)}],
                        config=config)
        return hits, [], S("search.mode.dense", lang)
    # No vectors present -> keyword hits are better than nothing.
    hits, hints, _ = search_pages_tolerant(
        conn, query, limit=SNIPPET_LIMIT, filters=filters or None,
        lang=lang)
    _note_retrieval("no_vectors", [{"id": "bm25", "count": len(hits)}])
    return hits, hints, S("search.no_vectors", lang)


def _retrieve_hybrid(conn, query: str, filters: dict | None, lang: str,
                     config: dict) -> tuple[list[dict], list[str], str]:
    """Every channel fused over RRF, then the configured reranker."""
    from backend.data import embeddings

    reranker, pool = _rerank_settings(config)
    hits, hints, channels = embeddings.search_hybrid(
        conn, query, limit=pool if reranker else SNIPPET_LIMIT,
        candidates=FUSION_CANDIDATES,
        model=config["embed_model"], filters=filters or None, lang=lang,
        visual_model=config.get("visual_model") or None,
        channels_declared=config.get("vector_channels") or None,
        # Every arm's best reaches the cross-encoder (`embeddings.rrf`).
        reserve=RERANK_RESERVE if reranker else 0)
    channel_note = _channels_hint(channels, lang)
    if channel_note:
        hints = hints + [channel_note]
    # The machine-shaped copy of the same facts, for the live feed.
    meta_channels = [
        ({"id": str(ch["id"]), "error": True} if ch.get("error") else
         {"id": str(ch["id"]), "count": int(ch.get("count") or 0),
          "ms": int(ch.get("ms") or 0)})
        for ch in channels
    ]
    rerank_meta = None
    if reranker and len(hits) > 1:
        hits, hints, rerank_meta = _rerank_fused(conn, query, hits, hints,
                                                 filters, lang, reranker)
    else:
        hits = hits[:SNIPPET_LIMIT]
    embed_ms = next((int(ch["embed_ms"]) for ch in channels
                     if ch.get("embed_ms") is not None), None)
    _note_retrieval("hybrid", meta_channels, rerank=rerank_meta,
                    config=config, embed_ms=embed_ms)
    return hits, hints, S("search.mode.hybrid", lang)


def _rerank_fused(conn, query: str, hits: list[dict], hints: list[str],
                  filters: dict | None, lang: str,
                  reranker: str) -> tuple[list[dict], list[str], dict]:
    """The cross-encoder behind the fusion; on failure the fused order,
    with a hint that says so."""
    from backend.services import rerank as rerank_service

    try:
        candidates = len(hits)
        hits, secs = rerank_service.rerank_hits(
            conn, query, hits, reranker, limit=SNIPPET_LIMIT,
            text_steps=search_shared.text_steps(filters))
        hints = hints + [S("search.rerank", lang, n=candidates,
                           model=reranker, s=f"{secs:.1f}")]
        best = max((float(h.get("rerank_score") or 0.0) for h in hits),
                   default=0.0)
        rerank_meta = {"model": reranker, "candidates": candidates,
                       "kept": len(hits), "s": round(secs, 1),
                       "best": round(best, 4)}
    except Exception as exc:   # noqa: BLE001
        _log.warning("cross-encoder rerank failed: %s", exc)
        hits = hits[:SNIPPET_LIMIT]
        hints = hints + [S("search.rerank_failed", lang,
                           error=str(exc)[:120])]
        rerank_meta = {"model": reranker, "error": True}
    return hits, hints, rerank_meta


def _search_hits(conn, reg: dict, query: str, filters: dict | None,
                 lang: str, config: dict,
                 mode: str | None = None) -> tuple[str, int, list[dict]]:
    """Shared body of search / search_document — the retrieval differs only in
    the filename scope carried in `filters`."""
    hits, hints, note = _retrieve_pages(conn, query, filters, lang, config, mode)
    lines, results = [], []
    if note:
        lines.append(note)
    if hints:
        lines.append(t("agent.search.ladder", lang, hints="; ".join(hints)))
    for h in hits:
        # Vector hits carry no FTS markers (>>…<<) — the PDF viewer then
        # highlights the search terms itself instead, or the find would open
        # without any highlighting at all.
        matches = snippet_hits(h["snippet"]) or _query_terms(query)
        # WHERE this was found, named by the type that owns it — the one
        # string, registered as the citation's place, printed in the line the
        # model reads and handed to the browser in the result row.
        place = search_shared.place_of(h, lang)
        n = sources.register(reg, h["filename"], place,
                             matches=matches, facts=_facts(h), **_address(h))
        snippet = re.sub(r"\s+", " ", h["snippet"])
        facts = _fact_line(h, lang)
        lines.append(f"[Quelle {n}] {h['filename']}"
                     + (f" {place}" if place else "")
                     + (f" ({facts})" if facts else "")
                     + f": {snippet}")
        results.append(_result_row(n, h["filename"], h, h["snippet"], matches,
                                   lang=lang))
    if not hits:
        lines.append(t("agent.search.no_hits", lang))
    else:
        weak = _weak_rerank(hits)
        if weak is not None:
            lines.append(S("search.rerank_weak", lang, score=f"{weak:.2f}"))
    return "\n".join(lines), len(hits), results


def _weak_rerank(hits: list[dict]) -> float | None:
    """The best cross-encoder score of a reranked search where it is below
    RERANK_WEAK_SCORE — none of the candidates clearly answers; None for a
    search that was not reranked or found something that does."""
    scores = [float(h["rerank_score"]) for h in hits
              if h.get("rerank_score") is not None]
    if not scores:
        return None
    best = max(scores)
    return best if best < RERANK_WEAK_SCORE else None


def _facts(h: dict) -> list[dict]:
    """The declared facts a hit carries (`shared.as_hit`), or none."""
    return list(h.get("facts") or ())


def _fact_line(h: dict, lang: str) -> str:
    """What a report is, in one clause, for a text a MODEL reads.

    `Name: Wert`, joined — a model has no column headers, so a bare value tells
    it nothing about what kind of fact it is looking at. The browser's subline
    joins the values alone, because there the name of the field is the shape of
    the list.

    It was `(Kunde: X)` here, `doc_type, ca. year, MPA-Nr n, Kunde: X` in the
    report list and `doc_type, MPA-Nr n` in the document info — three different
    hand-picked subsets of the same five MPA facts, in one file.
    """
    return " · ".join(f"{_fact_name(f, lang)}: {f['value']}" for f in _facts(h))


def _stated_facts(stated: dict, declared: list[dict],
                  role: str | None = None) -> list[dict]:
    """The declared facts of one FILE, out of what its steps said.

    The same shape a hit row carries (`shared.as_hit`), built from the
    projection instead of from a SELECT — `document_info` holds the whole
    statement already and has no row to alias columns onto. `role` narrows it
    to one `display` role; None takes everything declared.
    """
    out = []
    for f in declared:
        if role is not None and (f.get("display") or "") != role:
            continue
        values = stated.get(f["id"]) or []
        if values:
            out.append({"id": f["id"], "name": dict(f.get("name") or {}),
                        "value": ", ".join(str(v) for v in values)})
    return out


def _fact_name(f: dict, lang: str) -> str:
    names = f.get("name") or {}
    return (names.get(lang) or names.get("de") or names.get("en-US")
            or f.get("id") or "")


def _mode_arg(args: dict) -> str | None:
    """Map the search kind the model asked for onto the internal mode. Unknown
    values count as 'auto' (the configuration decides)."""
    return _MODES.get(str(args.get("mode") or "auto").strip().lower())


def tool_search(conn, reg: dict, args: dict, filters: dict | None,
                lang: str, config: dict) -> tuple[str, int, list[dict]]:
    # Whatever the schema offered this turn, from the same place — an
    # argument the model was shown must not be one this function then drops.
    # It was three names of the MPA's, while `_search_schema` already offered
    # every declared facet, so a model that filtered by `verfahren` was
    # answered out of the unfiltered corpus without being told.
    f = dict(filters or {})
    f.update({k: args[k] for k in _live_filters(conn) if args.get(k)})
    return _search_hits(conn, reg, args.get("query", ""), f or None, lang,
                        config, _mode_arg(args))


def tool_search_document(conn, reg: dict, args: dict, filters: dict | None,
                         lang: str, config: dict) -> tuple[str, int, list[dict]]:
    """Search scoped to a SINGLE report — find the relevant pages without
    reading it front to back. Inherited UI filters still apply; the report
    hard-scopes on top.

    The scope travels as the file's ID. A model names a report the way a person
    does and that is right, but a name is resolved HERE, once; passing it on as
    a name made the ladder filter `d.filename` in SQL, which two reports of
    that name in two projects both answer to and a file a plugin placed answers
    to not at all."""
    file = _resolve_file(conn, args.get("file") or "")
    if not file:
        return t("agent.searchdoc.need_file", lang), 0, []
    # Two projects, one report name: searching both was what the filename
    # filter did, and it answers a question about one report out of another;
    # answering "no hits" would be a true-sounding sentence about a report full
    # of them. Say which of the two problems it is, with the names that tell
    # the two apart.
    doc, refusal = _one_file(conn, file, lang, "d.id")
    if refusal:
        return refusal, 0, []
    if doc is None:
        return t("agent.file.unknown", lang, file=file), 0, []
    f = dict(filters or {})
    f["file_id"] = int(doc["id"])
    text, count, results = _search_hits(conn, reg, args.get("query", ""), f, lang,
                                        config, _mode_arg(args))
    if not count:
        text = t("agent.searchdoc.no_hits", lang, file=file)
    return text, count, results


def _browse_pictures(conn, file: str, config: dict) -> list[dict]:
    """Every picture of one file, whatever made it — the browse behind
    "show me the graphics from report X".

    It asked `figures` and nothing else, so a report whose pictures come from a
    plugin answered with none: the pictures existed, were described, embedded
    and findable as passages, and this one tool could not see them. Now it goes
    through the makers the graph declares (`graph.picture_sources`) and asks
    each type where its items are.

    The rows keep the shape the figure search returns, because the caller
    renders both the same way. A picture that is not a crop has no rectangle
    and no page, and says so with None rather than a zero — a bbox of zeroes is
    a box, and something would draw it.

    Returns the rows and how many pictures the file has in all. The listing
    stops at FIGURE_BROWSE_LIMIT, and a stop nobody mentions reads as the
    whole: a leaflet with 29 pictures was reported as having 12 (2026-10-06)."""
    doc = _file_row(conn, file, "id")
    if doc is None:
        return [], 0
    file_id = int(doc["id"])
    meta = _picture_meta(conn, file_id, config)
    out: list[dict] = []
    total = 0
    for source in config.get("picture_sources") or ():
        step = source.get("source_step") or ""
        total += visuals.count_in_file(conn, source["item_type"], file_id, step)
        if len(out) >= FIGURE_BROWSE_LIMIT:
            continue
        found = visuals.in_file(conn, source["item_type"], file_id, step,
                                limit=FIGURE_BROWSE_LIMIT - len(out))
        out += _picture_rows(conn, found, meta, config)
    return out[:FIGURE_BROWSE_LIMIT], max(total, len(out))


def _picture_meta(conn, file_id: int, config: dict | None = None) -> dict:
    """How a citation into this file is LABELLED — the fields of a hit that are
    not about the picture but about the report it sits in.

    The declared facts, through the same expression a search builds them with
    (`shared.facts_sql`) — a browse has to label a citation the same way a
    search does, or one report goes by two names in one answer. It named four
    of the MPA's here and read the fifth off a subselect."""
    state = {search_shared.STATE: configs.search_state(config or {})}
    # Only a file this conversation may read: the label of a picture is read
    # by id, and an id is no permission (`_seen_sql`).
    seen, seen_params = _seen_sql()
    doc = conn.execute(
        f"SELECT id, filename, name, content_version"
        f" {search_shared.facts_sql(state)}"
        f" FROM files d WHERE d.id = ?{seen}",
        (int(file_id), *seen_params)).fetchone()
    if doc is None:
        return {"file_id": int(file_id), "file_version": 1, "filename": ""}
    return {"filename": doc["filename"] or doc["name"],
            "facts": search_shared.as_hit(doc, state)["facts"],
            "file_id": int(doc["id"]),
            # The generation, so a citation into a report that has since been
            # re-read can be told from one into the report as it is now.
            "file_version": int(doc["content_version"] or 1)}


#: The locator keys that make an address a RECTANGLE. Named rather than
#: repeated, because the frontend draws a box only when all four arrive and a
#: partial one would be drawn wrong rather than not at all.
_RECT = frozenset(("x0", "y0", "x1", "y1"))


def _picture_rows(conn, found: list, meta: dict, config: dict) -> list[dict]:
    """`visuals.Visual` records in the shape the figure tool renders.

    One shape for the browse and for the search, because the caller renders
    both the same way and a picture that reads differently depending on how it
    was found is two pictures to whoever is reading. A picture that sits
    nowhere in particular has no rectangle and no page and says so with None
    rather than a zero — a bbox of zeroes is a box, and something would draw
    it.

    Whether there IS a rectangle is read off the LOCATOR, which is where an
    address lives. It used to be read off the way the picture is obtained
    (`way == VISUAL_CROP`), and those are two different questions that happened
    to have one answer while the only rectangle in the platform belonged to the
    only type the host cut out itself. They came apart the moment that type
    became a plugin's and started being drawn on demand like anything else: it
    still sits in a rectangle on a page, and it is not a `crop` any more —
    there is no such way left."""
    rows = []
    for v in found:
        box = v.locator if _RECT <= set(v.locator or {}) else {}
        rows.append({
            **meta, "figure_id": v.id, "item_type": v.type,
            "kind": v.kind, "image_key": v.blob_ref,
            "caption": v.caption, "ref_no": v.ref_no,
            "description": visuals.statement(conn, v.type, v.id,
                                             config.get("describe_step") or ""),
            # What the type calls this spot, rendered by its owner. There was
            # a `page_no` beside it, read off the locator here and nowhere
            # upstream, for a citation register that was keyed on (file, page);
            # the register holds the place now and nothing wants the number.
            "place": v.place,
            "locator": v.locator,
            "x0": box.get("x0"), "y0": box.get("y0"),
            "x1": box.get("x1"), "y1": box.get("y1"),
        })
    return rows


def _figure_address(h: dict) -> dict:
    """A picture hit as an addressable item.

    Every hit carries its TYPE and its own locator, because every hit came
    through `_picture_rows`. It did not always: the keyword arm read the narrow
    tables and returned a crop, so the address was assembled here out of a page
    number and four coordinates — right for a crop and an invented rectangle
    for a picture that is a whole file."""
    return {**h, "item_id": h["figure_id"],
            "locator": h.get("locator") or {}}


def _fig_result_row(no: int, h: dict, label: str) -> dict:
    """Clickable/renderable row for a picture hit: what the frontend needs to
    show it inline and to box it in the viewer.

    `item_type` says where the picture comes from: one door,
    `/api/items/{type}/{id}/media`, which asks the type how the host gets a
    picture of it and either cuts it out of the report or asks the plugin that
    owns it. `bbox` is only there for something that HAS one: a box of four
    Nones is not a box, and a box of four zeroes is one somebody would draw.

    It carries the ADDRESS, the same one the citation registers. A row with an
    `item_type` is opened through `viewer.openItem`, which hands the row to the
    owning viewer as the item — and a row that named the type but not the item
    or its locator opened the report at no place in particular (2026-09-26,
    a click on a find under "Abbildungen finden"). The row lost its page to
    `place` on 2026-08-25 and never got the address that replaced it."""
    desc = re.sub(r"\s+", " ", h.get("description") or "").strip()
    row = {"no": no, "file": h["filename"], "place": h["place"], "kind": h["kind"],
           "image_key": h["image_key"], "figure_id": h["figure_id"],
           "item_type": h["item_type"], "label": label,
           **_address(_figure_address(h))}
    if h.get("x0") is not None:
        row["bbox"] = [h["x0"], h["y0"], h["x1"], h["y1"]]
    if h.get("caption"):
        row["caption"] = h["caption"]
    if desc:
        row["snippet"] = desc[:_SNIPPET_CHARS] + ("…" if len(desc) > _SNIPPET_CHARS else "")
    return row


def _retrieve_figures(conn, query: str, filters: dict | None, config: dict,
                      mode: str | None = None) -> list[dict]:
    """Picture search in the kind of the configuration — the same logic as for
    the pages, only over what is SAID about a picture rather than over its own
    text: keyword, text vectors and — when the data state carries them — the
    crop-image vectors, fused over RRF. A configured multimodal reranker
    re-orders the fused candidates (crop image + description); its failure
    keeps the fused order.

    Three of these arms used to be written out here, reading `figures`,
    `figure_vectors` and `figure_visual_vectors` — the narrow tables of
    `mpa/figure`. So a corpus whose pictures came from a plugin answered "no
    graphics" for pictures that were described, embedded, findable as passages
    and visible in a browse: only the browse had been generalised, and the
    difference read as "the tool works until you type a word". The crops lost
    their own tables on 2026-08-24, and with them this function lost the
    distinction: every picture type goes through `_picture_arms`.
    """
    from backend.data import embeddings

    mode = mode or config.get("retrieval") or "hybrid"
    filters = search_shared.with_state(conn, filters or None,
                                       configs.search_state(config))
    ranked = _picture_arms(conn, query, filters, config, mode)
    if not ranked:
        return []
    if len(ranked) == 1:
        hits = ranked[0][:SNIPPET_LIMIT]
    else:
        # Fused by (TYPE, id) and not by id alone. Figure 7 and photograph 7
        # are different pictures in different id spaces, and fusing on the
        # number would rank one as evidence for the other.
        hits = embeddings.rrf(*ranked, key=_picture_key, limit=SNIPPET_LIMIT)
    vl_reranker = str((config.get("retrieval_params") or {})
                      .get("vl_reranker_model") or "").strip()
    if vl_reranker and len(hits) > 1:
        from backend.services import rerank as rerank_service

        def crop_png(h: dict) -> bytes:
            # Through the type's own door, the way `vision.describe` and the
            # browser get the picture. It read `blobs.read(h["image_key"])`
            # until 2026-09-28, and `image_key` is empty for a crop drawn on
            # demand (`pdf/figure`, `visual="drawn"`), so the multimodal
            # rerank failed on its first candidate every time, silently, and
            # the fused order was kept.
            found = visuals.load_for(conn, h["item_type"], [int(h["figure_id"])])
            if not found:
                raise LookupError(f"{h['item_type']}/{h['figure_id']}: gone")
            return visuals.png(found[0])

        try:
            hits, _ = rerank_service.rerank_figure_hits(
                query, hits, vl_reranker, crop_png=crop_png,
                limit=SNIPPET_LIMIT)
        except Exception as exc:   # noqa: BLE001
            _log.warning("multimodal rerank failed: %s", exc)
    return hits


def _picture_key(hit: dict) -> tuple:
    return (hit["item_type"], hit["figure_id"])



def _picture_arms(conn, query: str, filters: dict | None,
                  config: dict, mode: str | None) -> list[list[dict]]:
    """One set of retrieval arms per picture type the graph makes.

    Two declarations drive it and they are not the same one, which is the bug
    that would otherwise be built in here. WHICH types exist comes from the
    makers (`graph.picture_sources`) — a plugin's pictures are searchable by
    keyword the moment they are described, with no embedding anywhere. What is
    EMBEDDED comes from `graph.vector_channels`, per type and per maker,
    because two branches that both make pictures of one type make two disjoint
    sets and a matrix keyed only by the embedding step would answer out of the
    wrong one.

    Nothing here names a table or a type. An arm that fails is dropped with a
    line in the log, the way the narrow ones are: a broken side channel
    degrades an answer, it does not take the tool down.
    """
    from backend.data import embeddings

    mode = mode or "hybrid"
    arms: list[list[dict]] = []
    meta_cache: dict[int, dict] = {}

    def hydrate(item_type: str, hits: list[dict]) -> list[dict]:
        """Passage hits -> picture rows, in the order the arm ranked them."""
        ids = [int(h["item_id"]) for h in hits if h.get("item_id")]
        if not ids:
            return []
        by_id = {v.id: v for v in visuals.load_for(conn, item_type, ids)}
        out = []
        for i in ids:
            v = by_id.get(i)
            if v is None:
                continue
            if v.file_id not in meta_cache:
                meta_cache[v.file_id] = _picture_meta(conn, v.file_id,
                                                      config)
            out += _picture_rows(conn, [v], meta_cache[v.file_id], config)
        return out

    def arm(label: str, item_type: str, run) -> None:
        try:
            arms.append(hydrate(item_type, run() or []))
        except Exception as exc:   # noqa: BLE001
            _log.warning("%s search (%s) failed: %s", label, item_type, exc)

    subjects = sorted({
        s.get("item_type") or "" for s in (config.get("picture_sources") or ())
        if content.is_described(s.get("item_type") or "")})

    if mode != "dense":
        for item_type in subjects:
            # The statement of record about a picture is projected into the
            # passage index by `store.item` and its caption and cell text are
            # in the projection from the moment it exists, so the keyword arm
            # is the general one scoped to this type — no second FTS table per
            # kind of picture, which is what `figures_fts` was.
            arm("keyword", item_type, lambda t=item_type: _picture_keywords(
                conn, query, filters, t))
    if mode == "bm25":
        return [a for a in arms if a]

    for channel in config.get("vector_channels") or ():
        item_type = channel.get("item_type") or ""
        if item_type not in subjects:
            continue
        source = channel.get("source_step") or ""
        if channel.get("vector_step"):
            arm("vector", item_type, lambda c=channel: embeddings.search_items_dense(
                conn, query, limit=SNIPPET_LIMIT, filters=filters or None,
                step_key=c["vector_step"], source_step=source,
                item_type=c["item_type"]))
        if channel.get("visual_step"):
            arm("visual", item_type, lambda c=channel: embeddings.search_items_visual(
                conn, query, limit=SNIPPET_LIMIT, filters=filters or None,
                model=config.get("visual_model") or None,
                step_key=c["visual_step"], source_step=source,
                item_type=c["item_type"]))
    return [a for a in arms if a]


def _picture_keywords(conn, query: str, filters: dict | None,
                      item_type: str) -> list[dict]:
    from backend.data.search import registry
    adapter = registry.get_adapter()
    return adapter.run_prepared(
        conn, adapter.build_exact_query(query, any_term=True), SNIPPET_LIMIT,
        filters=filters or None, types=[item_type])


def tool_find_figures(conn, reg: dict, args: dict, filters: dict | None,
                      lang: str, config: dict) -> tuple[str, int, list[dict]]:
    """Search over the figure/table nodes (descriptions, captions, table
    Markdown) — keyword and/or vector, as the configuration says — OR, with a
    file but no query, a browse of that report's pictures. Each hit is
    registered as a renderable [Quelle N] source so the agent can embed it and
    the frontend shows the picture.

    Both halves go through what the GRAPH declares and neither names a table.
    The browse asks every picture maker (`graph.picture_sources`) where its
    items are; the search runs a keyword, a dense and a visual arm per picture
    type (`graph.vector_channels`). They fuse on (type, id), because figure 7
    and photograph 7 are different pictures."""
    query = (args.get("query") or "").strip()
    file = _resolve_file(conn, args.get("file") or "")
    browsed = 0
    doc, refusal = _one_file(conn, file, lang, "d.id") if file else (None, None)
    if refusal:
        # Not a corpus-wide search in its place: the model named one report.
        return refusal, 0, []
    if not query:
        # Browse mode: no keyword to search on ("show me the graphics from report
        # X"). Needs a report to scope to — listing every picture in the corpus
        # is not a useful answer.
        if not file:
            return t("agent.figures.need_query", lang), 0, []
        hits, browsed = _browse_pictures(conn, file, config)
    else:
        f = dict(filters or {})
        if doc is not None:
            f["file_id"] = int(doc["id"])
        hits = _retrieve_figures(conn, query, f or None, config)
    lines, results = [], []
    for h in hits:
        label = visuals.kind_label(h["kind"])
        # What the frontend needs to SHOW it. `item_type` decides where the
        # picture comes from; the box only where there is one to draw.
        figure = {"figure_id": h["figure_id"], "image_key": h["image_key"],
                  "kind": h["kind"], "caption": h.get("caption"),
                  "ref_no": h.get("ref_no"), "item_type": h["item_type"]}
        if h.get("x0") is not None:
            figure["bbox"] = [h["x0"], h["y0"], h["x1"], h["y1"]]
        n = sources.register(reg, h["filename"], h["place"], figure=figure,
                             facts=_facts(h),
                             **_address(_figure_address(h)))
        desc = re.sub(r"\s+", " ", h.get("description") or "").strip()
        # Where it sits, said by the type that owns the address — and nothing
        # where it sits nowhere. A picture that IS its file sits in no place,
        # and "S.None" is what printing one anyway looked like.
        head = f"[Quelle {n}] {label} in {h['filename']}"
        if h["place"]:
            head += f" {h['place']}"
        if h.get("caption"):
            head += f" — {h['caption']}"
        lines.append(f"{head}: {desc}")
        results.append(_fig_result_row(n, h, label))
    if not hits:
        lines.append(t("agent.figures.no_hits", lang))
    elif browsed > len(hits):
        lines.append(t("agent.figures.browse_capped", lang, shown=len(hits),
                       total=browsed, file=file))
    return "\n".join(lines), len(hits), results


def _valid_filter_values(conn, category: str) -> str:
    # One query for every field, including the ones with a column. `doc_type`
    # had an arm of its own that read `files.doc_type` — the primary
    # pipeline's copy, so a research pointed at a second graph was told the
    # first one's vocabulary, and no other column-backed field had an arm at
    # all. `store.attributes` writes the row beside the column for every field
    # it projects, so there is one place to read.
    # The live values of the field, whichever step stated them. It was
    # `doc_tags_active` — a view over a table only `llm.extract` could write,
    # so a model told to pick a valid value was shown the built-in
    # extraction's vocabulary and nothing a plugin had contributed.
    rows = conn.execute(
        """SELECT t.value, MIN(v.label) AS label
           FROM file_field_values t
           LEFT JOIN vocabulary v ON v.abbreviation = t.value
           WHERE t.field = ? GROUP BY t.value ORDER BY t.value""", (category,))
    return ", ".join(r["value"] + (f" ({r['label']})" if r["label"] else "")
                     for r in rows)


def tool_reports(conn, reg: dict, args: dict, filters: dict | None,
                 lang: str,
                 config: dict | None = None) -> tuple[str, int, list[dict]]:
    # Whatever the schema offered this turn — the same set, from the same
    # place, so an argument the model was shown cannot be one this function
    # then drops. It was a seven-name tuple of the MPA's own facts.
    f = dict(filters or {})
    f.update({k: args[k] for k in _live_filters(conn) if args.get(k)})
    f = {k: v for k, v in f.items() if v not in (None, "")}
    if not f:
        return t("agent.reports.need_filter", lang), 0, []
    hits, total = list_documents(
        conn, search_shared.with_state(conn, f, configs.search_state(config)),
        limit=REPORT_LIMIT)
    if not hits:
        help_lines = [t("agent.reports.none", lang)]
        for cat in [k for k in f if not k.endswith(("_from", "_to"))]:
            if f.get(cat):
                help_lines.append(t("agent.reports.valid_values", lang, cat=cat,
                                    values=_valid_filter_values(conn, cat)))
        # A free-text field is a substring search and a shorter fragment finds
        # more — the one hint this list can give without a valid-value list.
        # It was `if f.get("customer")`, which is the MPA's word for it.
        catalog = search_shared.field_catalog(
            search_shared.with_state(conn, None))
        loose = [k for k in f if (catalog.get(k) or {}).get("type")
                 in ("string", "text")]
        if loose:
            help_lines.append(t("agent.reports.substring_hint", lang,
                                fields=", ".join(sorted(loose))))
        return "\n".join(help_lines), 0, []
    head = (t("agent.reports.head_capped", lang, total=total, shown=len(hits))
            if total > len(hits)
            else t("agent.reports.head_all", lang, total=total))
    lines, results = [head], []
    for h in hits:
        # No place: the row IS the report. It used to register page 1, which
        # is a place nobody found anything at — and it made the report listed
        # and the same report asked about by `document_info` two sources.
        # With the file's id (2026-10-15): a value cited to the report can
        # then be looked for on its pages (`verify.relocated`) — by name
        # alone it could not, two projects may hold a report of one name.
        n = sources.register(reg, h["filename"], None, facts=_facts(h),
                             file_id=int(h["file_id"]),
                             file_version=int(h["file_version"] or 1))
        parts = [p for p in (
            _fact_line(h, lang) or None,
            # How big the file is, in ITS OWN units. This said "Seiten" for
            # everything until 2026-08-25, so a spreadsheet with forty indexed
            # sheets was offered to the model as forty pages.
            f"{h['doc_parts']} {content.unit(h['doc_part_type'], 'de')}"
            if h["doc_parts"] else None) if p]
        line = f"[Quelle {n}] {h['filename']} — " + ", ".join(parts)
        if h["snippet"]:
            line += f": {h['snippet'][:180]}"
        lines.append(line)
        results.append(_result_row(n, h["filename"], h, ", ".join(parts)))
    return "\n".join(lines), len(hits), results


def _part_at(conn, file_id: int, file_version: int, page: int,
             config: dict | None = None):
    """The unit of a file a person means by "page N", whatever divides it.

    Read out of `item_text`, the projection every part type writes into, so the
    answer does not depend on which table the items live in. This used to be a
    join over `pages`, which meant the one tool for "read me that passage"
    could only ever open the subdivision the host makes itself: a citation into
    a plugin's sheet could be produced by the search and not followed up by the
    model that produced it.

    Two ways of meaning it, in order. A part whose ADDRESS names the number is
    the one the person named — `content.numbered` asks the type which of its
    address fields is a number a person would say, so this stays right when a
    file's parts do not start at one and works for a kind of part invented
    after this line was written. Failing that, the ordinal: the position the
    part sits at, counted from one. Nothing invents a page number for a type
    that has none (`content.render_locator` says where a part sits, in the
    words of whoever owns it).
    """
    # Out of THIS data state's projection. Every pipeline publishes its own
    # reading since 2026-08-26, so an unscoped read would hand the model any of
    # them — and "read me page 7" answering out of a graph the research is not
    # pointed at is the one place a citation and its text can silently disagree.
    steps = search_shared.text_steps(
        {search_shared.STATE: configs.search_state(config or {})})
    # No `OR step_key = ''`: a row no publishing node claims is not part of
    # any data state, and "read me page 7" answering out of one would be the
    # one place a citation and its text can silently disagree.
    scope = ("" if steps is None
             else f" AND ({search_shared.steps_sql(steps, 'step_key')})")
    rows = conn.execute(
        f"""SELECT item_type, item_id, ordinal, locator, text
           FROM item_text
           WHERE file_id = ? AND file_version = ? AND text != ''{scope}
           ORDER BY ordinal""", (file_id, file_version)).fetchall()
    if not rows:
        return None, 0
    for row in rows:
        if content.numbered(row["item_type"],
                            projection.decode_locator(row["locator"]), page):
            return row, len(rows)
    # The position is the part's own, not its place among the parts that have
    # text: where some have none yet (a scan read one page at a time), the
    # third of these rows is not the third part.
    for row in rows:
        if row["ordinal"] is not None and int(row["ordinal"]) == page - 1:
            return row, len(rows)
    return None, len(rows)


def _loaded_models() -> set[str]:
    """Which models are resident. Unanswerable is not an error — every step then
    prices as cold, which errs towards asking rather than towards spending."""
    from mpa_corpus import llm
    try:
        return set(llm.loaded_models())
    except Exception:      # noqa: BLE001
        return set()


def _demand_refusal(refused, lang: str) -> str:
    """A refusal the model can act on — and for two of them that means telling
    it NOT to try again. `models_paused` is a person having handed the GPU to
    this very chat; a closed data state is a pinned version of the holdings,
    which will not reopen."""
    known = {"models_paused", "state_is_closed", "no_adopted_state",
             "not_ready", "plugin_unreachable",
             "nothing_produces_it", "no_such_thing"}
    key = refused.reason if refused.reason in known else "unavailable"
    return t(f"agent.demand.{key}", lang)


def tool_request_analysis(conn, reg: dict, args: dict, lang: str,
                          config: dict | None = None,
                          run_id: int | None = None,
                          config_id: int | None = None,
                          user: dict | None = None,
                          domain: int | None = None,
                          ) -> tuple[str, int, list[dict]]:
    """Compute what is missing for one named thing, now (`mpa_corpus.demand`).

    The first tool that does not only read. It is deliberately not called a
    write: it changes no answer, it asks for a COMPUTATION — and what comes out
    is the same rows the standing pipeline would have produced, under the same
    keys. So there is nothing here to undo: the second call for the same
    figures is a SELECT. What IS kept is that it was asked, and by whom and from
    which conversation (`demand.open_request`) — beside the rows, so a
    comparison can take the holdings with and without what agents requested.

    What it does spend is GPU, and that is what the three guards are for. A
    BUDGET per turn, so a model that decides everything needs analysing cannot
    spend an afternoon of the cluster on one question. The COLD-MODEL question,
    because a resident model answers in seconds and a cold one costs up to the
    whole cold-start budget — a person is told the number and says yes, through
    `ask_user`, before any of it is paid. And the data STATE: a demand is served
    in the adopted run or not at all, because a result computed into another
    version is a result this turn cannot read.

    It is not offered to a subagent (`subagent_tools`). A delegated search is
    the one place nobody is watching the cost.
    """
    from mpa_corpus import demand as demands

    what = (args.get("what") or "").strip()
    doc, refusal = _demand_file(conn, reg, args, lang, config, what)
    if refusal:
        return refusal, 0, []
    try:
        run, pipeline, anchor = _demand_anchor(conn, doc, args, run_id,
                                               config_id, domain)
        if anchor is None:
            return t("agent.demand.no_page", lang, page=args.get("page")), 0, []
        part = doc["part_type"] or _divided_into(doc) or content.PAGE
        plans = demands.plan_what(conn, pipeline, what, part, anchor,
                                  active=True)
        priced = demands.cost_of(plans, loaded=_loaded_models())
        open_items, cold = priced["items"], priced["cold"]
        if not open_items:
            # Nothing is missing. Said as its own answer rather than as a
            # success with zero: the model called this because a search came
            # back empty, and "computed 0 items" would read as "it is coming".
            return t("agent.demand.nothing_open", lang, file=doc["name"]), 0, []
        if cold and not args.get("confirm"):
            return t("agent.demand.cold", lang, model=", ".join(cold),
                     items=open_items, file=doc["name"]), 0, []
        did = _serve_demand(conn, run, pipeline, plans, what, anchor, doc,
                            user)
    except demands.Refused as refused:
        return _demand_refusal(refused, lang), 0, []
    reg[_DEMAND_SPENT] = int(reg.get(_DEMAND_SPENT) or 0) + 1
    _log.info("demand: %s for %s (%s) — %d items", what, doc["name"],
              args.get("page") or "whole file", did)
    return t("agent.demand.done", lang, items=did, file=doc["name"],
             tool=("find_figures" if what == DEMAND_FIGURES
                   else "read_page" if what == DEMAND_PAGE_TEXTS
                   else "find_figures")), 0, []


def _demand_file(conn, reg: dict, args: dict, lang: str,
                 config: dict | None, what: str) -> tuple:
    """The file a request names, or the refusal that stops it before any
    computation: an unknown kind, a narrowed state, a spent budget, a name
    that is no single file."""
    if what not in DEMANDS:
        return None, t("agent.demand.unknown_what", lang, what=what)
    if ((config or {}).get("as_if") or {}).get("aspects") is not None:
        # A state read as if analysed for less hides what a request would
        # compute — the work would be paid and never seen by this turn.
        return None, t("agent.demand.state_is_narrowed", lang)
    if int(reg.get(_DEMAND_SPENT) or 0) >= DEMAND_BUDGET:
        return None, t("agent.demand.budget", lang, n=DEMAND_BUDGET)
    name = _resolve_file(conn, args.get("file") or "")
    doc, refusal = _one_file(conn, name, lang,
                             "d.id, d.content_version, d.part_type, d.name,"
                             " d.content_type")
    if refusal:
        return None, refusal
    if doc is None:
        return None, t("agent.demand.no_file", lang, file=name or "?")
    return doc, None


def _demand_anchor(conn, doc, args: dict, run_id: int | None,
                   config_id: int | None, domain: int | None) -> tuple:
    """The adopted run a request is served in, its pipeline and the thing
    it names — the whole file, or the part at `page` (None: no such part).
    Raises `demand.Refused` where the state cannot serve it."""
    from mpa_corpus import demand as demands
    from mpa_corpus import runs as run_ledger

    # In the adopted run of the turn's group (`mpa_corpus.domains`).
    run = demands.adopted_run(conn, run_id, domain)
    if config_id is not None and int(config_id) != int(run["pipeline_id"]):
        raise demands.Refused("state_is_closed", str(config_id))
    pipeline = run_ledger.as_pipeline(conn, run)
    if pipeline is None:
        raise demands.Refused("no_adopted_state")
    part = doc["part_type"] or _divided_into(doc) or content.PAGE
    page = args.get("page")
    if page is None:
        anchor = demands.Anchor(content.FILE, int(doc["id"]))
    else:
        anchor = demands.part_at(conn, int(doc["id"]),
                                 int(doc["content_version"] or 1), part,
                                 int(page))
    return run, pipeline, anchor


def _serve_demand(conn, run, pipeline, plans: list, what: str, anchor, doc,
                  user: dict | None) -> int:
    """Note the request beside its rows and serve every plan; how many items
    were computed."""
    from mpa_corpus import demand as demands

    from backend.services.agentgraph import swarm_control

    paused = app_settings.get_setting("models_paused", conn) == "1"
    asked = demands.open_request(
        conn, run_id=int(run["id"]), what=what, anchor=anchor,
        file_id=int(doc["id"]), via=demands.VIA_AGENT,
        # The turn's person as the state holds them (`engine._audit_user`).
        asked_by=(user or {}).get("name") or None,
        thread_id=swarm_control.current_thread_id())
    did = 0
    for plan in plans:
        did += int(demands.serve(conn, pipeline, plan, active=True,
                                 models_paused=paused,
                                 demand_id=asked)["items"])
    return did


def _undivided(conn, file_id: int) -> bool:
    """No item of this file exists yet: nothing has analysed it. A file put
    into a chat is like that until the agent asks (`uploads`)."""
    return conn.execute(
        "SELECT 1 FROM items WHERE file_id = ?"
        " UNION ALL SELECT 1 FROM item_text WHERE file_id = ? LIMIT 1",
        (int(file_id), int(file_id))).fetchone() is None


def _divided_into(doc) -> str:
    """What a file nobody has divided yet WILL be divided into — asked of the
    plugin that claims its kind. `files.part_type` is written by the divider,
    so a file put into a chat and not analysed since has none, and planning
    its demand as pages sent an image down a PDF chain that has no step for
    it."""
    from mpa_corpus import plugins as contract

    name = doc["name"] or ""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return contract.subdivides(doc["content_type"] or "", ext)


def tool_page(conn, reg: dict, args: dict, lang: str,
              config: dict | None = None) -> tuple[str, int, list[dict]]:
    file = _resolve_file(conn, args.get("file") or "")
    # The facts this corpus declares a citation carries, through the same
    # expression a search builds them with. It selected three of the MPA's
    # columns by name.
    state = search_shared.with_state(conn, None)
    doc, refusal = _one_file(
        conn, file, lang,
        f"d.id, d.content_version, d.parts{search_shared.facts_sql(state)}")
    if refusal:
        return refusal, 0, []
    if doc is None:
        return t("agent.page.not_found", lang), 0, []
    page = int(args.get("page", 0))
    row, read = _part_at(conn, int(doc["id"]), int(doc["content_version"]),
                         page, config)
    if row is None:
        # A file nobody has divided is not a misspelling: a file put into a
        # chat is analysed only when the agent asks (`uploads`), and "page
        # not found" sent the model off looking for another name.
        if _undivided(conn, int(doc["id"])):
            return t("agent.file.unanalysed", lang, file=file), 0, []
        return t("agent.page.not_found", lang), 0, []
    # "of N" is how many parts the FILE has, as its divider counted them. The
    # parts that have text are a different number wherever reading is not
    # done: a scan with one page read said "S. 3 von 1" (2026-10-06).
    total = int(doc["parts"] or 0) or read

    locator = projection.decode_locator(row["locator"])
    # Asked for by number and cited by address: the model names a number
    # because that is how a person asks for a page, and what comes back is the
    # same citation any other tool would produce for that item.
    hit = {"file_id": int(doc["id"]), "file_version": int(doc["content_version"]),
           "item_type": row["item_type"], "item_id": int(row["item_id"]),
           "locator": locator}
    # Where it sits, said by the type that owns the address. The fallback is a
    # POSITION and says so — `#3` rather than `S.3`, which would be this
    # function claiming that the third part of any file is its third page.
    where = (content.render_locator(row["item_type"], locator, lang)
             or f"#{int(row['ordinal']) + 1}")
    n = sources.register(reg, file, where,
                         facts=search_shared.as_hit(doc, state)["facts"],
                         **_address(hit))
    text = re.sub(r"\s+", " ", row["text"])[:PAGE_CHARS]
    return (f"[Quelle {n}] {file} {where} von {total}:\n"
            f"{text}"), 1, [_result_row(n, file, hit, text, lang=lang)]


def tool_docinfo(conn, reg: dict, args: dict, lang: str,
                 config: dict) -> tuple[str, int, list[dict]]:
    """Report metadata — from the extraction STEP of this data state, so a
    comparison column really shows what its own state extracted. Falls back to
    the live projection when that step has not read the document yet.

    Scoped by `meta_step` and not by the model's name. Two states can extract
    with the same model and still hold different metadata, because what went in
    was different text — which is the whole reason a result belongs to a step
    and not to a model. The rows were keyed both ways for a while and this read
    the older one, so a second state that shared a model saw the first one's
    answers.

    Read out of `file_attributes` / `file_field_values` since 2026-08-25. It
    was `doc_meta` and `doc_tags`, two tables only `llm.extract` could write,
    joined column by column and category by category — so a comparison column
    driven by a plugin's extraction step showed an empty report, and a fact no
    column was named for could not be shown at all."""
    file = _resolve_file(conn, args.get("file") or "")
    doc, refusal = _one_file(conn, file, lang, "d.*")
    if refusal:
        return refusal, 0, []
    if doc is None:
        return t("agent.docinfo.unknown", lang), 0, []
    # The live projection, with this state's own extraction on top of it. It
    # was one OR the other, and the columns then had to be read off the file
    # row beside it — `mpa_no`, `doc_type`, `project`, by name. Every field a
    # step projects has a row in `file_field_values`, the five with a column
    # included, so there is one place to read and nothing to name.
    stated = dict(attributes.projected(conn, doc["id"]))
    stated.update(attributes.read(conn, doc["id"], [config["meta_step"]]) or {})
    declared = list(config.get("fields") or ())

    # Register a document-level [Quelle N] (no place): the metadata is not tied
    # to one part, so a summary built from document_info alone can still cite
    # the report — shown place-less in the sources list — instead of emitting
    # an unbacked [Quelle N]. A click still opens the report at its start.
    #
    # With the file's ID, which is the whole address a citation into a FILE
    # has: there is no item and no locator, and the report's name is what it
    # READS as. Registering without it was the one citation the browser could
    # only open by looking the name up again — and looking a name up is what
    # cannot be done reliably in a tree where two projects may hold a report
    # of the same name.
    n = sources.register(reg, doc["filename"] or doc["name"], None,
                         facts=_stated_facts(stated, declared, "line"),
                         file_id=int(doc["id"]),
                         file_version=int(doc["content_version"] or 1))
    # How big it is, in the words of whatever divides it — and nothing at all
    # where nothing has: `files.parts` and `files.part_type` are written by the
    # divider, so both are NULL between the import and the first run of the
    # pipeline. "None Seiten" is a worse answer than no answer.
    size = (f"{doc['parts']} {content.unit(doc['part_type'], lang)}, "
            if doc["parts"] and doc["part_type"] else "")
    head = f"[Quelle {n}] {doc['filename'] or doc['name']} — {size}".rstrip(", ")
    if _undivided(conn, int(doc["id"])):
        # Nothing has divided it yet — say what to do, not "0 pages".
        head += "\n" + t("agent.file.unanalysed", lang, file=file)
    # The facts that NAME this report, in the declared order and under the
    # declared names. It was `doc_type or "Dokument"`, the size, and
    # `MPA-Nr {mpa_no or '?'}` — two of the MPA's five, one of them printed
    # with a question mark where a corpus that has no such number would print
    # one on every report it holds.
    line = " · ".join(f"{_fact_name(f, lang)}: {f['value']}"
                      for f in _stated_facts(stated, declared, "line"))
    parts = [f"{head} — {line}" if line and size else (head + line)]
    # Every fact this data state knows, under the name IT gives it (2026-08-29).
    # It was eight lines naming the MPA's own — `customer`, `test_date`,
    # `test_object`, `materials`, `process`, `standards`, `summary` — against
    # eight i18n keys, so a plugin's `docx/author` was stated, projected,
    # filterable, and invisible to the model that was reading the report. And a
    # deployment that renamed one got the old label.
    #
    # The declaration carries the name per locale, so there is nothing to
    # translate here: `labelOf` in the browser answers the same way, and the
    # only fields that still take an i18n key are the ones with a column, which
    # are the host's own.
    named = {f["id"] for f in _stated_facts(stated, declared, "line")}
    for f in declared:
        if f["id"] in named or f.get("from"):
            # Already on the line above, or DERIVED from a field that is —
            # saying a year under the date it was sliced out of is noise in a
            # block a model re-reads every round. It was `if field_id ==
            # "year"`, which is the one derivation this archive happens to have.
            continue
        values = stated.get(f["id"]) or []
        if values:
            parts.append(f"{_fact_name(f, lang)}: {', '.join(values)}")
    # A clickable row to the report itself — metadata is document-level, and
    # there is no page it is "on" for a row to point at.
    return "\n".join(parts), 1, [
        _result_row(n, doc["filename"] or doc["name"],
                    {"file_id": int(doc["id"]),
                     "file_version": int(doc["content_version"] or 1)})]


def tool_memory_write(memory: list[str], args: dict, lang: str) -> tuple[str, int, list[dict]]:
    note = (args.get("note") or "").strip()
    if not note:
        return S("mem.empty", lang), 0, []
    if len(note) > MEMORY_NOTE_CHARS:
        note = note[:MEMORY_NOTE_CHARS] + S("mem.too_long", lang)
    memory.append(note)
    del memory[:-MEMORY_MAX_NOTES]  # keep only the newest MEMORY_MAX_NOTES
    return S("mem.saved", lang, n=len(memory)), 1, []


def tool_memory_read(memory: list[str], lang: str) -> tuple[str, int, list[dict]]:
    """The working memory as the model reads it: the newest MEMORY_LIST_MAX
    notes under their numbers, and a line that says how many older ones
    there are (2026-09-26) — every note of a long research was one tool
    result of up to MEMORY_MAX_NOTES × MEMORY_NOTE_CHARS before. The count
    returned is the memory's, not the listing's."""
    if not memory:
        return S("mem.empty", lang), 0, []
    head = S("mem.list_head", lang, n=len(memory))
    shown = memory[-MEMORY_LIST_MAX:] if MEMORY_LIST_MAX > 0 else list(memory)
    first = len(memory) - len(shown) + 1
    lines = [f"{i}. {m}" for i, m in enumerate(shown, first)]
    if len(shown) < len(memory):
        lines.append(S("mem.list_more", lang, rest=len(memory) - len(shown)))
    return "\n".join([head, *lines]), len(memory), []


def dispatch_readonly(reg: dict, memory: list[str], name: str, args: dict,
                      filters: dict | None, lang: str = DEFAULT_LANG,
                      config_id: int | None = None,
                      run_id: int | None = None,
                      user: dict | None = None,
                      as_if: dict | None = None) -> tuple[str, int, list[dict]]:
    """Run a non-delegating tool. Returns (tool message, hit count, clickable
    result rows). Opens its own DB connection (WAL: concurrent readers are safe,
    so subagent threads may call this in parallel). ask_user and delegate are
    handled by the graph, not here.

    `run_id` picks the data state this turn retrieves against — one completed
    run, addressed through the step keys it pinned — so a comparison column can
    ask the same question of a different state, including a second run of the
    same pipeline. `config_id` is the same choice named as a PIPELINE,
    resolved to its current head, and only applies when no run is named.
    `as_if` reads that state as if its holdings had been analysed for less
    (`configs.seen_as_if`): a comparison column limited to some levels.

    `user` is the person the turn runs for — who a computation it requests is
    kept under (`request_analysis`)."""
    token = _SEEN.set({
        search_shared.CHAT_FILES: tuple(
            (filters or {}).get(search_shared.CHAT_FILES) or ()),
        **({access.VISIBLE: filters[access.VISIBLE]}
           if access.VISIBLE in (filters or {}) else {})})
    try:
        return _dispatch_readonly(reg, memory, name, args, filters, lang,
                                  config_id, run_id, user, as_if)
    finally:
        _SEEN.reset(token)


def _dispatch_readonly(reg: dict, memory: list[str], name: str, args: dict,
                       filters: dict | None, lang: str, config_id: int | None,
                       run_id: int | None, user: dict | None,
                       as_if: dict | None) -> tuple[str, int, list[dict]]:
    if name in ("memory_write",):
        return tool_memory_write(memory, args, lang)
    if name in ("memory_read",):
        return tool_memory_read(memory, lang)
    conn = connect()
    try:
        # The analysis of the group the turn's person reads in (`GROUP`,
        # carried like `VISIBLE`); the global admin may name any.
        domain = access.domain_of_group(conn, (filters or {}).get(access.GROUP)) \
            if access.GROUP in (filters or {}) else configs.ASKER
        config = configs.resolve_data_state(
            conn, run_id, config_id, as_if, domain=domain,
            anywhere=bool(user and access.is_global_admin(conn, user))
            if domain is not configs.ASKER else None)
        if name == "search":
            return tool_search(conn, reg, args, filters, lang, config)
        if name == "search_document":
            return tool_search_document(conn, reg, args, filters, lang, config)
        if name == "filter_reports":
            return tool_reports(conn, reg, args, filters, lang, config)
        if name == "find_figures":
            return tool_find_figures(conn, reg, args, filters, lang, config)
        if name == "read_page":
            return tool_page(conn, reg, args, lang, config)
        if name == "document_info":
            return tool_docinfo(conn, reg, args, lang, config)
        if name == "request_analysis":
            # The one tool here that spends rather than reads.
            return tool_request_analysis(conn, reg, args, lang, config,
                                         run_id=run_id, config_id=config_id,
                                         user=user,
                                         domain=None if domain is configs.ASKER
                                         else domain)
    finally:
        conn.close()
    return t("agent.tool.unknown", lang, name=name), 0, []
