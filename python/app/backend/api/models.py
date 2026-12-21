"""Pydantic request models of the API (controller layer)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator


#: What the filter bar narrows a research to: field id -> value.
#:
#: A FREE dict, and it has to be. It was seven named fields of the MPA's
#: (`doc_type`, `process`, `material_group`, `standard`, `customer` and the
#: year's two bounds), so from the day a field became a declaration
#: (2026-08-29) the browser — which sends what the corpus declares, keyed by
#: field id — had every other filter silently DROPPED on the way to the agent:
#: this archive's own `material`, `topic` and `test_object`, a department's
#: `mandant`, and every plugin field, whose id carries a slash and cannot be a
#: Python identifier at all.
#:
#: Unknown keys are not a trust problem: `search._filter_sql` answers a key the
#: data state does not declare by dropping the clause, which is the reading a
#: saved link needs anyway. A closed model here would have to be re-generated
#: per data state, and the moment it lagged the symptom would be a filter the
#: user can see and the agent cannot.
Filters = dict[str, str | int | list[str] | None]


# The UI language (see backend.i18n): drives prompts, chat language, tool texts
# and error messages. None -> the backend default (German). The frontend sends
# its active locale ('de' | 'en-US').


class AgentRequest(BaseModel):
    question: str = ""
    model: str | None = None
    filters: Filters | None = None  # narrowing from the filter bar
    think: bool | None = None       # model deliberations per round (default: on)
    session_id: str | None = None   # continuation: followup answer or follow-up question
    answer: str | None = None       # user answer or follow-up question
    finalize: bool = False          # live "answer now": force a final answer from
                                    # what the thread already gathered (session_id)
    steer: bool = False             # live course correction: `answer` reaches the
                                    # running research as an interjection and it
                                    # works ON — the turn is neither ended (as by
                                    # finalize) nor restarted (as by a follow-up)
    stream: bool = False            # true: SSE with step events (live tree)
    lang: str | None = None         # only read when starting (session keeps it)
    references: list[str] | None = None  # documents the user referenced with `#`
                                         # (filenames) — folded into the turn's task
                                         # as priority sources (start or continuation)
    resume_chat_id: str | None = None  # continue a persisted chat (signed-in): rebuild
                                       # the session from history, then apply `answer`
    # Continue a stored COMPARISON column (signed-in): same rebuild, from the
    # column's transcript instead of a chat's. Both ids are needed — a column id
    # is unique only within its comparison.
    resume_comparison_id: str | None = None
    resume_column_id: str | None = None
    run_id: int | None = None       # the data state this turn retrieves against
                                    # (pipeline_runs.id): the pinned result of one
                                    # completed run. None = the adopted one; a
                                    # comparison column sends its own.
    # The holdings of that state read AS IF they had been analysed for less
    # (`configs.seen_as_if`): a comparison column limited to some analysis
    # levels. Only read when a thread starts — the state carries it after.
    as_if: AsIf | None = None
    # The composer's switch (2026-11-29, "The lead agent runs the subagents"):
    # on, the turn runs in the swarm tier and the lead decides itself
    # whether to delegate and how; off, it is offered no `delegate`.
    subagents: bool = False
    # A column of the direct comparison (the comparison panel sends it when a
    # thread starts; continuing a stored column implies it): what the thread
    # spends counts as the comparison's, not as research (`backend.data.usage`).
    comparison: bool = False


class AsIf(BaseModel):
    """A data state narrowed AS IF the holdings had been analysed differently
    (`configs.seen_as_if`). `aspects`: only what steps these aspects open
    computed counts (None = as computed; `*` opens every step). `requested`:
    False leaves out what a request computed outside a file's scope. Both only
    take away — a level above what was computed is not simulated."""
    aspects: list[str] | None = Field(default=None, max_length=64)
    requested: bool | None = None


class RegisterRequest(BaseModel):
    username: str
    password: str


class LoginRequest(BaseModel):
    username: str
    password: str
    # Which way in the person chose on the sign-in card (`local` or
    # `directory`); absent = a local account first, then the directory.
    method: Literal["local", "directory"] | None = None


class PasswordChangeRequest(BaseModel):
    currentPassword: str
    newPassword: str


class SetAdminRequest(BaseModel):
    """Grant/revoke admin for a user (admin user-management UI)."""
    isAdmin: bool


class CreateUserRequest(BaseModel):
    """An account the global admin makes for somebody else."""
    username: str
    password: str
    isAdmin: bool = False


class GroupIn(BaseModel):
    """A new access group (global admin)."""
    name: str
    description: str | None = None


class GroupPatch(BaseModel):
    name: str | None = None
    description: str | None = None


class SearchRingsIn(BaseModel):
    """A scope's search rings, whole (`backend.data.search.rings`): `own`
    false gives its own up, so it reads the installation's (a group) or the
    shipped ones (the installation) again; `rings` is then ignored."""
    own: bool = True
    rings: list = []


class HoldingsIn(BaseModel):
    """A description of holdings per language ("de", "en"), which research
    prompts and pipeline prompts carry as `{holdings}`."""
    holdings: dict[str, str | None] = {}


class GroupPromptsIn(BaseModel):
    """What a group tells its research agent, as its admins wrote it: the
    description of its holdings and its own text of any prompt, each per
    language ("de", "en"). A missing or empty text is the catalogue's
    (`agentgraph.research_prompts`). Without `holdings` the stored
    description stays: since 2026-12-14 it is written from the tab Settings,
    and a prompt saved from another tab must not write an older one back."""
    holdings: dict[str, str | None] | None = None
    prompts: dict[str, dict[str, str | None]] = {}


class GroupComparisonIn(BaseModel):
    """Whether a group's members may use the direct comparison (its admins
    always may)."""
    members: bool = False


class MemberIn(BaseModel):
    """A person's role in a group: member | admin."""
    role: str = "member"


class ShareIn(BaseModel):
    """One project handed to one person (`user_id`) or one group
    (`group_id`) — exactly one of them — to read or to write."""
    user_id: str | None = None
    group_id: int | None = None
    role: str = "read"


class AnalysisSettingsRequest(BaseModel):
    """The one operating switch that belongs to no pipeline (admin).

    `models_paused` holds every step that spends a MODEL, so the GPU goes to
    the live chat while the rest of the analysis carries on. Everything that
    used to be here — the models, the OCR language, a second toggle for the OCR
    step — is a parameter of a NODE and is edited in the pipeline editor."""
    models_paused: bool | None = None


class PipelineNodeIn(BaseModel):
    """One node of an analysis pipeline. `pos_x`/`pos_y` are the canvas layout —
    stored server-side on purpose, so the drawing belongs to the pipeline rather
    than to one browser, and stays editable afterwards."""
    node_id: str
    kind: str
    label: str | None = None
    params: dict = {}
    pos_x: float = 0
    pos_y: float = 0
    #: Which ASPECTS this node serves (`mpa_corpus.aspects`): a list, or a map
    #: keyed by channel where the two halves of a publish are paid for
    #: separately. `None` means the node declares nothing and inherits from what
    #: it feeds — which is NOT the same as `[]`, a node that serves no aspect at
    #: all and can therefore never be scheduled.
    #:
    #: Deliberately not a param: it never enters `graph.step_key`, because an
    #: aspect says whether a step is computed and never what comes out of it.
    aspects: list[str] | dict[str, list[str]] | None = None


class PipelineWaypointIn(BaseModel):
    """One hand-placed bend of a connection, in canvas coordinates."""
    x: float
    y: float


class PipelineEdgeIn(BaseModel):
    """One connection. `waypoints` is the manual routing — drawing, not meaning:
    it travels with the layout and never enters a step fingerprint."""
    from_node: str
    from_port: str = "out"
    to_node: str
    to_port: str = "in"
    waypoints: list[PipelineWaypointIn] = []
    #: Which of two equally near readings a merge takes: higher first, 0 for
    #: no preference (`work._ranked`). Meaning, unlike the waypoints, but no
    #: fingerprint either: a merge compares by value and heals.
    precedence: int = Field(0, ge=-100, le=100)


class PipelineGraphRequest(BaseModel):
    """Nodes + edges of a pipeline. Sent whole: the editor holds the graph and
    saves it as one, so a partial write can never leave a dangling edge."""
    nodes: list[PipelineNodeIn] = []
    edges: list[PipelineEdgeIn] = []


class PipelineRequest(BaseModel):
    """Create/update a pipeline. On create the graph may come along; without one
    the pipeline starts as a copy of the primary (`copy_of`) or empty.
    `retrieval_params` carries the query-time settings that are not graph nodes
    (the cross-encoder reranker behind the RRF fusion, the optional multimodal
    reranker); an empty object clears them."""
    name: str | None = None
    description: str | None = None
    retrieval: str | None = None     # hybrid | bm25 | dense
    retrieval_params: dict | None = None
    copy_of: int | None = None
    nodes: list[PipelineNodeIn] | None = None
    edges: list[PipelineEdgeIn] | None = None


class PipelinePauseRequest(BaseModel):
    """Halt or resume one pipeline's scheduling — operation, not an edit."""
    paused: bool


class StepRetryRequest(BaseModel):
    """Which failed items go back into the queue: named ones, one error group
    (the collapsed message key the errors endpoint returns), or everything the
    step gave up on. Operation, not an edit — nothing about the graph changes,
    the items simply become pending again."""
    target_ids: list[int] | None = None
    group: str | None = None
    everything: bool = False


class AspectPreviewRequest(BaseModel):
    """A hypothetical aspect set, to ask what it would keep alive.

    The question a person has BEFORE annotating anything. The gate rule is an
    inference over the whole graph, and at a hundred nodes nobody traces it by
    eye — so the server answers with the three states and the backlog, from the
    same derivation the runs page counts with.
    """
    aspects: list[str] = []


class DemandRequest(BaseModel):
    """Compute one named thing now — a demand (`mpa_corpus.demand`).

    Not an aspect: an aspect is standing configuration about a FILE and granting
    one widens the backlog across the holdings. This names a THING — the figures
    of this report, the graphics on this page, a reading of this one figure — and
    computes the chain to it and nothing else.

    `accept_cold` is the answer to a question the server asks first. A resident
    model serves a demand in seconds; a cold one costs up to the whole
    cold-start budget, and paying that inside somebody's chat turn without
    asking is not a choice they made. So a chain needing a cold model is refused
    until this says otherwise, and the preview is where the number to put in the
    question comes from.
    """
    #: One of `mpa_corpus.demand.WHATS` — figures, figure_texts, page_texts.
    #: The same three words the agent's tool takes, resolved to content types
    #: once, against the graph (`demand.targets_for`). A surface that had to
    #: name `pdf/figure` would be a surface that knows which plugin is
    #: installed.
    what: str
    file_id: int
    #: One part of it, by number as a person says it. Absent means the whole
    #: file, which costs accordingly.
    page: int | None = None
    accept_cold: bool = False


class StepRecomputeRequest(BaseModel):
    """Throw a step's stored results away so the scheduler computes them
    again — named items, or the whole step. Unlike the retry (which only
    clears failures) this deletes the step's OWN result rows; downstream
    steps keep theirs (same fingerprints), which is exactly the semantics of
    re-running the same step. The one route for results that are DONE but
    wrong — e.g. metadata extracted from a half-finished transcription."""
    target_ids: list[int] | None = None
    everything: bool = False


class ReviewDecisionRequest(BaseModel):
    """A person's verdict on one subject in a review queue: endorse what is
    there, store a correction, reject it — or reopen a decided one. Operation,
    not an edit: the graph is untouched, the subject simply leaves the step
    through the chosen port.

    What a correction IS depends on what is being reviewed. For a picture it is
    `text`, the statement the decision endorses, required for `accepted` and
    `corrected`. For a FILE it is `values`, and only `corrected` carries one:
    accepting a set of facts means the machine's answer stands, and pinning a
    copy of it under the review step would freeze it against the next
    extraction.

    `all_open` is the wholesale variant of `accepted`: every open item adopts
    its most refined stored statement so the corpus is complete first, and each
    decision stays individually revisable afterwards. Bulk decisions are marked
    as such, so a later rework pass can tell them from considered ones."""
    figure_id: int | None = None     # required unless all_open
    decision: str                    # accepted | corrected | rejected | reopen
    text: str | None = None
    #: An ATTRIBUTE review's correction: what the file really says, per field
    #: (`human.attributes`, 2026-08-31). Free-shaped rather than a model with
    #: one attribute per name — which fields exist is the data set's
    #: declaration, so a fixed set of names here would be the archive's
    #: vocabulary compiled into the API, and a plugin's field carries a slash
    #: and cannot be a Python identifier at all. Validated against the
    #: catalogue in the route; a key nothing declares is refused.
    values: dict[str, list[str]] | None = None
    all_open: bool = False           # accepted only; figure_id/text are ignored


class ItemExclusionRequest(BaseModel):
    """Switch an item's answer off, or back on — one step's, by channel.

    `step_key` is whose answer — an exclusion belongs to one data set, so
    switching off what one pipeline published leaves another pipeline's reading
    of the same item alone. `channels` is which of the three ways the item takes
    part in an answer are meant: `text` (the published reading), `vector`,
    `visual`.

    A LIST because the reading and the vector made of it are one thing to
    switch: since 2026-08-28 one step publishes both and they share a step key,
    so a page whose transcription is wrong has a vector of that same wrong
    transcription, and two requests to say so would be two half-applied states
    whenever the second one failed. The three channels stay separate in the
    table — a bad visual embedding over a good description is a real thing to
    switch off alone.

    Not a delete: the row stays, the corpus stops offering it. An address still
    reads it — the division of its file draws it, a citation that names it
    opens it. See `mpa_corpus.exclusions`."""
    step_key: str
    channels: list[str]              # text | vector | visual
    excluded: bool


class PipelineDryRunRequest(BaseModel):
    """Try one node on a single real item without storing anything — what makes
    prompt editing workable. Without `item_id` the backend picks one itself."""
    nodes: list[PipelineNodeIn] = []
    edges: list[PipelineEdgeIn] = []
    node_id: str
    item_id: int | None = None


class PipelineRecomputeRequest(BaseModel):
    """Throw a whole PIPELINE's stored results away — for named files, or for
    everything — so the scheduler computes them again.

    The sibling of {@link StepRecomputeRequest}, one level up: that one answers
    "this step is wrong", this one answers "this document is wrong". It walks
    the pipeline's nodes rather than naming the kinds that happen to read a
    document today, which is what the route it replaced did — a list that went
    stale the moment somebody added a node, and silently, because a step it did
    not name simply kept its results.

    Rows belong to a STEP, so only the named pipeline's are cleared. Another
    pipeline that shares a step keeps its state."""
    file_ids: list[int] | None = None
    everything: bool = False


class ChatCreateRequest(BaseModel):
    """Open a chat for the agent history. The title is generated from prompt via
    the local model; lang picks the title language (like the other LLM routes).
    model/filters are stored as the chat's meta so a later resume keeps the same
    frame (filters already in search-param shape, like AgentRequest.filters)."""
    prompt: str
    lang: str | None = None
    model: str | None = None
    filters: dict | None = None
    fork_of: dict | None = None      # {id, title} of the origin chat when this is a
                                     # fork — stored in meta for the "fork of …" divider
    run_id: int | None = None        # the data state the research ran on, so resuming a
                                     # stored chat retrieves against the same one


class ChatNodeIn(BaseModel):
    """One message node of a chat's tree. `id` is the client-generated node id,
    `parent_id` the node it follows (None = a root). Inserting a node makes it its
    parent's active child (an appended turn / a fresh edit becomes visible)."""
    id: str
    parent_id: str | None = None
    role: str                       # user | agent (anything else -> agent)
    content: str
    sources: list[dict] | None = None  # agent citations (stored as JSON)
    tools: list[dict] | None = None    # replay spec: the turn's tool calls
                                       # ([{tool, args}]) — resume re-derives results
    steps: list[dict] | None = None    # display timeline (thinking + tool rows with
                                       # durations) so a reopened chat shows the actions
    references: list[dict] | None = None  # user turns: the reports the user attached
                                       # ([{file,title,doc_type,mpa_no}]) — input sources


class ChatNodesRequest(BaseModel):
    """Append the new nodes of a turn to a chat's tree (incremental)."""
    nodes: list[ChatNodeIn]


class ChatActiveRequest(BaseModel):
    """Switch which child of a branch point is on the active path (the version
    switcher). `parent_id` None switches the active root of the chat."""
    parent_id: str | None = None
    child_id: str | None = None


class ComparisonColumnIn(BaseModel):
    """One column of the direct comparison. `id` is the client-generated column
    id, `position` its place left to right. The axes are frozen here: the
    answering `model`, the data state `run_id` it retrieves against (None = the
    adopted one) and `run_label`, that state's display name at the time — a
    comparison must keep naming what it compared."""
    id: str
    position: int = 0
    model: str
    run_id: int | None = None
    run_label: str | None = None
    # The analysis levels the column reads that state as if it had been
    # analysed for (`AgentRequest.as_if`); None = as computed.
    aspects: list[str] | None = None


class ComparisonCreateRequest(BaseModel):
    """Open a comparison for the history. The title is generated from `prompt`
    via the local model; lang picks its language. `filters` (search-param shape,
    like AgentRequest.filters) are the frame shared by all columns."""
    prompt: str
    lang: str | None = None
    filters: dict | None = None
    columns: list[ComparisonColumnIn] = []


class ComparisonNodeIn(BaseModel):
    """One turn of a comparison column — the chat node payload without the tree
    pointers (a column has no edit/retry branching, so its turns are a linear
    list in send order)."""
    id: str
    role: str                       # user | agent (anything else -> agent)
    content: str
    sources: list[dict] | None = None  # agent citations (stored as JSON)
    tools: list[dict] | None = None    # replay spec: the turn's tool calls
    steps: list[dict] | None = None    # display timeline (thinking + tool rows)
    references: list[dict] | None = None  # user turns: the reports attached to the prompt
    # Agent turns: how long the turn took, wall clock as the page watched it —
    # in the comparison the time is one of the things compared.
    elapsed_ms: int | None = Field(default=None, ge=0)


class ComparisonNodesRequest(BaseModel):
    """Append a turn's new nodes to one column (incremental)."""
    nodes: list[ComparisonNodeIn] = []


class EvalRunConfigIn(BaseModel):
    """One configuration of a comparison-lab run: answering model x data state.
    `config_id` is the pipeline the retrieval runs against (None = primary),
    `label` an optional display name (default: model · data state).

    The lab is strictly local: a cloud model is refused."""
    model: str
    config_id: int | None = None
    label: str | None = None
    think: bool = True


class EvalJudgeConfigIn(BaseModel):
    """The judge of a run — always a local model (llm.chat_raw). `guidance`
    is appended to both judge prompts as the creator's additional
    criteria."""
    model: str | None = None
    guidance: str | None = None


class EvalRunRequest(BaseModel):
    """Create a catalog run: every question x every configuration, answered by
    full agent runs, unattended and STRICTLY LOCAL. `judge_model` (local
    catalog) switches the automatic verdicts on — `judge` is the richer form
    and wins when both are sent; `filters` narrow the corpus like the filter
    bar."""
    catalog_id: int
    name: str = ""
    configs: list[EvalRunConfigIn]
    judge_model: str | None = None
    judge: EvalJudgeConfigIn | None = None
    filters: Filters | None = None
    lang: str | None = None
    item_budget_s: int | None = None  # wall clock per answer; None = default


class EvalReviewRequest(BaseModel):
    """A human verdict on one question: the picked best answer, a tie, or
    "none usable". `revealed` notes the reviewer uncovered the configuration
    names before voting."""
    best_item_id: int | None = None
    verdict: str = "pick"           # pick | tie | none
    notes: str | None = None
    revealed: bool = False


class EvalJudgeRequest(BaseModel):
    """(Re-)run the automatic verdicts, optionally with a different local
    judge model. Human reviews are never touched."""
    model: str | None = None


class FeedbackRequest(BaseModel):
    """A note from the rail's feedback dialog and where it was written
    (`backend.data.feedback`). The bounds are the data module's; these keep
    an oversized body from being parsed at all."""
    text: str = Field(max_length=20_000)
    location: dict = Field(default_factory=dict)


class FeedbackDoneRequest(BaseModel):
    """Close a feedback note, or open it again."""
    done: bool
