# Geführte Touren

Geführte Touren führen mit [driver.js](https://driverjs.com/) durch eine Fläche des
Werkzeugs. Diese Seite hält die Regeln fest, nach denen die Touren gebaut sind.
Code-Kommentare zitieren ihre Abschnitte mit Nummer („section 5“, „section 7,
point 3“); die Nummerierung bleibt deshalb stehen.

Implementierung:

| Ort | Inhalt |
|---|---|
| `js/app/src/lib/tour/tours.ts` | Der Katalog: Touren, Schritte, Scopes, Stufen |
| `js/app/src/lib/tour/anchors.ts` | Die erklärten Ankernamen (`data-tour="<bereich>.<name>"`) |
| `js/app/src/lib/tour/driver.ts` | Das einzige Modul, das driver.js importiert: Platzierung, Ausgänge, Warten auf Ruhe |
| `js/app/src/stores/tours.ts` | Gedächtnis, laufende Tour, Sperren |
| `js/app/src/components/tour/TourMenu.vue` | Das Fragezeichen im Rail; Touren einer Route und `?tour=`-Links |
| `js/app/src/components/tour/TourHelpButton.vue` | Das Fragezeichen am Kopf einer ganzen Seite |
| `js/app/src/lib/tour/tours.test.ts`, `driver.test.ts` | Die Wächter |

## 1. Was das Werkzeug schon erklärt

Eine Tour ist nicht die erste Hilfe im Werkzeug und darf keine andere wiederholen. Die
Suchsprache hat ihre Übersicht hinter dem `?` (`QueryHelp.vue`), der
Pipeline-Editor seine gezeichneten Bildunterschriften (`EditorHelp.vue`), die
Laufansicht ihre Legende und den Datenfluss-Dialog, jede Bedienstelle ihren Tooltip.
Daraus die erste Regel:

> **Eine Tour erklärt den Weg, nicht das Ding.** Was ein Baustein ist, sagt die
> Legende daneben; wie man von der Frage zur belegten Antwort kommt, sagt die Tour.
> Wo beides sich berührt, zeigt der Schritt auf das vorhandene `?` und sagt einen
> Satz dazu — er schreibt dessen Inhalt nicht ab.

## 2. Grundsätze

1. **Eine Tour ist eine Fläche und eine Aufgabe.** Keine Tour navigiert durch die
   halbe Anwendung. Die Willkommens-Tour ist die einzige, die mehrere Flächen nennt,
   und sie nennt sie nur.
2. **Detailtouren starten, wo ihr Gegenstand ist.** Die Willkommens-Tour sagt, dass
   es den Agenten gibt; die Agenten-Tour läuft, wenn jemand die Agenten-Spalte öffnet.
3. **Ungefragt genau einmal, danach nie wieder.** Gedächtnis je Browser. Wer eine
   Tour zurückhaben will, holt sie über das Fragezeichen.
4. **Eine Tour unterbricht nichts.** Streamt eine Recherche, ist ein Dialog offen oder
   tippt jemand, startet keine Tour; sie bleibt ungesehen und versucht es beim
   nächsten ruhigen Moment. Wer bei offener Tour eine Recherche startet, beendet sie,
   und sie gilt als gesehen — das ist die Antwort des Lesers.
5. **Nie zwei auf einmal.** Ein Platz, keine Warteschlange: ein Auslöser, der den
   Platz nicht bekommt, wird verworfen und bleibt ungesehen; er feuert wieder, wenn
   die Fläche das nächste Mal benutzt wird. Ein aufgehobener Auslöser käme genau dann,
   wenn er nicht mehr passt.
6. **Eine Tour ändert nichts am Bestand.** Sie darf eine Spalte öffnen, eine
   Filterreihe ausklappen, einen Reiter oder Modus wechseln — sie sendet, gibt frei,
   löscht und verwirft nichts.
7. **Ein fehlender Anker streicht seinen Schritt, er bricht nicht ab.** Kein Admin,
   Spalte zu, Plugin nicht geladen: der Schritt entfällt still, und eine Tour ohne
   gültigen Schritt startet nicht. Ein Schritt darf `whenMissing: "float"` erklären und
   wird dann mittig gezeigt — vorbehalten den wenigen, deren *Gegenstand* der Punkt
   ist, bevor das Ding existiert. Ein schwebender Schritt ist die Ausnahme, nicht der
   Ausweg: wo das Ding später kommt, wartet die Tour darauf (die fertige Antwort hat
   ihre eigene Tour, `agent-answer`).
8. **Kein Text im Code.** Jeder Tour-Text steht in den i18n-Katalogen, in beiden
   Sprachen. Ein Schritt nennt einen Schlüssel, und der Schlüssel ist ein **Name**,
   keine Zahl — sonst verschöbe eine umgestellte Tour still ihre Texte.
9. **Anker sind erklärt, nicht geraten.** `data-tour="<bereich>.<name>"` im Markup,
   die Namen in `anchors.ts`; kein Schritt hängt an einer CSS-Klasse oder einer
   Baumposition.

## 3. Der Katalog

Vierzehn Touren in drei Stufen: Stufe 1 ist der Einstieg, Stufe 2 die
Nachbarflächen, Stufe 3 die Admin- und Maschinenflächen. `scope` entscheidet, wo das
Hilfemenü eine Tour anbietet (`app` überall, `column` solange die Spalte steht,
`route` solange die Seite offen ist).

| Tour | Stufe | Scope | Startet von selbst |
|---|---|---|---|
| `welcome` | 1 | app | erste Benutzung, sobald die Bestandsliste ihre erste Zeile hat |
| `sources` | 1 | Spalte `sources` | Fokus oder Druck im Kontrollkopf der Spalte (Feld, Modus, Filter, Sortierung) |
| `agent` | 1 | Spalte `agent` | solange die Agenten-Spalte steht und die Tour ungesehen ist |
| `agent-answer` | 1 | Spalte `agent` | wenn ein Zug fertig ist und die Antwort steht |
| `query` | 2 | Spalte `sources` | Umschalten auf die Suchsprache |
| `document` | 2 | Spalte `document` | die Datei-Spalte öffnet sich zum ersten Mal |
| `quotes` | 2 | Spalte `document` | nie — nur über das Hilfemenü |
| `settings` | 2 | app | nie — nur über das Hilfemenü (öffnet den Dialog selbst) |
| `runs-watch` | 3 | Route `runs` | Betreten der Laufansicht |
| `runs-operate` | 3 | Route `runs` (Admin) | nie — die zweite Tour ihrer Seite |
| `projects` | 3 | Route `projects` (Admin) | Betreten der Seite |
| `pipeline-editor` | 3 | Route `admin-pipelines` (Admin) | Betreten des Editors |
| `compare` | 3 | Routen `compare`, `compare-run` (Admin) | Betreten des Direktvergleichs |
| `eval` | 3 | Katalog-Routen (Admin) | Betreten der Fragenkataloge |

Keine Tour auf der Benutzerverwaltung, dem Styleguide und der Download-Seite: wo
drei Tooltips genügen, ist eine Tour Zierrat.

## 4. Wann eine Tour anspringt, und wie sie sich erinnert

**Gedächtnis.** Zwei Einträge in localStorage (`STORAGE_KEYS.tours` = `mpa-tours`,
`STORAGE_KEYS.toursAuto` = `mpa-tours-auto`): Tour-Id → gesehene Version, und ob
ungefragte Touren überhaupt gewünscht sind. Den ersten zurückzusetzen heißt „zeig es
mir noch einmal“; den zweiten auszuschalten heißt „nie von selbst“, und das
Fragezeichen funktioniert weiter. Jede Tour hat eine `version`; sie steigt nur, wenn
eine Fläche so umgebaut wurde, dass die alte Tour *falsch* wäre, nie für einen
geänderten Satz — denn dann sieht jeder die Tour noch einmal.

**Auslöser** sind „die Fläche wird wirklich benutzt“, nicht „die Route wurde
betreten“: `tours.request(id)` aus der Komponente, die es weiß (`SourcesBrowser`,
`AgentChat`, `ColumnHost`, `WorkbenchColumns`); Touren einer Route aus dem Rail
(`TourMenu.vue`, die eine Komponente, die auf jeder Route steht). Ein Auslöser, der
ein Zustand ist (die Agenten-Spalte steht auf dem Schirm), bleibt angeboten, solange
der Zustand gilt — neu gefragt, wenn die Spalte wieder aufklappt oder eine andere
Tour den Schirm freigibt —, ein verworfener Auslöser geht so nicht verloren.

**Sperren.** Keine Tour startet von selbst, solange eine Recherche streamt, ein Dialog
offen ist, das Fenster schmaler als 640 px ist oder jemand in den letzten zwei
Sekunden getippt hat. `prefers-reduced-motion` sperrt nicht: reduzierte Bewegung
heißt ruhigere Übergänge, nicht weniger Erklärung.

**Ausgänge.** Eine Tour endet als `shown`, `interrupted` oder `empty` (`TourEnd` in
`driver.ts`). Nur `shown` — der Leser drückte „Fertig“, das Kreuz, Esc oder klickte
daneben — kommt ins Gedächtnis. Eine Tour, die Code oder eine Navigation abräumt,
oder eine, die nichts zu zeigen hatte, bleibt ungesehen. driver.js ruft
`onDestroyed` in allen drei Fällen gleich; unterschieden wird in `onDestroyStarted`,
das es nur für den Leser ruft.

**Die Routen-Wache liest den Namen der Route, nicht die Adresse.** Seiten schreiben,
was sie zeigen, in ihren eigenen Pfad und ihre Query (der Editor seinen Graphen, die
Laufansicht Lauf, Schritt und Ergebnis); wer `fullPath` liest, beendet die Tour, die
die Seite gerade gestartet hat.

**Nichts wird gebaut, solange die Seite noch an sich baut** (`settled()`): ein
`MutationObserver` wartet 250 ms Ruhe ab, höchstens 3 s, bevor die Schritte
aufgelöst und gezählt werden.

**Ein Link auf eine Tour.** `?tour=<id>` startet die Tour, egal was gespeichert ist,
und verschwindet sofort aus der Adresse. Aufgelöst wird gegen dieselbe gefilterte
Liste wie im Menü; ein Link auf eine Admin-Tour tut bei allen anderen nichts.

**Zurücksetzen.** Der Einstellungsdialog hat einen Schalter „Touren beim ersten
Besuch zeigen“ und einen Knopf „Alle Touren zurücksetzen“.

## 5. Der Weg zurück — wo das Fragezeichen sitzt

Zwei Stellen, geteilt nach dem, was ein Kopf tragen kann. Das Zeichen ist überall
`CircleQuestionMark` (Abschnitt 7, Punkt 5).

**a) Am Kopf einer ganzen Seite — „was hier zu sehen ist“.** `TourHelpButton` in den
Aktionen des Seitenkopfs, als erstes in der Gruppe: die Hilfe steht vor dem, was etwas
tut. Eine Tour: der Knopf startet sie, der Tooltip nennt sie. Mehrere: ein Popover
listet sie, mit einem Häkchen an den schon gesehenen (die Vergleichsseiten nennen
`compare` und `eval`).

**Kein Fragezeichen in einem Spaltenkopf.** Der Kopf einer Workbench-Spalte trägt
schon Symbol, Gegenstand, Zustand, die eigenen Kontrollen und Einklappen/Schließen —
bei 440 px Mindestbreite, dreimal nebeneinander. Für die Spalten antwortet das Rail,
unmittelbar daneben und immer sichtbar. In einem Satz: **eine Seite trägt ihre Hilfe
am Kopf, die Workbench trägt sie im Rail.**

Wo eine Fläche schon ein `?` hat (Pipeline-Editor, Laufansicht, Suchsprache), kommt
kein zweites dazu; die Tour wird die erste Zeile des vorhandenen Popovers.

**b) Unten im Rail — „alles, von vorn“.** Ein `?` über dem Zahnrad (`TourMenu.vue`).
Ein Popover mit zwei Gruppen: **Hier** (die Touren zur aktuellen Route und zu den
offenen Spalten, in der Reihenfolge der Spalten, jede mit dem Namen ihrer Spalte
davor) und **Alles** (der ganze Katalog nach Stufen, Admin-Touren nur für Admins).
Unten ein Link zum Zurücksetzen in den Einstellungen. Die Willkommens-Tour ist hier
immer zu haben — sie hat sonst keinen Kopf, an dem sie hängen könnte.

## 6. Technik

- **Paket.** `driver.js` ist nur eine Abhängigkeit von `js/app`. Das Paket des
  Pipeline-Editors führt keine Touren aus.
- **Gestalt des Katalogs.** `Tour = { id, version, scope, tier, admin?, before?,
  awaitAnchor?, keyBase?, steps }`, ein Schritt `{ key, anchor?, whenMissing? }`.
- **Die Fläche vorbereiten.** `Tour.before()` läuft einmal, vor `awaitAnchor` und vor
  jedem Schritt; er darf einen Store anfassen (Spalte öffnen, die Suche auf die
  Suchsprache stellen, die Einstellungen öffnen) und nichts, was hinausgeht oder
  verwirft. Anker werden einmal beim Start aufgelöst, damit „3 von 6“ ehrlich bleibt:
  ein Schritt ohne Anker ist weg, bevor gezählt wird.
- **Flächen des Editor-Pakets.** Die Texte von `pipeline-editor`, `runs-watch` und
  `runs-operate` stehen im Katalog des Editor-Pakets (`pipeline.tour`, `runs.tour.*`,
  benannt über `keyBase`), denn dieser Katalog wird auf oberster Ebene über den der
  Anwendung gelegt, und eine `tours`-Gruppe dort würde die der Anwendung ersetzen.
  Anker und Schrittlisten bleiben im Katalog der Anwendung; der Wächter liest die
  Templates beider Pakete.
- **Plugin-Oberflächen.** Der Kern zeigt nicht in eine Plugin-UI hinein (Abschnitt 7,
  Punkt 4).
- **Aussehen.** Das Stylesheet von driver.js wird einmal mit den Haus-Tokens
  überschrieben; Popover und Schleier bewegen sich über die Rollen aus `motion.css`
  (`motion-anchored`, `motion-veil`), nie über die Animation der Bibliothek, und das
  Hineinskalieren des Popovers ist abgeschaltet (`--motion-shrink-anchored: 1`), weil
  driver.js es mitten in der Animation vermisst.
- **Platzierung.** Die Workbench besteht aus senkrechten Streifen, links und rechts
  stehen Nachbarspalten, unten der Composer; `sideFor()` wählt deshalb nur zwischen
  oben und unten — oben, wann immer dort Platz ist. Der Kasten trägt `tour-placing`
  und bleibt unsichtbar, bis der Anker drei Frames still steht (mindestens 150 ms,
  höchstens 900 ms, `placingNext()`); erst dann wird die Seite noch einmal gewählt
  und der Kasten gezeigt. Verdeckt er seinen Anker trotzdem, rückt ihn `clearBand()`
  in das größere Band und kappt seinen Text. `scroll` wird in der Capture-Phase
  mitgehört.
- **Was die Tour scrollt, hat nicht der Leser gescrollt.** Während einer Tour schreibt
  ein von ihr verursachtes Scrollen die Marke „folgt dem Ende“ der Zeitleiste nicht
  fort; der vorige Zustand kommt zurück.
- **Tastatur und Screenreader.** Pfeiltasten und Esc funktionieren; der Fokus kehrt
  zurück, wo er war; Titel und Text werden über `aria-live="polite"` angesagt.

## 7. Entscheidungen

1. **Das Fragezeichen sitzt am Kopf einer ganzen Seite und unten im Rail** — nicht in
   einem Spaltenkopf (Abschnitt 5).
2. **Admin-Touren springen von selbst an** wie jede andere. Auch ein Admin ist beim
   ersten Mal neu, und die Pipeline-Flächen brauchen am meisten Erklärung.
3. **Kein kontogebundenes Gedächtnis.** localStorage, je Browser. Wer an einem zweiten
   Rechner sitzt, sieht die Willkommens-Tour noch einmal — ein kleinerer Preis als ein
   Endpoint und eine Schemastelle für ein Problem, das niemand gemeldet hat.
4. **Keine Tour in eine Plugin-UI hinein.** Der Dateileser ist eine Plugin-UI unter
   `UI_SCOPE`; der Kern weiß nicht, was darin steht, und ein Kern-Anker im fremden
   Blatt wäre genau die Kopplung, die der Plugin-Contract verhindert. Die Tour
   `document` hört am Rand der Spalte auf. Braucht je eine Plugin-Oberfläche eine
   Anleitung, ist die Antwort eine Beitragsstelle (`plugin.tour()`, erklärt vom
   Plugin, ausgeführt vom Kern) — vorher nicht.
5. **Ein Zeichen, ein Name: `CircleQuestionMark`.** `HelpCircle` und `CircleHelp` sind
   Aliasse, die eine Hauptversion wegnehmen kann. Der Schritt `ask_user` des Agenten
   trägt dasselbe Zeichen; beide stehen nie am selben Ort (Zeitleiste gegen Kopf einer
   Fläche).

## 8. Wächter und eine neue Tour

`tours.test.ts` prüft:

- jeder in einer Tour genannte Anker steht als `data-tour` in genau **einer Datei**
  (eine Fläche in zwei Gestalten darf ihn zweimal in dasselbe Template schreiben);
- kein `data-tour` im Markup, das der Katalog nicht kennt, und kein Anker in der
  Liste, den keine Tour nennt;
- **kein Anker in einer Plugin-UI** (Abschnitt 7, Punkt 4);
- jeder Textschlüssel existiert in `de` und `en-US`, auch im Katalog des
  Editor-Pakets;
- Tour-Ids sind eindeutig, jede Tour hat einen Schritt, eine Stufe und einen Scope,
  den das Menü gruppieren kann;
- jedes `<TourHelpButton :tours="[…]">` nennt existierende Touren, und jede Tour einer
  ganzen Seite nennt ein Fragezeichen im Seitenkopf (Laufansicht und Editor
  ausgenommen: ihr `?` bedeutet schon etwas anderes).

Eine neue Tour: Anker in `anchors.ts` und im Markup erklären, die `Tour` in
`tours.ts` eintragen (Id in `TourId`), die Texte in beide Kataloge schreiben, den
Auslöser wählen (`tours.request(id)` dort, wo die Fläche wirklich benutzt wird, oder
ein Scope `route`) und `npm test` in `js/` laufen lassen.
