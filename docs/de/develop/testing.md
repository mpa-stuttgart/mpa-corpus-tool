# Tests und Codequalität

Tests haben in diesem Repository zwei Aufgaben. Sie prüfen Verhalten, wie überall. Und viele von
ihnen sind **Wächter**: ausführbare Invarianten, die eine Entwurfsentscheidung wahr halten, auch
wenn die Menschen, die sie getroffen haben, längst an etwas anderem arbeiten. Ein Wächter heißt
nach dem Satz, den er schützt (`test_nothing_leaves_the_house.py`,
`test_a_node_is_keyed_by_its_own_version.py`); ein roter Wächter sagt also, welche Regel man
gerade bricht, nicht nur welche Zeile.

## Tests ausführen

| Suite | Befehl | Wo |
|---|---|---|
| Python (alle Pakete) | `uv run pytest` | Repository-Stamm |
| Nur die Engine | `uv run pytest python/corpus-pipeline` | Repository-Stamm |
| Lint-Tor | `uv run ruff check` | Repository-Stamm |
| JavaScript (alle Workspaces) | `npm test` | `js/` |
| Typprüfung | `npm run typecheck` | `js/` |
| Import-Map der Plugin-Laufzeit | `npm run verify:plugin-runtime --workspace app` | `js/` |
| Verzeichnis-Agent | `cargo test` | `rust/dir-agent` |
| Verzeichnis-Agent Ende zu Ende | `uv run python tools/e2e_dir_agent.py [--keep]` | Repository-Stamm |

`uv run pytest` führt jede Python-Suite aus, die `testpaths` in der `pyproject.toml` des Stamms
nennt: App, Engine, Plugin-SDK, die drei Plugins und den Office-Konverter. Die Suiten laufen ohne
Index und ohne Netz; was eine echte Datenbank braucht, gehört in einen Benchmark, nicht hierher.

**Auf Postgres.** Die Fixture `db` ist SQLite. Mit `MPA_TEST_DB_BACKEND=postgres` und
`MPA_TEST_PG_DSN` (die DSN eines Superusers auf einem Server, der `pg_textsearch` vorlädt) legt
sie stattdessen je Test eine Wegwerf-Datenbank an, und die Suchtests laufen gegen den echten
Index:

```bash
MPA_TEST_DB_BACKEND=postgres MPA_TEST_PG_DSN=postgresql://postgres@127.0.0.1:5432/postgres \
  uv run --with "psycopg[binary]" pytest python/app/tests/test_the_postgres_search_runs_on_pg_textsearch.py \
  python/app/tests/test_search_items.py python/app/tests/test_search_order.py
```

Ein Server dafür: das Image `deploy/Dockerfile.postgres` oder ein Postgres 18 mit pg_textsearch,
aus seinem Release gebaut (`make with_llvm=no install`), und
`shared_preload_libraries = 'pg_textsearch'`. Tests, die nur auf SQLite Sinn haben, werden dort
übersprungen.

Das Lint-Tor wählt nur die Familie der undefinierten Namen (`F821`, `F822`, `F823`). Eine
Umbenennung, die den Import erreicht, aber nicht die Aufrufstelle, bindet keinen Namen, und
Python merkt es erst, wenn diese Zeile läuft; Tests decken nicht jeden Zweig ab, ein Lint schon.
Das Backend-Image prüft dasselbe beim Bauen.

Der Verzeichnis-Agent hat zwei Hälften, die sich nicht in der Mitte treffen können:
`cargo test` kennt das Protokoll und hat nie einen Korpus gesehen; `uv run pytest` kennt den
Korpus und beantwortet seine eigenen Sockets. `tools/e2e_dir_agent.py` startet ein Backend auf
einer Wegwerf-Datenbank, baut den Agenten, richtet ihn auf eine erfundene Freigabe
(`tools/dir_agent_demo.py`) und geht durch, was eine Person damit tun würde. Der Exit-Code ist
die Zahl der gescheiterten Prüfungen.

::: tip
Widerspricht eine Live-Prüfung den Tests, liefert der Vite-Dev-Server womöglich ein veraltetes
Modul aus. Erst den Web-Bereich neu starten, dann den Diff verdächtigen.
:::

## Browser-Audits

Die Unit-Suiten prüfen jede Oberfläche gegen Fixtures; die Browser-Audits in
`python/app/tests/e2e/` sehen die laufende App in einem kopflosen Chromium so an, wie ein
Mensch es täte, bei vielen Breiten, hell und dunkel. pytest sammelt sie nicht ein (keine
Datei heißt `test_*.py`): sie brauchen Server, einen Browser und eine bis zehn Minuten.

Einmalig einrichten:

```bash
uv sync --group e2e                    # Playwright ist eine optionale Abhängigkeitsgruppe
.venv/bin/playwright install chromium
(cd js && npm ci)                      # axe-core für das Barrierefreiheits-Audit
```

`run_audit.py` startet ein eigenes Backend auf Port 8140 und Vite auf 5273, Datenbank, Blobs
und Agent-Checkpoints liegen in einem Scratch-Verzeichnis, die Worker sind aus. So läuft es
neben einer Dev-Instanz auf 8040/5173, ohne sie zu berühren. Es meldet sich als erstes Konto
der frischen Instanz an (der globale Admin), lässt die Audits laufen und beendet jeden Server,
den es gestartet hat:

```bash
.venv/bin/python python/app/tests/e2e/run_audit.py --all     # alle Audits, ein Serverpaar
.venv/bin/python python/app/tests/e2e/run_audit.py --axe     # ein einzelnes Audit
```

| Schalter | Audit | Was es prüft |
|---|---|---|
| `--smoke` | `smoke_ui.py` | Die App-Hülle startet ohne schwere Konsolenfehler. |
| (Vorgabe) | `ui_audit.py` | Überlappung, Abschneiden und waagrechtes Scrollen auf jeder Seite und Breite. |
| `--axe` | `axe_audit.py` | axe-core-Regeln; schwerwiegende und kritische Verstöße schlagen fehl. |
| `--composer` | `composer_audit.py` | Die Bedienelemente des Eingabefelds brechen bis zur schmalsten Box sauber um. |
| `--models` | `model_switch.py` | Modellwähler im Eingabefeld, in den Einstellungen und im Pipeline-Inspektor. |
| `--dialogs` | `dialog_audit.py` | Die Dialoge, die der Seitendurchlauf auslässt: sie passen, ihre Bedienelemente bleiben erreichbar. |
| `--keyboard` | `keyboard_audit.py` | Jedes Bedienelement ist per Tastatur erreichbar und sichtbar fokussiert. |
| `--mobile` | `mobile_audit.py` | Telefon-Viewports: kein seitliches Scrollen, Ziele mindestens 24 px groß. |
| `--states` | `states_audit.py` | Ausgefallene und schlafende Dienste: die Seite bleibt bedienbar und erklärt sich. |
| `--stress` | `stress_audit.py` | Lange Namen, viele Einträge und beide Sprachen sprengen kein Layout. |
| `--zoom` | `zoom_audit.py` | Auf 200 % vergrößerter Text im selben Fenster lässt jede Seite bedienbar (WCAG 1.4.4). |
| `--layout` | `layout_adapt_audit.py` | Spalten, die sich öffnen, falten und schließen, geben ihren Platz richtig weiter. |
| `--swarm` | `swarm_column_probe.py` | Die Schwarm-Spalte, während ein aufgezeichneter Schwarm läuft (über `swarm_stream_stub.py` und ein zweites Vite auf 5274). |

Jedes Audit legt Screenshots im Scratch-Verzeichnis ab und endet mit einem Exit-Code ungleich
null, wenn es etwas findet; `--all` schließt mit einer Übersicht über alle. Geführte Touren
sind in jedem Audit ausgeschaltet (`audit_context.py`): ein Tour-Popover liegt absichtlich über
der Seite und würde als Überlappung gezählt.

Zwei Prüfungen laufen ohne Browser im Prozess, gegen einen Korpus, den der echte Ingest gebaut
hat: `api_surface.py` (Projekte, Dokumente, Suche mit Umlauten, Inhalt und Bereichslesen,
Node-Typen, die Seite der Läufe) und `reconciliation.py` (die Bytes einer Datei auf der
Freigabe ersetzt, danach Abgleich, Suche, Leser und Zitate). `MPA_SQLITE_PATH` und
`MPA_BLOB_DIR` auf ein Scratch-Verzeichnis zeigen lassen, mit
`tools/fabricate_corpus.py --projects 8 --pages 5` einen Korpus erzeugen und das Skript mit
denselben Variablen starten. `reconciliation.py` löscht abgeleitete Daten; deshalb läuft
keines von beiden von selbst gegen die Datenbank eines Entwicklers. `live_check.py` richtet
dasselbe DOM-Audit auf eine Bereitstellung (`MPA_LIVE`), nur lesend und ohne Anmeldung.

## Wächter: Invarianten als Tests

Eine Auswahl der wichtigsten Wächter. Jeder setzt eine Regel aus diesen Seiten durch.

| Wächter | Paket | Invariante |
|---|---|---|
| `test_the_engine_reads_no_format.py` | Engine | Die Engine öffnet kein Dateiformat; eine Datei zu teilen ist Sache des beanspruchenden Plugins. |
| `test_step_contract.py` | Engine | Der Fingerprint jeder Node-Art ist eingefroren; ein geänderter Prompt oder Standardwert erscheint als Diff. |
| `test_a_node_is_keyed_by_its_own_version.py` | Engine | Ein Plugin-Step ist nach seiner Knotenversion geschlüsselt, nicht nach jeder Manifeständerung. |
| `test_a_merge_takes_the_reading_its_edge_ranks_first.py` | Engine | Unter gleich weiten Lesungen entscheidet der Vorrang der Kante. |
| `test_no_model_looks_at_a_picture_at_the_lowest_level.py` | Engine | Auf der untersten Analysestufe läuft kein Sehmodell. |
| `test_text_rag_*.py` | Engine, App | Passagen sind Items, das Schneiden ist deterministisch, die Text-RAG-Pipeline ist gültig. |
| `test_nothing_leaves_the_house.py` | App | Kein externes Modell, keine Websuche, keine Route, die Bytes nach draußen schickt. |
| `test_everything_needs_a_sign_in.py` | App | Läuft jede Route ab: Ohne Sitzung antworten nur die namentlich offenen Türen. |
| `test_a_group_sees_only_its_projects.py` | App | Sichtbarkeit ist Mitgliedschaft in der Gruppe oder eine Freigabe, sonst nichts. |
| `test_a_group_analyses_its_own_holdings.py` | App | Eine Pipeline rechnet nur die Projekte ihrer Domäne; Live-Zeilen gehören der eigenen Gruppe der Datei. |
| `test_the_release_is_shielded.py` | App | Rendert das Helm-Chart: Deny-all-Netzwerkregel, ohne root, schreibgeschützte Wurzel (übersprungen ohne `helm`). |
| `test_the_embedder_takes_the_vllm_route.py` | App | Ein abgebildetes Einbettungsmodell nimmt den OpenAI-kompatiblen Weg. |
| `test_the_wake_carries_the_control_token.py` | App | Das Wecken eines Modelldienstes trägt das Steuer-Token; ein bereiter Dienst wird nicht geweckt. |
| `test_no_prompt_names_a_department.py` | App | Kein Standard-Prompt beschreibt eine bestimmte Abteilung oder einen bestimmten Bestand. |
| `test_the_standard_pipeline_is_rebuilt.py` | App | Die Standard-Pipeline mit drei Stufen lässt sich an Ort und Stelle umbauen und hält ihre Invarianten. |
| `test_a_claim_lights_its_sentence.py` | App | Ein Klick auf eine Belegziffer hebt den Satz hervor, auf dem die Aussage steht. |
| `test_the_tool_is_called_mpa_corpus.py` | App | Der Produktname ist in jeder versionierten Datei einheitlich. |
| `test_every_package_names_its_licence.py` | App | Das `LICENSE` im Wurzelverzeichnis ist die Apache License 2.0, und jedes pyproject, package.json und Cargo.toml nennt `Apache-2.0`. |
| `test_no_dependency_is_copyleft.py` | App | Keine Abhängigkeit aus den Lock-Dateien steht unter einer Copyleft-Lizenz, außer ein Eintrag in der Ausnahmeliste sagt, warum (siehe [Lizenzen](#lizenzen)). |
| `test_contract_only.py`, `test_image_contract_only.py` | Plugins | Die eigenen Plugins nutzen nur den öffentlichen Contract. |
| `test_only_ocr_seats_starts_tesseract.py` | PDF-Plugin | Nur `ocr_seats` startet einen Prozess (die Kommandozeile `tesseract`, einen je Aufruf); ein Absturz oder ein Hänger kostet den Aufruf, nicht das Plugin. |
| `test_a_helper_runs_in_a_box.py` | Plugin-SDK | Ein Helper läuft isoliert: leere Umgebung, Grenzen, eigene Prozessgruppe. |
| `test_a_derived_form_is_made_once.py` | Plugin-SDK | Eine abgeleitete Form (etwa ein umgewandeltes Dokument) wird einmal gemacht und wiederverwendet. |
| `storageKeys.test.ts` | Web-App | Jeder Schlüssel im Browser-Speicher ist in `lib/storageKeys.ts` erklärt. |
| `motion.test.ts` | Web-App | Bewegung ist an einer Stelle definiert (`motion.css`), in vier Rollen. |
| `i18n.test.ts` | Editor | Jeder Katalogschlüssel existiert in beiden Sprachen. |

Wer eine Regel absichtlich ändert, ändert ihren Wächter im selben Commit und passt die
Dokumentation an, die die Regel nennt. Wer eine Regel hinzufügt, fügt einen Wächter hinzu.

### Der Step-Contract in der Praxis

`test_step_contract.py` wird rot, sobald man einen Prompt, einen Parameter-Standardwert oder die
Hash-Regel ändert. Das ist gewollt. Ein stilles Umschlüsseln ließe jede Zeile an ihrem Platz,
während jede Abfrage unter neuen Schlüsseln sucht — der Korpus liest sich leer, und nirgends
erscheint ein Fehler. Also: den Diff lesen, entscheiden, ob das Neuberechnen gewollt ist, und die
neue Konstante mit der Änderung committen.

## Konventionen

- **Eindeutige Namen für Testdateien, im ganzen Repository.** pytest sammelt mehrere Pakete in
  einem Lauf; zwei `test_utils.py` kollidieren.
- **Ein Test heißt nach dem Verhalten, das er schützt**, als Satz:
  `test_a_failure_can_be_opened.py`.
- **Code ist Englisch.** Bezeichner, Kommentare, Docstrings, Tests, Commit-Nachrichten, SQL,
  CLI-Ausgaben und Logs sind Englisch.
- **Deutsch nur als Inhalt.** Lokalisierungskataloge (`backend/i18n/de.py`,
  `js/app/src/i18n/locales/de.ts`, `src/i18n/` des Editors, `messages.ts` der Plugin-UIs),
  LLM-Prompts, Korpus-Vokabular und
  die deutschen Schlüsselwörter der Abfragesprache. Umlaute korrekt.
- **Keine Literale in sichtbaren Texten.** Jeder Text geht durch die i18n, und jeder Schlüssel
  existiert in beiden Sprachen, mit denselben Platzhaltern. Tests halten jedes Katalogpaar
  daran: das der App und des Editors (`locales.test.ts`, `i18n.test.ts`), das jeder Plugin-UI
  (`messages.catalogue.test.ts`) und das des Backends,
  samt `_STRINGS` des Agenten und der Plugin-Manifeste
  (`test_every_message_is_said_in_both_languages.py`).
- **Markdown ist Englisch, die Doku zweisprachig.** READMEs, `CLAUDE.md` und jede andere
  Markdown-Datei sind Englisch; die Doku-Seite hat jede Seite in beiden Sprachen
  (`test_every_docs_page_has_its_counterpart.py`).
- **Keine Emojis** in sichtbaren Texten.
- **Schlüssel im Browser-Speicher** stehen in `js/app/src/lib/storageKeys.ts` (`mpa-*`).

## Ziele für die Codequalität

| Ziel | Werkzeug | Befehl |
|---|---|---|
| Funktionen mit höchstens 50 Codezeilen | [lizard](https://github.com/terryyin/lizard) | `lizard -T nloc=50 -w python js/app/src js/corpus-pipeline-editor/src` |
| Keine kopierten Code-Duplikate | Duplikat-Erweiterung von lizard | `lizard -Eduplicate python js/app/src` |
| Keine undefinierten Namen | ruff | `uv run ruff check` |

Lange Module sind in Ordnung, wenn sie eine Idee enthalten; lange Funktionen nicht. Wächst eine
Funktion über die Grenze, teilt man sie entlang der Schritte, die ihre Kommentare schon nennen —
meist sagt der Docstring, welche das sind.

## Aktualisierung von Abhängigkeiten

Neue Releases fremder Pakete werden erst nach einer **Karenzzeit von zwei Tagen** übernommen. Ein
kompromittiertes Release wird meist binnen Stunden entdeckt und zurückgezogen; zwei Tage Warten
halten es aus den Lock-Dateien heraus.

| Ökosystem | Einstellung |
|---|---|
| npm | `min-release-age=2` in `.npmrc` (Tage) |
| uv | `exclude-newer` in `[tool.uv]` der `pyproject.toml`, auf ein Datum mindestens zwei Tage zurück gesetzt |

Ein Ökosystem nach dem anderen aktualisieren, die vollen Suiten laufen lassen und die Lock-Datei
mit dem Grund der Aktualisierung committen.

## Lizenzen

Das Repository soll unter einer freizügigen Lizenz erscheinen, also darf nichts, was in seine
Programme gelinkt wird, unter der GPL, der AGPL oder der SSPL stehen.
`python/app/tests/test_no_dependency_is_copyleft.py` liest die drei Lock-Dateien und die Lizenz,
die jedes Paket darin angibt:

| Ökosystem | Pakete | Lizenz gelesen aus | Nur für die Entwicklung ist |
|---|---|---|---|
| Python | `uv.lock`, Marker für Linux auf x86_64 und aarch64 ausgewertet | den Metadaten der Distribution (`License-Expression`, sonst die `License ::`-Classifier, sonst die erste Zeile von `License`), aus der Umgebung oder aus dem entpackten Wheel in uvs Cache | was nur die Dependency Groups der Wurzel und die `dev-dependencies` der Mitglieder erreichen; `dependencies` und Extras jedes Mitglieds werden ausgeliefert |
| npm | `js/package-lock.json`, `docs/package-lock.json` | dem Feld `license` der Lock-Datei | ein Eintrag mit `"dev": true` |
| Rust | `rust/dir-agent/Cargo.lock` | der `Cargo.toml` des Crates in `~/.cargo/registry/src` (Crates anderer Plattformen sind nicht heruntergeladen und werden nicht gelesen; ohne Registry entfällt die Prüfung) | nichts: der Agent hat keine `dev-dependencies` |

Eine freizügige Lizenz geht durch. Ein schwaches Copyleft (LGPL, MPL, EPL) geht nur mit einem
Eintrag in der Liste `ALLOWED` des Tests durch, der sagt, wo das Paket verwendet wird: `shipped`
(ausgeliefert), `build` (ein Build-Werkzeug, das npm als Produktionsabhängigkeit führt, etwa
lightningcss) oder `dev` (scheitert, sobald die Lock-Datei das Paket ausliefert). Ein starkes
Copyleft oder eine unlesbare Lizenz scheitert in allem, was ausgeliefert wird. Ein SPDX-`OR`
wird nach seiner besten Alternative beurteilt, ein `AND` nach seinem schlechtesten Teil. Ein
Eintrag, auf den kein Paket der Lock-Dateien mehr passt, scheitert ebenfalls, damit die Liste mit den
Abhängigkeiten schrumpft. Ein starkes Copyleft, das gerade entfernt wird, darf einen Eintrag
`pending` haben; PyMuPDF (AGPL-3.0) hatte einen, bis PDF- und Bild-Plugin am 2026-12-16 davon
weggezogen waren.

`python/app/tests/test_nothing_imports_pymupdf.py` hält PyMuPDF auch aus dem Quelltext heraus:
Der Test liest jede versionierte Python-Datei (Plugins, Engine, App, Tests, Tools) auf einen
Import von `fitz` oder `pymupdf`, als Anweisung oder über `pytest.importorskip` und
`importlib`. Der Wächter über die Lock-Dateien allein sähe keinen Test und kein Tool, das es
auf einem Rechner importiert, auf dem es noch installiert ist. Fixtures werden mit reportlab
und pypdf gezeichnet, PDFs über `mpa_pdf_plugin.engine` gelesen.

Die Extras des Deployments (psycopg, boto3, mlflow-tracing) sind nicht in der üblichen
Entwicklungsumgebung; der Test liest sie aus uvs Cache und verlangt `uv sync --all-extras`,
wenn der sie nicht hat.

Eigenständige Programme in den Images (PostgreSQL mit pg_textsearch, Tesseract, LibreOffice, BusyBox) sind
nicht gelinkt und werden nicht geprüft; `THIRD_PARTY_NOTICES.md` an der Wurzel des Repositorys
nennt sie zusammen mit den Abhängigkeiten unter schwachem Copyleft und dem, was jede verlangt.
Das Repository selbst steht unter Apache-2.0 (`LICENSE`, `NOTICE`).
