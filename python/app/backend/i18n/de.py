# -*- coding: utf-8 -*-
"""German locale — the default language. Flat {key: template} catalog.

Keep in sync with en.py (same keys). Placeholders use str.format; literal braces
in the LLM prompt JSON examples are doubled ({{ }}).
"""
from __future__ import annotations

MESSAGES: dict[str, str] = {
    # -- API / HTTP errors (routes + deps) ---------------------------------
    "err.llm.stuck": "Der Modell-Dienst war auch nach mehreren Minuten "
    "Wartezeit nicht bereit (GPU-Kaltstart oder GPU ausgelastet) — bitte "
    "erneut versuchen",
    "err.llm.http": "LLM-Backend meldet HTTP {code} ({reason})",
    "err.llm.unreachable": "LLM-Backend nicht erreichbar: {reason}",
    "err.llm.timeout": "LLM-Backend antwortet nicht (Timeout) — GPU-Kaltstart "
    "kann Minuten dauern, erneut versuchen",
    "err.internal": "Interner Fehler: {error}",
    "err.import.disabled": "Import ist nicht aktiviert — MPA_IMPORT_TOKEN am "
    "Backend setzen",
    "err.content.plugin_only": "Diese Tür ist für Plugins — ein angemeldeter Nutzer\n"
                                "schreibt hier nicht in den Korpus",
    "err.content.rendition_kind": "Unzulässige Art einer Ableitung",
    "err.content.not_made": "Diese Datei lässt sich nicht in die Form bringen, in der sie hier angezeigt würde",
    "err.import.unclaimed": "Diesen Dateityp liest hier niemand — kein Plugin "
                            "beansprucht {media}",
    "err.import.no_group": "Der Import braucht eine Gruppe (group=<Name>), in die die Datei kommt",
    "err.import.empty_body": "Leerer Body — keine Daten empfangen",
    "err.import.no_pdf": "Kein PDF (fehlende %PDF-Signatur)",
    "err.import.unknown_reference": "Unbekannte Referenz-Datei: {name}",
    "err.import.token": "Ungültiges oder fehlendes Import-Token",
    "err.question.empty": "Frage darf nicht leer sein",
    "err.agent.session_unknown": "Agent-Sitzung unbekannt oder abgelaufen — "
    "Recherche neu starten",
    # Die Tafel des Schwarms (2026-09-26): nur ein Schwarm aus mindestens
    # zwei Workern im Haus hat eine.
    # Eine neu geplante Welle wartet auf die Person (2026-10-13).
    # Nichts verlässt das Haus (2026-10-14): ein Cloud-Modell ist kein Modell,
    # auf dem eine Recherche läuft.
    "err.model.external": "{model} läuft außerhalb des Hauses — hier "
    "rechnen nur Modelle im Haus",
    "err.auth.required": "Anmeldung erforderlich",
    "err.admin.required": "Administratorrechte erforderlich",
    "err.chat.unknown": "Chat nicht gefunden",
    "err.comparison.unknown": "Vergleich nicht gefunden",
    "err.comparison.column_unknown": "Vergleichsspalte nicht gefunden",
    "err.comparison.forbidden": "Der Vergleich ist für Sie in dieser Gruppe nicht freigegeben",
    "err.model_offer.invalid": "Die Auswahl nennt je Feld (Chat, Vision, Embedding) eine Liste von Modellnamen oder nichts",
    "err.model_tags.invalid": "Ein Tag braucht einen Namen aus Buchstaben, Ziffern, „-“, „_“, „.“ oder „:“ und ein Modell, das selbst kein Tag ist",
    "err.group.has_pipeline": "Die Gruppe hat schon eine eigene Pipeline",
    "err.run.nothing_to_save": "Diese Pipeline hat noch keinen Lauf, in den gespeichert werden kann — starte einen neuen Lauf",
    "err.run.adopted_stop": "Der Datensatz in Verwendung hält sich selbst aktuell und lässt sich nicht anhalten — pausiere dafür die Pipeline",
    "err.run.unknown": "Lauf nicht gefunden",
    "err.pipeline.unknown": "Pipeline nicht gefunden",
    "err.run.not_ready": "Nur ein Lauf mit festgehaltenem Datensatz kann"
                         " verwendet werden",
    "err.doc.unknown": "Unbekannte Datei",
    "err.doc.not_found": "Dokument nicht gefunden",
    "err.project.unknown": "Projekt nicht gefunden",
    "err.project.other_group": "Dieses Projekt liegt in der Gruppe „{group}“.",
    "err.group.not_enterable": "In dieser Gruppe sind Sie nicht.",
    "err.source.gone": "Diese Quelle ist gerade nicht verbunden — das Vorhaben wurde nicht angelegt",
    "projects.source.builtin": "In dieser Plattform",
    "projects.source.builtinHint": "Dateien werden hochgeladen und hier gespeichert.",
    "projects.source.connector": "Verzeichnis ({plugin})",
    "projects.source.connectorHint": "Die Struktur wird gespiegelt; die Dateien bleiben, wo sie sind, und werden beim Öffnen geholt.",
    "err.project.bad_name": "Ungültiger Name — keine Pfadtrenner, keine Steuerzeichen, höchstens 200 Zeichen",
    "err.file.unknown": "Datei nicht gefunden",
    "err.content.not_stored": "Diese Datei hat keinen auf der Plattform gespeicherten Inhalt",
    "err.content.version": "Fassung {asked} dieser Datei ist nicht die gespeicherte ({have})",
    "err.content.range": "Angeforderter Bereich liegt außerhalb der Datei",
    "err.content.holder_unreachable": "Diese Datei liegt auf einem Rechner, der gerade nicht verbunden ist — sie bleibt im Bestand und lässt sich lesen, sobald er zurück ist",
    "err.item.no_media": "Von {type} gibt es keine Ansicht",
    "err.plugin.no_model": "Der Schritt „{kind}“ hat kein Modell angemeldet — ein Schritt, der ein Modell ausgibt, muss das erklären (`model_param`), sonst kann die Bremse ihn nicht anhalten",
    "err.plugin.not_yours": "Der Schritt „{kind}“ gehört diesem Plugin nicht",
    "err.plugin.model_payload": "Zu viele Bilddaten für einen Modellaufruf",
    "err.plugin.model_failed": "Der Modelldienst hat nichts geliefert",
    "err.plugin.model_asleep": "Der Dienst für dieses Modell ist nicht wach geworden: {error}",
    "err.model.repeated": "Das Modell hat sich wiederholt ({loop}) und kam auch nach {attempts} Anläufen nicht heraus",
    "err.attach.kind": "{name}: Dieses Format kann nicht gelesen werden — kein Plugin nimmt es an, und es ist kein Text (txt, md, csv, json, log)",
    "err.attach.sign_in": "{name}: Zum Hochladen anmelden — ein hochgeladenes Dokument wird gespeichert und analysiert, und es gehört jemandem",
    "err.attach.size": "{name}: größer als {mb} MB",
    "err.attach.broken": "{name}: Datei ließ sich nicht lesen",
    "err.attach.empty": "{name}: kein Text gefunden (gescanntes PDF ohne Textebene?)",
    "err.feedback.empty": "Die Rückmeldung ist leer",
    "err.feedback.too_long": "Die Rückmeldung ist zu lang — bitte unter 10.000 Zeichen bleiben",
    "err.feedback.location_too_long": "Der mitgeschickte Ort ist zu groß",
    "err.feedback.not_found": "Rückmeldung nicht gefunden",
    "err.audio.unavailable": "Die Spracheingabe ist auf dieser Instanz nicht eingerichtet",
    "err.audio.size": "Die Aufnahme ist zu lang — bitte in kürzeren Abschnitten diktieren",
    "err.audio.empty": "Es kam keine Aufnahme an",
    "err.audio.silent": "Nichts verstanden — war das Mikrofon stumm?",
    "err.audio.service": "Die Spracherkennung antwortet nicht",
    "err.model.prompt_too_long": "Die Eingabe passt nicht ins Kontextfenster (etwa {needed} von {budget} Token) — num_ctx erhöhen oder weniger Text schicken",
    "err.model.truncated": "Die Antwort war beim Token-Budget ({num_predict}) zu Ende, bevor sie vollständig war — max_tokens erhöhen",
    "err.plugin.models_paused": "Die Modelle sind angehalten — der Schritt „{kind}“ gibt keinen Aufruf aus, solange die Bremse steht",
    "err.item.unknown": "Dieses Element gibt es nicht",
    "err.plugin.no_ui": "Das Plugin „{plugin}“ bringt keine Oberfläche mit",
    "err.plugin.unreachable": "Das Plugin „{plugin}“ ist gerade nicht erreichbar — seine Oberfläche fehlt, der Rest der Anwendung nicht",
    "err.file.name_taken": "An dieser Stelle im Projekt gibt es bereits eine Datei dieses Namens",
    "err.file.folder_not_empty": "Der Ordner ist nicht leer — zuerst seinen Inhalt entfernen",
    "err.mirror.no_rename": "Dieses Vorhaben spiegelt ein Verzeichnis, und dieses Verzeichnis ist nur zum Lesen freigegeben — Name und Ort der Datei bestimmt der Rechner, der sie hält.",
    "err.mirror.no_delete": "Dieses Vorhaben spiegelt ein Verzeichnis, das nur zum Lesen freigegeben ist — die Datei müsste dort gelöscht werden, wo sie liegt.",
    "err.mirror.no_upload": "In dieses gespiegelte Verzeichnis darf die Plattform nichts schreiben — der Rechner, der es hält, hat es nur zum Lesen freigegeben.",
    "err.mirror.no_folder": "In einem gespiegelten Verzeichnis entsteht ein Ordner dadurch, dass eine Datei hineingelegt wird — einen leeren gibt es hier nicht.",
    "err.source.not_offered": "Der Rechner ist verbunden, bietet dieses Verzeichnis aber nicht mehr an — es wurde umbenannt, verschoben oder aus seiner Konfiguration genommen. Was bereits im Bestand ist, bleibt lesbar.",
    "err.cursor.invalid": "Ungültiger Paginierungs-Cursor",
    "err.ast.invalid": "Abfrage ist kein gültiges JSON",
    "err.user.not_found": "Konto nicht gefunden",
    "err.user.last_admin": "Der letzte Administrator kann nicht entfernt werden",
    "err.user.cannot_delete_self": "Das eigene Konto kann hier nicht gelöscht "
    "werden — ein anderer Administrator kann das übernehmen",
    "err.setting.invalid": "Unbekannte Einstellung: {key}",
    "err.config.unknown": "Unbekannte Konfiguration",
    "err.project.forbidden": "Dieses Projekt ist für dieses Konto nur zum Lesen freigegeben — ändern dürfen es die Admins seiner Gruppe",
    "err.user.taken": "Diesen Benutzernamen gibt es bereits",
    "err.user.bad_username": "Ein Benutzername hat 3 bis 32 Zeichen: Buchstaben, Ziffern, Punkt, Binde- und Unterstrich",
    "err.user.weak_password": "Ein Passwort hat mindestens 8 Zeichen",
    "err.user.local_disabled": "Lokale Konten sind ausgeschaltet; Konten kommen aus dem Verzeichnis",
    "err.user.not_a_person": "Nur eine Person kann Administrator sein, keine Verzeichnisgruppe",
    "err.group.unknown": "Gruppe nicht gefunden",
    "err.usage.bad_period": "Ein Zeitraum braucht einen Anfang vor seinem Ende, als Datum (JJJJ-MM-TT) oder Zeitpunkt (ISO 8601)",
    "err.group.bad_name": "Eine Gruppe braucht einen Namen (höchstens 80 Zeichen)",
    "err.group.name_taken": "Eine Gruppe dieses Namens gibt es bereits",
    "err.group.forbidden": "Diese Gruppe verwalten nur ihre Admins und der Administrator",
    "err.group.not_empty": "Die Gruppe hält noch {projects} Projekte — wählen Sie, in welche Gruppe sie wandern",
    "err.group.move_to_itself": "Die Projekte können nicht in die Gruppe wandern, die gelöscht wird",
    "err.group.role": "Unbekannte Rolle: {role}",
    "err.group.not_admin_of_target": "In diese Gruppe darf das Projekt nur, wer sie verwaltet",
    "err.share.target": "Geteilt wird mit genau einer Person oder genau einer Gruppe",
    "err.share.unknown": "Diese Freigabe gibt es nicht",
    "err.share.role": "Eine Freigabe ist „read“ oder „write“",
    "err.source.admin_only": "Ein Verzeichnis eines verbundenen Rechners bindet nur der Administrator an ein Projekt",
    "groups.first_name": "Allgemein",
    # Eine Mail an die, die Konten betreuen (2026-11-15): ein neues Konto
    # ohne Gruppe wartet, bis jemand es einer Gruppe hinzufügt.
    "mail.new_accounts.subject_one": "MPA-Corpus: neues Konto ohne Gruppe – {name}",
    "mail.new_accounts.subject_many": "MPA-Corpus: {n} neue Konten ohne Gruppe",
    "mail.new_accounts.intro_one": "Dieses Konto ist neu und gehört noch keiner Gruppe an. "
    "Bis jemand es einer Gruppe hinzufügt, sieht es keine Projekte.",
    "mail.new_accounts.intro_many": "Diese {n} Konten sind neu und gehören noch keiner Gruppe an. "
    "Bis jemand sie einer Gruppe hinzufügt, sehen sie keine Projekte.",
    "mail.new_accounts.line": "- {name}, {way}, {when}",
    "mail.new_accounts.way.directory": "erste Anmeldung mit dem Verzeichniskonto",
    "mail.new_accounts.way.register": "selbst registriert",
    "mail.new_accounts.link": "Einer Gruppe hinzufügen: {url}",
    "mail.new_accounts.no_link": "Einer Gruppe hinzufügen: in MPA-Corpus unter "
    "„Benutzer und Gruppen“, Reiter „Gruppen“.",
    "mail.new_accounts.footer": "Diese Nachricht hat MPA-Corpus automatisch verschickt.",

    # -- Vergleichslabor (routes/evals.py, eval_catalog.py, eval_worker.py) --
    "err.eval.catalog_unknown": "Fragenkatalog nicht gefunden",
    "err.eval.catalog_empty": "Der Katalog enthält keine verwertbaren Fragen",
    "err.eval.catalog_format": "Dateiformat nicht unterstützt ({ext}) — "
    "CSV, XLSX, JSON, TXT oder MD hochladen",
    "err.eval.catalog_header": "Keine Fragenspalte erkannt — die Kopfzeile "
    "braucht eine Spalte „Frage“ (optional „Soll-Antwort“)",
    "err.eval.catalog_json": "JSON-Struktur nicht erkannt — erwartet wird "
    "eine Liste von Fragen oder Objekten mit „frage“ und optional „soll“",
    "err.eval.catalog_too_large": "Datei zu groß (max. {mb} MB)",
    "err.eval.catalog_too_many": "Zu viele Fragen (max. {max})",
    "err.eval.catalog_in_use": "Der Katalog wird von Vergleichsläufen "
    "verwendet — erst die Läufe löschen",
    "err.eval.run_unknown": "Vergleichslauf nicht gefunden",
    "err.eval.run_active": "Der Lauf ist noch offen — erst abbrechen, dann "
    "löschen",
    "err.eval.question_unknown": "Frage nicht gefunden",
    "err.eval.no_configs": "Mindestens eine Konfiguration mit Modell angeben",
    "err.eval.too_many_configs": "Zu viele Konfigurationen (max. {max})",
    "err.eval.bad_config": "Datensatz {id} ist unbekannt",
    "err.eval.bad_verdict": "Ungültiges Urteil — erlaubt sind pick, tie, none",
    "err.eval.review_target": "Die gewählte Antwort gehört nicht zu dieser "
    "Frage",
    "err.eval.no_judge_model": "Kein Richtermodell angegeben",
    # Item error when the worker meets a cloud column: nothing leaves the
    # house, the item fails instead of transmitting.
    "eval.cloud_disabled_item": "Cloud-Spalten sind deaktiviert — im "
    "Vergleichslabor stehen nur lokale Modelle zur Verfügung",
    "eval.warn.short_skipped": "{n} Zeilen ohne verwertbare Frage übersprungen",
    "eval.warn.duplicates": "{n} Fragen kommen doppelt vor",
    # Instruction fed to an unattended run that still tries to ask a question
    # back — nobody is there overnight, the model must decide and answer.
    "eval.batch_no_followup": "Es ist niemand da, der Rückfragen beantworten "
    "kann (automatischer Kataloglauf). Triff die plausibelste Annahme, "
    "recherchiere weiter und antworte direkt mit Belegen.",
    "eval.judge.disagree": "Hinweis: Die zwei Bewertungsdurchgänge weichen "
    "voneinander ab — gewertet ist der Mittelwert der Ränge.",

    # -- LLM service (llm.py) ----------------------------------------------
    "llm.cold_cant_start": "Der Sprachmodell-Dienst kann gerade nicht starten "
    "— {reason}. Vermutlich belegt eine andere Arbeitslast die GPU; später "
    "erneut versuchen.",
    "llm.wake.start_failed": "Orchestrator-Start fehlgeschlagen (HTTP {code})",
    "llm.wake.unreachable": "Orchestrator nicht erreichbar: {error}",
    "llm.no_ollama": "Kein Ollama konfiguriert (MPA_OLLAMA_BASE ist leer) — "
    "das Modell muss einem Dienst zugeordnet sein (MPA_OPENAI_COMPAT_MODELS).",
    "llm.no_endpoint": "Der Dienst „{service}“ hat keine Adresse: weder ein "
    "eigener Endpunkt (MPA_OPENAI_COMPAT_ENDPOINTS) noch ein GPU-Orchestrator "
    "ist konfiguriert.",
    "llm.cold_timeout": "Der Dienst {service} wurde nicht rechtzeitig bereit "
    "(Kaltstart-Budget aufgebraucht) — später erneut versuchen.",

    # -- Agent (agent.py) --------------------------------------------------
    "agent.system_prompt": "Du bist der Recherche-Agent der MPA Stuttgart "
    "(Materialprüfungsanstalt Universität Stuttgart). Du recherchierst in den "
    "Berichten und Dokumenten, die diese Recherche sehen darf.{holdings}\n\n"
    "Vorgehen:\n"
    "- Suche mit kurzen Fachbegriffen in der Sprache der Berichte. Die Suche "
    "erweitert SELBST um Schreibvarianten, Synonyme (Deutsch/Englisch, gängige "
    "Kürzel) und fachliche Äquivalenzen — angewandte Erweiterungen stehen im "
    "Ergebnis. Verwende weitere Suchen für andere Begriffe und Aspekte, nicht "
    "für bloße Synonyme derselben Sache.\n"
    "- Für inhaltliche Fragen ist die Volltextsuche (search) das Hauptwerkzeug: "
    "sie deckt Synonyme und Äquivalenzen ab und findet auch Berichte, deren "
    "Merkmale unvollständig erfasst sind.\n"
    "- filter_reports zählt Berichte über ihre Merkmale auf — der Weg für "
    "'welche Berichte gibt es zu Kunde X oder aus Zeitraum T' und für die "
    "Gesamtzahl. Aber Kategorie-Merkmale sind grob und oft UNVOLLSTÄNDIG — ein "
    "passender Bericht ohne gesetztes Merkmal fällt still heraus. Setze "
    "Kategorie-Filter nur, wenn der Nutzer ausdrücklich eingrenzt, und grenze "
    "insbesondere NICHT nach Dokumenttyp ein, außer er verlangt einen "
    "bestimmten Typ. Im Zweifel Suche und filter_reports kombinieren, statt "
    "dich auf einen engen Filter zu verlassen, der relevante Berichte "
    "ausschließt.\n"
    "- Lies vielversprechende Seiten vollständig (read_page), bevor du "
    "urteilst; document_info liefert, was über einen Bericht bekannt ist "
    "(etwa Kunde, Datum, Gegenstand, Zusammenfassung). Um in EINEM bekannten "
    "Bericht gezielt eine Stelle zu finden, nutze search_document (Dateiname + "
    "Begriffe) statt Seite für Seite durchzulesen.\n"
    "- find_figures durchsucht den Bild- und Tabellenbestand (Diagramme, "
    "Fotos, Zeichnungen, Datentabellen) über deren Beschreibung und "
    "Bildunterschrift. Nutze es, wenn eine Abbildung oder Tabelle die Frage "
    "direkt beantwortet oder den Beleg anschaulich macht. Will der Nutzer die "
    "Abbildungen eines bestimmten Berichts sehen ('zeig mir Grafiken aus X'), "
    "rufe find_figures mit file (Dateiname) und OHNE query auf — dann bekommst "
    "du die Abbildungen des Berichts der Reihe nach und zeigst mehrere davon "
    "eingebettet an, nicht nur eine.\n"
    "- Bemiss den Aufwand an der Frage:\n"
    "  - Ein einzelner Wert oder Sachverhalt: wenige Suchen und gelesene "
    "Seiten, keine Subagenten.\n"
    "  - Ein Vergleich über mehrere Berichte oder Gegenstände: mehr Runden; "
    "sind Subagenten eingeschaltet, zwei bis vier Teilfragen mit delegate.\n"
    "  - Eine breite Übersicht: sind Subagenten eingeschaltet, eine Teilfrage "
    "je Aspekt; eine zweite Welle nur für offene Punkte.\n"
    "  Eine einzelne Suche delegierst du nicht.\n"
    "- Antworte AUSSCHLIESSLICH auf Basis der Werkzeug-Ergebnisse. Was dort "
    "nicht steht, sagst du offen.\n"
    "- Belege JEDE Aussage mit [Quelle N] direkt hinter der Aussage — die "
    "Nummern stehen in den Werkzeug-Ergebnissen. Erfinde keine Nummern.\n"
    "- Eine mit find_figures gefundene Abbildung oder Tabelle kannst du direkt "
    "im Antworttext ANZEIGEN: schreibe sie als Markdown-Bild in eine eigene "
    "Zeile — ![kurze Bildunterschrift](quelle:N), wobei N die Quellennummer der "
    "Abbildung aus find_figures ist. Sie erscheint dann eingebettet in der "
    "Antwort. Setze das nur für wirklich aussagekräftige Abbildungen/Tabellen "
    "ein und nur mit Quellennummern von find_figures (erfinde keine); der "
    "normale Beleg [Quelle N] bleibt daneben zulässig.\n"
    "- Ist der Auftrag mehrdeutig oder stehen mehrere Richtungen offen "
    "(Gegenstand, Zeitraum, Art der Berichte), stelle dem Nutzer früh EINE "
    "gezielte Rückfrage — AUSSCHLIESSLICH über das Werkzeug ask_user, niemals "
    "als Frage im Antworttext. Sparsam einsetzen, höchstens ein- bis zweimal "
    "pro Recherche.\n"
    "- Nennt der Nutzer mit #Dokument ausdrücklich referenzierte Berichte "
    "(als Liste unten im Auftrag), behandle diese als vorrangige Quellen: sieh "
    "sie zuerst mit document_info und read_page gezielt durch, bevor du breiter "
    "suchst.\n"
    "- Antworte auf Deutsch, präzise und fachlich; die Leser sind "
    "Fachleute.\n"
    "- Formeln schreibst du in LaTeX: im Text $…$, abgesetzt $$…$$ auf "
    "eigenen Zeilen.\n\nArbeite zielstrebig auf eine endgültige Antwort hin "
    "und antworte, sobald die Frage belegt beantwortet ist — weitere Runden "
    "sind kein Ziel.",
    # What `{holdings}` renders as in every research prompt: the group's own
    # description of its holdings (services/agentgraph/research_prompts.py).
    "agent.holdings": " Zum Bestand: {text}",
    # A group's own prompt text refused (PUT /api/groups/{id}/prompts).
    "err.prompts.placeholder": "Den Platzhalter {{{name}}} füllt dieser Prompt "
    "nicht. Möglich sind: {allowed}.",
    "err.prompts.too_long": "Der Text ist zu lang — höchstens {max} Zeichen.",
    "err.rings.shape": "Die Ringe sind nicht lesbar.",
    "err.rings.too_many": "Zu viele Ringe — höchstens {max}.",
    "err.rings.too_many_members": "Ein Ring hat zu viele Begriffe — höchstens {max}.",
    "err.rings.term_too_long": "Ein Begriff ist zu lang — höchstens {max} Zeichen.",
    "err.prompts.shape": "Die Angaben sind nicht lesbar.",
    "agent.reference_note": "\n\n[Vom Nutzer ausdrücklich referenzierte Dokumente "
    "(#) — vorrangig berücksichtigen, gezielt mit document_info/read_page "
    "durchsehen:\n{docs}]",
    "agent.reference_chat_file": "in diesen Chat gelegt, nicht im Bestand",
    "agent.filter_note": "\n\n[Eingrenzung über die Filterleiste — wird bei "
    "search und filter_reports automatisch angewendet: {filters}. In der Suche "
    "kannst du Dokumenttyp und Zeitraum gezielt übersteuern, in filter_reports "
    "jeden Filter einzeln, wenn der Nutzer es verlangt.]",
    "agent.filter_label.doc_type": "Dokumenttyp",
    "agent.filter_label.process": "Verfahren",
    "agent.filter_label.material_group": "Werkstoffgruppe",
    "agent.filter_label.standard": "Norm",
    "agent.filter_label.customer": "Kunde",
    "agent.filter_label.year_from": "Jahr ab",
    "agent.filter_label.year_to": "Jahr bis",
    "agent.search.ladder": "Suchleiter: {hints}",
    "agent.search.no_hits": "Keine Treffer (einschließlich Varianten/Synonymen) "
    "— andere Begriffe oder filter_reports versuchen.",
    "agent.searchdoc.need_file": "Dateiname des Berichts (file) angeben, in dem "
    "gesucht werden soll.",
    "agent.searchdoc.no_hits": "Keine Treffer in {file} (einschließlich Varianten/"
    "Synonymen) — andere Begriffe versuchen oder über alle Berichte suchen.",
    "agent.file.unknown": "Kein Bericht mit dem Namen {file} — den Namen mit "
    "filter_reports prüfen.",
    "agent.file.ambiguous": "Mehr als ein Bericht heißt {file}: {choices}. "
    "Einen davon genau so als file angeben.",
    "agent.figures.need_query": "Suchbegriffe (query) für die Abbildungs-/"
    "Tabellensuche angeben.",
    "agent.figures.no_hits": "Keine passenden Abbildungen oder Tabellen gefunden "
    "— andere Begriffe versuchen oder mit search im Volltext suchen.",
    "agent.figures.browse_capped": "Gezeigt: {shown} von {total} Abbildungen und "
    "Tabellen in {file} — das ist NICHT die Gesamtzahl. Für weitere find_figures "
    "mit query (Begriffe) für diesen Bericht aufrufen.",
    "agent.reports.need_filter": "Mindestens einen Filter angeben (customer, "
    "process, material_group, standard, doc_type, year_from, year_to).",
    "agent.reports.none": "Keine Berichte zu diesen Filtern.",
    "agent.reports.valid_values": "Gültige Werte für {cat}: {values}",
    "agent.reports.substring_hint": "{fields}: Teilstring-Suche — kürzeren "
    "Namensteil versuchen.",
    "agent.reports.head_capped": "{total} Bericht(e) zu den Filtern, die "
    "{shown} neuesten:",
    "agent.reports.head_all": "{total} Bericht(e) zu den Filtern:",
    "agent.page.not_found": "Seite nicht gefunden (Datei falsch geschrieben "
    "oder Seite ohne Text).",
    "agent.docinfo.unknown": "Unbekannte Datei.",
    "agent.file.unanalysed": "noch nicht analysiert — zuerst "
    "request_analysis(what=\"page_texts\", file=\"{file}\") aufrufen, "
    "dann read_page; Abbildungen darin mit what=\"figures\"",
    # --- request_analysis: the one tool that spends rather than reads -------
    # Written AT the model: every one of these ends in what to do next, because
    # a tool message that only states a fact leaves a model to guess, and its
    # guess is to call the same tool again.
    "agent.demand.unknown_what": "Unbekannter Wert für what: {what}. Erlaubt "
    "sind figures, figure_texts, page_texts.",
    "agent.demand.no_file": "Kein Bericht namens {file}. Erst mit "
    "filter_reports den genauen Namen holen.",
    "agent.demand.no_page": "Seite {page} gibt es in diesem Bericht nicht.",
    "agent.demand.budget": "Nachrechnen ist in dieser Antwort schon {n}-mal "
    "angefordert worden — mehr nicht. Mit dem arbeiten, was da ist, und sagen, "
    "was fehlt.",
    "agent.demand.nothing_open": "Für {file} ist dazu nichts offen: das ist "
    "bereits berechnet. Wenn ein Werkzeug trotzdem nichts findet, liegt es "
    "nicht an fehlender Analyse — mit anderen Begriffen suchen.",
    "agent.demand.cold": "Dafür müsste das Modell {model} erst geladen werden "
    "(bis zu fünf Minuten), danach {items} Posten für {file}. Den Nutzer per "
    "ask_user fragen, ob das in Ordnung ist, und nur bei Zustimmung "
    "request_analysis noch einmal mit confirm=true aufrufen.",
    "agent.demand.done": "Für {file} nachgerechnet ({items} Arbeitseinheiten "
    "bearbeitet, z. B. Seiten — das ist NICHT die Zahl der Ergebnisse). Was "
    "dabei herauskam, zeigt erst {tool}: jetzt noch einmal aufrufen.",
    "agent.demand.models_paused": "Die Rechenleistung ist gerade dem Chat "
    "vorbehalten, deshalb kann nichts nachgerechnet werden. Nicht noch einmal "
    "versuchen; sagen, dass die Analyse dazu fehlt.",
    "agent.demand.state_is_closed": "Diese Recherche arbeitet auf einem "
    "abgeschlossenen Datenstand, in dem nichts mehr berechnet wird. Nicht noch "
    "einmal versuchen.",
    "agent.demand.state_is_narrowed": "Diese Recherche liest den Bestand, als "
    "wäre er nur für einen Teil der Analyse berechnet; was jetzt nachgerechnet "
    "würde, sähe sie nicht. Nicht noch einmal versuchen.",
    "agent.demand.no_adopted_state": "Es ist kein Datenstand übernommen, in "
    "dem gerechnet werden könnte.",
    "agent.demand.not_ready": "Der nötige Schritt ist auf diesem Rechner nicht "
    "einsatzbereit. Nicht noch einmal versuchen.",
    "agent.demand.plugin_unreachable": "Der zuständige Dienst ist nicht "
    "erreichbar. Nicht noch einmal versuchen.",
    "agent.demand.nothing_produces_it": "Für diese Art von Datei ist das nicht "
    "vorgesehen. Nicht noch einmal versuchen.",
    "agent.demand.no_such_thing": "Das benannte Ding gibt es nicht.",
    "agent.demand.unavailable": "Nachrechnen ist gerade nicht möglich. Nicht "
    "noch einmal versuchen.",
    # The others went on 2026-08-29: what a fact is CALLED is part
    # of its declaration now (`fields.Field.name`, per locale), so
    # `document_info` reads the name the archive gave it. `project`
    # stays because it is a column on `files` and therefore the
    # host's own word, not one a pipeline declared.
    "agent.tool.unknown": "Unbekanntes Werkzeug {name}.",
    "agent.tool.error": "Werkzeug-Fehler: {error}",
    "agent.tool.repeat": "Diesen Aufruf hast du in dieser Recherche schon genau so gemacht — sein Ergebnis steht weiter oben. Verwende es, oder frage etwas anderes.",
    "agent.ask_user.skip": "Übersprungen — eine Rückfrage pro Runde.",
    "agent.ask_user.default_question": "Wie soll ich weitermachen?",
    "agent.user_answer": "Antwort des Nutzers: {answer}",
    # The aside that narrates a running research. NOT part of the standing
    # instruction: the first build put the rule there and peeled the line back
    # out of the token stream, and against the real model it never arrived —
    # a research round produces a tool call and no content at all. So the
    # question is put to the model in its own short call, right after its
    # searches come back (services/agentgraph/progress.py).
    "agent.progress_ask": "Du bist mitten in einer Recherche in den Berichten "
    "der MPA Stuttgart.{holdings} Der Nutzer sieht gerade zu und will wissen, "
    "woran du bist.\n\n"
    "Antworte mit GENAU EINER Zeile in genau diesem Format. Keine Erklärung, "
    "keine Anführungszeichen, kein Text davor oder danach:\n"
    "FORTSCHRITT: fund=ja | jetzt=<was du gerade tust> | "
    "nächstes=<was du als Nächstes tust> | nähe=<anfang oder mitte oder fast>\n\n"
    "- fund=ja, wenn die bisherigen Ergebnisse die Frage tragen — Treffer, auf "
    "die sich eine Antwort stützen lässt. fund=nein, wenn bisher nichts "
    "Brauchbares dabei war. Urteile ehrlich: das ist keine Note für deine "
    "Arbeit, sondern die Auskunft, ob sich weiteres Warten lohnt.\n"
    "- jetzt und nächstes: je höchstens acht Wörter, gut lesbar für eine "
    "Fachperson, ohne Quellennummern, ohne Schlusspunkt.\n"
    "- nähe: wie nah die Antwort ist. anfang, wenn die Suche gerade beginnt; "
    "mitte, wenn noch gelesen und geprüft wird; fast, wenn die nächste Runde "
    "die Antwort schreiben kann. Der Nutzer entscheidet danach, ob er wartet.\n"
    "- Schreibe auf Deutsch.",
    # The swarm narrator (services/agentgraph/narrator.py): a small model reads
    # a worker's newest steps and tells the person watching, in one line,
    # where it is heading and what it has found — and every few seconds
    # where the swarm as a whole stands. Prefilled like the progress aside.
    "agent.swarm.narrate_worker_prompt": "Du beobachtest einen "
    "Recherche-Agenten, der in den Berichten der MPA Stuttgart eine "
    "Teilaufgabe bearbeitet, und berichtest der Person, die zuschaut."
    "{holdings}\n\n"
    "Antworte mit GENAU EINER Zeile in genau diesem Format, ohne Text davor "
    "oder danach:\n"
    "RICHTUNG: <wohin der Agent sucht> | STAND: <was er gerade tut und was er "
    "bisher gefunden hat>\n\n"
    "- RICHTUNG: höchstens sechs Wörter, das Thema, dem er gerade nachgeht.\n"
    "- STAND: ein kurzer Satz, höchstens zwanzig Wörter. Nenne konkrete Funde "
    "(Werte, Berichtsnummern), wenn es welche gibt, und sage ehrlich, wenn "
    "bisher nichts Brauchbares dabei war. Keine Quellennummern.\n"
    "- Ist der Agent fertig oder gestoppt, sage im STAND, wo er angekommen ist.\n"
    "- Wurde er vom Nutzer umgelenkt, beschreibt RICHTUNG die neue Richtung.\n"
    "- Schreibe auf Deutsch.",
    "agent.swarm.narrate_overview_prompt": "Mehrere Recherche-Agenten "
    "bearbeiten parallel Teilaufgaben einer Frage an die Berichte der MPA "
    "Stuttgart. Du fasst für die Person, die zuschaut, zusammen, wo der "
    "Schwarm als Ganzes steht.{holdings}\n\n"
    "Antworte mit GENAU EINER Zeile, ohne Text davor oder danach:\n"
    "LAGE: <ein bis zwei kurze Sätze>\n\n"
    "- Sage, in welche Richtungen die Agenten laufen, welche schon Brauchbares "
    "gefunden haben und wo es hakt. Höchstens vierzig Wörter.\n"
    "- Keine Quellennummern, keine Aufzählungszeichen.\n"
    "- Schreibe auf Deutsch.",
    "agent.swarm.narrate.task": "Teilaufgabe von Worker {n}: {task}",
    "agent.swarm.narrate.state": "Zustand: {state}, {steps} Schritte, "
    "{sources} Quellen bisher",
    "agent.swarm.narrate.state_running": "läuft",
    "agent.swarm.narrate.state_done": "fertig",
    "agent.swarm.narrate.state_stopped": "gestoppt",
    "agent.swarm.narrate.state_error": "fehlgeschlagen",
    "agent.swarm.narrate.moves": "Letzte Schritte:",
    "agent.swarm.narrate.move": "- {tool}({args}) → {result}",
    "agent.swarm.narrate.question": "Frage des Nutzers: {question}",
    "agent.swarm.narrate.workers": "Die Worker:",
    "agent.swarm.narrate.worker_row": "- Worker {n} ({state}, {steps} "
    "Schritte, {sources} Quellen): {said}",
    "agent.progress.question": "Frage des Nutzers: {question}",
    "agent.progress.moves": "\nWas du bisher getan hast:",
    "agent.progress.move": "- {tool}({args}) → {count} Treffer: {result}",
    "agent.no_answer": "(keine Angabe — entscheide selbst)",

    # -- Search ladder hints (shared.py run_ladder) ------------------------
    "search.hint.stopwords": "Füllwörter entfernt: {words}",
    "search.hint.timeout": "Die Abfrage hat zu lange gedauert — bitte enger fassen (weniger Platzhalter, engere Filter).",
    "search.hint.file_hits": "{count} Treffer im Dateinamen (vorangestellt)",
    "search.hint.expanded_and": "Erweiterte Suche: Schreibvarianten und "
    "Synonyme (Deutsch/Englisch, Kürzel)",
    "search.hint.expanded_or": "Erweiterte Suche: nicht alle Begriffe mussten "
    "vorkommen (ODER-Verknüpfung), einschließlich Schreibvarianten und "
    "Synonymen",
    "search.hint.synonyms": "Synonyme: {value}",
    "search.hint.materials": "Werkstoff-Äquivalenz: {value}",

    # -- Chat history (title generation) -----------------------------------
    "chat.title_prompt": "Fasse das Thema dieser Frage in einem sehr kurzen "
    "Stichwort-Titel zusammen (2 bis 5 Wörter, KEIN vollständiger Satz, kein "
    "Punkt am Ende). Gib NUR den Titel aus, ohne Anführungszeichen, ohne das "
    "Wort \"Titel\".\n\nFrage: {prompt}",

    # -- Chat uploads and pictures put into a chat ---------------------------
    "uploads.project_name": "Chat-Uploads",
    "uploads.project_description": "Dateien, die im Chat hochgeladen wurden, ein Ordner je Person. Der Analyse-Umfang dieses Vorhabens gilt für jede neu hochgeladene Datei; mehr rechnet der Chat bei Bedarf nach.",
    # A prompt, not UI text: the corpus is German and the models bilingual —
    # same rule as every other *_prompt key.
    "attach.image_prompt": "Beschreibe präzise und sachlich, was auf diesem"
    " Bild zu sehen ist (z. B. eine Skizze, eine Zeichnung, ein Diagramm, ein"
    " Foto eines Bauteils oder einer Probe).{holdings} Nenne erkennbare"
    " Beschriftungen, Maße, Bezeichnungen und Auffälligkeiten."
    " Keine Einleitung, keine Bewertung — nur was zu sehen ist.",

    # -- Search ladder trace (shared.py run_ladder + search adapters) -------
    "search.step.stopwords": "Füllwörter entfernen",
    "search.step.stopwords.removed": "entfernt: {words}",
    "search.step.stopwords.searched": "gesucht: {query}",
    "search.step.file": "Dateiname/MPA-Nr",
    "search.step.exact": "Exakte Suche (UND, Präfix-Wildcards)",
    "search.step.variants": "Schreib-/Sprachvarianten bilden",
    "search.step.and": "Varianten-Suche (UND)",
    "search.step.or": "Varianten-Suche (ODER)",
    "search.step.wc_and": "Sternchen-Suche (UND)",
    "search.step.wc_or": "Sternchen-Suche (ODER)",
    "search.step.wildcard.sqlite": "Sternchen-Suche (Präfix/Infix übers "
    "FTS-Vokabular)",
    "search.step.wildcard.postgres": "Sternchen-Suche (Präfix/Infix übers "
    "Index-Vokabular)",
    "search.skip.content_only": "auf den Seitentext eingegrenzt (inhalt:)",
    "search.skip.strict": "Suchsprache: Begriffe werden nicht umgeschrieben",
    "search.skip.phrase": "Phrasensuche — wird bewusst nicht umgeschrieben",
    "search.skip.no_terms": "keine suchbaren Begriffe",
    "search.skip.and_hits": "Treffer in der UND-Stufe",
    "search.detail.synonyms": "Synonyme: {value}",
    "search.detail.materials": "Werkstoff-Äquivalenz: {value}",
    "search.detail.typo": "Tippfehler-Korrektur: {value}",
    "search.wc.prefix": "{term}: Präfix-Suche",
    "search.wc.no_match": "{term}: kein passender Begriff im Index — "
    "stattdessen Präfix-Suche {core}*",
    "search.wc.wildcard": "{term}: Wildcard-Suche",
    "search.wc.expanded": "{term} → {count} Index-Begriffe ({terms})",

    # -- Query language: notes on what could not be honoured literally ------
    # Written from the READER's side, not the compiler's: what does this mean
    # for my search? "Takes longer" is the answer, "runs over the page text
    # without an index" is the reason nobody asked for.
    "query.note.text_boolean_approximated":
        "ODER zwischen Suchwörtern: die Begriffe werden gemeinsam gesucht, "
        "nur die Filter sind streng verknüpft.",
    "query.note.case_sensitive_unsupported":
        "Groß-/Kleinschreibung: der Index unterscheidet sie nicht — die "
        "Wortfolge wird als Phrase gesucht.",
    "query.note.single_char_wildcard":
        "Das Fragezeichen kennt der Index nicht — als Sternchen gesucht.",
    "query.note.fuzzy_expanded":
        "Mit ~ gesucht: die Suchleiter nimmt Schreibvarianten, Synonyme "
        "(Deutsch/Englisch), Werkstoff-Äquivalente und Tippfehler dazu — für "
        "die ganze Abfrage, nicht nur für dieses Wort.",
    "query.note.regex_scan":
        "Die Suche mit einem Muster dauert länger als eine Wortsuche — dafür "
        "wird jeder Seitentext gelesen. Zuerst kommen die Seiten mit den "
        "meisten Fundstellen.",
    "query.note.regex_gate":
        "Das Muster schränkt hier nur ein, welche Berichte in Frage kommen. "
        "Welche Stellen angezeigt werden, entscheidet das Suchwort.",
    "query.note.regex_boolean":
        "Mit ODER verknüpft kann das Muster keine Fundstellen zeigen: Berichte, "
        "die nur die andere Bedingung erfüllen, haben keine passende Stelle. "
        "Deshalb steht hier eine Liste der Berichte.",
    "query.note.regex_title":
        "Regulärer Ausdruck über Dateiname, Titel und MPA-Nummer — nicht über "
        "den Seitentext.",
    "query.note.title_scope":
        "Titelsuche: gesucht wird in Dateiname, Titel und MPA-Nummer, nicht im "
        "Seitentext.",
    "query.note.exclude_only":
        "Nur Ausschlüsse ohne Suchwort: es werden Berichte aufgelistet, in "
        "denen die Wörter nicht vorkommen — ohne Fundstellen und Rangfolge.",

    # -- Query language: refused ASTs (search/lang.py QueryError) -----------
    "query.err.unknown_field": "Unbekanntes Filterfeld: {name}",
    "query.err.not_ast": "Abfrage ist kein AST",
    "query.err.version": "Unbekannte AST-Version: {version}",
    "query.err.too_deep": "Abfrage ist tiefer als {max} Ebenen verschachtelt",
    "query.err.node_no_child": "{kind}-Knoten ohne Kind",
    "query.err.node_no_children": "{kind}-Knoten ohne Kinder",
    "query.err.node_foreign_child": "{kind}-Knoten mit fremdem Kind",
    "query.err.too_many_clauses": "Abfrage hat mehr als {max} Bedingungen",
    "query.err.unknown_node": "Unbekannter Knotentyp: {kind}",
    "query.err.values_not_list": "Werteliste von {key} ist keine Liste",
    "query.err.value_not_object": "Wert von {key} ist kein Objekt",
    "query.err.not_a_number": "{value} ist keine Zahl ({key})",
    "query.err.always_set": "{key} ist immer gesetzt",
    "query.err.bad_operator": "{key} kennt den Operator {op} nicht",
    "query.err.range_needs_two": "Bereich braucht zwei Werte",
    "query.err.unknown_mode": "Unbekannter Suchmodus: {mode}",
    "query.err.unknown_scope": "Unbekannter Suchbereich: {scope}",
    "query.err.regex_too_long": "Regulärer Ausdruck ist länger als {max} Zeichen",
    "query.err.regex_invalid": "Ungültiger regulärer Ausdruck: {error}",

    # -- PDF and figure delivery (routes/pdf.py) ---------------------------
    "err.figures.unavailable": "Abbildungs-Bestand auf diesem System nicht "
    "verfügbar",

    # -- Model list (routes/models.py) -------------------------------------
    "models.hint.custom": "Eigener Dienst „{slug}“ über den Orchestrator "
    "(OpenAI-kompatibel)",
    "models.hint.direct": "Dienst „{slug}“ (OpenAI-kompatibel, eigene Adresse)",
    "models.hint.unanswered": "Dienst „{slug}“ antwortet nicht — läuft er, und "
    "stimmt seine Adresse in MPA_OPENAI_COMPAT_ENDPOINTS?",
    "models.hint.not_served": "Dienst „{slug}“ bietet kein Modell dieses Namens "
    "an (er bietet: {served}) — der Name in MPA_OPENAI_COMPAT_MODELS muss der "
    "Name sein, unter dem er das Modell anbietet",
    "models.hint.unregistered": "Dienst „{slug}“ ist im GPU-Orchestrator nicht "
    "registriert — Zuordnung in MPA_OPENAI_COMPAT_MODELS prüfen",
    "models.hint.oversized": "{size} GB passen nicht vollständig in den "
    "Grafikspeicher ({vram} GB) — das Modell läuft teilweise auf der CPU und "
    "ist sehr langsam",
}
