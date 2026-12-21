# Vergleichslabor

Das Vergleichslabor beantwortet eine Frage: welche Kombination aus antwortendem
Modell, Datensatz und Analysestufe liefert auf *diesem* Bestand die besten belegten
Antworten? Es ist ein Werkzeug unter `/compare` mit drei Arbeitsmodi, die eine
Reiterzeile umschaltet (`components/compare/CompareTabs.vue`), die nur der globale
Admin sieht:

| Reiter | Route | Was er tut |
|---|---|---|
| Direkt | `/compare`, `/compare/:id` | Ein Prompt, mehrere Spalten nebeneinander, live und lenkbar |
| Kataloge | `/compare/catalogs`, `/compare/catalogs/plan`, `/compare/catalogs/:runId` | Ein Fragenkatalog, unbeaufsichtigt von jeder Konfiguration beantwortet, dann verdeckt abgenommen, von einem lokalen Modell beurteilt und gereiht |
| Verfahren | `/compare/methods` | Ob der Datensatz hinter einer Spalte ist, was er vorgibt |

Jede Antwort in jedem Modus ist ein **vollwertiger Agent-Run** — dieselbe Engine,
dieselben Prompts, derselbe Werkzeugsatz, den eine Person im Chat bekommt. Ein
Vergleich einer abgespeckten Variante mäße etwas, das niemand je sieht.

::: warning Strikt lokal
Nichts im Labor verlässt das Haus. Ein Cloud-Modell wird als Spalte, als Kandidat und
als Richter abgelehnt (`err.model.external`, `llm.is_external`); eine alte
Cloud-Spalte lässt der Worker scheitern, statt zu übertragen. Vor einem
unbeaufsichtigten Lauf sitzt niemand an einem Tor, also gibt es keine Tore.
:::

## Wer vergleicht

Der Direktvergleich gehört einer Gruppe (seit 2026-12-14): seine Spalten wählen unter
den Datensätzen der Gruppe, in der man liest (`/api/configs`), also ist ihr Vergleich
Sache dieser Gruppe. `access.may_compare` sagt, wer darf: der globale Admin immer, die
Admins der Gruppe immer, ihre Mitglieder, sobald die Admins die Gruppeneinstellung
`comparison_for_members@<group>` eingeschaltet haben (`GET/PUT /api/groups/{id}/comparison`,
Reiter „Einstellungen“ der Gruppenseite, `GroupComparison.vue`), ein Gast nie.
`/api/auth/me` trägt es als `canCompare`; es zeigt den Knopf in der Leiste (oberer
Abschnitt, neben Agent und Verlauf), öffnet die Routen `compare`/`compare-run`
(`comparerOnly`) und die Datensatz-Auswahl im Eingabefeld (`DataStateSelect.vue`,
derselbe Wert wie im Einstellungsdialog, `useDataStateChoice`). Auf dem Server bewacht
`deps.require_comparer` jede Route unter `/api/comparisons` und, an `/api/agent`,
`as_if` und das Fortsetzen einer gespeicherten Spalte. Kataloge und Verfahren bleiben
beim globalen Admin: ein Katalog-Run verbraucht über Nacht die geteilten
Modelldienste, gleich welche Gruppe fragt. Ein Gruppenwechsel setzt den Vergleich
zurück, dessen Spalten Läufe der verlassenen Gruppe nennen. Wächter
`test_a_group_opens_the_comparison_to_its_members.py`.

**Designbegründung.** Wer vergleichen darf, ist eine Eigenschaft der Gruppe, nicht des Kontos: die
verglichenen Datensätze gehören der Gruppe, und ihre Admins wissen, ob ihre Mitglieder
eine Pipeline gegen eine andere abwägen sollen. Standardmäßig aus, weil eine Spalte
einen vollen Agenten-Turn auf den geteilten Diensten rechnet.

## Direktvergleich

`components/agent/ComparisonView.vue` mit einem `ComparisonPanel` je Spalte; der
Zustand liegt in `stores/comparison.ts`, damit ein laufender Vergleich das Verlassen
der Seite übersteht.

- **Eine Spalte hat drei Achsen:** das antwortende Modell, den Datensatz
  (`pipeline_runs.id`, `null` = der adoptierte Run, sein Name eingefroren in
  `run_label`) und die Analysestufen, für die sie diesen Datensatz liest, *als ob* er
  dafür analysiert wäre (`aspects` → `as_if` der Anfrage; siehe
  [Retrieval](retrieval)). `request_analysis` ist im Vergleich abgelehnt, damit eine
  Spalte nicht verändert, was sie misst.
- **Der gemeinsame Prompt geht nacheinander an jede Spalte:** der lokale
  Checkpointer serialisiert, und Modelle auf einer GPU verdrängten sich gegenseitig.
  „Nebeneinander“ heißt neben-, nicht gleichzeitig. Nach dem gemeinsamen Start lässt
  sich jede Spalte für sich fortsetzen.
- **Eine Spalte ist der Chat.** Die Spalten laufen auf demselben Stream-Kern wie die
  Agenten-Spalte (`lib/agentStream*.ts`): Subagent-Zeilen, Werkzeugschritte mit
  klickbaren Treffern, „Jetzt antworten“ und Lenken, Schwarm-Worker darunter
  (`SwarmInline`), die Marken der Belegprüfung. Zitate öffnen durch die eine Tür
  (`viewer.openCited`) neben dem Vergleich.
- **Jede Antwort wird gemessen.** `elapsedMs` je Agent-Zug, gespeichert als
  `comparison_messages.elapsed_ms`, und eine Logzeile je Antwort. Der Vergleich ist
  eine der wenigen Flächen, die Dauern zeigen (`SHOW_DURATIONS`).
- **Verlauf.** Ein angemeldeter Vergleich wird geschrieben, während er läuft
  (`/api/comparisons`, `services/comparison_history.py`): der gemeinsame Start legt
  den Datensatz an, jeder abgeschlossene Zug hängt die Knoten seiner Spalte an, die
  Spaltenmenge folgt der Ansicht. Wer Modell oder Datensatz einer Spalte ändert,
  leert ihr Protokoll — zwei Aufbauten unter einer Spalte hielten etwas fest, das nie
  lief. Tabellen: `comparisons`, `comparison_columns`, `comparison_messages`.

## Katalog-Runs

### Ablauf

```text
Katalog hochladen ─► Run planen ─► Worker antwortet (über Nacht) ─► Richter
                                                                        │
                Rangliste / CSV  ◄── verdeckte Abnahme durch Menschen ◄─┘
```

1. **Hochladen** eines Katalogs (`EvalCatalogsPanel.vue` → `POST /api/eval/catalogs`).
   Die Antwort zeigt die Fragen in einer Vorschau und die erkannten Soll-Antworten.
2. **Planen** im Planer (`EvalPlanView.vue`, `lib/evalPlan.ts`): eine feste Topologie
   auf einer VueFlow-Leinwand im Kartenvokabular des Pipeline-Editors — Katalog →
   Konfigurationsspalten (1–16) → Richter → Abnahme und Rangliste. Kanten sind
   abgeleitet, nicht gezeichnet: an einem Vergleichslauf ändert sich, was die
   Stationen tun, nicht ihre Verdrahtung. Links steht der Rahmen des Runs (Name,
   Budget je Antwort, Korpusfilter), im Inspector die gewählte Station.
   `PlanVariants.vue` fächert eine Spalte faktoriell auf (Modelle × Datensätze ×
   Überlegung), eine Spalte je Kreuzung. `planEstimate` zeigt Items und
   Richter-Aufrufe vorab; `planProblems` spiegelt die Ablehnungen des Backends vor dem
   Absenden.
3. **Anlegen** (`POST /api/eval/runs`): Items = Fragen × Konfigurationen, Status
   `running`. Eine Konfiguration ist `{model, config_id, label, think}`; `config_id`
   ist die Pipeline, deren Datensatz das Retrieval liest (`null` = primär), das Label
   ist vorgegeben „Modell · Datensatz“.
4. Der **Worker** antwortet, der **Richter** folgt, am Morgen **nehmen** Menschen
   **ab**.

### Katalogformate

`services/eval_catalog.py`, `parse_catalog(filename, data)` → `(questions,
warnings)`, gewählt nach der Endung:

| Format | Regel |
|---|---|
| CSV | Trennzeichen erschnüffelt; eine Kopfzeile nennt die Fragespalte (`frage`, `question`, `prompt`, …) und optional die Soll-Antwort (`soll`, `musterantwort`, `expected`, `answer`, `gt`, …); ohne Kopf einspaltig = eine Frage je Zeile; ohne Kopf mehrspaltig wird abgelehnt |
| XLSX | erstes Blatt, dieselbe Kopfzeilen-Logik |
| JSON | eine Liste von Zeichenketten, eine Liste von Objekten oder `{"fragen": …}` (englische Schlüssel ebenso) |
| TXT | eine Frage je nicht leerer Zeile, `#`-Zeilen sind Kommentare |
| MD | Listenpunkte sind Fragen; eine eingerückte Zeile `Soll:` / `Antwort:` / `Expected:` ist die Soll-Antwort |

Grenzen: 500 Fragen (`MAX_QUESTIONS`), 5 MB Upload, Fragen ab 5 Zeichen. Duplikate
werden gemeldet, nicht verworfen (ein Katalog darf eine Frage absichtlich
wiederholen). Eine mehrspaltige Datei ohne Kopf wird abgelehnt, weil eine geratene
Fragespalte die ganze Nacht den falschen Text bewerten ließe.

### Der Batch-Worker

`services/eval_worker.py`: ein Daemon-Thread aus der Lifespan, geschaltet über
`MPA_EVAL_WORKER` (Vorgabe an, in Tests aus). Die Arbeit wird aus dem Zustand der
Datenbank abgeleitet; jedes fertige Item wird für sich committet.

- **Konfigurations-major, ein Item nach dem anderen.** Erst alle Fragen einer
  Konfiguration, dann die nächste: große Modelle auf geteilten GPUs verdrängen sich
  gegenseitig, und die Nacht braucht Verlässlichkeit, keinen Durchsatz.
- **Dieselbe Engine.** `agentgraph.run_turn_events(question, model=, config_id=,
  filters=, think=, lang=)`. Antwort, Quellen-Registry, ein kompaktes
  Schrittprotokoll (Werkzeuge, Anzahlen, Dauern, Subagents; `_Collector`) und
  Statistik stehen am Item. Jeder Versuch bekommt einen frischen Thread
  (`eval-<run>-<item>-<suffix>`).
- **Niemand ist da, um zu antworten.** Eine Rückfrage bekommt einmal die stehende
  Antwort, dass niemand da ist (`eval.batch_no_followup`); eine zweite erzwingt die
  Antwort (`finalize`). Der Werkzeugsatz bleibt der des Live-Betriebs; eine
  Katalog-Antwort ist so mit einer Live-Antwort vergleichbar.
- **Budget je Antwort.** Wanduhr `item_budget_s` (Vorgabe `MPA_EVAL_ITEM_BUDGET_S` =
  900 s, je Run zwischen 60 und 3600 s). Ist es überschritten, wird der Stream
  geschlossen und der Thread gezwungen, aus dem Gesammelten zu antworten — dieselbe
  Mechanik wie der Knopf „Jetzt antworten“ (`MPA_EVAL_FINALIZE_BUDGET_S` = 300 s für
  diese Runde). Ein zähes Item liefert so eine ehrliche Teilantwort statt eines
  leeren Fehlers.
- **Neustartfest.** Beim Start kehren verwaiste `running`-Items auf `pending` zurück,
  ein laufender Richter ebenso; `paused` / `cancelled` gelten zwischen den Items. Ein
  gescheitertes Item wird einmal wiederholt, danach `error`; ein Item beendet nie die
  Nacht.
- **Hinten in der Schlange.** Alles, was ein Durchgang ausgibt, reist als
  Anfrageklasse `eval` (`llm.request_class`), Priorität 5 auf den Modelldiensten: die
  Recherche einer Person geht vor.
- **Umfang.** Der Worker liest als niemand Bestimmtes, also über alle Projekte. Darum
  sind auch Lesen und Abstimmen dem Admin vorbehalten.

### Der lokale Richter

`services/eval_judge.py`, immer ein lokales Modell über `llm.chat_raw`. Zwei
Verfahren, je Frage danach gewählt, ob der Katalog eine Soll-Antwort hat:

- **Soll-Abgleich** — ein Aufruf je Antwort: Urteil `richtig | teilweise | falsch`,
  Punkte 0–100, eine kurze Begründung. Beurteilt wird nur der fachliche Gehalt, nicht
  Stil oder Länge; zusätzliche richtige Information ist kein Fehler, erfundene
  Aussagen sind einer.
- **Listenweise Reihung** — alle Antworten einer Frage in **einem** Aufruf, die beste
  zuerst, Kriterien in fester Reihenfolge: Korrektheit, Belegbarkeit,
  Vollständigkeit, Präzision. Zweimal gerechnet, in umgekehrter Reihenfolge gegen den
  Positionseffekt; es zählt der mittlere Rang, und eine `rank_note` hält Abweichungen
  fest. Paarweise Duelle kosteten k·(k−1) Aufrufe je Frage — eine zweite Nacht nur
  für die Urteile.

Der Richter sieht die Antworten in derselben verdeckten Reihenfolge wie die
Abnehmenden, nie die Namen der Konfigurationen. Antworten werden auf 2.000 Zeichen
gekürzt (`ANSWER_CHARS`), das JSON wird nachsichtig gelesen. Wer den Run anlegt, darf
Zusatzvorgaben machen, die beiden Prompts nachrangig angehängt werden
(`GUIDANCE_NOTE`). Die Prompts sind deutsch wie jeder Prompt des Hauses — eine
Übersetzung wäre eine Verhaltensänderung. Neu urteilen (`POST
/api/eval/runs/{id}/judge`, optional mit anderem Modell) ersetzt nur die
automatischen Urteile, nie die Stimmen von Menschen. Ist das Richtermodell zugleich
Kandidat, warnt der Planer („bewertet sich selbst“), verbietet es aber nicht.

### Verdeckte Abnahme

`EvalReview.vue`, Frage für Frage. Die Antworten erscheinen als „Antwort A/B/C“ in
einer Reihenfolge, die je (Run, Frage) fest ist (`evals.blind_order`, gesäte
Mischung), als vollwertige Antwortdarstellung: dasselbe Markdown, dieselben
Zitat-Pills, das Schrittprotokoll aufklappbar, Zitate öffnen die zitierte Seite, ohne
die Abnahme zu verlassen. Die Soll-Antwort steht eingeklappt oben. Zuerst kommt die
Stimme — eine wählen, gleichwertig oder keine brauchbar —, danach werden Namen der
Konfigurationen, Richter-Urteile und Laufzeiten aufgedeckt (der Block `reveal`).
Aufdecken ohne Stimme geht und wird als `revealed` vermerkt. Eine Stimme je Person und
Frage (`UNIQUE(run_id, question_id, user_id)`). Erst nach der Stimme aufzudecken
verhindert, dass Konfiguration oder Richter das Urteil verankern.

### Rangliste und Export

`EvalResults.vue`, `GET /api/eval/runs/{id}/results`: je Konfiguration die Wahl der
Menschen, die Richter-Urteile (mittlere Punkte, mittlerer Rang, Anzahl richtig /
teilweise / falsch), mittlere Dauer, Fehler und die Zahl der Übereinstimmungen
Mensch↔Richter. `GET …/export.csv` exportiert Rangliste und die Matrix Frage ×
Konfiguration.

### API

Alle Routen in `api/routes/evals.py` verlangen einen globalen Admin
(`require_admin`).

| Route | Zweck |
|---|---|
| `POST /api/eval/catalogs?filename=` | Katalog hochladen und lesen |
| `GET /api/eval/catalogs`, `GET /api/eval/catalogs/{id}` | Liste, Detail |
| `DELETE /api/eval/catalogs/{id}` | löschen (abgelehnt, solange ein Run ihn nutzt) |
| `POST /api/eval/runs` | Run anlegen (`EvalRunRequest`: `catalog_id`, `name`, `configs`, `judge` {`model`, `guidance`}, `filters`, `item_budget_s`, `lang`); höchstens 16 Konfigurationen |
| `GET /api/eval/runs`, `GET /api/eval/runs/{id}` | Liste mit Fortschritt, Detail |
| `POST /api/eval/runs/{id}/pause` · `/resume` · `/cancel` | Steuerung, wirksam zwischen Items |
| `DELETE /api/eval/runs/{id}` | löschen samt Items, Urteilen und Stimmen |
| `POST /api/eval/runs/{id}/judge` | Richter (erneut) laufen lassen |
| `GET /api/eval/runs/{id}/questions` | Fragen mit Item-Zustand und eigenem Abnahmestand |
| `GET /api/eval/runs/{id}/questions/{qid}` | die verdeckten Antworten, Soll-Antwort, `reveal` |
| `POST /api/eval/runs/{id}/questions/{qid}/review` | Stimme (`best_item_id` oder `verdict` `tie`/`none`, `notes`, `revealed`) |
| `GET /api/eval/runs/{id}/results`, `…/export.csv` | Rangliste, CSV |

Die Run-Seiten fragen alle 5 s nach, solange sie sichtbar sind und etwas läuft; ein
Nachtlauf braucht keine Latenz im Sekundenbereich.

### Datenmodell

Im Schema des Kerns (`db_sqlite.SCHEMA`, `db_postgres.PG_SCHEMA`):

| Tabelle | Inhalt |
|---|---|
| `eval_catalogs` | Name, Dateiname des Uploads, Ersteller |
| `eval_questions` | Frage, `ground_truth`, übrige Spalten als `notes` |
| `eval_runs` | Status (`running`/`paused`/`done`/`cancelled`/`error`), `judge_model`, `judge_state` (`off`/`pending`/`running`/`done`/`error`), `options` als JSON (`lang`, `filters`, `item_budget_s`, `judge.guidance`) |
| `eval_run_configs` | Label, Modell, `config_id` und sein eingefrorener Name, `think` |
| `eval_items` | eines je Frage × Konfiguration: Status, Versuche, Dauer, Antwort, Quellen, Schritte, Statistik, `thread_id`, Fehler |
| `eval_judgments` | `kind` `gt`/`rank`/`rank_note`, Urteil, Punkte, Begründung, Detail |
| `eval_reviews` | die Stimme eines Menschen: `best_item_id`, `verdict` `pick`/`tie`/`none`, Notizen, `revealed` |

## Verfahren

`/compare/methods` (`GET /api/admin/methods`, `backend/data/methods.py`,
`lib/methods.ts`; ohne Browser `tools/methods_report.py`) beantwortet die Frage vor
jeder Rangliste: ist der Datensatz hinter einer Spalte, was er vorgibt? Je Run ein
Urteil (vollständig, läuft, unvollständig, mit Ausfällen, ohne Vektoren); je
Einbettungs-Step Umfang, Vektoren, offene und endgültig gescheiterte Items, Texte ohne
Inhalt und gekürzte Texte; die Textquellen mit ihren Modellen; was die Fragenkataloge
lesen; die Merkmale gewählter Runs nebeneinander, Unterschiede markiert. Ein Run ist
durch, wenn in seinem Graphen nichts offen und nichts endgültig gescheitert ist,
gezählt aus den Zeilen. Nur lesend, im Hintergrund gezählt (die Seite fragt nach,
solange die Antwort `computing` lautet).

Wichtig für die Kataloge: eine Katalog-Spalte liest den **Kopf** ihrer Pipeline
(`config_id`), keinen festen Run. Der Reiter Verfahren zeigt, ob dieser Kopf ein Run
ist (und wie vollständig) oder ein seit dem letzten Start geänderter Entwurf; eine
Rangliste über einen geänderten Entwurf misst, was unter seinen neuen Schlüsseln
steht.

## Nicht gebaut

- Kein Zeitplaner mit Uhrzeit: „über Nacht“ heißt abends anlegen und starten.
- Keine parallele Ausführung von Items; kein automatisches Aufräumen der
  Item-Checkpoints (die `thread_id` bleibt stehen, womit sich ein Item auch als Chat
  fortsetzen ließe).
- Keine Belegprüfung je Antwort im Katalog-Run; der Richter bewertet die Belegbarkeit
  summarisch.
- Die Übereinstimmung Mensch↔Richter ist eine Zählung, keine Kappa-Statistik.
- Keine DOCX-Kataloge: CSV und XLSX sind die Übergabeformate, und Word kann beides
  speichern.
