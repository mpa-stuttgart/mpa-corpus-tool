"""A shipped default prompt uses only the placeholders its node declares.

The editor checks a prompt's placeholders against the node's declaration, but
only where a prompt is SET; a default nobody set is never checked there. So a
default could use a placeholder the runner fills and the declaration forgets
(`vision.describe` and `{kind_examples}`, until 2026-12-01), and nothing would
notice until someone wrote that very text into a node: the card says "unknown
placeholder" about the text the tool shipped. `tools/pin_prompt_defaults.py`
did exactly that in production.
"""
from __future__ import annotations

from mpa_corpus import graph, nodes


def test_every_default_prompt_passes_the_editors_check():
    problems = []
    for kind, nt in nodes.NODE_TYPES.items():
        eff = nodes.effective_params(kind, {})
        for name, spec in nt.params.items():
            if spec.type == "prompt" and isinstance(eff.get(name), str):
                problems += graph._prompt_problems(kind, name, eff[name], spec)
    assert not problems, problems


def test_a_pinned_describe_default_validates():
    """The text the pin tool writes is the default itself."""
    text = nodes.effective_params("vision.describe", {})["prompt"]
    spec = nodes.get("vision.describe").params["prompt"]
    assert "{kind_examples}" in text
    assert graph._prompt_problems("describe_figure", "prompt", text, spec) == []
