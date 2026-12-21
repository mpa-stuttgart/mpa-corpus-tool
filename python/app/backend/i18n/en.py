# -*- coding: utf-8 -*-
"""American-English locale. Flat {key: template} catalog — keep the keys in sync
with de.py (the default language). Placeholders use str.format; literal braces in
the LLM prompt JSON examples are doubled ({{ }})."""
from __future__ import annotations

MESSAGES: dict[str, str] = {
    # -- API / HTTP errors (routes + deps) ---------------------------------
    "err.llm.stuck": "The model service was still not ready after several "
    "minutes of waiting (GPU cold start or GPU busy) — please try again",
    "err.llm.http": "LLM backend reports HTTP {code} ({reason})",
    "err.llm.unreachable": "LLM backend unreachable: {reason}",
    "err.llm.timeout": "LLM backend not responding (timeout) — a GPU cold start "
    "can take minutes, try again",
    "err.internal": "Internal error: {error}",
    "err.import.disabled": "Import is not enabled — set MPA_IMPORT_TOKEN on the "
    "backend",
    "err.content.plugin_only": "This door is for plugins — a signed-in user does\n"
                                "not write into the corpus here",
    "err.content.rendition_kind": "Not a permitted rendition kind",
    "err.content.not_made": "This file cannot be made into the form it would be shown in here",
    "err.import.unclaimed": "Nothing here reads this kind of file — no plugin "
                            "claims {media}",
    "err.import.no_group": "The import needs a group (group=<name>) to put the file into",
    "err.import.empty_body": "Empty body — no data received",
    "err.import.no_pdf": "Not a PDF (missing %PDF signature)",
    "err.import.unknown_reference": "Unknown reference file: {name}",
    "err.import.token": "Invalid or missing import token",
    "err.question.empty": "Question must not be empty",
    "err.agent.session_unknown": "Agent session unknown or expired — restart "
    "the research",
    "err.model.external": "{model} runs outside the house — only models in "
    "the house compute here",
    "err.auth.required": "Sign-in required",
    "err.admin.required": "Administrator rights required",
    "err.chat.unknown": "Chat not found",
    "err.comparison.unknown": "Comparison not found",
    "err.comparison.column_unknown": "Comparison column not found",
    "err.comparison.forbidden": "The comparison is not open to you in this group",
    "err.pipeline.unknown": "Pipeline not found",
    "err.model_offer.invalid": "The offer names, per slot (chat, vision, embedding), a list of model names or nothing",
    "err.model_tags.invalid": "A tag needs a name of letters, digits, “-”, “_”, “.” or “:” and a model that is not itself a tag",
    "err.group.has_pipeline": "The group already has a pipeline of its own",
    "err.run.nothing_to_save": "This pipeline has no run to save into yet — start a new run",
    "err.run.adopted_stop": "The dataset in use keeps itself up to date and cannot be stopped — pause the pipeline instead",
    "err.run.unknown": "Run not found",
    "err.run.not_ready": "Only a run with a pinned dataset can be used",
    "err.doc.unknown": "Unknown file",
    "err.doc.not_found": "Document not found",
    "err.project.unknown": "Project not found",
    "err.project.other_group": "This project is in the group “{group}”.",
    "err.group.not_enterable": "You are not in this group.",
    "err.source.gone": "That source is not connected right now — the project was not created",
    "projects.source.builtin": "In this platform",
    "projects.source.builtinHint": "Files are uploaded and stored here.",
    "projects.source.connector": "Directory ({plugin})",
    "projects.source.connectorHint": "The structure is mirrored; the files stay where they are and are fetched when opened.",
    "err.project.bad_name": "Invalid name — no path separators, no control characters, at most 200 characters",
    "err.file.unknown": "File not found",
    "err.content.not_stored": "This file has no stored content on the platform",
    "err.content.version": "Version {asked} of this file is not the stored one ({have})",
    "err.content.range": "Requested range is outside the file",
    "err.content.holder_unreachable": "This file is on a machine that is not connected right now — it stays in the corpus and can be read once the machine is back",
    "err.item.no_media": "There is no view of {type}",
    "err.plugin.no_model": "The step \u201c{kind}\u201d declares no model — a step that spends one has to say so (`model_param`), or the brake cannot hold it",
    "err.plugin.not_yours": "The step \u201c{kind}\u201d does not belong to this plugin",
    "err.plugin.model_payload": "Too much image data for one model call",
    "err.plugin.model_failed": "The model service returned nothing",
    "err.plugin.model_asleep": "The service for this model did not wake up: {error}",
    "err.model.repeated": "The model repeated itself ({loop}) and did not come out of it in {attempts} attempts",
    "err.attach.kind": "{name}: this format cannot be read — no plugin takes it, and it is not text (txt, md, csv, json, log)",
    "err.attach.sign_in": "{name}: sign in to upload — an uploaded document is stored and analysed, and it belongs to somebody",
    "err.attach.size": "{name}: larger than {mb} MB",
    "err.attach.broken": "{name}: the file could not be read",
    "err.attach.empty": "{name}: no text found (scanned PDF without a text layer?)",
    "err.feedback.empty": "The feedback is empty",
    "err.feedback.too_long": "The feedback is too long — please keep it under 10,000 characters",
    "err.feedback.location_too_long": "The location sent with the feedback is too large",
    "err.feedback.not_found": "Feedback not found",
    "err.audio.unavailable": "Dictation is not set up on this instance",
    "err.audio.size": "The recording is too long — please dictate in shorter passages",
    "err.audio.empty": "No recording arrived",
    "err.audio.silent": "Nothing heard — was the microphone muted?",
    "err.audio.service": "The speech recognition service is not responding",
    "err.model.prompt_too_long": "The prompt does not fit the context window (about {needed} of {budget} tokens) — raise num_ctx or send less text",
    "err.model.truncated": "The answer ran into its token budget ({num_predict}) before it was complete — raise max_tokens",
    "err.plugin.models_paused": "Models are paused \u2014 the step \u201c{kind}\u201d spends no call while the brake is on",
    "err.item.unknown": "No such item",
    "err.plugin.no_ui": "The plugin \u201c{plugin}\u201d contributes no interface",
    "err.plugin.unreachable": "The plugin \u201c{plugin}\u201d cannot be reached right now — its interface is missing, the rest of the application is not",
    "err.file.name_taken": "A file of that name already exists at this place in the project",
    "err.file.folder_not_empty": "The folder is not empty — remove its contents first",
    "err.mirror.no_rename": "This project mirrors a directory, and that directory is shared read-only — the machine holding the file decides its name and its place.",
    "err.mirror.no_delete": "This project mirrors a directory that is shared read-only — the file would have to be deleted where it lies.",
    "err.mirror.no_upload": "The platform may not write into this mirrored directory — the machine holding it shares it read-only.",
    "err.mirror.no_folder": "In a mirrored directory a folder appears when a file is put into it — there is no empty one to make here.",
    "err.source.not_offered": "The machine is connected but no longer offers this directory — it was renamed, moved, or taken out of its configuration. What is already in the corpus stays readable.",
    "err.cursor.invalid": "Invalid pagination cursor",
    "err.ast.invalid": "The query is not valid JSON",
    "err.user.not_found": "Account not found",
    "err.user.last_admin": "The last administrator cannot be removed",
    "err.user.cannot_delete_self": "You cannot delete your own account here — "
    "another administrator can do that",
    "err.setting.invalid": "Unknown setting: {key}",
    "err.config.unknown": "Unknown configuration",
    "err.project.forbidden": "You may read this project but not change it — the admins of its group change it",
    "err.user.taken": "This user name is taken",
    "err.user.bad_username": "A user name has 3 to 32 characters: letters, digits, dot, hyphen and underscore",
    "err.user.weak_password": "A password has at least 8 characters",
    "err.user.local_disabled": "Local accounts are switched off; accounts come from the directory",
    "err.user.not_a_person": "Only a person can be an administrator, not a directory group",
    "err.group.unknown": "Group not found",
    "err.usage.bad_period": "A period needs a start before its end, as a date (YYYY-MM-DD) or a point in time (ISO 8601)",
    "err.group.bad_name": "A group needs a name (at most 80 characters)",
    "err.group.name_taken": "A group of this name exists already",
    "err.group.forbidden": "Only the group's admins and the administrator manage this group",
    "err.group.not_empty": "The group still holds {projects} projects — choose the group they move to",
    "err.group.move_to_itself": "The projects cannot move to the group being deleted",
    "err.group.role": "Unknown role: {role}",
    "err.group.not_admin_of_target": "Only who manages a group may move a project into it",
    "err.share.target": "A project is shared with exactly one person or exactly one group",
    "err.share.unknown": "No such share",
    "err.share.role": "A share is \"read\" or \"write\"",
    "err.source.admin_only": "Only the administrator binds a directory of a connected machine to a project",
    "groups.first_name": "General",
    "mail.new_accounts.subject_one": "MPA-Corpus: new account in no group – {name}",
    "mail.new_accounts.subject_many": "MPA-Corpus: {n} new accounts in no group",
    "mail.new_accounts.intro_one": "This account is new and belongs to no group yet. "
    "Until somebody adds it to a group, it sees no projects.",
    "mail.new_accounts.intro_many": "These {n} accounts are new and belong to no group yet. "
    "Until somebody adds them to a group, they see no projects.",
    "mail.new_accounts.line": "- {name}, {way}, {when}",
    "mail.new_accounts.way.directory": "first sign-in with the directory account",
    "mail.new_accounts.way.register": "registered themselves",
    "mail.new_accounts.link": "Add to a group: {url}",
    "mail.new_accounts.no_link": "Add to a group: in MPA-Corpus under "
    "“Users and groups”, tab “Groups”.",
    "mail.new_accounts.footer": "This message was sent automatically by MPA-Corpus.",

    # -- Comparison lab (routes/evals.py, eval_catalog.py, eval_worker.py) --
    "err.eval.catalog_unknown": "Question catalog not found",
    "err.eval.catalog_empty": "The catalog contains no usable questions",
    "err.eval.catalog_format": "Unsupported file format ({ext}) — upload "
    "CSV, XLSX, JSON, TXT or MD",
    "err.eval.catalog_header": "No question column recognized — the header "
    "row needs a \"Frage\"/\"Question\" column (optional expected answer)",
    "err.eval.catalog_json": "JSON structure not recognized — expected a "
    "list of questions or of objects with \"question\" and optional "
    "\"expected\"",
    "err.eval.catalog_too_large": "File too large (max. {mb} MB)",
    "err.eval.catalog_too_many": "Too many questions (max. {max})",
    "err.eval.catalog_in_use": "Comparison runs still reference this catalog "
    "— delete the runs first",
    "err.eval.run_unknown": "Comparison run not found",
    "err.eval.run_active": "The run is still open — cancel it before "
    "deleting",
    "err.eval.question_unknown": "Question not found",
    "err.eval.no_configs": "Provide at least one configuration with a model",
    "err.eval.too_many_configs": "Too many configurations (max. {max})",
    "err.eval.bad_config": "Dataset {id} is unknown",
    "err.eval.bad_verdict": "Invalid verdict — allowed are pick, tie, none",
    "err.eval.review_target": "The picked answer does not belong to this "
    "question",
    "err.eval.no_judge_model": "No judge model given",
    # Item error when the worker meets a cloud column: nothing leaves the
    # house, the item fails instead of transmitting.
    "eval.cloud_disabled_item": "Cloud columns are disabled — only local "
    "models are available in the comparison lab",
    "eval.warn.short_skipped": "Skipped {n} lines without a usable question",
    "eval.warn.duplicates": "{n} questions appear more than once",
    # Instruction fed to an unattended run that still tries to ask a question
    # back — nobody is there overnight, the model must decide and answer.
    "eval.batch_no_followup": "Nobody is available to answer questions back "
    "(automated catalog run). Make the most plausible assumption, keep "
    "researching and answer directly with citations.",
    "eval.judge.disagree": "Note: the two judging passes disagree — the mean "
    "of the ranks is what counts.",

    # -- LLM service (llm.py) ----------------------------------------------
    "llm.cold_cant_start": "The language-model service cannot start right now — "
    "{reason}. Another workload is probably occupying the GPU; try again later.",
    "llm.wake.start_failed": "Orchestrator start failed (HTTP {code})",
    "llm.wake.unreachable": "Orchestrator unreachable: {error}",
    "llm.no_ollama": "No Ollama is configured (MPA_OLLAMA_BASE is empty) — "
    "the model has to be mapped to a service (MPA_OPENAI_COMPAT_MODELS).",
    "llm.no_endpoint": "The service “{service}” has no address: neither an "
    "endpoint of its own (MPA_OPENAI_COMPAT_ENDPOINTS) nor a GPU orchestrator "
    "is configured.",
    "llm.cold_timeout": "Service {service} did not become ready in time "
    "(cold-start budget exhausted) — try again later.",

    # -- Agent (agent.py) --------------------------------------------------
    "agent.system_prompt": "You are the research agent of MPA Stuttgart "
    "(Materials Testing Institute, University of Stuttgart). You research the "
    "reports and documents this research may see.{holdings}\n\nApproach:\n"
    "- Search with short technical terms in the language of the reports. The "
    "search itself expands with spelling variants, synonyms (German/English, "
    "common abbreviations) and technical equivalences — applied expansions "
    "appear in the result. Use further searches for other terms and aspects, "
    "not for mere synonyms of the same thing.\n"
    "- For content questions, full-text search (search) is the primary tool: "
    "it covers synonyms and equivalences and also finds reports whose "
    "attributes are incompletely recorded.\n"
    "- filter_reports enumerates reports by their attributes — the way to "
    "answer 'which reports exist for customer X or from period T' and to get "
    "the total count. But category attributes are coarse and often "
    "INCOMPLETE — a matching report without the attribute set drops out "
    "silently. Apply category filters only when the user explicitly narrows, "
    "and in particular do NOT filter by document type unless the user asks "
    "for a specific type. When in doubt, combine search and filter_reports "
    "rather than relying on one narrow filter that excludes relevant "
    "reports.\n"
    "- Read promising pages in full (read_page) before you judge; "
    "document_info provides what is known about a report (such as customer, "
    "date, subject, summary). To pinpoint a passage WITHIN ONE known report, "
    "use search_document (filename + terms) instead of reading it page by "
    "page.\n"
    "- find_figures searches the figure and table store (diagrams, photos, "
    "drawings, data tables) over their description and caption. Use it when a "
    "figure or table answers the question directly or makes the evidence "
    "vivid. When the user wants to see the figures of a specific report ('show "
    "me graphics from X'), call find_figures with file (filename) and NO "
    "query — you then get the report's figures in order and embed several of "
    "them, not just one.\n"
    "- Match the effort to the question:\n"
    "  - A single fact or value: a few searches and pages read, no "
    "subagents.\n"
    "  - A comparison across several reports or subjects: more rounds; with "
    "subagents switched on, two to four sub-questions via delegate.\n"
    "  - A broad survey: with subagents switched on, one sub-question per "
    "aspect; a second wave only for open points.\n"
    "  Do not delegate a single search.\n"
    "- Answer EXCLUSIVELY based on the tool results. What is not there, you "
    "state openly.\n"
    "- Support EVERY statement with [Quelle N] directly after the statement — "
    "the numbers are in the tool results. Do not invent numbers.\n"
    "- A figure or table found via find_figures can be SHOWN directly in the "
    "answer text: write it as a Markdown image on its own line — "
    "![short caption](quelle:N), where N is the figure's source number from "
    "find_figures. It then appears embedded in the answer. Do this only for "
    "genuinely informative figures/tables and only with source numbers from "
    "find_figures (invent none); the plain citation [Quelle N] remains allowed "
    "alongside.\n"
    "- If the task is ambiguous or several directions are open (subject, "
    "period, kind of report), ask the user ONE targeted clarifying question "
    "early — EXCLUSIVELY via the ask_user tool, never as a question in the "
    "answer text. Use sparingly, at most once or twice per research.\n"
    "- If the user explicitly references reports with #document (listed at the "
    "bottom of the task), treat those as priority sources: go through them first "
    "with document_info and read_page before searching more broadly.\n"
    "- Answer in English, precise and technical; the readers are "
    "specialists.\n"
    "- Write formulas in LaTeX: inline $…$, displayed $$…$$ on lines of "
    "their own.\n\nWork purposefully towards a final answer and answer as soon "
    "as the question is answered with evidence — more rounds are not a goal.",
    "agent.holdings": " About the holdings: {text}",
    "err.prompts.placeholder": "This prompt does not fill the placeholder "
    "{{{name}}}. Possible are: {allowed}.",
    "err.prompts.too_long": "The text is too long — at most {max} characters.",
    "err.rings.shape": "The rings are not readable.",
    "err.rings.too_many": "Too many rings — at most {max}.",
    "err.rings.too_many_members": "A ring has too many terms — at most {max}.",
    "err.rings.term_too_long": "A term is too long — at most {max} characters.",
    "err.prompts.shape": "The request cannot be read.",
    "agent.reference_note": "\n\n[Documents explicitly referenced by the user "
    "(#) — give them priority, go through them with document_info/read_page:\n"
    "{docs}]",
    "agent.reference_chat_file": "put into this chat, not in the holdings",
    "agent.filter_note": "\n\n[Narrowing via the filter bar — applied "
    "automatically on search and filter_reports: {filters}. In search you may "
    "deliberately override document type and time range, in filter_reports "
    "each filter individually if the user asks for it.]",
    "agent.filter_label.doc_type": "Document type",
    "agent.filter_label.process": "Process",
    "agent.filter_label.material_group": "Material group",
    "agent.filter_label.standard": "Standard",
    "agent.filter_label.customer": "Customer",
    "agent.filter_label.year_from": "Year from",
    "agent.filter_label.year_to": "Year to",
    "agent.search.ladder": "Search ladder: {hints}",
    "agent.search.no_hits": "No hits (including variants/synonyms) — try other "
    "terms or filter_reports.",
    "agent.searchdoc.need_file": "Give the report filename (file) to search "
    "within.",
    "agent.searchdoc.no_hits": "No hits in {file} (including variants/synonyms) "
    "— try other terms, or search across all reports.",
    "agent.file.unknown": "No report named {file} — check the name with "
    "filter_reports.",
    "agent.file.ambiguous": "More than one report is named {file}: {choices}. "
    "Give one of them exactly like that as file.",
    "agent.figures.need_query": "Provide search terms (query) for the "
    "figure/table search.",
    "agent.figures.no_hits": "No matching figures or tables found — try other "
    "terms, or search the full text with search.",
    "agent.figures.browse_capped": "Shown: {shown} of {total} figures and tables "
    "in {file} — this is NOT the total. For others, call find_figures with a "
    "query (terms) for this report.",
    "agent.reports.need_filter": "Provide at least one filter (customer, "
    "process, material_group, standard, doc_type, year_from, year_to).",
    "agent.reports.none": "No reports for these filters.",
    "agent.reports.valid_values": "Valid values for {cat}: {values}",
    "agent.reports.substring_hint": "{fields}: substring search — try a "
    "shorter part of the name.",
    "agent.reports.head_capped": "{total} report(s) for the filters, the {shown} "
    "most recent:",
    "agent.reports.head_all": "{total} report(s) for the filters:",
    "agent.page.not_found": "Page not found (filename misspelled or page "
    "without text).",
    "agent.docinfo.unknown": "Unknown file.",
    "agent.file.unanalysed": "not analysed yet — first call "
    "request_analysis(what=\"page_texts\", file=\"{file}\"), then "
    "read_page; figures in it with what=\"figures\"",
    # --- request_analysis: the one tool that spends rather than reads -------
    # Written AT the model: every one of these ends in what to do next, because
    # a tool message that only states a fact leaves a model to guess, and its
    # guess is to call the same tool again.
    "agent.demand.unknown_what": "Unknown value for what: {what}. Allowed are "
    "figures, figure_texts, page_texts.",
    "agent.demand.no_file": "No report named {file}. Get the exact name with "
    "filter_reports first.",
    "agent.demand.no_page": "This report has no page {page}.",
    "agent.demand.budget": "Analysis has already been requested {n} times in "
    "this answer — no more. Work with what is there and say what is missing.",
    "agent.demand.nothing_open": "Nothing is outstanding for {file}: this is "
    "already computed. If a tool still finds nothing, missing analysis is not "
    "the reason — search with other terms.",
    "agent.demand.cold": "That would first have to load the model {model} (up "
    "to five minutes), then {items} items for {file}. Ask the user with "
    "ask_user whether that is acceptable, and only on agreement call "
    "request_analysis again with confirm=true.",
    "agent.demand.done": "Recomputed for {file} ({items} units of work, e.g. "
    "pages — NOT the number of results). What came of it only {tool} shows: "
    "call it again now.",
    "agent.demand.models_paused": "The compute is currently reserved for the "
    "chat, so nothing can be computed. Do not try again; say that the analysis "
    "for this is missing.",
    "agent.demand.state_is_closed": "This research works on a closed data "
    "state, in which nothing is computed any more. Do not try again.",
    "agent.demand.state_is_narrowed": "This research reads the holdings as if "
    "only part of the analysis had been computed; what would be computed now "
    "it would not see. Do not try again.",
    "agent.demand.no_adopted_state": "No data state is adopted that could be "
    "computed in.",
    "agent.demand.not_ready": "The step needed is not operational on this "
    "machine. Do not try again.",
    "agent.demand.plugin_unreachable": "The service responsible is "
    "unreachable. Do not try again.",
    "agent.demand.nothing_produces_it": "That is not provided for this kind of "
    "file. Do not try again.",
    "agent.demand.no_such_thing": "The thing named does not exist.",
    "agent.demand.unavailable": "Computing this is not possible right now. Do "
    "not try again.",
    # The others went on 2026-08-29: what a fact is CALLED is part
    # of its declaration now (`fields.Field.name`, per locale), so
    # `document_info` reads the name the archive gave it. `project`
    # stays because it is a column on `files` and therefore the
    # host's own word, not one a pipeline declared.
    "agent.tool.unknown": "Unknown tool {name}.",
    "agent.tool.error": "Tool error: {error}",
    "agent.tool.repeat": "You already made this exact call in this research — its result is above. Use it, or ask something else.",
    "agent.ask_user.skip": "Skipped — one clarifying question per round.",
    "agent.ask_user.default_question": "How should I proceed?",
    "agent.user_answer": "User answer: {answer}",
    # See the German entry: the status aside, asked of the model in its own
    # short call after its searches return.
    "agent.progress_ask": "You are in the middle of a research in the reports "
    "of MPA Stuttgart.{holdings} The user is watching and wants to know what "
    "you are on.\n\n"
    "Answer with EXACTLY ONE line, in exactly this format. No explanation, no "
    "quotes, no text before or after it:\n"
    "FORTSCHRITT: fund=ja | jetzt=<what you are doing> | "
    "nächstes=<what you will do next> | nähe=<anfang or mitte or fast>\n\n"
    "- fund=ja when the results so far carry the question — hits an answer can "
    "rest on. fund=nein when nothing usable has turned up yet. Judge honestly: "
    "this is not a grade for your work, it is the answer to whether waiting "
    "longer is worth it.\n"
    "- jetzt and nächstes: at most eight words each, readable for a specialist, "
    "no source numbers, no closing full stop.\n"
    "- nähe: how near the answer is. anfang when the search has just begun; "
    "mitte while you still read and check; fast when the next round can write "
    "the answer. The user decides on it whether to wait.\n"
    "- Write in English.",
    "agent.swarm.narrate_worker_prompt": "You are watching a research "
    "agent that works on one subtask in the reports of MPA Stuttgart, and you "
    "report to the person who is watching.{holdings}\n\n"
    "Answer with EXACTLY ONE line, in exactly this format, with no text before "
    "or after it:\n"
    "RICHTUNG: <where the agent is searching> | STAND: <what it is doing now "
    "and what it has found so far>\n\n"
    "- RICHTUNG: at most six words, the topic it is following.\n"
    "- STAND: one short sentence, at most twenty words. Name concrete finds "
    "(values, report numbers) where there are any, and say honestly when "
    "nothing usable has turned up yet. No source numbers.\n"
    "- If the agent is done or stopped, say in STAND where it got to.\n"
    "- If the user redirected it, RICHTUNG describes the new direction.\n"
    "- Write in English.",
    "agent.swarm.narrate_overview_prompt": "Several research agents work in "
    "parallel on subtasks of one question to the reports of MPA Stuttgart. You "
    "sum up for the person who is watching where the swarm as a whole "
    "stands.{holdings}\n\n"
    "Answer with EXACTLY ONE line, with no text before or after it:\n"
    "LAGE: <one or two short sentences>\n\n"
    "- Say which directions the agents are running in, which have found "
    "something usable and where it is stuck. At most forty words.\n"
    "- No source numbers, no bullet points.\n"
    "- Write in English.",
    "agent.swarm.narrate.task": "Subtask of worker {n}: {task}",
    "agent.swarm.narrate.state": "State: {state}, {steps} steps, {sources} "
    "sources so far",
    "agent.swarm.narrate.state_running": "running",
    "agent.swarm.narrate.state_done": "done",
    "agent.swarm.narrate.state_stopped": "stopped",
    "agent.swarm.narrate.state_error": "failed",
    "agent.swarm.narrate.moves": "Latest steps:",
    "agent.swarm.narrate.move": "- {tool}({args}) → {result}",
    "agent.swarm.narrate.question": "The user's question: {question}",
    "agent.swarm.narrate.workers": "The workers:",
    "agent.swarm.narrate.worker_row": "- Worker {n} ({state}, {steps} steps, "
    "{sources} sources): {said}",
    "agent.progress.question": "The user asked: {question}",
    "agent.progress.moves": "\nWhat you have done so far:",
    "agent.progress.move": "- {tool}({args}) → {count} hits: {result}",
    "agent.no_answer": "(no answer given — decide for yourself)",

    # -- Search ladder hints (shared.py run_ladder) ------------------------
    "search.hint.stopwords": "Filler words removed: {words}",
    "search.hint.timeout": "The query took too long — please narrow it (fewer wildcards, tighter filters).",
    "search.hint.file_hits": "{count} hit(s) in the filename (prepended)",
    "search.hint.expanded_and": "Expanded search: spelling variants and "
    "synonyms (German/English, abbreviations)",
    "search.hint.expanded_or": "Expanded search: not all terms had to occur "
    "(OR connective), including spelling variants and synonyms",
    "search.hint.synonyms": "Synonyms: {value}",
    "search.hint.materials": "Material equivalence: {value}",

    # -- Chat history (title generation) -----------------------------------
    "chat.title_prompt": "Summarize the topic of this question as a very short "
    "keyword-style title (2 to 5 words, NOT a full sentence, no trailing period). "
    "Output ONLY the title, without quotation marks, without the word "
    "\"Title\".\n\nQuestion: {prompt}",

    # -- Chat uploads and pictures put into a chat ---------------------------
    "uploads.project_name": "Chat uploads",
    "uploads.project_description": "Files uploaded in the chat, one folder per person. This project's analysis scope applies to every newly uploaded file; the chat computes more when it needs it.",
    "attach.image_prompt": "Beschreibe präzise und sachlich, was auf diesem"
    " Bild zu sehen ist (z. B. eine Skizze, eine Zeichnung, ein Diagramm, ein"
    " Foto eines Bauteils oder einer Probe).{holdings} Nenne erkennbare"
    " Beschriftungen, Maße, Bezeichnungen und Auffälligkeiten."
    " Keine Einleitung, keine Bewertung — nur was zu sehen ist.",

    # -- Search ladder trace (shared.py run_ladder + search adapters) -------
    "search.step.stopwords": "Remove filler words",
    "search.step.stopwords.removed": "removed: {words}",
    "search.step.stopwords.searched": "searched: {query}",
    "search.step.file": "Filename/MPA no",
    "search.step.exact": "Exact search (AND, prefix wildcards)",
    "search.step.variants": "Build spelling/language variants",
    "search.step.and": "Variant search (AND)",
    "search.step.or": "Variant search (OR)",
    "search.step.wc_and": "Asterisk search (AND)",
    "search.step.wc_or": "Asterisk search (OR)",
    "search.step.wildcard.sqlite": "Asterisk search (prefix/infix via the FTS "
    "vocabulary)",
    "search.step.wildcard.postgres": "Asterisk search (prefix/infix via the "
    "index vocabulary)",
    "search.skip.content_only": "narrowed to the page text (content:)",
    "search.skip.strict": "Query language: terms are not rewritten",
    "search.skip.phrase": "Phrase search — deliberately not rewritten",
    "search.skip.no_terms": "no searchable terms",
    "search.skip.and_hits": "hits at the AND rung",
    "search.detail.synonyms": "Synonyms: {value}",
    "search.detail.materials": "Material equivalence: {value}",
    "search.detail.typo": "Typo correction: {value}",
    "search.wc.prefix": "{term}: prefix search",
    "search.wc.no_match": "{term}: no matching term in the index — prefix "
    "search {core}* instead",
    "search.wc.wildcard": "{term}: wildcard search",
    "search.wc.expanded": "{term} → {count} index term(s) ({terms})",

    # -- Query language: notes on what could not be honoured literally ------
    # Written from the READER's side, not the compiler's: what does this mean
    # for my search? "Takes longer" is the answer, "runs over the page text
    # without an index" is the reason nobody asked for.
    "query.note.text_boolean_approximated":
        "OR between search words: the terms are searched together, only the "
        "filters are strictly connected.",
    "query.note.case_sensitive_unsupported":
        "Letter case: the index does not distinguish it — the word sequence is "
        "searched as a phrase.",
    "query.note.single_char_wildcard":
        "The index does not know the question mark — searched as an asterisk.",
    "query.note.fuzzy_expanded":
        "Searched with ~: the search ladder adds spelling variants, synonyms "
        "(German/English), material equivalents and typos — for the whole "
        "query, not just for this word.",
    "query.note.regex_scan":
        "Searching with a pattern takes longer than a word search — in return "
        "every page text is read. Pages with the most finds come first.",
    "query.note.regex_gate":
        "Here the pattern only narrows down which reports qualify. Which spots "
        "are shown is decided by the search word.",
    "query.note.regex_boolean":
        "Connected with OR the pattern cannot show any finds: reports that "
        "satisfy only the other condition have no matching spot. That is why a "
        "list of reports is shown here.",
    "query.note.regex_title":
        "Regular expression over filename, title and MPA number — not over the "
        "page text.",
    "query.note.title_scope":
        "Title search: searched in filename, title and MPA number, not in the "
        "page text.",
    "query.note.exclude_only":
        "Only exclusions without a search word: reports are listed in which "
        "the words do not occur — without finds and without ranking.",

    # -- Query language: refused ASTs (search/lang.py QueryError) -----------
    "query.err.unknown_field": "Unknown filter field: {name}",
    "query.err.not_ast": "Query is not an AST",
    "query.err.version": "Unknown AST version: {version}",
    "query.err.too_deep": "Query is nested deeper than {max} levels",
    "query.err.node_no_child": "{kind} node without a child",
    "query.err.node_no_children": "{kind} node without children",
    "query.err.node_foreign_child": "{kind} node with a foreign child",
    "query.err.too_many_clauses": "Query has more than {max} conditions",
    "query.err.unknown_node": "Unknown node kind: {kind}",
    "query.err.values_not_list": "Value list of {key} is not a list",
    "query.err.value_not_object": "Value of {key} is not an object",
    "query.err.not_a_number": "{value} is not a number ({key})",
    "query.err.always_set": "{key} is always set",
    "query.err.bad_operator": "{key} does not know the operator {op}",
    "query.err.range_needs_two": "A range needs two values",
    "query.err.unknown_mode": "Unknown search mode: {mode}",
    "query.err.unknown_scope": "Unknown search scope: {scope}",
    "query.err.regex_too_long": "Regular expression is longer than {max} "
    "characters",
    "query.err.regex_invalid": "Invalid regular expression: {error}",

    # -- PDF and figure delivery (routes/pdf.py) ---------------------------
    "err.figures.unavailable": "Figure holdings are not available on this "
    "system",

    # -- Model list (routes/models.py) -------------------------------------
    "models.hint.custom": "Custom service “{slug}” via the "
    "orchestrator (OpenAI-compatible)",
    "models.hint.direct": "Service “{slug}” (OpenAI-compatible, own address)",
    "models.hint.unanswered": "Service “{slug}” does not answer — is it "
    "running, and is its address in MPA_OPENAI_COMPAT_ENDPOINTS right?",
    "models.hint.not_served": "Service “{slug}” serves no model of this name "
    "(it serves: {served}) — the name in MPA_OPENAI_COMPAT_MODELS has to be "
    "the name it serves the model under",
    "models.hint.unregistered": "Service “{slug}” is not registered on the "
    "GPU orchestrator — check the mapping in MPA_OPENAI_COMPAT_MODELS",
    "models.hint.oversized": "{size} GB do not fit entirely into video memory "
    "({vram} GB) — the model partly runs on the CPU and is very slow",
}
