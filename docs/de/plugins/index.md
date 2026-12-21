# Plugins

Ein Plugin bringt der Plattform eine neue Dateiart bei, einen neuen
Analyseschritt oder eine neue Art, etwas anzusehen. Jedes Dateiformat, das das
Werkzeug heute liest — PDF, Bilder, Word/PowerPoint/Excel —, kommt über ein
Plugin herein; die Engine selbst öffnet kein Dateiformat. Ein Plugin, das Sie
schreiben, geht durch genau dieselben Türen wie die mitgelieferten.

Dieser Abschnitt richtet sich an Dritte, die ein Plugin schreiben. Sie
brauchen zwei Pakete, und keines hängt von der Engine oder vom Backend ab:

| Paket | Sprache | Wofür |
| --- | --- | --- |
| `mpa_plugin_sdk` (`python/plugin-sdk`) | Python | Der Dienst: Manifest, Nodes, Handler, `POST /run`, Helper |
| `@mpa/plugin-sdk` (`js/plugin-sdk`) | TypeScript | Typen und Bauhilfen für ein optionales Browser-Modul |

## Was ein Plugin ist

Ein Plugin ist ein **eigener HTTP-Dienst**, der zwei Fragen beantwortet: *Was
trägst du bei?* (`GET /`, das Manifest) und *Wie geht eine Slice Arbeit?*
(`POST /run`). Alles andere — Adressen, Zugangsdaten, Planung,
Wiederholungen, Fingerprints, Speicher — gehört dem Kern (im SDK: Host).

Was ein Plugin beitragen kann, jeder Teil für sich optional:

- **Dateitypen** — welche Medientypen und Endungen es beansprucht
  (`plugin.file_type`), mit Symbol, und worin eine Datei dieser Art zerfällt
  (`subdivides=`).
- **Inhaltstypen** — Arten adressierbarer Teile, etwa eine Seite, eine Folie
  oder ein Abbildungsausschnitt (`plugin.content_type`). Jeder Teil wird ein
  *Item* im Korpus und lässt sich suchen und zitieren.
- **Pipeline-Nodes** — Schrittarten, die im Pipeline-Editor neben den
  eingebauten erscheinen (`@plugin.node`).
- **Renditions** — die ganze Datei noch einmal in anderer Form: das
  durchsuchbare PDF eines Scans, die `.docx` einer alten `.doc`
  (`node(renditions=)`, `plugin.rendition`).
- **Felder** — Tatsachen über eine Datei, etwa Verfasser oder Blattliste
  (`plugin.field` zusammen mit `node(attributes=True)`).
- **Zeichnungen** — ein Bild eines Items, auf Anfrage berechnet
  (`@plugin.media`).
- **Eine Browser-UI** — ein Viewer für seine Dateien und ein Embed für seine
  Items in einer Chat-Antwort (`plugin.ui`).
- **Storage** — Bytes halten, nach erklärter Regel (`plugin.storage`; siehe
  `examples/smallfiles`).

## Wie der Kern es findet

Die Bereitstellung nennt jedes Plugin und sein Secret in zwei
Umgebungsvariablen des Backends:

```bash
MPA_PLUGINS="pdf=http://pdf-plugin:8091,wordcount=http://wordcount:8090"
MPA_PLUGIN_SECRETS="pdf=…,wordcount=…"
```

Zwei Variablen mit Absicht: Das Inventar ist prüfbare Konfiguration, die
Secrets gehören in den Secret-Speicher der Umgebung. Das Plugin selbst liest
zwei eigene Variablen:

| Variable | Bedeutung |
| --- | --- |
| `MPA_HOST` | Wo der Kern dem Plugin Inhalte, Modelle und Renditions bereitstellt |
| `MPA_PLUGIN_SECRET` | Das gemeinsame Secret; geprüft bei jedem Aufruf außer `/healthz` und vom Plugin vorgezeigt, wenn es den Kern ruft |

Kein Plugin liest eine Variable des Kerns, und der Kern keine des Plugins.

## Lebenszyklus

```text
 Start des Kerns                  im Betrieb
 ---------------                  ----------
 GET /  (Manifest)  ---------->   POST /run       Slices Arbeit (NDJSON-Strom)
   Hauptversion des Contracts     GET /ready      was das Plugin gerade kann (alle 30 s)
   Digest gegen den Cache         POST /media     eine Zeichnung eines Items
   Namensräume vergeben           POST /rendition eine Form der Datei für einen Viewer
   freischalten oder begründet    GET /ui.js ...  das Browser-Modul, durchgereicht
   ablehnen
```

1. **Start.** Der Kern holt jedes Manifest einmal, prüft die Version des
   Contracts (eine andere Hauptversion wird abgelehnt), vergleicht den Digest
   des Manifests mit dem gespeicherten und registriert die Beiträge.
   Node-Arten heißen dann `<plugin>:<kind>` (`pdf:transcribe`), Inhaltstypen
   `<plugin>/<typ>` (`pdf/figure`). Das Präfix setzt der Kern; kein Plugin kann
   einen eingebauten Namen beanspruchen.
2. **Gespeichertes Manifest.** Das Manifest liegt in der Datenbank. Ein Plugin,
   das steht, legt den Korpus nicht still: Pipelines bleiben aus dem
   gespeicherten Manifest heraus offen und fingerprintbar; nur das Rechnen
   seiner Schritte wartet.
3. **Bereitschaft.** Sagt das Manifest `readiness`, fragt der Kern
   `GET /ready` (höchstens alle 30 s). Ein Schritt, der eine Fähigkeit
   `requires`, die das Plugin als fehlend meldet, wird mit dem Grund
   `not_ready` zurückgehalten.
4. **Arbeit.** Der Scheduler schickt Slices an `POST /run`. Das Plugin holt die
   Bytes, die es braucht, über den Kern zurück und antwortet je Item.
5. **Ablehnung.** Ein Manifest, dem der Kern nicht glaubt — verändert unter
   gleicher Version, falscher Contract, fehlende Abhängigkeit —, wird nicht
   freigeschaltet, und der Grund steht dort, wo ein Betreiber ihn sieht.

## Erklären, dann tun

Die Regel, die den ganzen Contract durchzieht: **Was ein Plugin tut, muss es
vorher im Manifest erklärt haben, und Unerklärtes wird abgelehnt.**

| Sie tun | Sie müssen erklärt haben |
| --- | --- |
| Ein Item über den Port `empty` ausgeben | `outputs=("out", "empty", "error")` am Node |
| Ein Item vom Typ `paragraph` erzeugen | `content_type(id="paragraph", …)` und `output_type="paragraph"` |
| Einem Item einen Locator geben | die Locator-Schlüssel an seinem Inhaltstyp |
| Eine Rendition schreiben | `renditions=("searchable",)` am Node |
| Eine Tatsache über eine Datei sagen | `plugin.field("author")` und `attributes=True` am Node |
| Eine Lesung eines Teils anbieten | `text=True` am Node |
| Ein Modell ausgeben | `model_param=` am Node |
| Ein installiertes Programm brauchen | `requires=` am Node und einen `@plugin.readiness`-Bericht |

Der Grund ist immer derselbe: Der Kern muss *vor jedem Lauf* sagen können,
was ein Graph tun wird — ihn zeichnen, fingerprinten, vor einem fehlenden
Zweig warnen, ihn mit Begründung anhalten. Ein Schritt, der etwas Unerklärtes
tut, ist einer, den der Betreiber weder sieht noch anhalten oder erklären
kann.

## Grundsätze, die man früh kennen sollte

- **Bytes reisen nie in einer Anfrage.** Ein Run trägt Kennungen und eine
  `content_url`; `step.fetch(item)` holt die Datei über den Kern, mit dem
  eigenen Secret des Plugins. Der Kern ist die eine Stelle, an der über den
  Zugang zu einem vertraulichen Bestand entschieden wird.
- **Modelle nur über den Kern.** Ein Schritt gibt ein Modell mit
  `step.chat()` aus, nie über einen eigenen Endpoint. Siehe
  [Kern-Dienste](./host-services).
- **Die Version gehört zum Fingerprint.** Wer ändert, was ein Schritt tut,
  ändert seine Version. Siehe
  [Der Plugin-Contract](./contract#versionen-und-fingerprints).
- **Der Kern teilt keine Datei.** Wer eine Dateiart beansprucht, teilt sie,
  und eine Datei wird genau einmal geteilt.
- **Nicht erreichbar ist nicht gescheitert.** Ein Plugin, das neu startet,
  hält seinen Schritt an; es markiert nie Items als endgültig gescheitert.

## Referenz-Plugins

Vier Plugins werden mit dem Werkzeug ausgeliefert und halten sich an genau
die Regeln, die für Dritte gelten. Sie sind die besten Vorlagen:

| Plugin | Beansprucht | Besonderheiten |
| --- | --- | --- |
| `pdf` | `application/pdf` | Seiten, Abbildungsausschnitte, OCR-Rendition, Layoutblöcke, Transkription mit Modell, der PDF-Leser |
| `image` | PNG, JPEG, TIFF, BMP, GIF, SVG | die kleinste nützliche Plugin-UI; ein Bild wird gelesen, indem man es ansieht |
| `office` | `.docx`, `.docm`, `.doc`, `.pptx`, `.ppt`, `.xlsx`, `.xls` | Abschnitte, Folien, Blätter; alte Formate wandelt ein Helper ohne Netz um |
| `plaintext` | `.txt`, `.md`, `.markdown` | Abschnitte, nach Zeilenbereich adressiert; ein Leser, der eine große Datei nach Bytebereichen holt |

Siehe [Referenz-Plugins](./reference-plugins).

## Wie es weitergeht

- [Schnellstart](./quickstart) — das Beispiel `wordcount` bauen und
  registrieren.
- [Der Plugin-Contract](./contract) — jede Erklärung und das
  `/run`-Protokoll.
- [Kern-Dienste](./host-services) — Inhalte holen, Modelle, Renditions,
  Sonden.
- [Helper](./helpers) — nicht vertrauenswürdige Konverter ohne Netz betreiben.
- [Plugin-UIs](./ui) — Viewer und Embeds im Browser.
