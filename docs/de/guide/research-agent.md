# Der Recherche-Agent

Der Recherche-Agent beantwortet Fragen über den Bestand Ihrer aktuellen Gruppe.
Er sucht, liest Seiten, macht sich Notizen und schreibt eine Antwort, in der
jede Aussage belegt ist. Jeden Schritt können Sie mitverfolgen, ihn während der
Arbeit lenken und jeden Beleg prüfen.

## Eine Frage stellen

Die Frage in ganzen Sätzen in das Feld tippen (**Frage an die Prüfberichte …**)
und **Enter** drücken. **Umschalt+Enter** macht eine neue Zeile. Einen
Senden-Knopf gibt es nicht.

| Im Feld | Bewirkt |
| --- | --- |
| `#` | wählt ein Dokument als Referenz (**Zitierte Quellen** oder **Alle Dokumente**) |
| einen Bericht aus dem Bestand hineinziehen | nimmt ihn als Referenz (siehe [Im Bestand suchen](./search#ein-dokument-in-den-chat-bringen)) |
| markierten Text aus einem Leser oder einer Antwort hineinziehen | zitiert ihn als Auszug mit Datei und Seite |
| Büroklammer, Strg+V oder eine Datei hineinziehen | hängt eine Datei an diesen Chat (siehe [unten](#dateien-anhangen)) |
| Mikrofon | diktiert die Frage; transkribiert wird im Haus |

Das **Modell**-Menü neben dem Feld wählt das Sprachmodell für diese Recherche
(**Modell für diese Recherche**). Alle Modelle laufen im Haus. Die Vorgabe steht
unter **Einstellungen → Standardmodell**.

## Wie eine Antwort entsteht

Der Agent arbeitet in Runden. In jeder Runde entscheidet er, was als Nächstes
zu tun ist, und ruft ein Werkzeug auf. Jeder Aufruf steht als Zeile über der
Antwort:

| Zeile | Was der Agent tat |
| --- | --- |
| **Schnelltreffer (Stichwortsuche)** | ein erster Blick in den Stichwortindex, während die Recherche weiterläuft |
| **Suche** | den Bestand nach Stichwörtern, nach Bedeutung und nach Bildähnlichkeit durchsucht |
| **In der Datei suchen** | in einem Dokument gesucht |
| **Dateien filtern** | den Bestand nach Merkmalen eingegrenzt (Jahr, Werkstoff …) |
| **Abbildungen finden** | nach Diagrammen, Fotos und Tabellen gesucht |
| **Seite lesen** | eine Seite ganz gelesen |
| **Dokumentinfo** | nachgeschlagen, was über ein Dokument bekannt ist |
| **Notiz speichern** / **Notizen lesen** | ein Zwischenergebnis festgehalten oder wieder abgerufen |
| **Rückfrage** | Sie etwas gefragt (Antwort im Feld) |

Eine Zeile klappt auf und zeigt, was der Schritt gefunden hat: seine Treffer mit
der Stelle in der Datei. **Suchwege und Auswahl** zeigt, welche Suchwege
beigetragen haben (Stichwörter, Bedeutung, Bildähnlichkeit) und wie die
Auswahl für die Antwort zustande kam.

### Mitlesen

- **Überlegung** — was das Modell zwischen den Schritten denkt. Jede
  Überlegungs-Zeile beginnt eingeklappt und klappt für sich auf; solange das
  Modell überlegt, zeigt ein kleiner Kasten den neuesten Stand.
- **Recherchiert …** — eine Statuszeile sagt, woran der Agent gerade ist
  (**Gerade**) und was als Nächstes kommt (**Als Nächstes**).
- **Wie nah die Antwort ist** — oben in der Status-Karte steht ein dreiteiliger
  Balken mit **Das dauert noch**, **Mittendrin** oder **Gleich fertig**, und
  warum (Runde 3, das Modell wird geladen, die Antwort wird geschrieben …). Das
  ist eine Stufe, keine Uhr: die Oberfläche zeigt nie Dauern.
- **Fortschrittsbuch** — nach jeder Runde sagt das Fortschrittsbuch, ob die
  Recherche vorankommt. Eine Runde, die keine neue Quelle fand, gilt ohne
  Modellaufruf als Stillstand; eine Runde mit neuen Quellen beurteilt ein
  Modell. Steht die Recherche zwei Runden lang still, wird der Agent zum
  Neuplanen angehalten; nach vier muss er antworten.
- **Verlauf verdichtet** — in einer langen Recherche werden die älteren Runden
  zu einem Stand verdichtet, damit das Kontextfenster des Modells nicht
  überläuft. Die Zeile zeigt den Stand, den das Modell an ihrer Stelle sieht.

Die Antwort erscheint erst, wenn sie eine ist — nicht Wort für Wort ab dem
ersten Token — und baut sich dann in ruhigem Lesetempo auf. **Zum Ende** bringt
Sie zurück ans Ende, wenn Sie weggescrollt haben.

## Belege und Quellen

Belege stehen als Ziffern in der Antwort. Die linke Spalte wechselt zu
**Quellen dieser Antwort**: ein Eintrag je Dokument, darunter die daraus
zitierten Fundstellen (eingeklappt hinter einem Zähler). Zur Frage mitgegebene
Dokumente tragen **mitgegeben**. Jedes zitierte Dokument nennt sein Projekt.

- Eine **Ziffer im Text** öffnet die zitierte Stelle in der Spalte **Datei** —
  die Seite oder Abbildung, nicht den Anfang des Dokuments — und markiert den
  **Satz**, auf dem die Aussage steht. Wo sich kein Satz findet, werden
  stattdessen die Suchwörter markiert.
- Eine **Zeile in den Quellen** öffnet ebenso.
- **Bestand** (der andere Reiter) holt die ganze Liste zurück.

Wurde eine zitierte Datei nach der Antwort neu eingelesen, trägt ihre Quelle
**Datei seither geändert**: was an der zitierten Stelle steht, muss nicht mehr
das Zitierte sein.

## Belegprüfung

Nach jeder Antwort prüft ein zweites Modell, das sie nicht geschrieben hat,
jeden zitierenden Satz gegen den Text der zitierten Seite. Die Zeile **Belege
geprüft** zählt die Urteile, und die Belegziffern tragen eine Marke:

| Urteil | Bedeutung |
| --- | --- |
| **gestützt** | die Seite sagt, was der Satz behauptet |
| **teilweise gestützt** | die Seite trägt einen Teil davon |
| **nicht gestützt** | die Seite sagt es nicht |
| **ungeprüft** | ließ sich nicht prüfen — etwa eine Abbildung statt Text, kein Text im Bestand, oder das Zeitbudget war erschöpft; zählt nie als gestützt |

Aufgeklappt zeigt die Zeile jeden geprüften Satz mit seinem Urteil und dem, was
**Die Seite sagt**.

Bevor das Modell gefragt wird, wird jede Zahl eines Satzes mit ihrer Einheit im
Text der zitierten Seite gesucht. Eine Zahl, die dort nicht steht, macht den
Satz sofort **nicht gestützt**, mit dem Grund **Wert nicht in der zitierten
Stelle**. Ein Dezimalkomma gilt wie ein Punkt, ein Bereich darf mit Strich,
„bis“ oder „to“ geschrieben sein; eine Seiten- oder Tabellennummer („S. 4“,
„Tabelle 3“), die Nummer des Berichts selbst und eine Bezeichnung, die die
Seite genau so trägt (1.4301, EN ISO 6892-1), werden nicht als Wert gesucht.
Steht jede Zahl auf der Seite, entscheidet weiter das Modell: gefundene Zahlen
machen einen Satz nie gestützt.

Ein **nicht gestützter** Satz wird dort korrigiert, wo er steht: die Antwort
bleibt stehen, während ein kurzer Aufruf diesen Satz gegen die Seite neu
schreibt (**korrigiert einen Satz …**). Die Zeile **Antwort korrigiert** zeigt,
was geändert wurde; ein Satz, der sich gar nicht belegen lässt, wird
**gestrichen**. Nur die korrigierten Sätze werden noch einmal geprüft.

## Formeln

Antworten setzen mathematische Schreibweise (`$…$`, `$$…$$`, `\(…\)`, `\[…\]`)
als Formeln. Kopieren, Zitieren oder Ziehen einer Stelle trägt den TeX-Quelltext
mit, nicht die gesetzten Zeichen.

## Eine laufende Recherche lenken

Während der Agent arbeitet, wird das Feld zum **Zwischenruf: Kurs korrigieren,
während recherchiert wird …**. Korrektur oder Hinweis eintippen und Enter
drücken; der Agent liest ihn vor seinem nächsten Schritt (er steht dann als
Zeile **Zwischenruf** da).

| Knopf | Wirkung |
| --- | --- |
| **Jetzt antworten** | der Agent hört auf zu suchen und schreibt die Antwort aus dem, was er hat (eine Korrekturrunde folgt dann nicht) |
| **Abbrechen** | beendet die Recherche sofort |

## Nach der Antwort

Unter einer Antwort: **Kopieren**, **Erneut versuchen**, **Neuer Chat ab hier**.
Die eigene Frage lässt sich bearbeiten (**Bearbeiten**) und erneut senden;
**Vorherige Version** / **Nächste Version** wechseln zwischen den Antworten.
Eine Folgefrage setzt dasselbe Gespräch fort.

Die Anzeige **Kontextfenster des lokalen Modells zu {pct} % gefüllt** zeigt, wie
viel vom Fenster des Modells das Gespräch belegt, aufgeteilt in Anweisungen,
Werkzeugbeschreibungen, Dialog und Werkzeugergebnisse.

## Dateien anhängen

Die Büroklammer (oder Strg+V, oder eine Datei aufs Feld ziehen) lädt eine PDF-,
Word-, PowerPoint-, Excel-, Text- oder Markdown-Datei oder ein Bild hoch — jede
Art von Datei, die die Installation analysieren kann. Die Datei:

- gehört **diesem Chat** und Ihnen: sie wird privat gespeichert, in keinem
  Projekt, und niemand sonst kann sie öffnen;
- wird in der Frage mit `#` referenziert;
- wird nur so weit analysiert, wie der Agent es braucht — bis dahin erfährt der
  Agent, dass sie noch nicht analysiert ist, und kann die nötige Analyse
  anfordern.

Eine Textdatei einer Art, die nichts analysiert (eine `.log`-, `.json`- oder
`.csv`-Datei, oder eine `.txt`, wo die Installation kein Klartext-Plugin hat),
wird nicht gespeichert; ihr Text wird als Zitat eingefügt.

## Verlauf

Angemeldet bleibt jede Recherche erhalten. **Verlauf** in der Leiste listet die
Chats der aktuellen Gruppe; durchsuchbar nach Frage oder Antwort, per Klick
wieder geöffnet oder gelöscht. Ein wiedergeöffneter Chat zeigt seine Schritte,
Treffer, seinen Schwarm und seine Belegprüfung wie damals und lässt sich
fortsetzen.

## Tipps

- Fragen Sie nach dem, was Sie brauchen, nicht nach Stichwörtern: „Nach welcher
  Norm liefen 2012 die Zugversuche an Aluminiumlegierungen?“ trägt
  weiter als „Zug Aluminium 2012“.
- Den gemeinten Bericht mit `#` oder durch Hineinziehen mitgeben.
- Läuft die Recherche in die falsche Richtung, lieber einen Zwischenruf
  schicken als neu anfangen.
- Für breite Fragen mit mehreren unabhängigen Teilen schalten Sie die
  [Recherche mit Subagents](./swarm-research) ein.
