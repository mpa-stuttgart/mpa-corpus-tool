# Zugriff und Anmeldung

In MPA-Corpus braucht alles eine Anmeldung, und jedes Lesen ist das Lesen einer Person in einer
Gruppe. Diese Seite beschreibt die beiden Wege hinein (lokale Konten und Verzeichniskonten), das
Tor vor der API, Sitzungen, Gruppen und Freigaben, die Sichtbarkeitsregeln, die jede Abfrage
anwendet, die Rollen fürs Ändern, die Privatheit von Chat-Uploads und die Mail, die neue Konten
meldet.

Der Code liegt in `python/app/backend/services/auth.py` (Konten, Sitzungen, Passwörter),
`services/directory.py` (LDAP/Active Directory), `api/gate.py` (das Tor), `data/access.py`
(Gruppen, Freigaben, Sichtbarkeit, Stufen) und `api/deps.py` (Wächter der Routen).

## Zwei Wege hinein, oder keiner

Jeder Weg lässt sich einzeln ein- und ausschalten.

| Weg | Schalter | Was er tut |
|---|---|---|
| Lokales Konto | `MPA_AUTH_LOCAL` (Vorgabe an) | Name und Passwort hält das Werkzeug, gehasht mit PBKDF2 (`MPA_AUTH_PBKDF2_ROUNDS`) und einem serverseitigen Pepper (`MPA_AUTH_PEPPER`). Aus: keine lokale Anmeldung, offene lokale Sitzungen enden, kein lokales Konto wird angelegt oder registriert. |
| Verzeichniskonto | `MPA_AUTH_DIRECTORY` (Vorgabe aus) | Active Directory oder ein anderer LDAP-Server, eingestellt über `MPA_DIRECTORY_*`. |
| Gar kein Weg hinein | `MPA_AUTH_NONE` (Vorgabe aus) | Eine Appliance meldet niemanden an: jede `/api`-Anfrage liest als das EINE Konto, das `MPA_AUTH_ADMIN_USER` nennt — aus der Datenbank gelesen und nie erfunden (`auth.appliance_user`). Es überstimmt beide Wege darüber. |

`MPA_AUTH_NONE` ist für eine luftdicht getrennte Einzelbox und für nichts anderes: dort ist die
Anmeldung an der Maschine selbst das Tor, und ein zweites vor dem Korpus kostet die eine Person
nur ihr Passwort. Überall sonst ist es ein Loch — jede Admin-Fläche ist offen, die Import-Tür
fragt nicht mehr nach ihrem Token, und ohne Cookie gibt es auch keinen Cross-Site-Schutz, also
kann jede Seite, die der Browser auf dieser Box öffnet, die ganze API fahren. Der Port darf auf
kein routbares Interface. `MPA_AUTH_LOCAL` muss an bleiben, denn `auth.ensure_default_admin`
legt das Konto an, als das die Appliance dann liest; die Anmeldung bleibt der Weg zurück
(`MPA_AUTH_NONE=0` und das erzeugte Admin-Passwort). Wächter
`test_an_appliance_signs_nobody_in.py`; ausgeschaltet gilt die Doktrin unverändert
(`test_everything_needs_a_sign_in.py`).

`GET /api/auth/methods` sagt der Anmeldekarte, welche Wege offen sind (und wie das Verzeichnis
beschriftet ist, `MPA_DIRECTORY_LABEL`). Die Karte hat einen Reiter je Weg, und der Server fragt
nur den Weg, den die Person gewählt hat.

### Lokale Konten

- Konten legt der globale Admin an (`POST /api/admin/users`, Seite „Benutzer und Gruppen“).
- Selbstregistrierung ist aus (`MPA_AUTH_ALLOW_REGISTRATION=0`). Einzige Ausnahme ist das erste
  Konto einer leeren Instanz: es darf sich registrieren und wird globaler Admin.
- `MPA_AUTH_ADMIN_USER` / `MPA_AUTH_ADMIN_PASSWORD` legen beim Start einen Admin an, wenn es ihn
  noch nicht gibt; ein bestehendes Konto wird nie angefasst.
- Ein geänderter Pepper macht jedes bestehende Passwort unbrauchbar; er wird einmal gesetzt, als
  Secret.

### Verzeichniskonten

Das Werkzeug bindet am Verzeichnis **als die Person, die sich anmeldet**. Es braucht dort kein
eigenes Dienstkonto und behält keine Kopie des Passworts. Als die Person gebunden, liest es ihren
eigenen Eintrag (eine stabile Id, den Login, einen Anzeigenamen) und die Verzeichnisgruppen, in
denen sie ist, in der Vorgabe mit verschachtelter Gruppensuche. Daraus folgt:

- Niemand ist vor seiner ersten Anmeldung bekannt. In diesem Moment werden die Person und jede
  ihrer Verzeichnisgruppen zu Konten (`users.source = directory`, `users.kind = person|group`,
  gefunden über `external_id`, nie über den Namen, ohne lokales Passwort).
- Wer in welcher Verzeichnisgruppe ist, steht in `directory_members` und wird bei jeder
  Anmeldung ersetzt (`auth.adopt`). Die Detailspalte der Benutzerseite liest diesen Stand in
  beide Richtungen (`GET /api/admin/users/{id}`, `auth.user_detail`: `members` einer
  Verzeichnisgruppe, `directoryGroups` einer Verzeichnisperson, je mit `seenAt`), dazu die
  Gruppen des Werkzeugs, in denen das Konto ist (`groups`: `direct` die eigene Rolle, `via` die
  Verzeichnisgruppen, `role` die stärkere); gefragt wird das Verzeichnis dafür nie, denn das
  Werkzeug hat dort kein eigenes Konto.
- Eine Verzeichnisgruppe kann wie eine Person Mitglied einer Gruppe sein oder eine Freigabe
  bekommen; globaler Admin ist sie nie. Die Oberfläche nennt sie immer „Verzeichnisgruppe“, damit
  sie von den Gruppen des Werkzeugs unterscheidbar bleibt.
- `MPA_DIRECTORY_ADMIN_LOGINS` macht die genannten Logins bei der Anmeldung zu globalen Admins.

Sicherheitsregeln, die keine Einstellung sind:

- Passwörter gehen nie im Klartext: `ldaps://` oder `ldap://` mit StartTLS
  (`MPA_DIRECTORY_START_TLS=1`). Klartext-LDAP braucht `MPA_DIRECTORY_ALLOW_PLAIN=1`, gedacht nur
  für ein Testverzeichnis, und schreibt eine Warnung ins Log.
- Ein leeres Passwort wird abgelehnt, bevor etwas hinausgeht (ein Simple Bind ohne Passwort ist
  ein nicht authentifizierter Bind, den viele Server mit Erfolg beantworten).
- Ein eingetippter Name mit Zeichen, die einen Filter oder einen DN verbiegen könnten, wird
  abgelehnt und dort, wo er eingesetzt wird, maskiert.

Alle Attributnamen, Filter, das Bind-Muster (`{login}@example.org`, `EXAMPLE\{login}` oder eine
DN-Vorlage) und Fristen stehen auf der Seite [Konfiguration](./configuration); die Vorgaben sind
die von Active Directory.

## Sitzungen und das Cookie

Sitzungen liegen auf dem Server. Das Cookie (`MPA_AUTH_COOKIE_NAME`, Vorgabe `mpa_session`) trägt
ein undurchsichtiges Token, lebt `MPA_AUTH_SESSION_DAYS` (Verzeichnis-Sitzungen
`MPA_DIRECTORY_SESSION_HOURS`) und ist `Secure`, wenn `MPA_AUTH_COOKIE_SECURE=1` gilt — das gehört
in jede Bereitstellung hinter TLS.

Der Pfad des Cookies folgt dem Basispfad (`auth.COOKIE_PATH` aus `MPA_BASE_PATH`): eine Instanz
unter `/mpa-corpus/` setzt ihr Cookie auf `/mpa-corpus`, damit der Browser es anderen Anwendungen
auf demselben Host nicht mitschickt. Siehe [Frontend](./frontend#basispfad) und
[Bereitstellung](./deployment#unter-einem-pfad).

## Das Tor

`backend.api.gate.LoginGate` ist reine ASGI-Middleware vor jedem `/api/`-Pfad. Sie weist jede
Anfrage ohne Sitzung mit 401 ab, außer den ausdrücklich offenen Pfaden:

```python
OPEN_PATHS = re.compile(
    r"^/api/(?:health"
    r"|auth/.*"
    r"|plugins/[^/]+/(?:ui\.js|ui\.css|ui/.*)"
    r"|import/.*)$")
```

- `/api/health` (die Sonde) und `/api/auth/*` (die Anmeldung selbst);
- das Browser-Modul eines Plugins und seine Dateien;
- die Import-Tür, die ihr eigenes Token prüft (`MPA_IMPORT_TOKEN`);
- jede Anfrage mit dem Secret eines Plugins (`X-Plugin-Secret`): ein Plugin analysiert jede Datei
  und liest als niemand Bestimmtes (`Viewer(unrestricted=True)`).

Der WebSocket des Verzeichnis-Agenten authentifiziert sich selbst; das Tor lässt ihn in Ruhe.

Der Grundsatz ist „zu, außer namentlich offen“: eine neue Route, die vergisst zu prüfen, ist zu,
nicht offen. Für jede Anfrage, die es durchlässt, setzt das Tor den `access.Viewer` als
Kontextvariable; jede Abfrage innerhalb der Route liest so als diese Person, ohne dass ein Benutzer
durchgereicht wird. Weil das Tor reines ASGI ist, läuft auch eine gestreamte Antwort (ein Zug des
Agenten) bis zu ihrem letzten Event in diesem Kontext. Wächter:
`test_everything_needs_a_sign_in.py` läuft jede Route ab.

## Gruppen, Mitglieder, Freigaben

| Tabelle | Hält |
|---|---|
| `access_groups` | Die Gruppen. |
| `group_members` | Mitglied oder Admin einer Gruppe (`member` / `admin`), an der Benutzer-Id — einer Person oder einer Verzeichnisgruppe. |
| `project_shares` | Ein Projekt, geteilt mit einer Person oder einer Gruppe, `read` oder `write`. |
| `projects.group_id` | Die Gruppe, der jedes Projekt gehört. |

- **Jedes Projekt nennt seine Gruppe.** Eine Standardgruppe gibt es nicht. Eine Tür, die die Gruppe
  nicht kennt, legt kein Projekt an: ein Angebot eines Verzeichnis-Agenten ohne `group`, ein Import
  ohne `?group=`. Nur das Projekt der Chat-Uploads hat keine Gruppe.
- **Mitgliedschaft über Verzeichnisgruppen.** Mitglied ist, wer selbst in der Gruppe ist oder in
  einer Verzeichnisgruppe, die Mitglied ist (`access._member`); die stärkere Rolle gilt.
- Eine frische Instanz bekommt eine erste Gruppe, deren Admin das erste Konto wird
  (`access.ensure_groups`).
- Eine gelöschte Gruppe nimmt ihre Pipelines mit; ihre Projekte gehen in eine genannte Zielgruppe.

## Sichtbarkeit: man liest in einer Gruppe

Eine Person liest immer in **einer** Gruppe (`access.current_group`, je Konto in `group_context`
gespeichert, sonst die erste). Was sie sieht (`access.visible_projects`):

| Wer | Sieht |
|---|---|
| Mitglied der aktuellen Gruppe | Die Projekte der Gruppe und die in sie geteilten. |
| Gast (nur eine persönliche Freigabe, Rolle `guest` in `access.contexts`) | Nur seine Freigaben. |
| Globaler Admin | Wie ein Mitglied, in den Gruppen, zu denen er gehört. Er verwaltet jede Gruppe, liest aber nicht in Gruppen, denen er nicht angehört. |
| Wer in keiner Gruppe ist | Eine Hinweisseite statt der Seiten, die den Bestand lesen; die Verwaltung bleibt erreichbar. |

Der Gruppenwechsel (`PUT /api/auth/group`) lädt die Seite nicht neu; siehe
[Frontend](./frontend). Ein Chat liest weiter in der Gruppe, in der er begann (`chats.group_id`).

### Eine Klausel für jeden Leser

Alle Leser des Bestands — Projektlisten, Bäume, Such-Arme, Filterzählungen, Werkzeuge des Agenten
— benutzen dieselbe SQL-Klausel, `backend.data.search.shared.holdings_sql`:

```python
def holdings_sql(filters: dict | None = None, alias: str = "d") -> tuple[str, list]:
    own = sorted({int(i) for i in (filters or {}).get(CHAT_FILES) or ()})
    clause, params = access.holdings_clause(access.visible_of(filters), alias)
    ...
```

Eine Klausel heißt: eine Liste, ein Such-Arm und ein Werkzeug können sich nicht darüber uneinig
sein, was im Bestand ist. Vektor-Arme skoren zuerst und maskieren danach. Die sichtbare Menge
reist in den Filtern eines Agenten-Zugs als `access.VISIBLE`, gesetzt nur vom Server
(`access.strip_trusted` entfernt sie aus Client-Eingaben). Ohne Viewer und ohne diesen Schlüssel
(Scheduler, Evaluation) ist alles sichtbar.

Türen über eine Id — `/api/content/{id}`, Item-Medien, `/api/files/{id}/…`, `/api/doc`,
`/api/evidence` — antworten für eine Datei, die der Fragende nicht lesen darf, mit 404
(`deps.readable_or_404`), als gäbe es sie nicht. Wächter: `test_a_group_sees_only_its_projects.py`,
`test_one_reads_in_one_group.py`, `test_every_project_names_its_group.py`.

## Rollen: was man ändern darf

`access.project_level` gibt für ein Projekt eine von drei Stufen zurück; Routen prüfen sie mit
`deps.require_project(conn, request, project_id, needed)` (401 abgemeldet, 404 nicht sichtbar, 403
sichtbar, aber nicht erlaubt):

| Stufe | Wer | Darf |
|---|---|---|
| `manage` | Globaler Admin, Admins der Gruppe des Projekts | Anlegen, umbenennen, löschen, Analyse-Umfang setzen, teilen, in eine andere Gruppe verschieben |
| `write` | Zusätzlich eine Schreibfreigabe | Dateien hochladen, löschen, umbenennen |
| `read` | Mitglieder der Gruppe, Lesefreigaben | Lesen |

Verzeichnisse binden sowie Gruppen anlegen und löschen darf nur der globale Admin. Die Admins
einer Gruppe benennen ihre Gruppe: `PATCH /api/groups/{id}` (Name und Beschreibung) prüft seit
2026-12-14 `_may_manage`, wie die Mitglieder, Prompts, Ringe und der Vergleichsschalter der
Gruppe; die Seite bietet es im Reiter Einstellungen der Gruppenseite an (`GroupSettings.vue`).
Guard `test_a_group_admin_names_the_group.py`.

**Designbegründung.** Wie eine Gruppe heißt und wofür sie da ist, ist Sache der Gruppe, und wer
es weiß, sind ihre Admins; jede Umbenennung über den globalen Admin zu leiten machte ihn zum
Helpdesk für ein Textfeld. Anlegen und Löschen bleiben global: sie entscheiden, wo Projekte
liegen und wer eingesetzt werden darf, und das ist Sache der Installation. Alles, was ein
Gruppen-Admin für die Gruppe einstellt, steht in einem Reiter, damit eine neue Einstellung pro
Gruppe einen Platz hat, statt unter der nächstbesten Liste zu landen.

### Die Maschine ist nicht der Korpus

Die Pipeline-Maschinerie — Editor, Laufansicht und jede Route dahinter
(`/api/pipelines/runs*`, Traces, Hierarchien, Item-Texte, `/api/admin/documents`, Stufen) — ist mit
`deps.require_machine` geschützt: der globale Admin und die Admins der Gruppe, der die Pipeline
gehört (bzw. der aktuellen Gruppe). Die Standard-Pipeline gehört der Installation, nur der globale
Admin bearbeitet sie; eine Pipeline einer fremden Gruppe antwortet 404. Listen, Zähler, Fehler,
Prüfungen und Beispiele einer Pipeline zeigen nur Dateien ihrer Domäne, weil ein Step-Key, den
Gruppen teilen, Zeilen aller Gruppen hält. Modellbremse und Aufräumen bleiben bei
`require_admin`. Zu Domänen siehe [Pipeline-Engine](./pipeline-engine).

## Chat-Uploads sind privat

Ein Dokument, das im Chat angehängt wird (Büroklammer, Ablegen, Einfügen) und das ein Plugin
beansprucht, speichert `projects.store_file` im Projekt „Chat-Uploads“:

- privat (`projects.private`), aus den Runs genommen (`analysis_enabled = 0`, keine Aspects), ohne
  Gruppe;
- in einem Ordner `<user_id>/<token>/<datei>` — die Konto-Id, nicht der Name, damit ein neu
  registrierter Name nichts erbt;
- in der Nachricht mit `#` und dem Pfad verwiesen.

Es gehört zu keinem Bestand: Listen, Bäume, Suche und Werkzeuge sehen es nur in dem Gespräch, in
das es gelegt wurde (`shared.CHAT_FILES`, das die Engine aus den `#`-Verweisen des Gesprächs baut:
nur Pfade mit Token, nur der eigene Ordner, nie vom Client). Die Id-Türen antworten für einen
Upload nur seiner Person (`uploads.readable`). Hochladen ist Speichern; analysiert wird, wenn der
Agent es braucht (`request_analysis`).

## Neue Konten werden gemeldet

Ein Konto, das von selbst entsteht — eine Person aus dem Verzeichnis bei der ersten Anmeldung,
eine selbst registrierte lokale Person — und danach in keiner Gruppe ist, kann nichts lesen, bis
die Admins einer Gruppe es aufnehmen. `services/mail.py` sagt jemandem Bescheid:

- nur solche Konten (nie ein vom Admin angelegtes, nie ein globaler Admin);
- gesammelt über `MPA_MAIL_NEW_ACCOUNTS_DIGEST_S`, dann eine Mail an `MPA_MAIL_NEW_ACCOUNTS_TO`
  mit einem Link aus `MPA_PUBLIC_URL`;
- verschickt von einem Worker-Thread, nie auf der Anfrage: ein scheiterndes Relay kostet eine
  Log-Zeile, keine Anmeldung;
- ein Relay-Login geht nie im Klartext (`MPA_MAIL_SECURITY=none` nur ohne Login);
- die Mail nennt das Konto und den Weg hinein, nichts aus dem Bestand.

Wächter: `test_a_new_account_in_no_group_is_announced.py`.

## Lokale Entwicklung

`scripts/dev.sh` schreibt eine `.env` mit einem schwachen lokalen Admin
(`MPA_AUTH_ALLOW_WEAK_ADMIN=1` erlaubt genau diesem Konto ein kurzes Passwort und meldet das bei
jedem Start). Skripte, die den Korpus lesen, melden sich zuerst an (`POST /api/auth/login`) und
führen das Cookie mit.
