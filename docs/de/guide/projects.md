# Projekte und Gruppen

## Gruppen und Projekte

Dokumente liegen in **Projekten** (die Oberfläche sagt an manchen Stellen auch
**Vorhaben**). Ein Projekt ist eine Sammlung von Dateien mit einem Ordnerbaum —
ein Kundenauftrag, ein Forschungsvorhaben, ein gespiegeltes Verzeichnis von
einem Dateiserver. Jedes Projekt gehört genau einer **Gruppe**.

Eine Gruppe ist ein Kreis von Personen (und Verzeichnisgruppen), die denselben
Bestand recherchieren. Sie lesen jeweils in einer Gruppe (siehe
[Gruppe wechseln](./getting-started#gruppe-wechseln)) und sehen:

- die Projekte dieser Gruppe,
- die in diese Gruppe geteilten Projekte,
- als Gast nur, was Ihnen persönlich freigegeben wurde.

Suche, Recherche, Verlauf und jeder Beleg bleiben innerhalb dieser Projekte.
Eine Recherche greift nie auf ein Projekt zu, das Sie nicht sehen, und ein
Verweis auf ein Dokument, das Sie nicht lesen dürfen, führt ins Leere.

## Rollen

| Rolle | Darf |
| --- | --- |
| **Mitglied** | die Projekte der Gruppe lesen und darin recherchieren |
| **Gruppen-Admin** | außerdem Projekte anlegen, umbenennen, löschen, teilen und verschieben, Dateien hochladen, umbenennen und löschen, den Analyse-Umfang setzen und die Mitglieder verwalten |
| **Gast** | lesen, was ihm persönlich freigegeben wurde |
| Globale Administration | verwaltet jede Gruppe (anlegen, löschen, besetzen), liest aber nur in den Gruppen, zu denen sie gehört |

Wem ein Projekt mit **Schreiben** freigegeben ist, der darf darin Dateien
hochladen, umbenennen und löschen. Das Projekt selbst löschen oder weiter teilen
bleibt bei den Gruppen-Admins.

## Die Projektseite

Gruppen-Admins finden **Projekte** in der Leiste. Die Seite listet die Projekte
der aktuellen Gruppe und **In diese Gruppe geteilt**; jede Person sieht dort nur
die Bedienelemente, die ihre Rechte erlauben (**Sie dürfen dieses Projekt
lesen, aber nicht ändern.**).

### Ein Projekt anlegen

- **Neues Vorhaben** — einen Namen geben. Hat Ihre Installation
  Verzeichnis-Agenten (Rechner, die dem Werkzeug ihre Verzeichnisse anbieten),
  lässt sich auch ein **Rechner** und ein **Verzeichnis** zum Spiegeln wählen.
- **Dateien auf die Projektliste ziehen** — der Dialog **Neues Vorhaben aus
  Dateien** fragt, ob **Ein Vorhaben je Datei** entstehen soll oder **Alle in
  ein Vorhaben**.

Ein neues Projekt kommt in die aktuelle Gruppe.

### Der Dateibaum

Der Baum zeigt, was das Projekt enthält, in seiner Ordnerstruktur. Ordner sind
zu, bis man sie öffnet; ein Klick (oder Enter) auf einen Ordner klappt ihn auf
und zu.

- Dateien auf ein Projekt oder einen Ordner ziehen lädt sie hoch, ebenso
  **Dateien hochladen**. **Ordner anlegen** legt einen Ordner an.
- Rechtsklick für **Umbenennen**, **Herunterladen**, **Als ZIP herunterladen**,
  **Löschen**. Strg und Umschalt wählen mehrere Einträge; einen davon ziehen
  nimmt alle mit.
- **Vorhaben als ZIP herunterladen** lädt alles herunter.
- Eine Datei löschen entfernt auch alles, was aus ihr abgeleitet wurde.

Ein **Gespiegeltes Verzeichnis** gehört dem Rechner, der es hält: Namen und
Orte bestimmt er, und was das Werkzeug darf (Dateien ablegen, löschen,
umbenennen), erlaubt er. Ist der Rechner nicht verbunden, bleiben seine Dateien
lesbar; bietet er das Verzeichnis nicht mehr an, bleibt das Projekt lesbar, aber
es kommt nichts mehr dazu.

### Eine Datei, zwei Ansichten

Eine gewählte Datei zeigt zwei Reiter:

- **Datei** — die Datei, wie ihr Plugin sie zeichnet.
- **Analyse** — was die Analyse aus ihr gemacht hat: die Teile, in die sie
  geteilt wurde (Seiten, Abbildungen, Layoutblöcke …), und je Teil den Text,
  den die Analyse veröffentlicht hat, und ob er einen Vektor hat.

**Neu analysieren** rechnet eine Datei neu: jeder Schritt der Pipeline verwirft
seine Ergebnisse für diese Datei und erzeugt sie neu.

## Ein Projekt teilen

**Teilen** im Projektkopf teilt das Projekt über seine Gruppe hinaus: mit
einzelnen Konten (**Konten**) oder mit anderen Gruppen, jeweils mit dem Recht
**Lesen** oder **Schreiben**. **Geteilt mit** listet die bestehenden Freigaben;
**Freigabe entziehen** nimmt eine zurück. Ein über seine Gruppe hinaus geteiltes
Projekt trägt **Geteilt**.

Um ein Projekt ganz an eine andere Gruppe abzugeben, gibt es den Gruppenknopf im
Kopf (**Verschieben in …**). Dann lesen dessen Mitglieder es, und die der
bisherigen Gruppe nicht mehr.

## Analyse-Umfang

Nicht jede Datei braucht dieselbe Analyse. Der Scan eines alten Berichts
braucht OCR; ein Foto braucht ein Sehmodell, das es beschreibt; ein reines
Textdokument braucht beides nicht. Der **Analyse-Umfang** sagt, wofür die
Dateien eines Projekts analysiert werden. Gesetzt wird er mit dem Knopf
**Umfang** im Projektkopf.

Der Umfang wird als eine oder mehrere **Stufen** gewählt. Eine typische
Installation bringt vier mit:

| Stufe | Bringt dazu |
| --- | --- |
| **Minimal** | den Text, den die Datei schon trägt, im Bestand, und ihre Metadaten — kein Sehmodell, kein Vektor |
| **Minimal mit Vektoren** | den Vektor jedes Textes, den Minimal veröffentlicht, Seiten eingeschlossen, für die Suche nach Bedeutung — sonst nichts |
| **Standard** | Passagen mit eigenem Vektor und die Abbildungen, ausgeschnitten und beschrieben |
| **Vollständig** | was je Seite teuer ist: ein Sehmodell liest Scans, und die durchsuchbare Kopie entsteht |

**Alles** steht immer mit zur Wahl: alles, was die Pipeline kann — auch, was
später dazukommt. Admins können die Stufen umbenennen, umordnen und ergänzen
(siehe [Verwaltung](./administration#analyse-stufen)).

Der Umfang erbt sich nach unten:

- Der Umfang des Projekts ist das, was jede Datei mindestens bekommt.
- Ein **Ordner** oder eine **Datei** kann Stufen dazunehmen (**Was dieser Ordner
  hinzufügt**, **Was diese Datei hinzufügt**), aber keine wegnehmen.

Während der Wahl zeigt **Was läuft**, wie viele Schritte der Pipeline mit der
Auswahl liefen.

### Dateien, deren Quelle den Umfang festlegt

Ein Projekt, das ein Verzeichnis-Agent spiegelt, kann Dateien enthalten, deren
Umfang die Konfiguration des Agenten schon festgelegt hat — etwa große Logs, die
im Bestand bleiben, aber für nichts analysiert werden. Für eine solche Datei
tritt der Umfang der Quelle an die Stelle dessen des Projekts:

- Der **Umfang** des Projekts sagt, wie viele Dateien ihren Umfang von ihrer
  Quelle übernehmen; eine Änderung am Umfang des Projekts betrifft sie nicht.
- An einer solchen Datei zeigt **Wofür diese Datei analysiert wird** die
  **Vorgabe der Quelle**. Sie können frei wählen — weniger oder mehr; Ihre Wahl
  ersetzt die Vorgabe der Quelle und bleibt, was der Agent auch später meldet.
- **Wieder der Quelle folgen** vergisst Ihre Wahl; die Datei folgt dann dem,
  was die Quelle sagt, jetzt und nach jeder Änderung dort.
- Ordner über der Datei fügen weiterhin hinzu, wie bei jeder Datei.

### Umfang wegnehmen

Nehmen Sie eine Stufe weg, rechnet das Werkzeug zuerst aus, was aufhören würde,
und fragt: **Das nimmt {n} Dokumenten Analyse weg**, mit den Schritten, die dort
aufhören. **Trotzdem ändern** übernimmt es. Bereits Berechnetes bleibt
erhalten; es wird nur nicht mehr weitergerechnet.

Eine Stufe dazunehmen braucht keine Bestätigung: die offene Arbeit entsteht von
selbst, und ein abgeschlossener Lauf geht dafür wieder auf.

### Dateien ohne Text

Ein Projekt zeigt vielleicht **{n} Datei(en) ohne Text im Bestand**. Diese
Dateien haben im aktuellen Datensatz keinen veröffentlichten Text, meist weil
das Projekt dafür nicht analysiert wird. Entweder die passende Stufe setzen
oder einzelne Dateien nachrechnen lassen.

## Einmal nachrechnen

**Einmal nachrechnen…** an einer Datei berechnet genau das Genannte — auch wenn
das Projekt dafür nicht analysiert wird:

| Was | Bewirkt |
| --- | --- |
| **Seitentexte** | liest die Seiten und veröffentlicht ihren Text |
| **Abbildungen heraustrennen** | legt die Grafiken und Tabellen als eigene Posten an |
| **Abbildungen beschreiben** | schreibt Beschreibungen dazu (braucht ein Sehmodell) |

Eine **Seite** angeben oder leer lassen für das ganze Dokument. **Was kostet
das?** sagt, wie viele Posten offen sind und ob erst ein Modell geladen werden
muss. **Jetzt rechnen** (oder **Modell laden und rechnen**) rechnet es mit
Vorrang — vor der Hintergrundanalyse, auch wenn die reguläre Analyse pausiert.
Nichts darüber hinaus wird berechnet.

Dasselbe kann der Recherche-Agent für ein Dokument anfordern, das er braucht.

## Ein Projekt aus der Analyse nehmen

**Regelmäßig analysieren** im Projektkopf nimmt ein Projekt in die regulären
Pipeline-Läufe auf oder heraus. Ausgeschaltet (**Pausiert**) lassen die Läufe es
aus; bereits Berechnetes bleibt, und einzeln nachrechnen geht weiter.

## Uploads im Chat

Eine im Chat angehängte Datei (Büroklammer, Strg+V, aufs Eingabefeld ziehen)
kommt **nicht** in ein Projekt. Sie wird privat für Sie gespeichert, in einem
eigenen Ordner, und gehört diesem Chat:

- nur Sie können sie öffnen;
- sie erscheint in keiner Projektliste, keiner Suche und keiner Filterzählung;
- die regulären Läufe analysieren sie nicht — analysiert wird sie so weit, wie
  der Agent sie für seine Antwort braucht.

Soll ein Dokument für alle in der Gruppe zum Bestand gehören, laden Sie es
stattdessen in ein Projekt hoch.
