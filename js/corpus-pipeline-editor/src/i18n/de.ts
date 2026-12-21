/**
 * The editor's own strings — the canvas, the inspector, the run ledger, the
 * review dialog.
 *
 * Its own catalogue rather than keys in the host's: the host merges these into
 * its messages, so a text can be overridden there, and an application that does
 * not mount the editor does not carry 500 strings it never renders.
 *
 * German is content, not code (project rule): the interface language of the
 * MPA. Every key exists in both locales — `i18n.test.ts` next door is the guard.
 */
export default {
    pipeline: {
        title: "Analyse-Pipeline",
        /** Die geführte Tour durch diese Fläche. Sie liegt hier und nicht im
         *  Katalog der Anwendung, weil dieser hier über jenen gelegt wird
         *  (i18n/messages.ts): eine `tours`-Gruppe hier würde die der Anwendung
         *  nicht ergänzen, sondern ersetzen. Der Schritt-Katalog nennt diesen
         *  Ort als `keyBase`. */
        tour: {
            title: "Die Analyse-Pipeline",
            hint: "Vom Baustein zum übernommenen Datensatz",
            step: {
                palette: {
                    title: "Die Palette",
                    body: "Jeder Baustein hier wird als Karte auf die Leinwand gezogen. Was ein Plugin mitbringt, steht in einem eigenen Block.",
                },
                help: {
                    title: "Wie die Leinwand funktioniert",
                    body: "Karten, Ports, Linien, Abzeichen — und die eine Regel, die man nicht raten kann: welche Linie einem Schritt seine Gegenstände bringt und welche ihn nur grundiert. Das steht hier, gezeichnet statt beschrieben.",
                },
                inspector: {
                    title: "Was ein Schritt tut",
                    body: "Am Knoten selbst, nicht in einer Einstellungsseite: Modell, Prompt, Vorgaben, und was der Schritt über eine Datei zu wissen erklärt.",
                },
                version: {
                    title: "Speichern oder neuer Lauf",
                    body: "Der Editor schreibt den Entwurf von selbst; gerechnet wird ein Lauf. „Speichern“ übernimmt den Entwurf in den Lauf der Pipeline (den Datensatz, sonst den neuesten): er rechnet nach, was sich geändert hat, und verwirft, was nur der alte Graph brauchte. „Neuer Lauf“ startet ihn daneben, und der alte behält seinen Stand.",
                },
                cost: {
                    title: "Was es kosten wird",
                    body: "Vor dem Start eine Schätzung, je Schritt, über die Dateien in ihrem Analyse-Umfang — daneben die Obergrenze, als wollte jede Datei jeden Schritt. Ein Graph, der drei Modellschritte über den ganzen Bestand legt, sagt das hier und nicht erst morgen früh.",
                },
                dataset: {
                    title: "Einen Lauf übernehmen",
                    body: "Der Stern macht einen Lauf zum Datensatz: ab dann liest jede Suche und jede Recherche daraus. Auch ein noch laufender ist übernehmbar — was schon fertig ist, ist schon benutzbar.",
                },
            },
        },
        primary: "Datensatz",
        steps: "Schritte",
        palette: "Bausteine",
        tidy: "Anordnen",
        // The dialog primitives of this package (ui/dialog): the close
        // control's accessible name. Shadcn ships it as an English literal.
        dialog: {
            close: "Schließen",
        },
        controls: {
            tidy: "Automatisch anordnen",
            zoomIn: "Vergrößern",
            zoomOut: "Verkleinern",
            fit: "Alles einpassen",
            lock: "Knoten festsetzen",
            unlock: "Knoten freigeben",
        },
        helpLabel: "Wie dieser Editor funktioniert",
        // Bildunterschriften, keine Absätze: jede Zeile steht neben dem Ding,
        // von dem sie redet (siehe EditorHelp.vue).
        help: {
            place: "Ein Baustein aus der Liste anklicken legt eine Karte auf die"
                + " Fläche. Ziehen verschiebt sie, die Nadel hält alle fest.",
            connect: "Ausgang rechts an Eingang links. Auf jedem Abschnitt der"
                + " Linie liegt ein Griff: ziehen verschiebt ihn, am Knoten"
                + " knickt die Linie dort ab, Doppelklick setzt sie zurück,"
                + " am Ende ziehen hängt sie um.",
            ports: "Eine Linie läuft von einem Ausgang zu einem Eingang. Hat"
                + " ein Schritt mehr als einen, stehen sie auf der Karte, und"
                + " woran die Linie andockt, ist das, was sie liefert: ein"
                + " Metadatenschritt nimmt am einen Eingang seine Elemente"
                + " entgegen und am anderen die Elementtexte davon.",
            badge: "Das Abzeichen nennt, was ein Element dieses Schritts ist."
                + " Das beantwortet der Graph, nicht der Schritt: derselbe"
                + " Beschreibungsschritt ist unter dem einen Zweig eine"
                + " Abbildung und unter dem anderen eine Fotografie.",
            path: "Eine Karte anzuklicken zeigt, woher ihre Elemente kommen —"
                + " zurück bis zu dem Schritt, der sie gemacht hat.",
            draft: "Gespeichert werden muss nichts: der Entwurf wird beim"
                + " Bearbeiten geschrieben. Was die Maschine rechnet, ist eine"
                + " Version, die man startet.",
            keys: "Entfernt die ausgewählte Karte, nimmt die letzte Änderung"
                + " zurück.",
            keyDelete: "Entf",
            keyUndo: "Strg+Z",
        },
        fallbackBadge: "Endpunkt — Fallback-Elementtext",
        /** Der Analyse-Umfang: wofür eine Datei analysiert wird
         *  (`mpa_corpus.aspects`). Ein Aspect am Knoten ist ein DECKEL — der
         *  Knoten ist dafür und für nichts sonst —, ein geerbter kommt von dem,
         *  was er füttert. Beide werden gezeichnet, aber verschieden: den einen
         *  hat jemand gesetzt und kann ihn hier wegnehmen, der andere ist der
         *  Schluss, den der Graph zieht. */
        aspects: {
            title: "Analyse-Umfang",
            capHint: "Ein Aspect hier ist ein DECKEL: der Schritt ist dann dafür und für nichts sonst und erbt nicht mehr von dem, was er füttert.",
            inheritedNote: "Geerbt: {aspects}. Der erste Aspect hier ERSETZT das — der Schritt erbt danach nicht mehr.",
            declared: "Dieser Schritt läuft nur für Dateien, die „{aspect}\u201c verlangen — hier gesetzt.",
            inherited: "Geerbt von dem, was dieser Schritt füttert: „{aspect}\u201c. Nicht hier gesetzt und hier nicht wegzunehmen.",
            always: "Läuft für jede Datei — kein Aspect hält diesen Schritt zurück.",
            preview: "Umfang-Vorschau",
            previewing: "{runs} von {total} laufen",
            previewHint: "Was liefe, wenn eine Datei genau das verlangt? Die Karte blendet ab, was dann nicht läuft.",
            nothing: "Nichts",
            everything: "Alles",
            stop: "Vorschau beenden",
            textChannel: "Text veröffentlichen für",
            vectorChannel: "Vektor zusätzlich berechnen für",
            vectorFollows: "Leer: der Vektor entsteht überall, wo der Text veröffentlicht wird.",
            vectorNarrows: "Der Vektor entsteht nur, wo die Datei eine dieser Stufen will UND der Text veröffentlicht wird.",
            picker: "Aspects wählen",
            pickerHint: "Was liefe, wenn eine Datei genau das verlangt?",
            state: {
                runs: "läuft",
                off: "aus",
                always: "immer",
            },
            /** Die dritte Farbe ist die, auf die es ankommt: ein Knoten, den
             *  kein Aspect hält, kostet gleich viel, was auch gewählt wird. Das
             *  sind die, die jemand zu annotieren vergessen hat. */
            alwaysHint: "Läuft unabhängig von der Auswahl. Diese Schritte kosten in jedem Fall — hier steht, was eine Auswahl NICHT spart.",
            pending: "{count} offen",
            unserved: "Niemand erschliesst: {aspects}",
            uncovered: "Der Zulauf deckt nicht ab: {aspects}",
        },
        levels: {
            configure: "Stufen bearbeiten …",
            title: "Analyse-Stufen",
            intro: "Jede Stufe ist ein Aspect, den Schritte der Pipeline erschließen. Vorhaben,"
                + " Ordner und Dateien wählen eine oder mehrere davon, in dieser Reihenfolge"
                + " angeboten; \u201eAlles\u201c steht immer dabei. Die Liste gilt für die ganze"
                + " Installation. Umbenennen ändert keine Datei.",
            loading: "Wird geladen …",
            order: "Stufen in der angebotenen Reihenfolge",
            dragHint: "Ziehen ändert die Reihenfolge (Alt+Pfeiltaste ebenso)",
            aspect: "Aspect",
            notServed: "Hier nicht angeboten",
            notServedHint: "Kein Schritt dieser Pipeline erschließt diesen Aspect. Die Stufe bleibt"
                + " gespeichert, wird im Umfang aber erst angeboten, wenn ein Schritt ihn bedient.",
            nameDe: "Name (Deutsch)",
            nameEn: "Name (Englisch)",
            hintDe: "Beschreibung (Deutsch)",
            hintEn: "Beschreibung (Englisch)",
            add: "Erschlossen, noch ohne Stufe:",
            remove: "Stufe entfernen",
            removeHint: "Der Aspect bleibt wählbar, dann unter seinem eigenen Namen und ohne"
                + " Beschreibung.",
            empty: "Keine Stufen. Im Umfang stehen dann die Aspects unter ihren eigenen Namen.",
            reset: "Standard wiederherstellen",
            resetHint: "Die mitgelieferten Stufen übernehmen. Gespeichert wird dann nichts Eigenes,"
                + " und künftige Änderungen der Vorgabe gelten automatisch.",
            cancel: "Abbrechen",
            save: "Speichern",
            problem: {
                badName: "Das ist kein möglicher Name für einen Aspect.",
                twice: "Dieser Aspect hat schon eine Stufe.",
            },
        },
        fallbackHint:
            "Endpunkt: Der Text wird gespeichert, aber nicht projiziert und"
            + " nicht eingebettet — Referenz und Rückfalloption.",
        empty: "Noch keine Pipeline angelegt.",
        openEditor: "Im Pipeline-Editor öffnen",
        autosave: {
            error: "nicht gespeichert",
        },
        undo: "Rückgängig (Strg+Z)",
        redo: "Wiederholen (Strg+Umschalt+Z)",
        start: "Starten",
        startHint: "Von jetzt an rechnet die Maschine diesen Graphen",
        newRun: "Neuer Lauf",
        newRunHint: "Startet den Entwurf als eigenen Lauf — der bisherige behält seinen Stand",
        inherits: {
            title: "Diese Gruppe rechnet mit der Standard-Pipeline",
            body: "Ihre Projekte werden mit der Standard-Pipeline analysiert, und Recherchen lesen deren Datensatz; jede Änderung an ihr erreicht auch diese Gruppe. Eine eigene Pipeline beginnt als Kopie davon — was beide gemeinsam haben, wird nicht neu gerechnet — und folgt der Standard-Pipeline danach nicht mehr.",
            makeOwn: "Eigene Pipeline anlegen",
        },
        inherit: {
            action: "Zur Standard-Pipeline zurück",
            title: "Zur Standard-Pipeline zurück?",
            hint: "Die eigene Pipeline dieser Gruppe und ihre Läufe werden gelöscht; ihre Projekte analysiert danach die Standard-Pipeline, und Recherchen lesen deren Datensatz. | Die {n} eigenen Pipelines dieser Gruppe und ihre Läufe werden gelöscht; ihre Projekte analysiert danach die Standard-Pipeline, und Recherchen lesen deren Datensatz.",
        },
        tags: {
            button: "Modell-Tags",
            hint: "Namen für Modelle, die man an einer Stelle umstellt — ohne neu zu rechnen",
            title: "Modell-Tags",
            intro: "Ein Schritt, der einen Tag statt eines Modells nennt, rechnet mit dem Modell, auf das der Tag zeigt. Einen Tag umzustellen ändert jeden solchen Schritt auf einmal und rechnet nichts neu: was schon gerechnet ist, bleibt, was ab jetzt gerechnet wird, nimmt das neue Modell. Für Einbettungsmodelle gibt es keine Tags — ein Vektorraum ohne Neuberechnung umgestellt würde zwei mischen.",
            empty: "Noch kein Tag angelegt.",
            group: "Tags",
            pointsAt: "zeigt auf {model}",
            name: "Name des Tags",
            namePlaceholder: "default-vlm",
            model: "Modell",
            pick: "Modell wählen",
            add: "Tag hinzufügen",
            remove: "Tag entfernen",
            cancel: "Abbrechen",
            save: "Speichern",
            readOnly: "Tags gelten für alle Gruppen und werden vom globalen Admin gepflegt.",
            badName: "„{name}“ ist kein gültiger Name (Buchstaben, Ziffern, -, _, ., :)",
            twice: "„{name}“ steht zweimal da",
            noModel: "„{name}“ zeigt auf kein Modell",
        },
        save: {
            label: "Speichern",
            hint: "Übernimmt den Entwurf in Lauf {n}: er rechnet nach, was sich geändert hat, und verwirft, was nur der alte Graph brauchte",
            hintDataset: "Übernimmt den Entwurf in den Datensatz (Lauf {n}): er rechnet nach, was sich geändert hat, und verwirft, was nur der alte Graph brauchte — bis dahin fehlt den Recherchen, was neu gerechnet wird",
            none: "Diese Pipeline hat noch keinen Lauf",
            upToDate: "Gespeichert",
        },
        dataset: {
            is: "Datensatz",
            use: "Als Datensatz",
            isCurrent: "Recherchen lesen den neuesten Lauf dieser Pipeline",
            hint: "Recherchen lesen ab jetzt Lauf {n} dieser Pipeline",
            unpinned: "Dieser Lauf hält keinen Datensatz",
            none: "Diese Pipeline hat noch keinen Lauf",
        },
        cost: "Was kostet das?",
        costLoading: "wird gerechnet …",
        costNone: "Keine Änderung — alle Schritte behalten ihren Fingerprint, es wird nichts neu gerechnet.",
        costScope: "Gezählt über die Dateien in ihrem Analyse-Umfang: das wirksame Gate jedes Schritts (erklärt oder geerbt von den Schritten, die er speist) gegen die Aspects, die die Dateien wollen, ohne pausierte Projekte. Verzweigungen eines Routers sind nicht berücksichtigt.",
        costItems: "{n} neu zu rechnen",
        costUpTo: "höchstens {n} ohne Umfang",
        costCounting: "wird gezählt …",
        costModel: "gibt ein Modell aus",
        costSummary: "{n} Elemente im Analyse-Umfang, davon {steps} Schritte mit Modell. Alte Ergebnisse bleiben erhalten, bis keine Pipeline sie mehr braucht.",
        costUpper: "Obergrenze, als wollte jede Datei jeden Schritt: {n} Elemente.",
        costPending: "Wird noch gezählt — die Zahlen sind unvollständig und ergänzen sich von selbst.",
        newName: "Name der neuen Pipeline",
        newDefault: "{name} (Kopie)",
        newFirst: "Neue Pipeline",
        newStart: "Womit beginnt sie?",
        newCopy: "Kopie von \u201e{name}\u201c",
        newCopyPrimary: "Kopie der primären Pipeline",
        newCopyHint: "Jeder Schritt, den beide behalten, wird übernommen und"
            + " nicht neu gerechnet.",
        newEmpty: "Leer",
        newEmptyHint: "Ohne einen Schritt — der Graph entsteht hier im Editor.",
        newCreate: "Pipeline anlegen",
        cancel: "Abbrechen",
        add: "Pipeline hinzufügen",
        // Was mit einer Pipeline verschwindet, steht im Dialog — nicht im
        // Fehler, den der Server danach schickt.
        remove: {
            action: "Pipeline löschen",
            title: "\u201e{name}\u201c löschen?",
            hint: "Ihre Läufe gehen mit, und alles, was nur ihre Schritte"
                + " erzeugt haben. Was eine andere Pipeline noch nutzt, bleibt.",
            primary: "Die primäre Pipeline lässt sich nicht löschen — erst eine"
                + " andere zur primären machen",
            last: "Die letzte Pipeline lässt sich nicht löschen",
            none: "Keine Pipeline ausgewählt",
        },
        select: "Pipeline auswählen",
        // Ein Plugin bringt seine Schritte mit — und nimmt sie wieder mit.
        pluginBadge: "Plugin",
        pluginVersion: "Aus einem Plugin, Stand {version}",
        group: {
            ingest: "Erschließung",
            detect: "Erkennung",
            model: "Modelle",
            flow: "Ablauf",
            projection: "Veröffentlichung",
            embed: "Einbettung",
        },
        // What a step hinterlässt, und wer es liest.
        writes: {
            title: "Schreibt",
            derived: "abgeleitet — wartet auf eine Veröffentlichung",
            projection: "veröffentlicht — Suche und Zitate dieses Datensatzes"
                + " lesen genau das",
            live: "veröffentlicht, ohne ein Veröffentlichungsschritt zu sein",
            text: "Elementtext",
            blocks: "Layoutblöcke",
            statement: "Aussage über ein Bild",
            items: "Elemente",
            attributes: "Merkmale der Datei",
            vectors: "Textvektoren",
            visual_vectors: "Bildvektoren",
            semantics: "Blockbeziehungen",
            graph: "Kapitel und Evidenzeinheiten",
            metadata: "Berichtsmetadaten",
            blob: "Dateien im Blob-Speicher",
            rendition: "Variante der ganzen Datei",
            file_columns: "Spalten an der Datei",
            project_name: "Name des Vorhabens",
        },
        // Stellen, an denen der Graph etwas rechnet, das niemand liest.
        warning: {
            title: "Wird nicht weiterverwendet",
            port_unwired: "Am Eingang „{port}“ kommt nichts an — ohne ihn weiss dieser Schritt nicht, woran er arbeitet.",
            vision_at_lowest_level: "Läuft auch auf der Stufe „{level}“, und dort sieht kein Modell ein Bild. Den Schritt auf die Stufen darüber begrenzen.",
            never_projected: "Schreibt {writes}, aber kein {needs} liegt dahinter: das Ergebnis wird nie veröffentlicht.",
            unread_vectors: "Vektoren über {item_type} — diesen Typ liest kein Abrufweg.",
            items_unused: "Erzeugt {item_type}, und nichts dahinter wertet sie aus.",
            decision_unused: "Entscheidet, und nichts dahinter handelt danach.",
            two_subdivisions: "Teilt Dateien in {item_type}, ein anderer Schritt in {others} — eine Datei wird einmal geteilt, sonst steht dieselbe Stelle zweimal im Index.",
            failingTitle: "Wird scheitern",
            model_tag_unknown: "Der Tag {tag} ist nicht angelegt.",
            model_unregistered: "Das Modell {model} zeigt auf den Dienst {slug}, den weder der Orchestrator kennt noch eine eigene Adresse nennt.",
            model_unserved: "Das Modell {model} ist keinem Dienst zugeordnet.",
            model_not_served: "Der Dienst {slug} bietet das Modell {model} nicht an, sondern: {served}.",
        },
        // Node kinds carry dots ("embed.items"); vue-i18n resolves dotted keys
        // as paths and would never find them, so the catalogue keys use
        // underscores and the lookup translates (see useNodeLabel).
        edge: {
            incompatible: "Diese Verbindung geht nicht: ein Schritt über {from} kann einen Schritt über {to} nicht speisen — keiner der beiden Typen enthält den anderen.",
        },
        node: {
            running: "läuft gerade",
            pending: "{n} offen",
            source_documents: "Dokumente",
            store_item: "Element veröffentlichen",
            route_rule: "Regel-Verzweigung",
            route_file: "Dateiart-Weiche",
            vision_structure: "Strukturextraktion",
            vision_describe: "Abbildung beschreiben",
            vision_analyze: "Seite tief lesen",
            llm_extract: "Metadaten extrahieren",
            llm_classify: "Einstufung",
            llm_review: "Qualitätsanalyse",
            llm_crosscheck: "Plausibilitätsprüfung",
            merge: "Zusammenführen",
            human_review: "Menschliche Prüfung",
            human_attributes: "Merkmale menschlich prüfen",
            text_compose: "Elementtexte zusammenführen",
            text_chunk: "Text in Passagen schneiden",
            read_pair: "Elementtext bilden",
            docgraph_link: "Blöcke semantisch verknüpfen",
            docgraph_assemble: "Dokumentgraph zusammensetzen",
            embed_evidence: "Evidenzeinheiten einbetten",
            embed_visual: "Bilder visuell einbetten",
            attr_regex: "Aus dem Dateinamen lesen",
            attr_lookup: "In einem Verzeichnis nachschlagen",
            attr_derive: "Merkmal aus einem Merkmal ableiten",
            store_attributes: "Merkmale übernehmen",
        },
        // ONE line each: what the step does. This is a hover tooltip on a card
        // and on a palette row, so it is a label, not a paragraph — the long
        // version lives in `detail` below, where the inspector has room for it
        // (2026-09-02: the tooltips were far too long). Same underscore
        // keys as `node` (dots would be resolved as paths, see useNodeLabel).
        desc: {
            source_documents: "Der Einstieg: alle abgelegten Dateien. Von hier verzweigt die Pipeline.",
            store_item: "Veröffentlicht den geltenden Elementtext und bettet ihn als Vektor ein.",
            route_rule: "Verzweigt ohne Modell, nach messbaren Fakten des Elements.",
            route_file: "Schickt jede Datei in den Zweig, der zu ihrer Art gehört.",
            vision_structure: "Liest Achsen, Einheiten, Legenden und Tabellenzellen einer Abbildung als Rohtext.",
            vision_describe: "Ein Sehmodell beschreibt die Abbildung in ein bis drei Sätzen.",
            vision_analyze: "Ein Sehmodell liest die ganze Seite: Diagramme, Tabellen, Fotos — als eigenes Item neben dem Text.",
            llm_extract: "Liest die Merkmale eines Berichts aus Deckblatt und Zusammenfassung.",
            llm_classify: "Stuft jedes Element in eine frei definierte Kategorie ein.",
            llm_review: "Prüft die vorhandene Beschreibung am Bild und gibt sie korrigiert zurück.",
            llm_crosscheck: "Ein zweites Modell beschreibt unabhängig — einig oder Widerspruch.",
            merge: "Führt Zweige zusammen — reine Topologie, kein Rechenschritt.",
            human_attributes: "Ein Mensch bestätigt oder korrigiert, was die Analyse über eine Datei sagt.",
            human_review: "Ein Mensch prüft die Aussage zu einem Element — die Pipeline wartet nicht.",
            text_compose: "Führt die Elementtexte mehrerer Zweige zu einem je Teil zusammen.",
            text_chunk: "Schneidet den Elementtext eines Teils in überlappende Passagen — die Sucheinheit des Lehrbuch-RAG.",
            read_pair: "Macht aus einem Teil und einem Text einen Elementtext"
                + " — wenn die beiden von verschiedenen Schritten kommen.",
            docgraph_link: "Verbindet die Blöcke einer Seite: Überschriften, Unterschriften, Verweise.",
            docgraph_assemble: "Setzt Kapitel und Belegstellen eines Berichts zusammen, ohne Modell.",
            embed_evidence: "Bettet jede Belegstelle ein — der feine Suchkanal zwischen Seite und Satz.",
            embed_visual: "Bettet ein Item als Bild ein — findet ein Diagramm über das, was es zeigt.",
            attr_regex: "Liest Merkmale aus dem Dateinamen, je Zeile ein regulärer Ausdruck.",
            attr_lookup: "Schlägt eine Datei in einem Verzeichnis nach und übernimmt dessen Spalten.",
            attr_derive: "Rechnet Merkmale aus Merkmalen — ein Jahr aus einem Datum etwa.",
            store_attributes: "Schreibt die geltenden Merkmale dorthin, wo Suche und Filter sie lesen.",
        },
        // The same steps at length, with the example: shown in the inspector,
        // which is open because somebody is configuring this step. A kind with
        // nothing more to say than its one line has no entry here.
        detail: {
            source_documents: "Der Einstieg: alle im Blob-Speicher abgelegten Berichts-PDFs. Kein eigener Rechenschritt — von hier verzweigt die Pipeline.",
            store_item: "Projektion: schreibt den Elementtext des Vorrangs — bei einer Seite ihren Text, bei einer Abbildung die Beschreibung (menschliche Entscheidung vor Qualitätsanalyse vor Erstinterpretation) — nach item_text und in den Volltextindex (FTS), und bettet genau diesen Text als Vektor ein (L2-normiert), die Grundlage der semantischen Suche. Einmal je Element-Typ: Suche und Zitate lesen genau diesen einen Elementtext, und der Vektor steht unter demselben Schlüssel wie der Text, aus dem er gemacht ist. Elemente unter „Mindestzeichen“ werden veröffentlicht und nicht eingebettet; ohne „Einbetten“ entsteht gar kein Vektor.",
            route_rule: "Deterministische Verzweigung ohne Modell: Regeln über messbare Fakten des Elements (Tabelle?, Ziffernanteil, Textlängen). Beispiel: has_table == 1 → Ausgang „zahlenkritisch“ — spart die teure Modellrunde.",
            route_file: "Deterministische Weiche eine Ebene höher: schickt jede DATEI in den Zweig, der zu ihrer Art gehört. Eine Tabelle über einen Fakt — plugin (wer die Art beansprucht: „image“, „pdf“), content_type oder extension —, jeder Wert zu genau einem Ausgang, ohne Reihenfolge; was kein Wert nennt, geht nach „other“. Ein Schritt darunter ist nach seinem Ausgang geschlüsselt, ein neuer Wert rechnet also nur den Zweig neu, in den er geht. Beispiel: plugin image → Ausgang „bild“. Ordner sind außer Reichweite.",
            vision_structure: "Strukturextraktion je Abbildung (Task-Modell, z. B. PaddleOCR-VL): liest Achsen, Einheiten, Legenden und Tabellenzellen als Rohtext. Grundierung für die Beschreibung — keine Interpretation.",
            vision_describe: "Erstinterpretation: ein Vision-Modell beschreibt den Crop knapp (1–3 Sätze), gestützt auf Bildunterschrift, Verweissätze, Seitentext und ggf. Strukturdaten. Beispiel: „Bild 12: Härteverlauf quer zur Schweißnaht, HV10, 1.4301.“",
            vision_analyze: "Tiefenlesung: ein Vision-Modell sieht die ganze Seite als Bild und bekommt dazu den Elementtext der Seite als verbindliche Quelle für Zahlen und Bezeichnungen. Es liefert Markdown unter festen Überschriften — Aufbau, Tabellen, Diagramme (Achsen, Kurven, abgelesene Werte, Ablesegenauigkeit), Fotos (Befunde mit Lage), Bezüge, Unsicher — und das Ergebnis wird ein EIGENES Item unter der Seite (Tiefenlesung), nie ihr Elementtext: die Textebene bleibt der Seitentext. Ein Treffer in der Tiefenlesung wird an der Seite gemeldet. Teuer — eine GPU-Runde je Seite; Aspect „full“ empfohlen.",
            llm_extract: "Metadaten je Bericht: Kunde, Prüfdatum, Prüfgegenstand, Werkstoffe, Verfahren, Normen und Kurzzusammenfassung — aus Deckblatt und Zusammenfassung, validiert gegen das Vokabular. Wartet, bis ALLE Seiten des Berichts ihren Elementtext haben.",
            llm_classify: "Einstufung mit frei definierten Ergebnissen: das Modell antwortet mit GENAU einer Kennung, Unlesbares geht sichtbar nach „sonst“. Beispiel: einfach | schwierig | zahlenkritisch.",
            llm_review: "Qualitätsanalyse: sieht Crop UND bisherige Beschreibung und gibt die korrigierte Beschreibung zurück (Achsen, Einheiten, Werkstoffbezeichnungen, Kennwerte). Braucht ein Vision-fähiges Modell — ihr Elementtext hat Vorrang vor der Erstinterpretation.",
            llm_crosscheck: "Unabhängige Gegenprüfung durch ein ANDERES Modell: beschreibt den Crop, ohne die bisherige Beschreibung zu sehen; ein Text-Abgleich entscheidet danach „einig“ oder „Widerspruch“. Die eigene Beschreibung ist Prüfmaterial und wird nie projiziert oder eingebettet.",
            human_attributes: "Dieselbe Prüfung über eine DATEI: was die Analyse über einen Bericht sagt, bestätigt oder korrigiert von einem Menschen. Eine Korrektur wird unter diesem Schritt gespeichert und gilt, weil sie am nächsten steht; Bestätigen speichert nichts — es hält fest, dass jemand hingesehen hat.",
            human_review: "Entscheidet jedes Element sofort nach der Vorgabe und lässt die Entscheidung offen: die Pipeline läuft weiter, und was noch niemand angesehen hat, steht in der Warteschlange. Eine Person übernimmt, korrigiert oder verwirft später — und weil das neue Daten sind, wird alles darunter für dieses Element neu gerechnet. Zur Vorgabe gehört ausdrücklich KEINE Aussage: das Element behält den besten Elementtext, den es ohnehin hat.",
            read_pair: "Ein Elementtext ist ein Teil und ein Text. Meistens schreibt derselbe Schritt beides, dann braucht es diesen hier nicht. Kommen die Wörter von einer anderen Ebene, setzt er die beiden zusammen — und welche der drei Arten es ist, sagt das Verhältnis der Typen: derselbe Typ wird übernommen, ein Typ darunter wird aus seinen Stücken zusammengesetzt (Layoutblöcke zu einer Seite), ein Typ darüber wird geerbt (die Seite als Elementtext der Abbildungen darauf). Elemente, zu denen es keine Wörter gibt, verlassen ihn über „leer“ statt mit einem leeren Elementtext — eine leere Zeile verdeckt sonst den Schritt darunter.",
            text_compose: "Führt die Elementtexte der Zweige zu EINEM Elementtext je Seite zusammen (nächster vorhandener gewinnt). Alles Nachgelagerte — Metadaten, Grundierung, Seitenvektoren, Projektion — liest genau diesen einen.",
            text_chunk: "Schneidet den Elementtext eines Teils ohne Modell in Passagen von einigen hundert Wörtern (Absatzgrenze vor Satzgrenze vor hartem Schnitt, mit Überlappung; ein kurzer Rest geht zur vorigen Passage). Jede Passage ist ein Element unter dem Teil (mpa/passage), wörtlich und nie umgeschrieben, mit einer Kontextzeile (Bericht, Seite, nächste Überschrift) als Beschriftung, die „Element veröffentlichen“ zusammen mit dem Text einbettet. Ein Treffer wird an der Seite gemeldet; die Seite trägt den Volltext, die Passage den Vektor. Schneidet neu, sobald der Elementtext des Teils sich ändert.",
            docgraph_link: "Ein Vision-Modell sieht Seitenbild + Blockverzeichnis und VERBINDET die vorhandenen Blöcke: Überschrift-Ebenen, Unterschrift↔Abbildung, Text↔Tabelle (deutet/beziffert/verweist), Sinneinheiten, Seitenumbruch-Fortsetzung. Es erfindet keinen Text — nur IDs und Beziehungen, gegen das Verzeichnis validiert.",
            docgraph_assemble: "Deterministische Zusammensetzung je Bericht (ohne Modell): Kapitelbaum, Evidenzeinheiten (auch über Seitengrenzen), Tabellenzeilen bei verlässlichem Raster, Formeln. Quelltext und angereicherter Kontext werden GETRENNT gespeichert; jede Einheit bleibt auf Blöcke, Seiten und Bounding-Boxes rückführbar.",
            embed_evidence: "Bettet je Evidenzeinheit den wörtlichen Quelltext (plus getrennt gespeichertem Kontext) ein — der feine Suchkanal zwischen Seite und Satz; der Seitenvektor bleibt als Recall-Backstop. Arbeitet berichtsweise.",
            embed_visual: "Bettet jedes Item, zu dem es ein Bild gibt, als dieses Bild ein — den Crop aus einem Bericht, die Fotografie, die als eigene Datei kam. Findet ein Diagramm über das, was es ZEIGT, ergänzend zur eingebetteten Beschreibung.",
            attr_regex: "Liest Merkmale aus dem Namen der Datei — je Zeile ein regulärer Ausdruck; benannte Gruppen werden zu Merkmalen, oder die Zeile setzt ein Merkmal auf einen festen Wert. Die Reihenfolge entscheidet: der erste Treffer je Merkmal gewinnt. Beispiel: „881234_Abschlussbericht_1998.pdf“ → Nummer 881234, Art Abschlussbericht, Jahr 1998.",
            attr_lookup: "Nimmt ein Merkmal und sucht die zugehörige Zeile eines Verzeichnisses (z. B. des Auftragsregisters); Spalten dieser Zeile werden zu weiteren Merkmalen. Die Vergleichsart ist einstellbar — „längster Präfix“ findet zu 8909 den Registereintrag 890900/000.",
            attr_derive: "Rechnet Werte aus den Werten darüber: das Jahr eines Prüfdatums, eine bereinigte Schreibweise, ein gefüllter Leerwert. Steht weiter unten als die Schritte, aus denen es liest, und gewinnt deshalb — auch dort, wo man einem anderen Schritt für ein einzelnes Merkmal den Vortritt lassen will.",
            store_attributes: "Projektion: schreibt die Merkmale der zuletzt sprechenden Schritte in die Spalten, nach denen Suche und Filter arbeiten. Genau einmal je Pipeline, nur in der primären. Was kein Schritt mehr sagt, wird geleert — über eine Datei, zu der gar nichts gesagt wurde, wird nichts geändert.",
        },
        tabs: {
            editor: "Editor",
            runs: "Läufe",
        },
        // The real example on a card: one stored result of the step, straight
        // from the database — the analysed excerpt and what the step made of
        // it. The desc above says what a step does; this shows what it DID.
        example: {
            title: "Echtes Beispiel",
            counter: "{n} von {total}",
            another: "Anderes Beispiel",
            loading: "Beispiel wird geladen …",
            empty: "Noch kein gespeichertes Ergebnis — das Beispiel erscheint,"
                + " sobald der Graph gespeichert ist und der Schritt gerechnet"
                + " hat.",
            docParts: "{n} {unit}",
            openResult: "Ganzes Ergebnis in der Laufansicht öffnen",
        },
        port: {
            out: "weiter",
            error: "Fehler",
            other: "sonst",
            text: "mit Text",
            no_text: "ohne Text",
            has_graphics: "hat Grafik",
            text_only: "nur Text",
            consistent: "einig",
            conflict: "Widerspruch",
            accepted: "angenommen",
            corrected: "korrigiert",
            rejected: "verworfen",
            pending: "wartet",
            native: "Textlayer",
            vlm: "braucht ein Modell",
            paddle: "Scan-Weg",
            unmatched: "ohne Treffer",
            empty: "nichts gefunden",
            skipped: "übersprungen",
            // What the generic `out` port is called when the kind says what it
            // makes (`madeBy`). Items are not here: a type carries its own
            // word, and a contributed one could never be added to this file.
            made: {
                items: "Elemente",
                text: "Elementtext",
                attributes: "Merkmale",
                statement: "Aussage",
                rendition: "Fassung",
                blocks: "Layoutblöcke",
                semantics: "Beziehungen",
                graph: "Kapitel",
                metadata: "Metadaten",
                vectors: "Vektoren",
                visual_vectors: "Bildvektoren",
            },
            // Die EINGÄNGE, unter einem eigenen Schlüssel: `text` ist oben
            // schon ein Ausgang ("mit Text", der der Weiche), und ein Name
            // kann nicht beides heißen.
            in: {
                in: "Gegenstand",
                text: "Elementtext",
                items: "Gegenstand",
            },
            hint: {
                in: "Woran dieser Schritt arbeitet: die Items und damit ihre"
                    + " Art, ihr Erzeuger und ihre Generation.",
                text: "Welchen Elementtext dieser Schritt liest — ein"
                    + " Elementtext ist der Text EINES Elements unter dem"
                    + " Schlüssel EINES Schritts, und es stehen mehrere"
                    + " nebeneinander (Textlayer, Transkription,"
                    + " zusammengeführter). Es dürfen mehrere ankommen: es gilt"
                    + " der nächstgelegene, der zu einem Element etwas sagt."
                    + " Ohne Kante hier gilt der nächste von oben.",
                items: "Wovon diese Elementtexte die Texte sind — der"
                    + " Schritt, der die Elemente erzeugt hat, und damit ihre"
                    + " Art bestimmt.",
            },
        },
        // A sentence under a parameter's label, where its label cannot say
        // what it does.
        paramNote: {
            show_aliases: "Nennt neben jedem Wert die anderen Mitglieder seines Suchrings in der Gruppe dieser Pipeline. Die Ringe werden gelesen, wenn der Schritt läuft: eine Änderung an einem Ring rechnet keine Extraktion neu.",
        },
        param: {
            model: "Modell",
            prompt: "Prompt",
            lang: "Sprache",
            dpi: "DPI",
            dpi_text: "DPI (mit Textlayer)",
            dpi_scan: "DPI (Scan)",
            num_ctx: "Kontextfenster",
            max_tokens: "Antwortlänge (Token)",
            temperature: "Temperatur",
            context_chars: "Kontextlänge (Zeichen)",
            max_page_chars: "Zeichen je Seite",
            max_total_chars: "Zeichen gesamt",
            fulltext_page_limit: "Volltext bis Seitenzahl",
            show_aliases: "Andere Schreibweisen aus den Suchringen zeigen",
            min_area_frac: "Mindestfläche (Anteil)",
            max_area_frac: "Höchstfläche (Anteil)",
            min_points: "Mindestgröße (Punkt)",
            min_pixels: "Mindestgröße (Pixel)",
            tables: "Tabellen erfassen",
            min_table_cells: "Mindestzellen je Tabelle",
            max_items: "Elemente je Seite",
            embed: "Einbetten",
            min_chars: "Mindestzeichen",
            // The two first-party plugins' own parameters. A name without an
            // entry here is shown raw (`skip_empty`) in the inspector.
            min_avg_chars: "Mindestzeichen je Seite (Durchschnitt)",
            skip_empty: "Leere Seiten überspringen",
            max_megapixels: "Höchstgröße (Megapixel)",
            max_chars: "Höchstzeichen",
            batch: "Batch je Anfrage",
            batch_size: "Batch-Größe",
            min_batch: "Mindest-Batch",
            priority: "Priorität",
            max_attempts: "Versuche",
            default_decision: "Vorgabe-Entscheidung",
            compare_prompt: "Abgleich-Prompt",
            outcomes: "Ergebnisse",
            rules: "Regeln",
            engine: "Engine",
            max_garbled: "Höchstanteil defekter Zeichen",
            heading_scale: "Überschrift-Schwelle (Faktor)",
            max_blocks: "Blöcke je Seite (max.)",
            prompt_text: "Prompt Text (OCR)",
            prompt_table: "Prompt Tabelle",
            prompt_figure: "Prompt Abbildung",
            prompt_formula: "Prompt Formel",
            excerpt_chars: "Blockauszug (Zeichen)",
            max_unit_chars: "Einheit höchstens (Zeichen)",
            min_unit_chars: "Einheit mindestens (Zeichen)",
            table_rows: "Tabellenzeilen als Einheiten",
            max_rows_per_table: "Zeilen je Tabelle (max.)",
            section_units: "Abschnitte als Einheiten",
            section_excerpt_chars: "Abschnittsauszug (Zeichen)",
            max_context_chars: "Kontext höchstens (Zeichen)",
            include_context: "Kontext mit einbetten",
            target_chars: "Passagenlänge (Zeichen)",
            overlap_chars: "Überlappung (Zeichen)",
            context: "Kontextzeile mit einbetten",
            source: "Quelle",
            patterns: "Ausdrücke",
            stop_after_match: "Nach erstem Treffer aufhören",
            reference: "Verzeichnis",
            source_field: "Merkmal",
            match: "Vergleich",
            normalize: "Normalisierung",
            min_length: "Mindestlänge",
            mapping: "Übernahme",
            fields: "Merkmale dieses Bestands",
            ask: "Wonach das Modell gefragt wird",
            derivations: "Ableitungen",
            cleanup: "Nachbearbeitung",
            top_p: "Top-p (Kernwahrscheinlichkeit)",
            top_k: "Top-k (Kandidaten)",
            min_p: "Min-p (Schwelle)",
            repeat_penalty: "Wiederholungsstrafe",
            repeat_last_n: "Wiederholung: Rückschau (Token)",
            presence_penalty: "Presence-Strafe",
        },
        // A fold of the parameter form, declared by the catalogue
        // (`nodes.PARAM_SECTIONS`).
        section: {
            sampler: "Dekodierung",
            samplerHint: "Wie das Modell aus seinen Kandidaten wählt. Der Standard ist die Voreinstellung für diese Art Schritt; Änderungen daran zählen zum Fingerabdruck und lassen den Schritt neu rechnen.",
        },
        inspector: {
            precedence: {
                title: "Vorrang der Elementtexte",
                hint: "Kommen für ein Item mehrere Elementtexte gleich nah an, nimmt dieser Schritt den obersten, der etwas sagt. Beispiel: das Modell vor Tesseract, damit eine schwache Scan-Seite den Text des Modells bekommt, wo das Modell läuft.",
                note: "Umstellen rechnet nur die Items neu, deren Text sich dadurch ändert.",
            },
            rows: {
                add: "Zeile hinzufügen",
                remove: "Zeile entfernen",
                up: "nach oben",
                down: "nach unten",
                none: "keine",
                pattern: "Regulärer Ausdruck",
                field: "Merkmal",
                value: "Wert",
                replace: "Ersetzen durch",
                id: "Kennung",
                op: "Vergleich",
                from: "Spalte im Verzeichnis",
                to: "Merkmal",
                // The DECLARATION (`store.attributes`): what a fact IS.
                fields: {
                    id: "Kennung",
                    type: "Typ",
                    name_de: "Name (deutsch)",
                    name_en: "Name (englisch)",
                    aliases: "Weitere Schreibweisen",
                    vocabulary: "Vokabular",
                    facet: "Im Filter",
                    display: "In der Trefferzeile",
                },
                // The QUESTION (`llm.extract`): what a model is told.
                ask: {
                    field: "Merkmal",
                    type: "Typ",
                    vocabulary: "Nur aus diesem Vokabular",
                    describe: "Wonach gefragt wird",
                },
                // Values out of values (`attr.derive`).
                derivations: {
                    to: "Schreibt",
                    op: "Ableitung",
                    from: "Aus",
                    pattern: "Regulärer Ausdruck",
                    value: "Wert / Ersetzung",
                    vocabulary: "Vokabular",
                },
            },
            label: "Beschriftung",
            outcomes: "Mögliche Ergebnisse",
            outcomeId: "Kennung",
            removeOutcome: "Ausgang entfernen",
            removeNode: "Schritt aus der Pipeline entfernen",
            outcomeDescription: "Beschreibung für das Modell",
            addOutcome: "Ergebnis hinzufügen",
            placeholders: "Platzhalter:",
            scheduling: "Ablaufsteuerung",
            schedulingHint: "Diese Werte ändern das Ergebnis nicht — sie kosten keine Neuberechnung.",
            dryRun: "Probelauf",
            modelMissing: "im GPU-Orchestrator nicht verfügbar",
        },
        dryRun: {
            title: "Ergebnis des Probelaufs",
            noResult: "Kein Ergebnis — der Schritt hat für dieses Element nichts erzeugt.",
        },
    },
    // What a FILE was divided into, and what the corpus holds about each
    // piece. Its own block and not under `runs`: the question is about the
    // corpus, and the surface that asks it is a projects page.
    items: {
        divided: "In {n} {unit} geteilt",
        total: "{n} Teile insgesamt",
        loading: "Lade Aufteilung …",
        notDivided: "Noch nicht geteilt — keine Pipeline hat diese Datei bisher geöffnet.",
        unavailable: "Die Aufteilung ist gerade nicht lesbar.",
        position: "Nr. {n}",
        text: "Text ({n} Zeichen)",
        noText: "Kein Text veröffentlicht.",
        notIndexed: "Nicht im Index — dieser Typ ist keine Trefferebene.",
        openResult: "Ergebnis in der Laufansicht öffnen",
        similar: "Ähnliche zeigen ({step})",
        noNeighbors: "Keine Nachbarn in diesem Satz.",
        revealNeighbor: "In der Aufteilung der Datei zeigen",
        excluded: "Abgeschaltet",
        exclude: "Abschalten: bleibt liegen, wird nicht mehr angeboten",
        include: "Wieder einschalten",
        excludePair: "Abschalten: den Elementtext und den Vektor daraus",
        includePair: "Elementtext und Vektor wieder einschalten",
        noItemText: "Über dieses Element ist noch nichts veröffentlicht.",
        showFull: "Alle {n} Zeichen zeigen",
        showLess: "Nur den Anfang zeigen",
        itemText: {
            live: "im Datensatz",
            unread: "wird nicht gelesen",
            unreadHint:
                "Von einem Schritt veröffentlicht, den kein Datensatz liest"
                + " — adressierbar, aber von keiner Suche erreichbar.",
            unknownStep: "Schritt, den kein Graph mehr kennt",
        },
        vector: {
            text: "Textvektor · {model} · {dim} Dimensionen · {step}",
            visual: "Bildvektor · {model} · {dim} Dimensionen · {step}",
            off: " · abgeschaltet",
        },
    },
    runs: {
        title: "Läufe",
        /** Die zwei geführten Touren über diese Fläche — zusehen und steuern.
         *  Hier und nicht im Katalog der Anwendung: siehe `pipeline.tour`. */
        tour: {
            watch: {
                title: "Zusehen, was die Maschine tut",
                hint: "Die Läufe lesen, ohne einzugreifen",
                step: {
                    canvas: {
                        title: "Die Leinwand",
                        body: "Jede Karte ist ein Schritt der Pipeline, mit seinem Fortschritt und seinen Fehlschlägen. Ein Klick öffnet, was er gerechnet hat.",
                    },
                    strip: {
                        title: "Der Streifen",
                        body: "Wie die Arbeit zwischen den Schritten hin und her ging: welcher Schritt wann eine Schicht bekam und wie lange sie dauerte.",
                    },
                    legend: {
                        title: "Was das Bild bedeutet",
                        body: "Die Legende steht hier, einmal, neben dem Bild, über das sie spricht — Farben, Balken, Zustände.",
                    },
                    dataflow: {
                        title: "Wie alles zusammenkommt",
                        body: "Wer wissen will, wie aus einer Datei ein Treffer wird, findet hier den ganzen Weg: der Verbundschlüssel, die zwei Suchkanäle und die laufenden Zahlen dieses Laufs.",
                    },
                    reviews: {
                        title: "Wartet auf einen Menschen",
                        body: "Der bernsteinfarbene Punkt ist die Warteschlange der Prüfschritte. Sie hält nichts an — sie wartet nur darauf, dass jemand entscheidet.",
                    },
                },
            },
            operate: {
                title: "Läufe steuern",
                hint: "Anhalten, neu rechnen, übernehmen",
                step: {
                    pause: {
                        title: "Eine Pipeline anhalten",
                        body: "Hält diese eine Pipeline an, ohne einen Lauf zu verwerfen. Fortsetzen macht dort weiter, wo sie stand.",
                    },
                    models: {
                        title: "Die Modelle anhalten",
                        body: "Die zweite Bremse, und sie gilt der Maschine: sie hält jeden Schritt, der ein Modell ausgibt, über alle Pipelines. Damit geht die GPU an den laufenden Chat, während Textauszug und alles andere weiterläuft.",
                    },
                    address: {
                        title: "Die Adresse",
                        body: "Schritt, Ergebnisse, Ergebnis — der Stapel steht vollständig in der Adresse. Was Sie ansehen, steht im Pfad; wo darin, in der Query. Ein Link auf ein einzelnes Ergebnis ist damit verschickbar.",
                    },
                    failure: {
                        title: "Ein Fehlschlag ist eine Seite",
                        body: "Eine Fehlerzeile führt auf die volle Seite: die Anfrage, die der Schritt gestellt hat, das Bild als Bild, und der Fehlersatz im Wortlaut.",
                    },
                    reviews: {
                        title: "Die Prüf-Warteschlange",
                        body: "Prüfschritte entscheiden ohne Menschen selbst weiter; wer hier entscheidet, rechnet alles darunter neu. Angehalten wird dabei nichts.",
                    },
                    recompute: {
                        title: "Neu berechnen",
                        body: "Je Schritt oder je Datei, aus der Pipeline heraus. Was ein Schritt tut, steht am Knoten — und dort wird es auch noch einmal angestossen.",
                    },
                    dataset: {
                        title: "Den Datensatz wechseln",
                        body: "Der Stern übernimmt einen Lauf. Es gibt genau einen Datensatz, er gilt für alle, und ein noch laufender ist übernehmbar.",
                    },
                },
            },
        },
        subtitle: "Betriebssicht der Analyse-Pipelines",
        refresh: "Aktualisieren",
        loading: "Lade Läufe …",
        empty: "Keine Pipelines vorhanden.",
        paused: "pausiert",
        inMachine: {
            label: "Nichts läuft gerade | Ein Schritt läuft | {n} Schritte laufen",
            title: "Gerade im Rechner",
            none: "Gerade rechnet keine Slice; der nächste Schritt wird eingeplant.",
            slices: "{n} Slices",
            show: "Schritt im Graphen zeigen",
        },
        pause: "Pipeline anhalten",
        resume: "Pipeline fortsetzen",
        historic: "frühere Version",
        current: {
            title: "Aktuelle Version",
            hint: "Der Graph, den der Editor zeichnet",
        },
        notStarted: "Nicht gestartet",
        notStartedHint:
            "Der Entwurf wurde seit dem letzten Lauf geändert. Gerechnet wird"
            + " weiter die Version, auf der ein Lauf gestartet wurde.",
        start: "Version starten",
        save: "In Lauf {n} speichern",
        saveHint: "Lauf {n} rechnet nach, was sich geändert hat, und verwirft, was nur sein alter Graph brauchte",
        saveHintDataset: "Der Datensatz (Lauf {n}) rechnet nach, was sich geändert hat, und verwirft, was nur sein alter Graph brauchte",
        newRun: "Neuer Lauf",
        newRunHint: "Startet den Entwurf als eigenen Lauf — der bisherige behält seinen Stand",
        stop: "Anhalten",
        resumeRun: "Fortsetzen",
        resumeHint:
            "Rechnet, was fehlt — und die Dateien, die seitdem dazugekommen sind",
        resumeOpen: "{n} offen — rechnet, was fehlt",
        delete: "Lauf löschen",
        deleteConfirm: "Wirklich löschen?",
        historyHint: "Versionen, auf denen schon einmal gerechnet wurde",
        runNo: "Lauf {n}",
        started: "gestartet {date}",
        used: "Datensatz",
        datasetIs: "Der Datensatz — Recherchen lesen diesen Lauf",
        datasetUse: "Als Datensatz wählen",
        showHint: "Diesen Lauf im Graphen zeigen",
        origin: "Pipeline",
        finishedLabel: "abgeschlossen",
        history: "Frühere Läufe",
        noHistory: "Noch keine früheren Versionen.",
        details: "Schrittdetails",
        noSummary: "Keine Schrittdaten zu diesem Lauf gespeichert.",
        summaryPending: "Schritte werden gezählt …",
        halted: "Arbeit wird zurückgehalten",
        modelsPaused: "Modellschritte angehalten",
        holdModels: "Modellschritte anhalten (gibt die GPU an den Chat frei)",
        releaseModels: "Modellschritte fortsetzen",
        working: "Analyse läuft",
        waiting: "Analyse wartet",
        reviewWaiting: "{n} Elemente warten auf menschliche Prüfung",
        dataflowLabel: "Wie alles zusammenkommt",
        dataflowDialog: {
            title: "Wie alles zusammenkommt",
            intro: "Was der Lauf ablegt, unter welchem Schlüssel — und wie die"
                + " Suche des Agenten genau darüber läuft. Die Zähler unten sind"
                + " live.",
            store: {
                title: "Ablage — was der Lauf schreibt",
                file: "Datei (PDF, Bild …)",
                item: "Element · Adresse: Typ + Nummer",
                fts: "Text → Volltextindex (BM25)",
                vector: "Text → Vektor (Einbettung)",
                attrs: "Merkmale (Kunde, Jahr, Norm …)",
                filters: "Filter der Suche",
            },
            search: {
                title: "Suche — was der Agent liest",
                query: "Anfrage",
                vector: "Vektor-Ähnlichkeit",
                fusion: "Fusion (+ Reranker)",
                cite: "Beleg: Element → Datei + Seite",
                pdf: "Original-PDF",
                note: "Beide Kanäle laufen im gewählten Datensatz; jeder Treffer"
                    + " führt über die Element-Adresse zurück zur Datei und wird"
                    + " seitengenau zitiert. Im Agenten-Verlauf steht je Suche"
                    + " live, welche Kanäle liefen und was sie fanden.",
            },
            hint: {
                bm25: "Klassische Stichwortsuche über den veröffentlichten Text."
                    + " BM25 gewichtet, wie selten ein Begriff im Korpus ist und"
                    + " wie gehäuft er auf der Seite vorkommt.",
                vector: "Bedeutungssuche: Anfrage und Seiten sind mit demselben"
                    + " Modell als Vektoren eingebettet; verglichen wird"
                    + " Ähnlichkeit — findet Umschreibungen ohne Wortgleichheit.",
            },
            keyNote: "Der Schlüssel: Jedes Element hat eine feste Adresse"
                + " (Typ + Nummer, an der Datei hängend). Text, Vektor und"
                + " Aussagen liegen unter dieser Adresse; welcher Schritt sie"
                + " schrieb, steht als Fingerabdruck daneben — der gewählte"
                + " Datensatz (Lauf) entscheidet, welcher gilt.",
            state: {
                title: "Stand dieses Laufs (live)",
                running: "Der Lauf arbeitet noch — die Häkchen unten gelten für das bereits Angekommene.",
                finished: "Alle Schritte abgeschlossen — der ganze Bestand dieses Laufs ist durchsuchbar.",
                upstream: "Noch in Arbeit: {label}",
                attributes: "Merkmale",
                errors: "· {n} Fehler",
                note: "Veröffentlicht + eingebettet je Element-Art. Vollständig"
                    + " = alles, was dieser Lauf kennt, ist durchsuchbar.",
            },
        },
        legendLabel: "Was diese Ansicht zeigt",
        // Bildunterschriften zu je einem Musterstück der echten Ansicht
        // (siehe RunLegend.vue) — was der Leser sieht, steht daneben.
        legend: {
            slot: "Immer nur ein Schritt hat den Slot. Er holt sich ein Paket"
                + " von bis zu Batch-Größe Elementen, arbeitet es ab, danach"
                + " wird neu gereiht.",
            bars: "Balken im Streifen darunter: blau rechnet gerade, grau ist"
                + " abgeschlossen, rot ist mit Fehlern geendet. Ein Balken oder"
                + " ein Zeilenname öffnet den Schritt.",
            packet: "Deshalb laufen die Punkte als Paket über die Verbindung."
                + " Größe und Takt kommen aus Batch-Größe und gemessenem"
                + " Durchsatz (Elemente/min, letzte 10 Minuten) — kein"
                + " verfolgtes Dokument.",
            jam: "Punkte, die vor einem Schritt liegen bleiben, kommen dort"
                + " nicht hinein; das Paket dahinter hält an, statt zu kreuzen.",
            failed: "Rot: endgültig gescheitert — diese Elemente brauchen einen"
                + " Menschen. Die Fehlerliste des Laufs sagt, woran.",
            local: "Anordnung und Ausschnitt gelten nur für diese Ansicht; am"
                + " gespeicherten Graphen ändert sich davon nichts.",
        },
        controls: {
            tidy: "Automatisch anordnen (nur diese Ansicht)",
            reset: "Anordnung der Pipeline wiederherstellen",
        },
        step: {
            hint: "Schritt im Graph anklicken für seine Zahlen.",
            close: "Schritt schließen",
            state: "Zustand",
            running: "rechnet gerade",
            model: "Modell",
            unit: "Inhaltstyp",
            progress: "Fortschritt",
            pending: "Offen",
            rate: "Durchsatz",
            eta: "Restzeit",
            errors: "Fehler",
            notTracked: "Durchreiche-Knoten: zählt selbst nichts.",
            inRuns: "In früheren Läufen",
            noRuns: "Für diesen Schritt sind keine Zahlen aus früheren Läufen gespeichert.",
            batching: "Scheduler und Paket",
            slot: "Slot",
            rank: "Rang {n} in der Warteschlange",
            batch: "Batch",
            batchValue: "{batch} je Paket, Minimum {min}",
            warm: "Modell geladen",
            warmYes: "ja (warm)",
            warmNo: "nein (Kaltstart nötig)",
            attempts: "Versuche je Element",
            score: "Score",
            scoreHint: "offen × warm (4×) × primär (2×) × Priorität",
            sliceSince: "seit {v}",
            noSchedule: "Noch keine Scheduler-Runde gesehen.",
            lastSlices: "Letzte Pakete",
        },
        wait: {
            idle: "nichts offen",
            counting: "Offenes wird gezählt",
            paused: "Pipeline pausiert",
            giving_way: "tritt für eine Bitte zurück",
            models_paused: "Modelle angehalten",
            not_ready: "nicht installiert, wo der Schritt läuft",
            unknown_kind: "unbekannte Schritt-Art — Plugin aus oder umbenannt",
            cold_below_min_batch: "kaltes Modell: {n} offen, startet ab {min}",
            plugin_unreachable: "Plugin nicht erreichbar",
            service_restarting: "Dienst vorübergehend nicht erreichbar — wird automatisch fortgesetzt",
            waiting_for_input: "wartet auf den Text von oberhalb",
            step_failing: "letzter Lauf fehlgeschlagen, Wiederholung später — {error}",
            plugin_down: "Plugin {plugin} antwortet nicht seit {at} ({n}× versucht) — wird automatisch wiederholt; kein Item wird belastet, vermerkt nur im Planer: {cause}",
            service_down: "Dienst antwortet nicht seit {at} ({n}× versucht) — wird automatisch wiederholt; kein Item wird belastet, vermerkt nur im Planer: {cause}",
        },
        results: {
            title: "Ergebnisse",
            loading: "Ergebnisse werden geladen …",
            search: "Nach Bericht filtern …",
            apply: "Filtern",
            empty: "Noch keine Ergebnisse zu diesem Schritt.",
            openTrace: "Herleitung dieses Elements öffnen",
            back: "Zurück zum Schritt",
            prev: "Zurück",
            next: "Weiter",
            pageOf: "{from}–{to} von {total}",
        },
        trace: {
            published: "Was der Korpus dazu hält",
            noVector: "Kein Vektor über diesem Teil.",
            openNeighbour: "Ergebnis dieses Nachbarn öffnen",
            title: "Herleitung",
            back: "Zurück zur Ergebnisliste",
            openUnder: "Dieses Element unter diesem Schritt lesen",
            subtitle: "Jeder Schritt mit dem echten Ein- und Ausgang dieses Elements — was gelesen wurde, was gespeichert ist.",
            loadFailed: "Herleitung konnte nicht geladen werden.",
            noResult: "Dieser Schritt hat für das Element noch kein Ergebnis.",
            status: {
                done: "fertig",
                open: "offen",
                error: "endgültig fehlgeschlagen",
                retrying: "in Wiederholung",
            },
            inputPages: "Eingabe: gelesene Seiten (wörtlich)",
            input: {
                context: "Eingabe: Kontext von der Seite (wörtlich)",
                previous: "Eingabe: vorige Beschreibung",
                structure: "Eingabe: Strukturdaten",
                embedded_text: "Eingabe: eingebetteter Text (wörtlich)",
                page_image: "Eingabe: Seitenbild ({at})",
                image: "Eingabe: das Bild, das der Schritt gelesen hat",
                payload: "Eingabe: Anfrage an das Plugin {plugin}",
                rebuildFailed: "Die Eingabe liess sich nicht rekonstruieren: {error}",
                params: "Parameter des Schritts",
                imageGone: "Das Bild dazu liess sich nicht zeichnen.",
                prompt: "Prompt an das Modell (wörtlich, mit eingesetzten Platzhaltern)",
                compare_prompt: "Abgleich-Prompt an das Modell (wörtlich)",
            },
            output: {
                text: "Gespeicherter Seitentext",
                meta: "Extrahierte Metadaten",
                statement: "Gespeicherte Aussage",
                outcome: "Ergebnis",
                vector: "Vektor",
                vector_set: "Vektoren je Einheit",
                rendition: "Abgeleitete Fassung",
                detect: "Erkennung",
                semantics: "Semantische Verknüpfung",
                docgraph: "Dokumentgraph",
            },
            detectCount: "{n} Abbildungen/Tabellen auf der Seite erkannt",
            semanticsLine: "{links} Verknüpfungen · {units} Einheiten-Gruppen",
            docgraphLine: "{sections} Abschnitte · {units} Evidenzeinheiten · {links} Verknüpfungen",
            vectorSetLine: "{n} Einheiten-Vektoren",
            renditionLine: "Fassung „{kind}“ {note}",
            attributes: {
                none: "nichts ausgesagt",
                sourceParts: "gelesen aus {parts}",
            },
        },
        vector: {
            line: "{dim} Dimensionen · {model}",
            open: "Vektor ansehen",
            stats: "Norm {norm} · min {min} · max {max}",
            embeddedText: "Eingebetteter Text (wörtlich, wie gehasht)",
            values: "Komponenten ({shown} von {dim})",
            showAll: "Alle {dim} Komponenten anzeigen",
            neighbors: "Nächste Nachbarn im selben Vektorbestand (Kosinus)",
        },
        recompute: {
            action: "Neu rechnen",
            confirm: "{n} Ergebnisse verwerfen?",
            hint: "Verwirft die gespeicherten Ergebnisse dieses Schritts — der Scheduler rechnet sie neu. Für Ergebnisse, die fertig, aber falsch hergeleitet sind. Nachgelagerte Schritte behalten ihre Ergebnisse.",
        },
        problems: {
            showStep: "Schritt im Graphen zeigen",
            title: "Dokumente mit Problemen",
            count: "{n} Berichte",
            loading: "Wird ermittelt …",
            empty: "Kein Bericht hängt in diesem Lauf fest.",
            errors: "{n} Fehler",
            last: "zuletzt {date}",
            open: "Bericht öffnen",
            retryDoc: "Bericht erneut versuchen",
            stepDone: "{n} erledigt",
            stepCounting: "erledigt wird gezählt",
        },
        item: {
            at: "{file}, {place}",
            since: "{where} · seit {v} s",
            stuck: "hängt an {where} · seit {v} min",
            title: "Gerade in Arbeit",
            hanging: "hängt seit {v} an diesem Element",
            open: "Datei öffnen",
        },
        jam: {
            stuck: "{n} Elemente hängen hier fest",
            waiting: "{n} Elemente warten — der Schritt läuft gerade nicht",
            blocked: "Dieser Schritt kann gerade nicht laufen — die Warteschlange davor steht",
        },
        review: {
            title: "Menschliche Prüfung: {n} offen",
            open: "Prüfung öffnen",
            hint: "Elemente, die die Pipeline einer Person vorgelegt hat — meist, weil zwei Modelle sich"
                + " in einer sachlichen Aussage widersprechen. Bis zur Entscheidung behält das Element"
                + " den besten vorliegenden Elementtext; die Pipeline läuft weiter.",
            openCount: "{n} offen",
            backlog: "{n} warten auf Prüfung",
            backlogGo: "{pipeline}: Schritt „{step}“ öffnen",
            backlogPick: "Welche Warteschlange?",
            decidedCount: "{n} entschieden",
            tabOpen: "Offen ({n})",
            tabDecided: "Entschieden ({n})",
            loading: "Prüfliste wird geladen …",
            empty: "Nichts zu prüfen — die Warteschlange ist leer.",
            emptyDecided: "Noch nichts entschieden.",
            sampled: "Die Liste zeigt die ersten {n} Elemente; nach jeder Entscheidung rückt sie nach.",
            bulkAccept: "Alle {n} offenen übernehmen",
            bulkHint: "Jedes Element übernimmt seinen besten vorliegenden Elementtext — als „pauschal“ markiert und einzeln wieder aufhebbar. Erst drin, dann nacharbeiten.",
            bulkDone: "{n} übernommen, {skipped} ohne Elementtext übersprungen.",
            bulkTag: "pauschal",
            noStatements: "Zu diesem Element sind keine Elementtexte gespeichert.",
            comparison: "Begründung des Abgleichs",
            accept: "Diesen Elementtext übernehmen",
            correctionTitle: "Eigene Korrektur",
            applyCorrection: "Korrigierten Elementtext übernehmen",
            reject: "Alle Elementtexte verwerfen",
            reopen: "Entscheidung aufheben",
            decidedBy: "durch {name}, {date}",
            adminOnly: "Entscheiden können nur Administratoren — ansehen dürfen alle Angemeldeten.",
            openPdf: "Seite im PDF öffnen",
            kind: {
                figure: "Abbildung",
                table: "Tabelle",
            },
            role: {
                structure: "Strukturextraktion",
                interpret: "Erstinterpretation",
                review: "Qualitätsanalyse",
                crosscheck: "Plausibilitätsprüfung",
                human: "menschliche Entscheidung",
            },
            // Die zweite Warteschlange: nicht eine Aussage über ein Bild,
            // sondern die Tatsachen über einen Bericht.
            attributes: {
                hint: "Was die Analyse über diesen Bericht sagt — je Merkmal, mit dem Schritt, der es gesagt hat. Korrigieren schreibt die Werte unter diesen Schritt; sie gelten dann, weil sie am nächsten stehen.",
                unstated: "Bisher sagt kein Schritt etwas dazu.",
                perLine: "ein Wert je Zeile",
                accept: "Werte bestätigen",
                acceptHint: "Bestätigen speichert nichts — es hält fest, dass jemand hingesehen hat.",
                correct: "Korrektur übernehmen",
                bulkHint: "Jeder offene Bericht gilt als angesehen. Es wird nichts in den Bestand geschrieben — was die Pipeline sagt, bleibt stehen.",
                bulkDone: "{n} als angesehen vermerkt.",
            },
        },
        errors: {
            title: "Endgültig fehlgeschlagen: {n}",
            loading: "Fehlerliste wird geladen …",
            sampled: "Fehlerbild aus einer Stichprobe; unten die {n} jüngsten Elemente.",
            items: "Endgültig fehlgeschlagen",
            retryingTitle: "In Wiederholung: {n}",
            retryingItems: "Noch in Wiederholung (Versuche übrig)",
            resetOne: "Versuchszähler zurücksetzen",
            attempts: "{n} Versuche",
            noMessage: "ohne Meldung",
            uncounted: "noch nicht gezählt",
            openResult: "Fehlschlag öffnen: Eingaben und Meldung",
            unknownItem: "Element nicht mehr im Index",
            at: "{file} · {place}",
            open: "Datei öffnen",
            retryAll: "Alle erneut versuchen",
            retryGroup: "Diese Fehlergruppe erneut versuchen",
            retryOne: "Element erneut versuchen",
        },
        timeline: {
            title: "Slot-Belegung",
            hint: "wer hatte wann den Slot",
            empty: "In der letzten Stunde hat kein Paket gerechnet.",
            rate: "{v} Elemente/min",
            more: "Einen weiteren Schritt zeigen | {n} weitere Schritte zeigen",
            fewer: "Weniger Schritte zeigen",
            now: "jetzt",
            ago: "vor {n} min",
            agoH: "vor {n} h",
            all: "Alles",
            durMin: "{v} min",
            durSec: "{v} s",
            items: "{done}/{items} Elemente",
            slices: "ein Paket | {n} Pakete",
            startedAgo: "vor {n} min",
            startedAgoH: "vor {n} h",
            running: "läuft gerade",
        },
        duration: {
            h: "Dauer ~{v} h",
            min: "Dauer ~{v} min",
            s: "Dauer ~{v} s",
        },
        status: {
            running: "läuft",
            done: "abgeschlossen",
            stopped: "angehalten",
        },
        node: {
            counts: "{done} / {total}",
            rate: "{n}/min",
            eta: {
                h: "Rest ~{v} h",
                min: "Rest ~{v} min",
                s: "Rest ~{v} s",
            },
            errors: "{n} Fehler",
            waiting: "wartet auf Vorstufe",
            blocked: "nichts angekommen — {step} darüber ist fehlgeschlagen",
            done: "vollständig",
            doneWithErrors: "durchgelaufen, {n} endgültig fehlgeschlagen",
            slice: "Paket {done} / {size}",
            batch: "Batch {n}",
            queued: "Rang {rank} · Batch {batch}",
            demoted: "Rang {rank} · nach {n} Fehlschlägen hinten angestellt",
            cold: "kalt: {n} offen, ab {min}",
            failing: "fehlgeschlagen, erneut in ~{v} min",
            pluginDown: "Plugin {plugin} antwortet nicht seit {at}, wird wiederholt",
            serviceDown: "Dienst antwortet nicht seit {at}, wird wiederholt",
            errorsHint: "Schritt anklicken: Fehler ansehen und erneut versuchen",
            retrying: "{n} in Wiederholung",
            countFailed: "Zählung fehlgeschlagen",
            retryingHint: "Elemente mit Fehlversuchen, die noch Versuche übrig haben",
        },
    },
};
