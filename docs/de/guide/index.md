# Einführung

MPA-Corpus ist ein Recherche-Assistent über einen Bestand an Dokumenten —
Prüfberichte, Gutachten, Schreiben, Zeichnungen, Tabellen, Präsentationen,
Fotos. Sie stellen eine Frage in normaler Sprache; ein Recherche-Agent
durchsucht den Bestand, liest die passenden Seiten und schreibt eine Antwort, in
der jede Aussage seitengenau belegt ist. Ein Klick auf einen Beleg öffnet das
Dokument an dieser Seite und markiert den Satz, auf dem die Aussage steht.

Gebaut wurde das Werkzeug an der MPA für ihr Archiv an Prüfberichten, aber
nichts darin ist auf Prüfberichte festgelegt: was ein Bestand enthält, welche
Merkmale aus ihm gewonnen werden und was der Agent gesagt bekommt, stellt jede
Gruppe selbst ein.

## Was es kann

| Sie wollen … | Das Werkzeug … |
| --- | --- |
| Dokumente finden | sucht nach Stichwörtern und nach Bedeutung im veröffentlichten Text, mit Filtern auf die Merkmale, die die Analyse gewonnen hat (Jahr, Kunde, Werkstoff, Norm …). |
| eine Antwort bekommen | lässt einen Recherche-Agenten suchen, lesen und belegen; jeden seiner Schritte können Sie mitverfolgen. |
| der Antwort trauen können | prüft jeden belegten Satz mit einem zweiten Modell gegen seine Seite und markiert ihn als gestützt, teilweise gestützt oder nicht gestützt; nicht gestützte Sätze werden an Ort und Stelle korrigiert. |
| breit recherchieren | zerlegt mit eingeschalteten Subagents eine Frage selbst in Richtungen, schickt je Richtung einen Subagent los (ein Schwarm) und führt die Ergebnisse zusammen. |
| mit eigenen Dateien arbeiten | nimmt Dateien in Projekte auf oder ein Dokument nur in einen einzelnen Chat. |

## Antworten, die man prüfen kann

Eine Antwort ohne Beleg ist für eine Prüfanstalt wertlos. Deshalb ist das
Werkzeug um die Belege herum gebaut:

- Belege sind **seitengenau**: eine Datei und eine Stelle darin, nicht nur ein
  Dokument.
- Eine Ziffer in der Antwort öffnet **die zitierte Stelle**, nicht den Anfang
  der Datei.
- Der **Satz**, der die Aussage trägt, wird auf der Seite markiert.
- Eine **Belegprüfung** liest jeden zitierenden Satz gegen seine Seite und sagt,
  ob die Seite ihn stützt.

## Vollständig im Haus

Alle Sprach-, Einbettungs-, OCR- und Sehmodelle laufen auf Inferenzdiensten
innerhalb Ihrer Organisation. Nichts geht an ein externes Modell oder an eine
Websuche: externe Modell-Endpoints lehnt das Werkzeug ab, und eine Websuche, die
man einschalten könnte, gibt es nicht. Hochgeladene Dateien und der Bestand
bleiben auf Ihren Servern.

## Wer was sieht

Dokumente liegen in **Projekten**, und Projekte gehören **Gruppen**. Sie lesen
und recherchieren jeweils in einer Gruppe und sehen deren Projekte und die in
sie geteilten. Eine Recherche in einer Gruppe greift nie auf die Projekte einer
anderen zu. Siehe [Projekte und Gruppen](./projects).

## Aufbau dieses Handbuchs

| Seite | Für | Inhalt |
| --- | --- | --- |
| [Erste Schritte](./getting-started) | alle | Anmeldung, erster Bildschirm, Aufteilung, Gruppen, Sprache |
| [Im Bestand suchen](./search) | alle | die Bestandsspalte, die Suchsprache, Filter, Sortierung, Dokumente öffnen |
| [Der Recherche-Agent](./research-agent) | alle | fragen, mitlesen, Belege, Belegprüfung, lenken |
| [Recherche mit Subagents](./swarm-research) | alle | der Schalter für Subagents, den Workern zusehen, die Tafel, Zusammenführen |
| [Projekte und Gruppen](./projects) | Mitglieder und Gruppen-Admins | Projekte, Teilen, Dateibaum, Uploads, Analyse-Umfang |
| [Verwaltung](./administration) | Gruppen-Admins und globale Admins | Mitglieder, Pipelines, Prompts, Benutzer, Anmeldung, Modell-Tags, Vergleichswerkzeug |

::: tip Geführte Touren
Das Werkzeug erklärt sich auch selbst. Das Fragezeichen unten in der linken
Leiste öffnet die **Hilfe** mit geführten Touren zu jeder Oberfläche; beim
ersten Besuch einer Oberfläche starten sie von selbst (abschaltbar unter
**Einstellungen → Touren beim ersten Besuch zeigen**).
:::

Entwicklerinnen und Entwickler finden die Architektur im Bereich
[Kernplattform](../develop/) und den Plugin-Contract unter
[Plugin-Entwicklung](../plugins/).
