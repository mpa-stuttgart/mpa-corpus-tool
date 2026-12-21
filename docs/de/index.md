---
layout: home

hero:
  name: MPA-Corpus
  text: Recherche in Prüfberichten, seitengenau belegt
  tagline: Ein Recherche-Assistent für den eigenen Betrieb, der einen Dokumentenbestand über eine Pipeline aus Plugins liest und Fragen mit Quellen beantwortet, die sich am belegenden Satz öffnen lassen.
  actions:
    - theme: brand
      text: Benutzerhandbuch
      link: /de/guide/
    - theme: alt
      text: Kernplattform
      link: /de/develop/
    - theme: alt
      text: Ein Plugin schreiben
      link: /de/plugins/

features:
  - title: Antworten mit Beleg
    details: Jede Aussage trägt ein Zitat. Eine Ziffer in der Antwort öffnet die zitierte Seite und markiert den Satz, auf dem die Aussage steht; ein zweites Modell prüft jeden zitierenden Satz gegen die Seite.
  - title: Eine Pipeline, kein Skript
    details: Dokumente werden von einer versionierten Pipeline aus Nodes geteilt, gelesen, beschrieben und eingebettet. Ein Run ist eine Version; offene Arbeit wird je Datei geführt, und wer einen Step ändert, rechnet nur neu, was davon abhängt.
  - title: Dateiunterstützung aus Plugins
    details: PDF, Bilder und Office-Dokumente übernehmen Plugins, die als eigene Dienste laufen. Der Kern öffnet kein Dateiformat; ein Dritter kann über einen kleinen, erklärten Contract eines hinzufügen.
  - title: Nichts verlässt das Haus
    details: Alle Modelle laufen auf lokalen Inferenzdiensten. Externe Modell-Endpoints werden abgelehnt, und die Bereitstellung schirmt jede Komponente hinter einer Deny-all-Netzwerkregel ab.
---
