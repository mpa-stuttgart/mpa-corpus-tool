# Verwaltung

Es gibt zwei Arten von Admins:

- **Gruppen-Admins** verwalten eine Gruppe: ihre Mitglieder, ihre Projekte, wie
  ihr Bestand analysiert wird und was ihr Recherche-Agent gesagt bekommt.
- **Globale Admins** verwalten die Installation: Konten, Gruppen, was die
  Installation für jede Gruppe vorgibt, die Standard-Pipeline, Modell-Tags,
  die Analyse-Stufen und Fragenkataloge und Verfahren des Vergleichswerkzeugs. Sie verwalten jede Gruppe, *lesen* aber nur in den
  Gruppen, zu denen sie gehören.

Die Leiste zeigt jedem die Einträge, die er braucht:

| Eintrag in der Leiste | Wer | Öffnet |
| --- | --- | --- |
| **Projekte** | Gruppen-Admins der aktuellen Gruppe | die Gruppenseite mit dem Namen der Gruppe als Titel: Reiter **Projekte**, **Mitglieder**, **Recherche**, **Einstellungen**, **Nutzung** |
| **Analyse-Pipeline** | Gruppen-Admins der aktuellen Gruppe | den Pipeline-Editor und seine Läufe, für die Pipeline der Gruppe |
| **Benutzer und Gruppen** | globale Admins | Reiter **Benutzer**, **Gruppen**, **Rückmeldungen**, **Installation** und **Nutzung** |
| **Standard-Pipeline** | globale Admins | den Editor der Standard-Pipeline der Installation |
| **Vergleichswerkzeug** | Gruppen-Admins der aktuellen Gruppe, ihre Mitglieder, sobald freigegeben, globale Admins | den Direktvergleich; für globale Admins auch Fragenkataloge und Verfahren |

## Für Gruppen-Admins

### Mitglieder

Auf der Gruppenseite, Reiter **Mitglieder**: ein Konto oder eine
Verzeichnisgruppe **Hinzufügen** und ihr eine **Rolle** geben — **Mitglied**
oder **Gruppen-Admin**. Mitglieder lesen die Projekte der Gruppe und
recherchieren darin; Gruppen-Admins ändern sie auch und verwalten die
Mitglieder. Eine Verzeichnisgruppe macht jede Person darin zum Mitglied mit
dieser Rolle (**Angemeldet: …** nennt, wer daraus sich schon angemeldet hat).
**… aus der Gruppe nehmen** entfernt jemanden.

Projekte, Teilen und Analyse-Umfang beschreibt
[Projekte und Gruppen](./projects).

### Einstellungen

Auf der Gruppenseite, Reiter **Einstellungen**:

- **Gruppe**: **Name** und **Beschreibung** der Gruppe. **Speichern** übernimmt
  sie; der neue Name steht sofort im Seitentitel und im Gruppenwechsler. Die
  Beschreibung sagt, wofür die Gruppe da ist; die Recherche liest sie nicht.
  Gruppen anlegen und löschen bleibt bei den globalen Admins.
- **Mitglieder dürfen vergleichen**: öffnet das Vergleichswerkzeug für die
  Mitglieder der Gruppe (siehe [Datensätze vergleichen](#datensatze-vergleichen)).
- **Bestand**: ein, zwei Sätze, auf Deutsch und auf Englisch, was die Projekte
  der Gruppe enthalten und wer die Antworten liest. Jeder Prompt der Recherche
  und jeder Pipeline-Prompt der Gruppe trägt diese Beschreibung dort, wo sein
  Platzhalter steht. Vor dem Speichern sagt das Feld, wie viele Schritte der
  Pipelines neu rechnen, denn die Pipeline-Prompts enthalten sie.

### Nutzung

Auf der Gruppenseite, Reiter **Nutzung**: wie viel Platz der Bestand der Gruppe
einnimmt, welche Token ihre Modelle wofür ausgegeben haben und wie lange die
Pipeline für sie lief. Siehe [Was eine Gruppe verbraucht](./usage).

### Die Pipeline der Gruppe

Wie der Bestand einer Gruppe analysiert wird, entscheidet eine **Pipeline**;
**Analyse-Pipeline** in der Leiste öffnet sie. Es gibt zwei Fälle:

- **Diese Gruppe rechnet mit der Standard-Pipeline** — der übliche Anfang. Ihre
  Projekte werden mit der Standard-Pipeline der Installation analysiert,
  Recherchen lesen deren Datensatz, und jede Änderung an ihr erreicht auch diese
  Gruppe. Der Editor sagt das, statt eine Fläche zu zeigen.
- **Eigene Pipeline anlegen** — der Knopf dort legt eine Kopie der
  Standard-Pipeline an, startet und übernimmt sie. Was beide gemeinsam haben,
  wird nicht neu gerechnet. Danach folgt die Pipeline der Gruppe der
  Standard-Pipeline nicht mehr, und Sie ändern sie im Editor.

**Zur Standard-Pipeline zurück** (der Pfeil neben dem Namen der Pipeline im
Editor) löscht die eigenen Pipelines der Gruppe und ihre Läufe; die Projekte
rechnet danach die Standard-Pipeline.

Eine Pipeline der Gruppe rechnet nur die Projekte dieser Gruppe und die in sie
geteilten.

### Den Datensatz wählen

Der **Datensatz** ist der Lauf, den die Recherchen dieser Gruppe lesen —
Treffer, Textstellen und Vektoren kommen alle daraus. Mit einer eigenen
Pipeline wählen Sie ihn mit dem Stern **Als Datensatz**, im Editor oder im
Reiter **Läufe**. Auch ein noch laufender Lauf lässt sich übernehmen: was fertig ist,
ist schon benutzbar. Eine Gruppe, die die Standard-Pipeline erbt, liest deren
Datensatz; gewählt wird er bei der Standard-Pipeline.

### Prompts der Recherche

Reiter **Recherche** — **Was der Recherche-Agent gesagt bekommt**. Jede Gruppe
recherchiert in ihrem eigenen Bestand, und die mitgelieferten Prompts nennen
keine Abteilung und kein Fachgebiet.

Die Beschreibung des **Bestands**, die jeder Prompt trägt, steht im Reiter
**Einstellungen** (oben).

1. Die **Sprache der Prompts** wählen (Deutsch oder Englisch), um die Fassung
   dieser Sprache zu bearbeiten.
2. Für mehr Einfluss einen Prompt über **Prompt anpassen …** wählen und selbst
   schreiben (**Eigene Fassung**) oder mit **Auf Vorgabe zurücksetzen**
   zurückkehren. Der Reiter listet nur die Prompts, die die Gruppe geändert hat;
   solange es keine gibt, sagt er das. Die Prompts:

| Prompt | Wofür |
| --- | --- |
| **Recherche-Agent** | die stehende Anweisung jeder Recherche: wie gesucht, gelesen, belegt und geantwortet wird |
| **Subagent im Schwarm** | was ein Worker für seine Teilaufgabe gesagt bekommt |
| **Stand der Recherche** | den Verlauf einer Recherche zu einem Stand verdichten |
| **Belegprüfung** | jeden zitierenden Satz gegen seine Seite prüfen |
| **Satzkorrektur** | einen nicht gestützten Satz gegen seine Seite korrigieren |
| **Fortschrittsbuch** | nach jeder Runde urteilen, ob die Recherche vorankommt |
| **Statuszeile** | sagen, woran der Agent gerade ist |
| **Erzähler je Worker** / **Erzähler des Schwarms** | die Lagezeilen in der Schwarm-Spalte |
| **Bild im Chat** | ein in den Chat gelegtes Bild beschreiben |

Gefüllt werden nur die genannten **Platzhalter** (die Beschreibung des
Bestands, die Höchstzahl der Werkzeug-Runden); jede andere Klammer gehört zum Text. Änderungen
gelten für jede neue Recherche in der Gruppe. Hat Ihre Installation das Diktat
eingerichtet, hängt das Mikrofon in der Ecke jedes Felds gesprochene Worte an
seinen Text an.

Unter den Prompts sagen die **Suchringe** der Gruppe, welche Begriffe ihre Suche
als gleich behandelt (Fachwort und Kürzel, ein Werkstoff unter seinen Namen).
Eine Gruppe ohne eigene Ringe sucht mit denen der Installation.
Ein Ring, der einen Wert einer festen Liste enthält, etwa eine Werkstoffgruppe,
macht seine anderen Begriffe außerdem zu Schreibweisen dieses Werts: Ein Filter
auf einen von ihnen findet die Dateien, die unter dem Wert gespeichert sind, und
die Filterknöpfe zählen sie zusammen. Ein Ring mit zwei Werten derselben Liste
kann das nicht und bekommt nach dem Speichern einen Warnhinweis; gespeichert
wird er trotzdem, und die Suche erweitert er weiterhin.

### Datensätze vergleichen

Das **Vergleichswerkzeug** in der Leiste stellt zwei oder mehr Datensätze der
Gruppe nebeneinander: eine Frage, eine Spalte je Datensatz (wie eine Spalte
arbeitet, steht unter [Das Vergleichswerkzeug](#das-vergleichswerkzeug)).
Gruppen-Admins haben es immer. Für die Mitglieder der Gruppe schaltet es
**Mitglieder dürfen vergleichen** im Reiter **Einstellungen** frei;
ausgeschaltet nimmt es ihnen das Werkzeug wieder. Wer vergleichen darf, findet
außerdem im Eingabefeld des Chats neben dem Modell eine Auswahl **Datensatz**,
aus welchem Datensatz eine Recherche liest. Fragenkataloge und Verfahren
bleiben bei den globalen Admins.

## Für globale Admins

### Benutzer

**Benutzer und Gruppen → Benutzer** listet jedes Konto, filterbar nach Art
(**Personen**, **Verzeichnisgruppen**).

- **Konto anlegen** mit Namen und **Erstes Passwort**. Ein neues Konto gehört
  noch keiner Gruppe an — nehmen Sie es in eine auf.
- Der Schalter **Admin** gibt oder nimmt globale Adminrechte.
- **Konto löschen** entfernt ein Konto (nicht das eigene).

Verzeichniskonten erscheinen hier nach ihrer ersten Anmeldung (**Aus dem
Verzeichnis**), Verzeichnisgruppen, sobald sich jemand daraus angemeldet hat.
Vorher kennt das Werkzeug niemanden aus dem Verzeichnis.

Ein Klick auf ein Konto öffnet es in einer Spalte rechts neben der Liste:

- **Gruppen**: die Gruppen, in denen es ist, mit seiner Rolle. Eine Person kann
  auch über eine Verzeichnisgruppe Mitglied sein; die Spalte sagt, über welche.
  Ein Klick auf eine Gruppe öffnet sie im Reiter **Gruppen**.
- Bei einer Verzeichnisgruppe **Zuletzt darin bekannt**: die Personen, die ihre
  letzte Anmeldung darin zeigte, jede mit dem Datum dieser Anmeldung.
- Bei einer Verzeichnisperson die Verzeichnisgruppen ihrer letzten Anmeldung,
  mit deren Datum.

Das Werkzeug liest das Verzeichnis nur als die Person, die sich anmeldet; die
Verzeichnisseite ist also ein Stand der Anmeldungen, keine Live-Abfrage: Wer
eine Verzeichnisgruppe verlassen hat, steht bis zur nächsten eigenen Anmeldung
noch darunter. Ein Name in der Spalte öffnet dieses Konto.

### Gruppen

**Benutzer und Gruppen → Gruppen**: **Neue Gruppe** mit Name und Beschreibung;
eine Gruppe wählen, um sie umzubenennen, zu besetzen und ihre Projekte zu sehen.
**Gruppe löschen** fragt, wohin ihre Projekte wandern sollen (**Projekte wandern
in**); Mitgliedschaften und Freigaben an die Gruppe entfallen. Eine
Standardgruppe gibt es nicht: jedes Projekt nennt seine Gruppe.

### Rückmeldungen

**Benutzer und Gruppen → Rückmeldungen** listet, was über den Knopf
**Rückmeldung** in der Leiste geschickt wurde, die offenen zuerst. Jede nennt,
wer sie schrieb, wann und wo: die Seite (ein Klick führt dorthin), Dokument und
Stelle im Viewer, das Gespräch, Fenstergröße und Browser. **Als erledigt
markieren** schließt eine Rückmeldung (**Wieder öffnen** öffnet sie erneut);
**Löschen** entfernt sie endgültig.

### Installation

**Benutzer und Gruppen → Installation** hält, was für jede Gruppe gilt, die
selbst nichts festlegt: den **Bestand der Installation**, den die Prompts der
Standard-Pipeline tragen, und die **Suchringe der Installation**. Das Speichern
des Bestands sagt vorher, welche Pipeline-Schritte neu rechnen.

**Angebotene Modelle** legt fest, welche Modelle die Auswahlfelder zeigen, in
drei Listen: Sprachmodelle (das Eingabefeld, die Einstellungen und jeder
Schritt, der Text schreibt), Vision-Modelle (jeder Schritt, der ein Bild oder
eine Seite ansieht) und Embedding-Modelle. Ohne Auswahl bietet eine Liste jedes
Modell an, das sie füllen kann. Das erste abgewählte Kästchen macht sie zur
Auswahl: Ab dann wird ein Modell, das neu in den Modellspeicher kommt, erst
angeboten, wenn man es anhakt, und **Alle passenden Modelle anbieten** gibt die
Auswahl wieder auf. Ein ausgeblendetes Modell wird nur nicht angeboten; ein
Schritt, der es schon nennt, läuft weiter, und der Pipeline-Editor markiert es
nicht als fehlend.

### Nutzung

**Benutzer und Gruppen → Nutzung** zeigt alle Gruppen nebeneinander, die
Chat-Uploads in einer eigenen Zeile und darunter, was keiner Gruppe gehört: die
Datenbank, die Indizes und den Blob-Speicher. Siehe [Was eine Gruppe
verbraucht](./usage).

### Anmeldewege

Welche Wege hinein es gibt, entscheidet die Bereitstellung, nicht die
Oberfläche:

| Weg | Hinweise |
| --- | --- |
| Lokales Konto | hier angelegte Konten; abschaltbar, dann enden auch offene lokale Sitzungen |
| Verzeichniskonto | Active Directory oder LDAP über eine verschlüsselte Verbindung; das Werkzeug meldet sich *als die Person* an und hat kein eigenes Konto im Verzeichnis |

Selbstregistrierung ist aus; nur das erste Konto einer leeren Installation legt
die Person selbst an. Die Bereitstellung kann Logins nennen, die bei der
Anmeldung globale Admins werden; eine Verzeichnisgruppe ist nie globaler Admin.
Die Konfiguration steht unter [Zugriff und Anmeldung](../develop/access-and-auth).

### Neue Konten ohne Gruppe

Meldet sich jemand zum ersten Mal mit einem Verzeichniskonto an (oder
registriert sich, wo das eingeschaltet ist) und landet in keiner Gruppe,
sammelt das Werkzeug diese Konten und schickt eine Sammel-E-Mail an eine
Adresse, die die Bereitstellung festlegt, mit einem Link zur Benutzerverwaltung.
Von einem Admin angelegte Konten und globale Admins werden nicht gemeldet.

### Modell-Tags

Im Pipeline-Editor gibt **Modell-Tags** Modellen einen Namen, den man an einer
Stelle umstellt. Ein Schritt, der einen Tag (geschrieben `@name`, etwa
`@default-vlm`) statt eines Modells nennt, rechnet mit dem Modell, auf das der
Tag zeigt. Einen Tag umzustellen ändert jeden solchen Schritt auf einmal und
rechnet nichts neu: was schon gerechnet ist, bleibt, was ab jetzt gerechnet
wird, nimmt das neue Modell. Für Einbettungsmodelle gibt es keine Tags — ein
Vektorraum ohne Neuberechnung umgestellt würde zwei mischen. Tags gelten für
alle Gruppen und werden vom globalen Admin gepflegt.

### Analyse-Stufen

**Stufen bearbeiten …** — überall angeboten, wo ein Umfang gewählt wird —
bearbeitet die Stufen, aus denen Projekte, Ordner und Dateien wählen (siehe
[Analyse-Umfang](./projects#analyse-umfang)). Jede Stufe ist ein Aspect, den
Schritte der Pipeline erschließen; Sie geben ihr Namen und Beschreibung in
beiden Sprachen und ziehen die Stufen in die Reihenfolge, in der sie angeboten
werden. **Alles** steht immer dabei und ist keine Stufe. **Standard
wiederherstellen** kehrt zu den mitgelieferten Stufen zurück. Eine Stufe
umbenennen ändert keine Datei.

### Der Pipeline-Editor

**Standard-Pipeline** (und für Gruppen-Admins **Analyse-Pipeline**) öffnet den
Editor: eine Leinwand, auf der die Analyse als Karten (Schritte) und Linien (was
zwischen ihnen fließt) gezeichnet ist, mit den Reitern **Editor** und **Läufe**.

- Der Editor speichert den Entwurf von selbst; gerechnet wird erst, wenn Sie
  sich entscheiden: **Speichern** übernimmt den Entwurf in den Lauf der Pipeline
  (den Datensatz, sonst den neuesten) und rechnet nur nach, was sich geändert
  hat; **Neuer Lauf** startet ihn daneben, und der alte Lauf behält seinen
  Stand.
- Vor einem Start schätzt der Editor je Schritt, was es kosten wird.
- Ein Problem steht an der Karte, die es betrifft; ein Modell, das kein Dienst
  anbietet, ist rot markiert.
- Den Prompt eines Schritts kann man diktieren wie eine Frage: das Mikrofon in
  der Ecke des Felds hängt die gesprochenen Worte ans Ende.
- Der Stern (**Als Datensatz**) macht einen Lauf zum Datensatz, den Suche und
  Recherche lesen.
- **Läufe** zeigt den laufenden Stand: was jeder Schritt noch schuldet, was
  scheiterte und warum (eine gescheiterte Datei öffnet sich in ihrem Projekt),
  und einen Streifen je laufender Slice.

Wie Pipelines darunter funktionieren, beschreibt für Entwicklerinnen und
Entwickler die [Pipeline-Engine](../develop/pipeline-engine).

### Das Vergleichswerkzeug

**Vergleichswerkzeug** vergleicht Konfigurationen des Werkzeugs — Modelle,
Datensätze, Analyse-Stufen — an denselben Fragen. Alles läuft lokal. Reiter:

| Reiter | Wofür |
| --- | --- |
| **Direktvergleich** | eine Frage, mehrere Spalten nebeneinander |
| **Fragenkataloge** | viele Fragen, unbeaufsichtigt beantwortet |
| **Verfahren** | was jeder Analyselauf gerechnet hat und ob er durch ist |
| **Abnahme** | blinde menschliche Bewertung der Katalogantworten |
| **Rangliste** | wie jede Konfiguration abgeschnitten hat |

**Direktvergleich.** Jede Spalte ist eine Konfiguration: ein Modell, ein
**Datensatz** und **Analysestufen** — die Spalte liest ihren Datensatz, *als
wären* die Dateien nur für diese Stufen analysiert worden (**Wie gerechnet**
liest alles). Die gemeinsame Frage geht an alle Spalten (**Vergleichen**); eine
Nachfrage geht an eine Spalte allein. Spalten kommen mit **Spalte hinzufügen**
dazu. Jede Spalte zeigt, wie lange ihre Antwort gebraucht hat. Frühere
Vergleiche stehen im **Vergleichsverlauf**.

**Fragenkataloge.** **Katalog hochladen** — CSV oder XLSX mit einer
Fragenspalte und optional einer Spalte mit Soll-Antworten, JSON, TXT (eine Frage
je Zeile) oder eine Markdown-Liste. **Vergleichslauf planen** legt den Lauf auf
einer Leinwand an: den Katalog, die Konfigurationen (Modell, Datensatz,
Überlegung an oder aus; **Varianten aufspannen** macht je Kombination eine
Konfiguration), optional einen **Automatischen Richter** mit Modell und
Hinweisen, und was der Lauf liefert. Jede Frage wird mit jeder Konfiguration
als vollwertige Recherche beantwortet — typischerweise über Nacht. Ein Lauf
lässt sich pausieren, fortsetzen und abbrechen.

**Abnahme.** Je Frage erscheinen die Antworten als A, B, C in einer festen
Zufallsreihenfolge; Namen der Konfigurationen und das Urteil des Richters
erscheinen erst nach Ihrer eigenen Wahl (**A ist besser**,
**Gleichwertig**, **Keine brauchbar**). Fragen mit Soll-Antwort bewertet der
Richter als richtig / teilweise / falsch; die übrigen bringt er in eine
Rangfolge.

**Rangliste.** Stimmen, Soll-Antwort-Werte, Rang, Fehler und Dauer je
Konfiguration, mit **Als CSV exportieren**.

**Verfahren.** **Sind die Läufe durch?** sagt je Lauf, ob nichts mehr offen und
nichts endgültig gescheitert ist — „fertig“ allein heißt das nicht. **Merkmale
und Unterschiede** vergleicht Textquellen, Einbettungsmodelle, Vektoren und
Sucheinstellungen der Läufe und markiert, was sich unterscheidet.
