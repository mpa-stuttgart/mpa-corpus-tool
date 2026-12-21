"""No default prompt names a department (2026-10-21).

The tool began as one department's — the prompts named its archive, the size
of its holdings and its subject, took two of its material designations as the
examples of what the search expands, and named its readers. It serves every department of the MPA now, and each group says
what its own holdings are (`agentgraph.research_prompts`). A default that
names welding tells the research agent of a building-materials group that it
searches welding reports.

What is read: every default a group may rewrite, in both languages, with the
supplement beside the lead's; the tool descriptions the model reads every
round; the engine's default prompts of the pipeline (`mpa_corpus.prompts`),
the PDF plugin's page prompt and the sentences the seeds write into a new
pipeline. Not read: the search's own vocabulary (synonyms and equivalences
the index ships with), which is data.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from backend.services.agentgraph import research_prompts as RP

#: Words that belong to one department's work, not the MPA's.
DEPARTMENT = re.compile(
    r"schwei(ß|ss)|füge|rührreib|\bfsw\b|1\.4301|aisi|\bdvs\b"
    r"|\b228\b|schliffbild|gefüge|einbrand|bindefehler|wöhler|härteverlauf"
    r"|ingenieur|engineer|weld|micrograph|microstructure",
    re.IGNORECASE)


def _offenders(text: str) -> list[str]:
    return sorted({m.group(0) for m in DEPARTMENT.finditer(text)})


@pytest.mark.parametrize("key", [p.key for p in RP.PROMPTS])
@pytest.mark.parametrize("lang", ["de", "en-US"])
def test_no_research_prompt_names_a_department(key, lang):
    assert not _offenders(RP.default_text(key, lang)), key


def test_the_supplement_and_the_tools_name_none(monkeypatch):
    from backend.services.agentgraph import tools as T
    from backend.services.agentgraph.config import S

    monkeypatch.setattr(T, "_live_filters", lambda conn=None: {})
    for lang in ("de", "en-US"):
        assert not _offenders(S("supplement", lang))
    text = json.dumps(T.tools_for(swarm=True) + T.subagent_tools(),
                      ensure_ascii=False)
    assert not _offenders(text)


def test_the_pipeline_defaults_name_none():
    from mpa_corpus import prompts
    from mpa_corpus.executors import describe

    for name in ("META_PROMPT", "DEFAULT_DESCRIBE_PROMPT",
                 "PICTURE_READING_PROMPT", "DEFAULT_LINK_PROMPT",
                 "DEFAULT_ANALYZE_PROMPT"):
        assert not _offenders(getattr(prompts, name)), name
    assert not _offenders(json.dumps(describe._KIND_EXAMPLES, ensure_ascii=False))


def test_the_pdf_plugin_s_page_prompt_names_none():
    from mpa_pdf_plugin import transcribe

    assert not _offenders(transcribe.PAGE_PROMPT)


def test_the_seeds_write_none():
    """The sentences the seeded extraction asks with, and the prompts the two
    seed tools put on their nodes. Not the seed's fields themselves: which
    facts a pipeline extracts, and from which register vocabulary, is its
    data model, edited in the node like any other."""
    from mpa_corpus import graph

    for ask in graph._SEED_ASK:
        assert not _offenders(ask.get("describe") or ""), ask["field"]
    tools = Path(__file__).resolve().parents[3] / "tools"
    sys.path.insert(0, str(tools))
    try:
        import seed_deep_multimodal_pipeline as deep
        import seed_text_rag_pipeline as rag
    finally:
        sys.path.remove(str(tools))
    assert not _offenders(rag.CAPTION_PROMPT)
    assert not _offenders(deep.DEEP_FIGURE_PROMPT)
