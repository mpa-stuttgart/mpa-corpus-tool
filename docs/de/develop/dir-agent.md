# Verzeichnis-Agent

`rust/dir-agent` spiegelt Verzeichnisse auf einem anderen Rechner — einem Dateiserver, einem
Arbeitsplatz, einem Laptop im Labor — in den Bestand. Die Dateien bleiben, wo sie sind. Der Agent
ruft die Plattform über einen WebSocket an, sagt, was er anbietet, und beantwortet Fragen: eine
Bestandsliste, die Bytes einer Datei, ihre Größe und Revision und, wo ein Verzeichnis es erlaubt,
ein Schreiben, Löschen oder Umbenennen.

Er ist in Rust geschrieben, weil er auf dem Rechner läuft, der die Dateien hält: ein Binary, keine
Laufzeit daneben.

## Warum er anruft

Umgekehrt ist nur die Richtung des *Anrufs*, sonst nichts. Die Plattform fragt weiterhin, und der
Agent antwortet weiterhin; er wählt sich hinaus, weil der Rechner mit den Dateien meist einer ist,
den die Plattform nicht erreicht (hinter NAT, einem VPN, einer Desktop-Firewall). Andersherum
bräuchte jeder Rechner ein VPN und eine feste Adresse. Auf der Plattform verbindet sich der Agent
mit seiner eigenen Tür, `/api/connect/{plugin_id}`, auf einem eigenen Port des Gateways (siehe
[Bereitstellung](./deployment#verzeichnis-agenten)).

```text
Rechner mit Dateien                        Plattform
mpa-dir-agent ── wss://host:8081/api/connect/dir ──> Gateway (Agenten-Port) ──> Backend
   │   Handschlag: Instanz, Angebote, Rechte, Manifest
   │ <── Fragen: list, sync, head, read, write, delete, rename
   │ ──> Antworten (Spur live) / inventory, changed, removed, roots (Spur background)
```

Der Agent ist eine Instanz eines Plugins (Vorgabe-Id `dir`). Er zeigt das Secret des Plugins in
`X-Plugin-Secret`; der Kern prüft es gegen `MPA_PLUGIN_SECRETS`.

## Bauen und starten

Jedes Release trägt den Agenten als Download, ein Archiv je Plattform (Linux x86_64 und aarch64,
Windows x86_64, macOS Apple Silicon und Intel), jedes mit `agent.example.yaml` neben dem Binary;
`SHA256SUMS` nennt ihre Prüfsummen. Oder man baut ihn:

```bash
cd rust/dir-agent
cargo build --release                        # target/release/mpa-dir-agent
mpa-dir-agent --config agent.yaml --once     # zeigt, was er anbietet, ohne Verbindung
mpa-dir-agent --config agent.yaml --check    # was die `files:`-Regeln entscheiden, ohne Verbindung
MPA_PLUGIN_SECRET=… mpa-dir-agent --config agent.yaml
mpa-dir-agent --root /srv/vorhaben           # schneller Blick: ein Regal, nur lesend, nichts wird angelegt, keine Regeln
```

`--config` kann auch aus `MPA_AGENT_CONFIG` kommen, die Host-Adresse aus `MPA_HOST`, der Name der
Instanz aus `MPA_INSTANCE`. Das Secret kommt aus `MPA_PLUGIN_SECRET` oder aus `secret:` in der
Datei; die Umgebung gewinnt, weil der Dienst, der den Agenten startet, ein besserer Ort für ein
Secret ist als eine Datei neben der Freigabe.

## Konfiguration

YAML; `agent.example.yaml` neben den Quellen ist eine kommentierte Vorlage.

```yaml
host: wss://recherche.example.org:8081  # ws:// oder wss://
instance: labor-server          # stabiler Name; Bindungen werden darunter gespeichert
name: Labor-Server              # wie er in der Oberfläche heißt
hash: fast                      # oder "full"
retry_seconds: 5

sources:
  - name: vorhaben        # Präfix jedes Pfads, den die Plattform speichert
    path: /srv/vorhaben
    mode: container       # jedes Verzeichnis darin ist ein Projekt
    create: auto          # und wird im Bestand von selbst angelegt
    write: []             # nur lesend (der Normalfall)
    aspects: [minimal]    # wofür ein Projekt von hier analysiert wird
    group: Forschungsteam # die Gruppe, in der es angelegt wird
    files:                # welche Dateien, und wofür (siehe unten)
      - match: { name: "*.txt", min_size: 20MB }
        aspects: []       # gespiegelt, für nichts analysiert
      - match: { name: _archiv }
        mirror: false     # nie gespiegelt
      - match: { name: ".git" }
        mirror: false

  - name: berichte
    path: /srv/berichte
    mode: project         # dieses Verzeichnis IST ein Projekt
    label: Berichte 2026  # sein Name, wenn es angelegt wird
    create: manual        # angeboten; jemand bindet es in der Oberfläche
    write: [upload]       # die Plattform darf hier Dateien ablegen
```

| Schlüssel | Bedeutung |
|---|---|
| `instance` | Ein stabiler Name. Bindungen werden darunter gespeichert; ein erzeugter Name verwaiste beim nächsten Start jedes gebundene Projekt. |
| `name` (Source) | Die Adresse. Sie steht vor jedem Pfad, den die Plattform speichert; wohin sie zeigt, ist Sache dieser Datei. Ein absoluter Pfad in der Datenbank der Plattform zerbräche, sobald jemand die Freigabe verschiebt. |
| `mode` | `project`: das Verzeichnis ist ein Projekt. `container`: jedes Verzeichnis darin ist eines. Ein Container wird gelesen, wenn gefragt wird: ein Ordner von heute früh ist mittags ein Angebot, ohne Neustart. |
| `create` | `auto` legt das Projekt im Bestand an; `manual` bietet es nur an. Ein `auto`-Projekt, das jemand in der Oberfläche löscht, kommt **nicht** wieder (`mirror_declined`); von Hand lässt es sich neu binden. |
| `write` | Was die Plattform hier darf: beliebig aus `upload`, `delete`, `rename`. Leer oder weggelassen heißt nur lesen, die Vorgabe. Die Oberfläche zeigt genau diese Liste, und was nicht daraufsteht, lehnt auch der Server ab. |
| `aspects` | Wofür ein Projekt von hier analysiert wird (Stufen wie `minimal`, `standard`, `full`). Weggelassen heißt „diese Source sagt dazu nichts“; die leere Liste heißt „für nichts analysieren“. Eine Vorgabe bei der Anlage: danach gehört der Umfang dem Projekt, außer mit `aspects_follow_source: true`. |
| `analysis_enabled` | Ob die regelmäßigen Pipeline-Runs Projekte von hier aufnehmen. Weggelassen heißt ja; `false` legt sie pausiert an (eine Bitte um ein einzelnes Item läuft trotzdem). Eine Vorgabe bei der Anlage. |
| `group` | Die Gruppe der Plattform, in der ein Projekt von hier angelegt wird, mit Namen. Für `create: auto` nötig: ohne bekannte Gruppe wird kein Projekt angelegt, und die Plattform schreibt den Grund ins Log. Eine Vorgabe bei der Anlage. |
| `files` | Regeln je Datei: welche Dateien gespiegelt werden und wofür jede analysiert wird (nächster Abschnitt). Ersetzt das frühere `exclude`, das beim Start mit einem Satz abgelehnt wird, der sagt, was stattdessen zu schreiben ist. |
| `hash` | `fast` oder `full` (siehe Revisionen unten). |

Alle fünf Entscheidungen je Verzeichnis stehen in dieser Datei, weil dieser Rechner die einzige
Stelle ist, die sie beantworten kann, wenn die Plattform das Verzeichnis zum ersten Mal sieht.

## Welche Dateien, und wofür

Eine Freigabe besteht selten nur aus Berichten. Daneben liegen Exporte von mehreren Gigabyte
reinem Text, Logs, Rohdaten — Dateien, die im Bestand nützen (nach Namen gefunden, geöffnet,
zitiert), aber keinen Volltextindex und keine Vektoren wert sind. Welche das sind, weiß, wer die
Freigabe betreut, nicht die Plattform: sie sieht eine große Datei vom Typ `text/plain` und kann ein
Log nicht von einem Bericht unterscheiden. Also steht die Regel dort, wo dieses Wissen ist, je
Source als Liste:

```yaml
files:
  - match: { path: "*/export/**" }           # Glob über den Pfad in der Source
    aspects: [minimal]
  - match: { path: "*/export/summary/**" }
    aspects: ["*"]                            # "*" = alles, was die Plattform kann
  - match: { name: "*.txt", min_size: 20MB }  # Glob über den Blattnamen, und eine Größe
    aspects: []                               # gespiegelt, für nichts analysiert
  - match: { name: ".git" }
    mirror: false                             # nie gespiegelt, auch nichts darunter
```

- **`match`**: `name` (Glob über den Blattnamen: `*`, `?`, `[a-z]`, `[!a-z]`), `path` (dasselbe über
  den Pfad in der Source, von ihrer Wurzel an, `**` für beliebig viele Ordner; in einem Container
  beginnt der Pfad mit dem Verzeichnis des Projekts), `min_size`, `max_size` (Bytes, oder
  `KB`/`MB`/`GB`/`TB`, oder `KiB`/`MiB`/`GiB`/`TiB`). Jede angegebene Bedingung muss gelten; eine
  Regel braucht mindestens eine.
- **Genau eines von** `mirror: false` (die Plattform erfährt nie von der Datei) **oder**
  `aspects: [...]` (gespiegelt, mit diesem Umfang). Eine Regel mit beidem oder keinem wird beim
  Start abgelehnt.
- **Draußenhalten gewinnt, wo immer es steht.** Eine Datei, auf die irgendeine
  `mirror: false`-Regel passt, wird nicht gespiegelt, gleich was davor oder danach steht. Ob ein
  `.git` oder eine Office-Sperrdatei die Plattform erreicht, darf nicht davon abhängen, wo jemand
  eine breite Umfangsregel eingefügt hat.
- **Unter den Umfangsregeln entscheidet die letzte, die passt**, wie in einer `.gitignore`: die
  allgemeine Regel zuerst, ihre Ausnahmen danach. Eine Datei, auf die keine Regel passt, wird
  gespiegelt und bekommt den Umfang ihres Projekts.
- **Ein Verzeichnis bleibt draußen**, und wird nicht betreten, wenn eine `mirror: false`-Regel ohne
  Größenbedingung darauf passt. Eine Umfangsregel handelt von Dateien und passt nie auf ein
  Verzeichnis.

Eine eingebaute Liste gibt es nicht mehr. Der Agent übersprang früher `.git`, `Thumbs.db` und
einige andere von sich aus, neben einem `exclude` von Verzeichnisnamen je Source. Eine Vermutung im
Code ist für niemanden sichtbar, der die Konfiguration liest, und war immer um einen Eintrag zu
kurz; `agent.example.yaml` trägt die üblichen Einträge (`.git`, `.svn`, `.hg`, `__pycache__`,
`.DS_Store`, `Thumbs.db`, `$RECYCLE.BIN`, `System Volume Information`, Office-Sperrdateien `~$*`,
Auslagerungsdateien von Editoren) jetzt als Regeln, die man lesen und ändern kann.

`--check` ist der Probelauf: er geht durch jede Source, verbindet sich nirgends und gibt je Regel
aus, wie viele Dateien und Bytes sie entscheidet (bei einem Verzeichnis, das sie draußen hält, alles
darunter), die Dateien ohne Regel und die Summen gespiegelt und nicht gespiegelt. Er beantwortet
„was fängt diese Regel eigentlich?“, bevor irgendetwas die Plattform erreicht.

### Der Umfang einer Regel ist eine Vorgabe, keine Grenze

Ein Eintrag einer Auflistung oder einer Änderung trägt das Ergebnis als `aspects` (weggelassen, wo
keine Regel einen gesetzt hat). Die Plattform speichert es als **Umfang der Quelle** der Datei
(`files.source_aspects`) und liest es an einer Stelle (`mpa_corpus.aspects.base_of`):

- er **ersetzt den Umfang des Projekts** für diese Datei. Wird der Umfang des Projekts später
  erweitert, erreicht das sie nicht; wer die Freigabe betreut, hat gesagt, wofür diese Datei ist;
- **Ordner fügen weiterhin hinzu**, wie bei jeder Datei;
- ein Umfang, der in der Plattform **an der Datei selbst** gewählt wird, ersetzt den der Quelle —
  niedriger wie höher, `[]` eingeschlossen —, bis „Wieder der Quelle folgen“ ihn löscht. Der Agent
  schreibt diese Spalte nie, die Wahl übersteht also jeden Neustart und jede Änderung der Regeln.

Eine Vorgabe und keine Obergrenze, mit Absicht: die Freigabe weiß, was ihre Dateien sind, die
Plattform weiß, was eine Frage braucht, und die Person in der Plattform behält für eine Datei das
letzte Wort, ohne eine Datei auf dem Rechner eines anderen zu ändern. Eine Obergrenze, die nur die
Freigabe aufheben könnte, machte aus einer Regel für 4-GB-Logs eine Wand vor dem einen Log, das
jemand durchsuchen muss.

Ein geändertes Ergebnis einer Regel — eine Regel bearbeitet und der Agent neu gestartet, eine Datei
über ein `min_size` gewachsen — erreicht die Plattform bei der nächsten Auflistung oder
Änderungsmeldung als Aktualisierung des Umfangs der Quelle, **ohne dass die Bytes erneut geholt
werden** (`mirror.Result.rescoped`): die Revision hat sich nicht bewegt, also entsteht keine neue
Generation. Ein Name in `aspects`, den die Plattform nicht kennt, passt auf keinen Schritt; er ist
ein Name wie jeder andere, den nichts deklariert, ein Tippfehler analysiert eine Datei also für
weniger als gemeint, nie für mehr, und der Mirror schreibt ihn als Warnung mit den Namen und der
Zahl der Dateien ins Log.

### Protokollversion

Der Kanal ist Protokoll **3.0** (`CHANNEL` in `agent.rs`, `channel.CHANNEL` im Kern). Ein anderer
Major wird in beide Richtungen abgelehnt. 2.0 brachte `aspects` an den Einträgen: ein Kern 1.x
verwürfe das Feld kommentarlos und indizierte die Logs, die die Regeln in Ruhe lassen sollten. 3.0
taktet einen Read über Kredit und lässt ihn einen Ausschnitt nennen (unten): ein Agent 2.x schickte
jede Datei ganz und auf einmal in einen Kern, der für ihn nicht mehr aufhört zu lesen.

## Was der Agent garantiert

- **Nur eine vollständige Liste darf löschen.** Eine Bestandsliste geht in Frames zu 500 Einträgen
  hinaus, jeder mit der Id seiner Liste (`listing`), und nur der letzte ist `final`. Die Plattform
  entfernt, was *kein* Frame dieser Liste genannt hat (`mirror.apply_inventory(listed=)`), nicht
  was im letzten Frame fehlt. Ein abgebrochener Durchgang schickt kein `final`, und ein fehlendes
  Verzeichnis ist ein Fehler, keine leere Liste — sonst läse sich eine ausgehängte Freigabe als
  „alles gelöscht“.
- **Ein Frame liest nur, was er nennt.** Jeder Frame einer Bestandsliste sucht die Zeilen der
  Pfade, die er nennt, und ihrer Ordner, und zwar in dem Moment, in dem er angewendet wird; nur der
  `final`-Frame liest das ganze Projekt, einmal, um zu finden, was weg ist. Das ganze Projekt je
  Frame zu lesen, machte eine Liste quadratisch (125.000 Dateien in Frames zu 500 Einträgen: rund
  31 Millionen gelesene Zeilen). Von einem Frame zum nächsten wird nur die Menge der genannten
  Pfade getragen (`Connection.listings`), also braucht ein Upload, ein Umbenennen oder eine
  Änderungsmeldung zwischen zwei Frames keinen Schnappschuss, der aktuell gehalten werden müsste:
  der nächste Nachschlag findet sie einfach.
- **Lesen ist kein Ändern.** Der Wächter meldet, was den Inhalt einer Datei bewegen kann —
  Anlegen, Schreiben, Löschen, Umbenennen —, aber kein Öffnen und keine Metadaten. inotify meldet
  jedes Öffnen, und der Agent öffnet jede Datei, die er hasht; als Änderung gelesen, war das eine
  Schleife über die ganze Freigabe.
- **Wer wartet, kommt zuerst.** Ausgehende Frames nehmen eine von zwei Spuren (`Outbox`):
  Antworten und Datei-Bytes auf `live`, Bestandslisten und Änderungsmeldungen auf `background`.
  Der Schreiber leert immer zuerst `live`, damit eine Datei, die jemand direkt nach einem Neustart
  im Browser öffnet, nicht hinter der Liste einer großen Freigabe ansteht. Im Kern wendet ein
  Worker je Verbindung die Meldungen an (`connect._apply_events`), und die Leseschleife wartet erst
  auf die Datenbank, wenn `MPA_CONNECT_EVENT_BACKLOG` Meldungen warten; dann hört sie auf zu
  lesen, und der Agent wird von seinem Socket gebremst.
- **Ein angehaltener Kanal ist kein toter.** Dieser Gegendruck lässt den Kern absichtlich
  aufhören, den Socket zu lesen — und dann kann
  nichts ankommen, was der Agent schickt, das Pong auf einen WebSocket-Ping am wenigsten. uvicorns
  Pong-Frist (20 s) lief dabei weiter und schloss den Kanal als „keepalive ping timeout“; der
  Agent verband sich neu und ging seine Freigabe wieder von vorn durch, ohne Ende. Darum schickt
  der Server keine Pings (`UVICORN_WS_PING_INTERVAL=0` im Image, `ws_ping_interval=0` in
  `backend.cli.serve`), und der Kanal hält sich selbst am Leben: eine Frist für Schweigen, nicht
  für die Arbeit des Kerns. Nach `MPA_CONNECT_KEEPALIVE` Sekunden, in denen der Agent nichts gesagt
  hat, während der Kern las, fragt der Kern nach (`op: "ping"`, jede Antwort genügt, auch das
  „unknown op“ eines älteren Agenten), und schließt den Socket erst nach noch einmal so langer
  Stille (`connect._keep_alive`, `Connection.silence`, die 0 ist, solange ein Frame gehalten
  wird). Der Agent setzt dem Kern keine eigene Frist, er wartet einen angehaltenen Kanal also
  ebenfalls ab.
- **Ein langsamer Leser hält seine eigene Datei auf, und keine andere.** Jede Byte-Übertragung
  hat ihren eigenen Kredit: ein `read` nennt ein `window` (`MPA_CONNECT_STREAM_WINDOW`, 8 Frames
  zu 1 MB), der Agent schickt so viele und wartet dann, und der Kern sagt `more`, sobald sein Leser
  sie abnimmt (in halben Fenstern). Ein Frame hat im Kern also immer Platz, und die Schleife, die
  den Socket liest, wartet nie auf einen Leser (`channel._Transfer`). Ein Leser, der früh geht,
  sagt `cancel`, und der Agent hört auf, die Datei zu lesen. Ein Read darf einen Ausschnitt nennen
  (`offset`, `length`), den die Inhaltstür für jede Range-Anfrage nutzt
  (`PluginStorage.stream_range` → `SocketTransport.get_range`): eine Probe des ersten Bytes und ein
  fortgesetzter Abruf sind nicht mehr die ganze Datei.

  Die Begründung: alle Dateien eines Agenten kommen über einen Socket an, gelesen von einer
  Schleife. Mit Gegendruck auf dem Socket hielt ein Leser, der zurückfiel (ein Plugin, das zwischen
  zwei Reads beschäftigt war), diese Schleife an, und jede andere Übertragung mit ihr. Auf einer
  Maschine gemessen trägt der Kanal etwa 1 GB/s; ein langsamer Leser unter acht brachte ihn auf
  19 MB/s, und eine volle Neuanalyse von 12.128 Dateien wurde mit 10–28 MB/s gespeist, etwa 4 der
  Kerne des Clusters (2026-12-19). Mit Kredit je Übertragung lässt derselbe langsame Leser den
  Kanal bei etwa 1,1 GB/s. Mehr Sockets je Agent, größere Frames oder mehrere Instanzen über einer
  Freigabe waren nicht nötig.
- **Eine Revision ist undurchsichtig und keine Uhr.** blake2b-128 über die Größe und die ersten
  und letzten 64 KiB. Eine Kopie, die den Inhalt erhält, bleibt dieselbe Datei. Blind ist sie für
  eine Änderung mitten in einer Datei gleicher Größe; `hash: full` hasht alles.
- **Ein Pfad verlässt seine Source nicht**, auch nicht über einen Symlink.
- **Der Typ einer Datei ist eine Eigenschaft der Datei**, nicht des Rechners: verbreitete Endungen
  sind im Agenten fest zugeordnet, damit dieselbe Freigabe nicht je nach Registry eines Rechners
  anders im Bestand landet.
- **Nicht erreichbar ist nicht weg.** Fällt die Verbindung, behält die Plattform ihren Bestand und
  zeigt diese Dateien als vorübergehend nicht erreichbar. Beim Wiederverbinden läuft die
  Bestandsliste neu, weil dazwischen niemand zugesehen hat. Ein Neustart des Agenten nimmt nichts
  weg.

## Tests

```bash
cd rust/dir-agent
cargo test
```

`tests/agent.rs` prüft die Plattenseite (Angebote, Pfade, Rechte, Revisionen, welche Ereignisse
des Wächters zählen); `tests/channel.rs` prüft das Protokoll gegen einen echten Socket
(Handschlag, ein Ping, eine Bestandsliste über mehrere Frames, Bytes, eine Ablehnung, was der
Wächter meldet und dass ein Lesen keine Meldung ist).

Die Naht zum Kern sieht keine der beiden Suiten. Dafür, im Repo-Stamm:

```bash
uv run python tools/e2e_dir_agent.py          # Ende-zu-Ende-Prüfungen auf einem Wegwerf-Host
uv run python tools/e2e_dir_agent.py --keep   # zum Draufschauen stehen lassen
```

Das startet den Kern auf einer Wegwerf-Datenbank, baut eine Freigabe
(`tools/dir_agent_demo.py`: drei Verzeichnisse, je eine Einstellung) und geht durch, was ein
Mensch damit tut — von „ein Verzeichnis wird ein Projekt“ bis „ein Agent, der geht, nimmt nichts
mit“.

## Einen Agenten ausrollen

1. Die Plugin-Id in `syncAgents.agents` der Release eintragen (etwa `[dir]`); das Chart erzeugt
   ein Secret unter `agent-dir` und trägt es in `MPA_PLUGIN_SECRETS` ein.
2. Den Rechner des Agenten in `syncAgents.from` zulassen und den Agenten-Port erreichbar machen.
3. Auf dem Rechner: Binary installieren, die YAML mit `host: wss://<adresse>:<port>` schreiben und
   den Agenten als Dienst mit gesetztem `MPA_PLUGIN_SECRET` starten.

Mehrere Agenten dürfen sich ein Secret teilen; ihre `instance` entscheidet, welche Bindungen
wessen sind.
