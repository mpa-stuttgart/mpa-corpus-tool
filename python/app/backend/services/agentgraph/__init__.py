"""LangGraph agent engine (local-only) — the migration target of agent.py.

Same job as backend.services.agent (a tool-calling research loop over the report
index), rebuilt on LangGraph so that:
  - conversation state is a checkpoint in the DB (SQLite dev / Postgres deploy),
    restorable in a fresh process — replaces the in-memory session dict AND the
    resume/replay machinery (resume_session/_replay_tool/_too_new);
  - the agent has a working MEMORY it shares with its subagents (within a run;
    no memory across chats — a different chat is a different thread);
  - the agent may DELEGATE to subagents on its own (a `delegate` tool), e.g. to
    analyze/summarize several reports in parallel.

Everything runs locally: ChatOllama over the native /api/chat of the orchestrator
proxy (num_ctx enforced), LangSmith telemetry disabled at import time. No cloud.

The LangSmith kill switches below do NOT touch our own observability: MLflow
tracing (python/app/backend/tracing.py) hooks in through mlflow.langchain.autolog() and
exports to the MLflow server IN THE CLUSTER — in-house, same GDPR line.

Public surface (see engine.py):
  run_turn_events(question, ...)      -> event generator (start a research turn)
  resume_turn_events(thread_id, ...)  -> event generator (continue a thread)
  run_turn / resume_turn              -> blocking, return the final result dict

Import is lazy on purpose: the base install has no langgraph. Importing this
package pulls the `agent` optional-dependency group (pyproject).
"""
from __future__ import annotations

# GDPR / local-only: kill every LangSmith/LangChain tracing switch BEFORE any
# langchain import can read them. Nothing about a research turn leaves the house.
import os as _os

for _k in ("LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING", "LANGSMITH_TRACING",
           "LANGCHAIN_ENDPOINT", "LANGSMITH_ENDPOINT", "LANGCHAIN_API_KEY",
           "LANGSMITH_API_KEY"):
    _os.environ.pop(_k, None)
_os.environ["LANGCHAIN_TRACING_V2"] = "false"
_os.environ["LANGSMITH_TRACING"] = "false"

from backend.services.agentgraph.engine import (  # noqa: E402
    resume_from_chat, resume_from_chat_events, resume_turn, resume_turn_events,
    run_turn, run_turn_events)

__all__ = ["run_turn", "run_turn_events", "resume_turn", "resume_turn_events",
           "resume_from_chat", "resume_from_chat_events"]
