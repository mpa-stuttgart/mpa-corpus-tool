# Im Bestand suchen

In der Spalte **Bestand** stehen die Dokumente. Sie listet die Projekte Ihrer
aktuellen Gruppe und die in sie geteilten Projekte, und sie ist zugleich eine
Suche: was Sie tippen, grenzt die Liste beim Tippen ein.

## Die Liste

- Jedes **Projekt** ist eine Zeile; der Pfeil davor klappt das Projekt auf und
  zeigt seine Dateien und Ordner. Ordner bleiben zu, bis man sie öffnet.
- Bei einer Suche stehen die Treffer **unter dem Projekt, zu dem sie gehören**.
  Was eine Zeile sagt, bestimmt der Datensatz — Titel, eine Zeile Merkmale
  (Kunde, Jahr …), ein Symbol.
- **{n} weitere anzeigen** klappt ein Projekt mit vielen Treffern auf; **Name
  passt** kennzeichnet eine Datei, die über ihren Namen statt über ihren Text
  gefunden wurde.
- Über der Liste zählen Zähler Dokumente, Projekte und Treffer.

## Einfache Suche

Stichwörter in das Feld tippen (**Stichwörter, z. B. Werkstoff, Verfahren,
Bauteil …**). Die einfache Suche:

- ignoriert Groß-/Kleinschreibung und Umlaute;
- findet Wortanfänge — `korros` findet *Korrosionsschutz*;
- sucht in Seitentext und Dateinamen zugleich;
- verknüpft mehrere Wörter mit UND.

Um aus einer Suche eine Frage an den Agenten zu machen, gibt es den Knopf **Als
Rechercheauftrag an den Agenten**: der getippte Text geht an den Agenten und
muss nicht noch einmal geschrieben werden.

## Die Suchsprache

Der Knopf neben dem Feld (**Zur Suchsprache wechseln**) macht aus dem Feld die
erweiterte Suche. Eine Abfrage wird als Text geschrieben, aber als Blöcke
gezeigt — ein Feld, ein Wert, UND oder ODER dazwischen. Ein Klick auf einen
Block bearbeitet ihn; beim Tippen schlägt das Feld vor, was der Datensatz kennt.
**Als Text bearbeiten** zeigt die ganze Abfrage als reinen Text, etwa um sie aus
einer E-Mail einzufügen.

Darunter sagt ein Satz, wonach tatsächlich gesucht wird („Werkstoff ist
Aluminium und „Riss“ im Inhalt“). Wurde etwas nicht verstanden, steht ein
Hinweis daneben, oft mit einem Vorschlag, den man mit einem Klick übernimmt.
Abgelehnt wird eine Abfrage nie: was sich nicht als Filter lesen lässt, wird
als Text gesucht.

Zurück (**Zur Standardsuche wechseln**) fragt das Feld vorher, wenn Bedingungen
verloren gingen, denn die einfache Suche kennt keine Felder.

Das **?** neben dem Feld (**Hilfe zur Suchsyntax**) listet die Syntax und die
Filter, die der aktuelle Datensatz anbietet.

### Suchbegriffe und Suchmodi

| Schreibweise | Modus | Findet |
| --- | --- | --- |
| `riss` | enthält | das Wort, ohne Groß-/Kleinschreibung und Umlaute; der Wortanfang genügt |
| `"offene naht"` | Wortfolge | die Wörter in dieser Reihenfolge, direkt hintereinander |
| `=Riss` | exakt | den Wortlaut ohne Umschreibung (Groß-/Kleinschreibung unterscheidet der Index trotzdem nicht) |
| `korros*`, `*schutz` | Muster | `*` für beliebig viele Zeichen, `?` für eines; ein führendes `*` braucht mindestens drei Buchstaben |
| `rechnung~`, `rechnung~1` | ähnlich | nimmt Schreibvarianten, Synonyme (Deutsch/Englisch), Werkstoff-Äquivalente und Tippfehler dazu; `~1` oder `~2` setzt den erlaubten Abstand; Wörter ab vier Buchstaben |
| `/1\.4\d{3}/` | Regex | ein regulärer Ausdruck zwischen Schrägstrichen; findet Stellen, die eine Wortsuche nicht findet (etwa Werkstoffnummern); dauert länger, weil jede Seite gelesen wird |

### Wo gesucht wird

| Schreibweise (deutsch / englisch) | Sucht |
| --- | --- |
| `inhalt:riss` / `content:riss` | nur im Seitentext; Treffer im Dateinamen zählen nicht |
| `titel:zugversuch` / `title:zugversuch` | nur in Dateiname und Titel |

Beide Bereiche lassen sich mit jedem Suchmodus kombinieren:
`titel:"zugversuch"`, `inhalt:/DIN \d+/`. Statt `titel:` verstehen sich auch
`bericht:`, `datei:` und `dateiname:`, statt `inhalt:` auch `text:`,
`volltext:` und `seite:`.

### Filter

Ein Filter ist `feld:wert`. Welche Felder es gibt, legt nicht das Werkzeug
fest: es sind die Merkmale, die Ihr Datensatz über die Dateien erklärt. Eine
typische Installation hat etwa diese Felder (Feldnamen gehen in beiden
Sprachen):

| Deutsch | Englisch | Art |
| --- | --- | --- |
| `jahr` | `year` | Zahl |
| `kunde` | `customer` | Text |
| `prüfdatum` | `test_date` | Datum |
| `werkstoff` | `material` | Auswahl, mehrere Werte |
| `werkstoffgruppe` | `material_group` | Auswahl, mehrere Werte |
| `verfahren` | `process` | Auswahl, mehrere Werte |
| `thema` | `topic` | Auswahl, mehrere Werte |
| `norm` | `standard` | Auswahl, mehrere Werte |

Die Hilfe (**?**) nennt die Felder Ihres Datensatzes unter **Verfügbare
Filter**.

| Schreibweise | Bedeutung |
| --- | --- |
| `jahr:2004` | ein Wert |
| `werkstoff:stahl,aluminium` | mehrere Werte — einer davon genügt |
| `werkstoff:(stahl ODER aluminium)` | dasselbe, ausgeschrieben |
| `-norm:"DIN 50125"` | einen Wert ausschließen |
| `jahr:>2010` | größer als; ebenso `:<`, `:>=` (≥), `:<=` (≤) |
| `jahr:2000..2010` | ein Bereich, Grenzen eingeschlossen |
| `norm:*` | das Feld hat überhaupt einen Wert |
| `-norm:*` | das Feld ist leer |
| `kunde:"Muster GmbH"` | Anführungszeichen für Leerzeichen und Kommas |

Ein Wert eines Auswahlfelds darf in jeder Schreibweise stehen, die ihm die
Suchringe der Gruppe geben: Hält ein Ring `1.4301` und `AISI 304`, dann findet
`werkstoffgruppe:"AISI 304"` auch die Dateien, die unter `1.4301` gespeichert
sind, und umgekehrt. Die Filterknöpfe zählen solche Schreibweisen als einen Wert.

### Verknüpfungen

Durch Leerzeichen getrennte Begriffe und Filter müssen alle zutreffen (UND).
`ODER` / `OR` für Alternativen, `NICHT` / `NOT` oder ein vorangestelltes `-` zum
Ausschließen, Klammern zum Gruppieren:

```text
korrosion (werkstoff:stahl ODER werkstoff:aluminium) jahr:>2010 -thema:beton
```

Verknüpfungen gehen in beiden Sprachen und in jeder Schreibweise; `"oder"` in
Anführungszeichen sucht das Wort. Eine Abfrage darf bis zu 50 Bedingungen und 8
Klammerebenen haben.

## Filterknöpfe

**Filter** blendet über der Liste eine Reihe Knöpfe ein. Jeder steht für ein
Merkmal, das die Analyse den Dateien zugeordnet hat; eine Auswahl grenzt die
Liste ein, und mehrere Filter wirken zusammen und mit der Stichwortsuche. Ein
Zahlenfeld bietet einen Bereich (**von** / **bis**), ein Textfeld Freitext.
**Filter zurücksetzen** löscht alle.

## Sortieren

Das Menü **Sortierung** bietet **Relevanz**, **Dateiname**, **Umfang** und jedes
Feld, das der Datensatz als sortierbar erklärt (etwa ein Jahr oder ein
Prüfdatum).

## Ein Dokument öffnen

Ein Klick auf eine Datei öffnet sie rechts in der Spalte **Datei**, im Leser des
Plugins, das ihren Typ bearbeitet: ein PDF-Leser, eine Bildansicht, eine
Ansicht für Word, PowerPoint oder Excel. Ein Treffer öffnet an seiner eigenen
Stelle.

Der PDF-Leser zoomt am Mauszeiger (die Knöpfe zoomen an der Mitte). Im Kopf der
Dateispalte:

- **Im Dateibaum zeigen** öffnet im Bestand Projekt und Ordner bis zur Datei und
  scrollt hin.
- **Im Projekt öffnen** führt auf die Projektseite mit dieser Datei — für die,
  die das Projekt verwalten.

::: info Alte Scans
Bei Dokumenten ohne Textlayer steht der erkannte Text nur im Index. Über ihn
werden sie gefunden und belegt, im Original lässt sich aber nichts markieren,
solange keine durchsuchbare Kopie gemacht ist.
:::

## Ein Dokument in den Chat bringen

Einen Bericht aus dem Bestand ins Eingabefeld **ziehen**. Er kommt als Referenz
an: die Frage kennt den Bericht dann schon, und der Agent liest ihn zuerst. Im
Eingabefeld lässt sich auch mit `#` ein Dokument wählen (**Zitierte Quellen**
oder **Alle Dokumente**).

Um eine **Stelle** statt eines ganzen Dokuments zu zitieren, den Text im Leser
markieren und die Markierung ins Eingabefeld ziehen. Sie kommt als Auszug mit
Datei und Seite an. Im Feld lässt er sich kürzen; mitgeschickt wird genau, was
dort steht.
