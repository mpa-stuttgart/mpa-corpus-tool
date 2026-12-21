# Was eine Gruppe verbraucht

Gruppen-Admins sehen auf der Gruppenseite im Reiter **Nutzung**, was ihre Gruppe
verbraucht. Globale Admins sehen alle Gruppen nebeneinander unter **Benutzer und
Gruppen → Nutzung**.

Ein Projekt zählt immer für die Gruppe, der es **gehört**. Ein Projekt, das eine
andere Gruppe mit Ihrer teilt, zählt dort und nicht bei Ihnen; ein eigenes
Projekt, das Sie mit anderen teilen, zählt weiter bei Ihnen.

## Der Zeitraum

Oben: **24 Stunden**, **7 Tage**, **30 Tage** oder **Eigener Zeitraum** mit zwei
Daten (beide Tage zählen ganz). Modellnutzung und Pipeline-Zeit sind die des
Zeitraums; der Speicher ist immer der zuletzt gezählte.

## Speicher

- **Originale auf der Plattform**: die Dateien, die die Plattform selbst
  aufbewahrt, hochgeladen oder importiert — ihre Größe und ihre Anzahl.
- **Originale beim Verzeichnis-Agenten**: Dateien, die ein Verzeichnis-Agent auf
  seinem eigenen Rechner hält. Die Plattform holt sie nur zum Analysieren; sie
  belegen hier keinen Platz, gehören aber zu Ihrem Bestand.
- **Abgeleitet**: was die Analyse aus den Dateien gemacht hat, Art für Art —
  Elemente, Elementtexte, Dateitexte, Lesarten, Vektoren, Bildvektoren, Merkmale,
  Feldwerte, Fassungen (etwa die durchsuchbare Kopie eines Scans) und gespeicherte
  Ausschnitte, jeweils mit Zeilen und Größe.
- **Anteil an gemeinsamen Indizes**: die Suchindizes teilen sich alle Gruppen.
  Der gezeigte Anteil ist eine **Schätzung** nach der Zahl Ihrer Zeilen (mit ≈
  markiert).

Der Speicher wird im Hintergrund gezählt, einmal am Tag. Die Zeile darüber sagt,
wann zuletzt; der Pfeil daneben zählt sofort neu. Eine große Installation zu
zählen dauert eine Weile; die Seite füllt sich, wenn es fertig ist.

## Modelle

Token, die die Modelle gelesen (**Eingabe**) und geschrieben (**Ausgabe**) haben,
und wie viele Aufrufe, aufgelistet nach **Wofür** und nach **Modell**. Die Zwecke
sind die Schritte der Pipeline (je Schritt, etwa „Pipeline: vision.describe“),
Anforderungen einer Analyse, die Recherche (Lead-Agent, Subagents, Stand,
Belegprüfung, Korrektur, Fortschrittsbuch, Erzähler, Statuszeile), der
Direktvergleich (alles, was seine Spalten verbraucht haben, nach Verwendung,
etwa „Vergleich: Subagent“), der Belegsatz eines Zitats, die Suche (Embedding der Anfrage und Reranking) und Bilder im Chat.
Alles wird je Aufruf gezählt; was ein Plugin ausgab, zählt für die Gruppe, deren
Seite es war, und nur wo ein eigener Schritt des Kerns für mehrere Gruppen
zugleich arbeitete, werden seine Token nach der Zahl der Elemente zwischen ihnen
aufgeteilt. Eine mit **≈** markierte Zahl enthält Schätzungen: ein Modell, das
der eigene Dienst eines Plugins erreicht (PaddleOCR-VL des Layout-Parsers),
meldet keine Token, deshalb werden sie aus der Bildgröße und der Länge der
Antwort geschätzt; der Tooltip sagt, wie viele.

## Pipeline

- **Laufzeit**: wie lange die Pipeline in echter Zeit für Ihre Gruppe lief.
  Arbeit, die nebeneinander läuft, zählt einmal.
- **Slice-Zeit**: die Zeit aller Arbeit zusammen. Arbeitet die Pipeline an
  mehreren Dingen gleichzeitig, ist sie größer als die Laufzeit.
- **Elemente**: an wie vielen Elementen die Pipeline gearbeitet hat.
- **CPU**: Prozessorzeit. Die eigenen Schritte der Pipeline werden ganz
  gemessen, der Schritt eines Plugins nur, wo das Plugin sie meldet. Die Zeile
  darunter sagt, für wie viele Elemente sie gemessen wurde.

Darunter die Laufzeit je Pipeline und je Tag und eine Tabelle je Schritt:
Elemente, Slices, Slice-Zeit, Zeit je Element und CPU-Zeit.

Keiner Gruppe angerechnet: die Arbeit, die die Pipeline in Gang hält (Planen,
Ermitteln, was offen ist), die eigene Pflege der Datenbank und die
Grafikprozessoren. Für GPU-Zeit gibt es keine Zahl.
