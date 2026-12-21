"""The default prompts of the node catalogue.

They live here rather than beside the executors that send them, because a
prompt is not part of the EXECUTION — it is part of the STEP. An unset prompt
parameter falls back to the default below, and that default therefore goes into
the step fingerprint: change a word here and every result computed with it
belongs to a different step.

Everything that sends one of these prompts imports it from here — `vlm`,
`metadata`, `figures`, `docgraph` re-export the constant rather than carrying
their own copy. A second copy would be a second fingerprint: results written
under a `step_key` nothing reads back.

German on purpose: the corpus is German, the models are bilingual, and
translating a prompt is a behavioural change that needs its own benchmark
(CLAUDE.md).
"""
from __future__ import annotations

# PAGE_PROMPT stood here. Reading a page as a PICTURE is the PDF
# plugin's step since 2026-08-24, and a step's default prompt goes
# into that step's fingerprint — so it lives with the step
# (`mpa_pdf_plugin.transcribe.PAGE_PROMPT`). This catalogue is for the
# prompts of the ENGINE's own nodes.


# The metadata extraction. What it ASKS FOR is no longer written out here:
# `{fields}` is rendered from the `fields` declaration of the executing
# `llm.extract` node (`mpa_corpus.fields`, `executors.metadata.field_schema`),
# so the JSON object the model is asked for, the ids the answer is stored
# under, the vocabulary it is validated against and the names the interface
# shows are ONE list in one form.
#
# It used to spell eight German keys (`kunde`, `pruefdatum`, `werkstoffgruppen`
# …) which `metadata.save_meta` then mapped onto ten field ids that
# `mpa_corpus.fields` registered a third time. Three places that had to agree,
# none of which a deployment could reach; the department that wanted a ninth
# fact got a code change.
#
# `{known}` is what an earlier attribute step already put on the file's row,
# under the names the declaration gives those fields. It was `{type_hint}`,
# which rendered `doc_type` with what that column MEANS in this archive
# ("Dokumenttyp laut Dateiname") written into the sentence.
#
# What is left here is the FRAME — who is being read, and the rules that hold
# whatever is asked for. It stays German (CLAUDE.md) and names no department:
# it named one department's subject until 2026-10-21,
# when the tool became the whole MPA's and each group got a pipeline of its
# own. A group that wants its subject named edits it in its node.
#
# Since 2026-11-30 no default names the institute or the document kind either
# ("aus einem Prüf- oder Forschungsbericht der MPA …"). Every default here
# but the picture reading carries `{holdings}`, the group's description of its
# holdings, which the graph substitutes when it is saved and keys over
# (`mpa_corpus.holdings`). Installations that ran the old texts had them
# pinned into their nodes first (`tools/pin_prompt_defaults.py`), so this
# re-keyed nothing there.
META_PROMPT = """Du extrahierst Metadaten aus einem Dokument.{holdings} Unten stehen \
Auszüge aus dem Dokument "{filename}"{known}.

Antworte NUR mit einem JSON-Objekt mit exakt diesen Feldern:
{{
{fields}
}}

Regeln: Nichts erfinden — leere Listen und null sind zulässig und besser als \
geraten. Kürzellisten sind abschließend; passt nichts, bleibt die Liste leer.

{excerpts}"""


# Prompt of the description step. Since the pipeline graph (2026-08-13) this is
# only the SEED for a new `vision.describe` node — the live text is the node
# parameter and is edited in the pipeline editor. The German wording stays
# (German corpus, bilingual VLM, see CLAUDE.md); the placeholders are English.
#
# {kind_label}    "Abbildung" / "Tabelle"
# {kind_examples} the kind-dependent list of examples
# {context}       caption + referencing sentences + page-text slice (may be empty)
# {structure}     result of an upstream vision.structure node (may be empty)
DEFAULT_DESCRIBE_PROMPT = (
    "Du siehst eine einzelne {kind_label} aus einem Dokument.{holdings} "
    "Beschreibe sie knapp und sachlich (1–3 Sätze):\n"
    "- Art ({kind_examples}),\n"
    "- dargestellter Gegenstand (Bauteil, Probe, Material, Prüfung, wenn aus "
    "dem Kontext erkennbar),\n"
    "- bei Diagrammen: Achsenbeschriftung und Kernaussage.\n"
    "Nenne die Bild-/Tabellennummer, wenn sie im Kontext steht. "
    "Gib NUR die Beschreibung zurück, keine Einleitung.{context}{structure}"
)


# The reading of a picture that IS its file — a photograph, a screenshot, a
# sketch put into a chat (2026-10-14). The seed draws it on a picture branch
# whose divider has no words (`graph._seed_graph`). Unlike a crop on a report
# page there is no page text around it, so the description is the picture's
# ONLY reading: everything legible on it is transcribed, or nobody can ask
# about it. The short default above summarised a dimensioned sketch as "a
# V-shaped butt joint" and left out the material, the process and the test
# printed under it.
PICTURE_READING_PROMPT = (
    "Du siehst ein einzelnes Bild, das als eigene Datei vorliegt (Foto, "
    "Screenshot, Skizze, Zeichnung oder Scan) — es gibt keinen Text darum "
    "herum, deine Beschreibung ist alles, was über das Bild gelesen werden "
    "kann. Beschreibe es vollständig und sachlich:\n"
    "- Art des Bildes und dargestellter Gegenstand,\n"
    "- JEDE lesbare Beschriftung, Überschrift, Bemaßung, Zahl, Einheit, "
    "Bezeichnung und Tabelle WÖRTLICH, wie sie dasteht,\n"
    "- bei Diagrammen: Achsen mit Größe und Einheit, Legende, abgelesene "
    "Werte,\n"
    "- bei Fotos: sichtbare Befunde (Risse, Schäden, Verformungen, "
    "Verfärbungen …) mit ihrer Lage.\n"
    "Unleserliches nennst du „nicht lesbar“; erfinde keine Werte, Bezeichnungen "
    "oder Normen. Gib NUR die Beschreibung zurück, keine Einleitung."
    "{context}{structure}"
)


# The default prompt of the docgraph.link node (German — model prompts stay in
# German per the project language rules; the code around them is English).
DEFAULT_LINK_PROMPT = (
    "Du analysierst den semantischen Aufbau einer Seite eines Dokuments."
    "{holdings} Du siehst das Seitenbild und die "
    "bereits extrahierten Blöcke mit ihren IDs:\n\n{blocks}\n\n"
    "Verbinde die VORHANDENEN Blöcke. Erfinde keinen Text und keine neuen "
    "Blöcke. Antworte NUR mit JSON in genau dieser Form:\n"
    '{{"headings": [{{"block": ID, "level": 1}}],\n'
    ' "kinds": [{{"block": ID, "kind": "formula"}}],\n'
    ' "links": [{{"from": ID, "to": ID, "kind": "caption_of"}}],\n'
    ' "units": [{{"blocks": [ID, ID], "label": "kurzes Thema"}}],\n'
    ' "continues_prev": false, "continues_next": false}}\n\n'
    "Regeln:\n"
    "- headings: Blöcke, die Kapitel- oder Abschnittsüberschriften sind "
    "(level 1 = oberste Ebene).\n"
    "- kinds: NUR Blöcke, deren Art im Verzeichnis falsch ist (erlaubt: text, "
    "heading, table, figure, formula, caption).\n"
    "- links: caption_of = Unterschrift zu Abbildung/Tabelle; refers_to = "
    "Textstelle verweist auf Abbildung/Tabelle/Formel; interprets = Textstelle "
    "deutet eine Darstellung oder Messung; quantifies = Textstelle nennt "
    "Zahlenwerte zu einem Block; same_context = gleicher Versuch bzw. gleicher "
    "Beleg-Zusammenhang.\n"
    "- units: inhaltlich zusammengehörige Blockgruppen (eine Aussage, ein "
    "Versuch, ein Ergebnis); jeder Textblock gehört zu höchstens einer Gruppe; "
    "label ist eine knappe Themenangabe (max. 8 Wörter), kein neuer Inhalt.\n"
    "- continues_prev/continues_next: true, wenn der erste/letzte Textblock "
    "mitten im Satz beginnt bzw. endet (Seitenumbruch)."
)


# The default prompt of the `vision.analyze` node (2026-09-28) — the DEEP
# reading of one part as a picture, beside its authoritative text.
#
# What it asks for is the opposite of a transcription. The page's own text
# (`{context}`, the composed native/OCR reading) is handed in as the source of
# every number and name, and the model is told to take them from there rather
# than re-read them off the raster; what it adds is what a text layer cannot
# carry — the curves of a diagram, the cells of a table that has no text
# layer, the findings on a photograph. Fixed headings in a fixed order, so the
# executor can check that an answer is one (`executors.analyze`) and so a
# reader knows where to look; a section with nothing in it says so instead of
# being left out. Uncertainty is a section of its own and never a value.
#
# German, like every prompt of this catalogue: the corpus is German and a
# German report is read by a German prompt. The placeholder is English.
DEFAULT_ANALYZE_PROMPT = (
    "Du siehst EINE Seite eines Dokuments als Bild.{holdings} Unten steht "
    "außerdem der Text, den die Textebene dieser Seite hergibt. Dieser Text "
    "ist die verbindliche Quelle für alle Zahlen, Bezeichnungen, "
    "Materialangaben und Normen: übernimm sie von dort und lies sie nicht "
    "neu aus dem Bild ab. Deine Aufgabe ist, was der Text NICHT hergibt — "
    "Diagramme und Kurven, Tabellen ohne Textebene, Fotos, Skizzen, Stempel, "
    "handschriftliche Vermerke.\n\n"
    "Antworte als Markdown mit genau diesen sechs Überschriften in dieser "
    "Reihenfolge. Ein Abschnitt, zu dem die Seite nichts hergibt, enthält nur "
    "die Zeile „keine“.\n\n"
    "## Aufbau\n"
    "Was die Seite enthält: Abschnitte, Tabellen, Diagramme, Fotos, Skizzen — "
    "je mit Bild- oder Tabellennummer und Unterschrift, wie sie auf der Seite "
    "stehen.\n\n"
    "## Tabellen\n"
    "Jede Tabelle als Markdown-Tabelle: Zellwerte exakt wie gedruckt, "
    "Einheiten in der Kopfzeile. Steht die Tabelle bereits im Seitentext, "
    "übernimm die Werte von dort und lies sie nicht neu ab.\n\n"
    "## Diagramme\n"
    "Je Diagramm: Art (Linien-, Balken-, Streudiagramm, Messkurve, "
    "Zeitverlauf, Kennlinie …); Achsen mit "
    "Größe, Einheit und Wertebereich; Kurven und Legende; Werte an "
    "beschrifteten oder markierten Punkten, je mit Einheit; der Verlauf in "
    "einem Satz; und eine Zeile „Ablesegenauigkeit: …“ (Rasterweite, "
    "Markierungen, Unschärfe — wie genau ein Wert aus der Grafik abzulesen "
    "ist).\n\n"
    "## Fotos\n"
    "Je Foto: Gegenstand; Bauteil, Probe, Material und Prüfung, sofern "
    "beschriftet oder im Seitentext belegt; sichtbare Befunde mit ihrer Lage — "
    "Risse, Schäden, Verformungen, Verfärbungen, Bruchflächen; Maßstab oder "
    "Vergrößerung, wenn angegeben.\n\n"
    "## Bezüge\n"
    "Verweise, die auf der Seite stehen: andere Seiten, Bilder, Tabellen, "
    "Anlagen, Normen und Prüfvorschriften.\n\n"
    "## Unsicher\n"
    "Was unleserlich, abgeschnitten oder mehrdeutig ist. Nie raten: was du "
    "nicht sicher lesen kannst, steht hier als „nicht lesbar“ und nirgends "
    "sonst als Wert.\n\n"
    "Regeln: Nichts erfinden — keine Werte, Nummern, Bezeichnungen oder Normen, "
    "die nicht auf der Seite stehen. Zahlen exakt wie gedruckt, mit "
    "Dezimalkomma und Einheit. Keine Einleitung, keine Zusammenfassung, keine "
    "Abschrift des Fließtexts.\n\n"
    "Text der Seite:\n\"\"\"\n{context}\n\"\"\""
)
