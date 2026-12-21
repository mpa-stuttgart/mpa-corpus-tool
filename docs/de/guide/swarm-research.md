# Recherche mit Subagents

Manche Fragen haben mehrere voneinander unabhängige Teile: „Vergleiche die
Ermüdungsergebnisse der drei Probenserien“, „Was sagen die Berichte über
Korrosion in Rohrleitungen, in Behältern und in Armaturen?“. Für solche Fragen
kann der Recherche-Agent die Frage in **Richtungen** aufteilen und je Richtung
einen **Worker** (einen Subagent) losschicken. Die Worker suchen parallel,
können einander mitteilen, was sie gefunden haben, und ihre Ergebnisse werden
zu einer Antwort mit Belegen zusammengeführt. Das heißt **Schwarm**.

## 1. Subagents einschalten

Neben dem Modell im Eingabefeld steht der Schalter **Mit Subagents
recherchieren**. Solange er an ist, darf der Recherche-Agent bei jeder Frage,
die Sie stellen, Subagents einsetzen, bei der ersten wie bei jeder Folgefrage.
Er bleibt für das Gespräch an, bis Sie ihn ausschalten.

Der Recherche-Agent entscheidet selbst, ob sich eine Aufteilung lohnt, in wie
viele Richtungen, und ob er eine weitere Welle von Workern schickt, wenn noch
etwas fehlt. Eine Frage, die eine einzelne Suche beantwortet, beantwortet er
ohne Worker. Sie planen, genehmigen oder lenken die Worker nicht. Der Schalter
sagt nur, dass der Agent sie einsetzen darf: Worker kosten Rechenzeit auf
geteilten Diensten, lassen Sie ihn bei einfachen Fragen also aus.

Ist der Schalter aus, startet der Recherche-Agent nie Worker.

## 2. Dem Schwarm zusehen

Schickt der Agent Worker los, öffnet sich neben dem Chat die Spalte
**Schwarm**. Im Chat ist der Schwarm eine Zeile (**An Subagents delegiert**),
die sich zu derselben Liste von Workern aufklappt; ein Klick auf einen Worker
öffnet ihn in der Spalte.

Die Spalte hat:

- **Einen Kopf**: die Frage, die Zahl der Worker und Quellen, den Zustand
  (läuft, führt zusammen, zusammengeführt) und eine leise Zeile **Lage**, die
  ein kleines Erzählermodell schreibt.
- **Eine Zeile je Worker**: ein Zustandssymbol, seine Aufgabe und sein Zustand
  als Wort (sucht, fertig, gestoppt …).
- **Drei Reiter**: **Arbeit**, **Quellen**, **Tafel**.

### Arbeit

**Arbeit** zeigt den gewählten Worker genau wie einen Zug des Chats: seine
Überlegung und Zwischenberichte, je Werkzeugaufruf eine Zeile mit ihren
Treffern und am Ende seine Antwort mit Belegen. Jeder Aufruf sagt auch, was er
brachte: „2 neu“, „nichts Neues“ oder in Bernstein „wie Schritt 12“, wenn er
einen früheren Aufruf wiederholte.

Worker suchen nicht ewig:

- Ein Worker, der vier Schritte in Folge nichts Neues gefunden hat, schreibt
  seine Antwort aus dem, was er hat.
- Alle zwölf Schritte macht ein Worker eine Bestandsaufnahme. Seine Arbeit
  zeigt in drei Zeilen, wo er steht (**Bisher**, **Offen**, **Weiter**), und er
  sucht von dort aus weiter.
- An seiner Schrittgrenze schreibt ein Worker seine Antwort.

Ist ein Worker fertig, steht seine ganze Antwort in seiner Arbeit.

### Quellen

**Quellen** listet jeden Fund des Schwarms, nach Bericht, nummeriert wie in
der zusammengeführten Antwort. Ein Klick öffnet die Stelle in der Spalte
Datei, während der Schwarm weiterläuft.

### Tafel

Ab zwei Workern hat der Schwarm eine **Tafel**: die Nachrichtenliste der
Worker. Ein Worker schreibt darauf, wenn er etwas findet, das die anderen
wissen sollten; jeder Worker liest vor seinem nächsten Schritt, was für ihn neu
ist.

Jede Notiz sagt, was sie ist:

| Art | Grundlage |
| --- | --- |
| **Befund**, **Widerspruch**, **Offene Frage** | **steht so auf der Seite** oder **Schlussfolgerung** |

Jede Notiz zeigt ihren Absender, ihren Empfänger (**an alle** oder **an Worker
{n}**), die zitierten Funde als Chips und wer sie gelesen hat. Widersprüche
und offene Fragen gehen mit den Ergebnissen der Worker an den Recherche-Agenten,
damit die zusammengeführte Antwort auf sie eingehen kann.

## 3. Zusammenführen

Sind alle Worker fertig, führt der Recherche-Agent die Ergebnisse zu einer
Antwort zusammen. Stellen, die mehrere Worker unabhängig voneinander fanden,
werden ihm zuerst genannt. Belege werden für den ganzen Schwarm einmal
nummeriert: Die Nummer in der Antwort, in der Trefferzeile eines Workers und im
Reiter Quellen ist dieselbe. Die zusammengeführte Antwort wird geprüft wie jede
andere ([Belegprüfung](./research-agent#belegprufung)).

**Jetzt antworten** und das Quadrat im Eingabefeld wirken wie bei jeder
Recherche: Sie beenden jeden Worker nach seinem laufenden Schritt, und der
Agent antwortet aus dem, was die Worker bis dahin fanden. Ein Zwischenruf im
Eingabefeld erreicht den Recherche-Agenten, der daraufhin neue Worker schicken
kann.

Ein fertiger Schwarm wird mit dem Chat gespeichert und öffnet sich so, wie er
lief: die Worker, ihre Schritte, die Tafel und die Quellen.

## Gute Fragen für einen Schwarm

- Fragen mit Teilen, die sich für sich recherchieren lassen: mehrere Berichte,
  mehrere Verfahren, Werkstoffe oder Zeiträume im Vergleich.
- Sagen Sie, was zusammengehört und was nicht. „Vergleiche Serie A und B“
  lässt sich besser aufteilen als „erzähl mir von den Serien“.
