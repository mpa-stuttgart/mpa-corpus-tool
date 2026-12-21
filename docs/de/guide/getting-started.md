# Erste Schritte

## Anmelden

Alles im Werkzeug verlangt eine Anmeldung; ohne sie sehen Sie nur die
Anmeldekarte. Konten legt man nicht selbst an: lokale Konten legt eine globale
Administratorin oder ein globaler Administrator an, Verzeichniskonten kommen aus
dem Verzeichnis Ihrer Organisation. (Nur auf einer ganz neuen, leeren
Installation legt die erste Person selbst ein Konto an; es wird der erste
Admin.)

Die Anmeldekarte hat einen Reiter je Anmeldeweg, den Ihre Installation anbietet:

| Reiter | Wann |
| --- | --- |
| **Lokales Konto** | für Sie wurde in diesem Werkzeug ein Konto angelegt. |
| Verzeichniskonto (von Ihrer Installation benannt, z. B. „Firmenkonto“) | Sie melden sich mit Name und Passwort an, unter denen das Verzeichnis Ihrer Organisation Sie kennt. |

Ist nur ein Weg eingeschaltet, gibt es keine Reiter. Benutzername und Passwort
eingeben und **Weiter** drücken.

Mit einem Verzeichniskonto fragt das Werkzeug das Verzeichnis direkt, als Sie;
es behält keine Kopie Ihres Verzeichnispassworts. Ihre Verzeichnisgruppen kommen
mit und können Mitglied von Gruppen im Werkzeug sein (siehe
[Projekte und Gruppen](./projects)). Das Passwort eines Verzeichniskontos ändert
man im Verzeichnis, nicht hier.

Um das Passwort eines lokalen Kontos zu ändern oder sich abzumelden, klicken Sie
unten in der Leiste auf Ihren Namen: **Konto → Passwort ändern** /
**Abmelden**.

### „Noch keiner Gruppe zugeordnet“

Nach der ersten Anmeldung sehen Sie vielleicht **Noch keiner Gruppe zugeordnet**
statt des Bestands. Ihr Konto ist angelegt, aber welche Projekte Sie sehen,
hängt an Ihren Gruppen, und noch hat Sie niemand aufgenommen. Bitten Sie einen
Admin, Sie oder eine Ihrer Verzeichnisgruppen aufzunehmen, und drücken Sie
**Erneut prüfen**. Admins werden über neue Konten ohne Gruppe benachrichtigt.

## Der erste Bildschirm

Der erste Bildschirm ist die Frage und der Bestand:

```text
+--------+-----------------+-----------------------------------+
| Leiste |  Bestand        |  Agent                            |
|        |  suchen, filtern|                                   |
|        |  Projekte und   |     Frage an die Prüfberichte …   |
|        |  ihre Dateien   |     [Beispiele]                   |
|        |                 |                                   |
+--------+-----------------+-----------------------------------+
```

- Die **Leiste** links ist immer da: **Startseite**, **Agent öffnen** und
  **Verlauf** oben; Ihre Gruppe, **Rückmeldung**, **Hilfe**, **Einstellungen**,
  der Farbthema-Schalter und Ihr Konto unten. Admins sehen weitere Einträge (siehe
  [Verwaltung](./administration)).
- Die Spalte **Bestand** listet die Projekte Ihrer Gruppe mit ihren Dateien.
  Suchen, Filtern und Sortieren erklärt [Im Bestand suchen](./search).
- Die Spalte **Agent** hält das Gespräch. Frage eintippen und Enter drücken.
  Unter dem Feld stehen **Beispiele** zum Einstieg. Siehe
  [Der Recherche-Agent](./research-agent).

## Spalten

Die Arbeitsfläche ist eine Reihe von Spalten. Neben Bestand und Agent gibt es:

| Spalte | Öffnet sich, wenn |
| --- | --- |
| **Datei** | Sie ein Dokument im Bestand oder einen Beleg in einer Antwort anklicken; sie zeigt die Datei im Leser des Plugins, das ihren Typ bearbeitet (PDF, Bild, Word …). |
| **Schwarm** | der Recherche-Agent Subagents losschickt (bei eingeschalteten Subagents); sie zeigt die Worker, ihre Fundstellen und die Tafel. |

Neben einer Antwort hat die linke Spalte zwei Reiter: **Quellen dieser
Antwort** und **Bestand**. Eine neue Antwort oder ein Klick auf eine Belegziffer
zeigt die Quellen; der andere Reiter holt den ganzen Bestand zurück.

### Breite ziehen und einklappen

- Die Kante zwischen zwei Spalten **ziehen**, um ihre Breite zu ändern.
- **Zu schmal** gezogen klappt eine Spalte beim Loslassen zu einer schmalen
  Leiste am Rand ein. Ein Klick auf die Leiste holt sie zurück.
- **Doppelklick** auf eine Kante stellt die Ausgangsbreiten wieder her.
- Das Gespräch selbst lässt sich an den Griffen an seinen Seiten breiter und
  schmaler ziehen; Doppelklick stellt die Ausgangsbreite her.

Das Werkzeug merkt sich Ihre Breiten je Kombination offener Spalten in diesem
Browser. Ist das Fenster für zwei Spalten zu schmal, klappt der Bestand von
selbst zur Leiste ein und kommt zurück, sobald wieder Platz ist.

## Gruppe wechseln

Sie lesen immer in **einer Gruppe**: ihre Projekte, die in sie geteilten
Projekte, ihr Recherche-Verlauf. Gehören Sie zu zwei oder mehr Gruppen, zeigt
die Leiste **Gruppe: …**; ein Klick darauf wechselt die Gruppe (**Gruppe
wechseln**). Die Seite lädt dabei nicht neu.

Ein Chat bleibt in der Gruppe, in der er begonnen hat. Der Verlauf listet die
Chats der aktuellen Gruppe.

## Rückmeldung geben

**Rückmeldung** in der Leiste öffnet einen Dialog über der aktuellen Seite.
Tippen Sie Ihre Rückmeldung ein oder klicken Sie auf das Mikrofon, um sie zu
diktieren, sofern Ihre Installation das Diktat eingerichtet hat. Abgeschickt
wird mit **Strg+Enter** oder **Senden**.

Die aktuelle Seite wird automatisch mitgeschickt. Was dazugehört, zeigt der
Dialog unter **Wird mitgeschickt**: die Seite, das im Viewer offene Dokument
und die Stelle darin, das Gespräch und Ihre Gruppe. Rückmeldungen lesen können
nur die globalen Admins.

**Meine Rückmeldungen** im Dialog listet, was Sie geschickt haben, die neueste
zuerst, jede mit der Seite, von der sie kam, und ob sie erledigt ist. **Neue
Rückmeldung** führt zurück zum Schreiben; ein nicht gesendeter Entwurf ist noch
da.

## Einstellungen und Sprache

Die **Einstellungen** (Zahnrad unten in der Leiste) gelten auf diesem Gerät,
außer wo ein Abschnitt etwas anderes sagt:

| Abschnitt | Einstellung |
| --- | --- |
| Darstellung | **Sprache** (Deutsch oder Englisch (US)), **Farbthema** (hell oder dunkel), **Touren beim ersten Besuch zeigen**, **Alle Touren zurücksetzen** |
| Agent | **Standardmodell** — womit der Agent antwortet, solange ein Chat nichts anderes wählt |
| Recherche | **Datensatz** — welchen Analyselauf Suche und Recherche lesen; normalerweise der übernommene, hier ist nichts einzustellen |

Die Sprache stellt die ganze Oberfläche um, auch die festen Texte des Agenten.
Die Suchsprache versteht Feldnamen und Verknüpfungen in beiden Sprachen, gleich
in welcher Sprache die Oberfläche steht.

## Weiter

- [Im Bestand suchen](./search)
- [Der Recherche-Agent](./research-agent)
