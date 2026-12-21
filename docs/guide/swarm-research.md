# Research with subagents

Some questions have several independent parts: "Compare the fatigue results of
the three specimen series", "What do the reports say about corrosion in
piping, in tanks and in valves?". For these, the research agent can split the
question into **directions** and send one **worker** (a subagent) per
direction. The workers search in parallel, can tell each other what they found,
and their results are merged into one answer with citations. This is called a
**swarm**.

## 1. Switching subagents on

Next to the model in the question field is the switch **Research with
subagents**. While it is on, every question you send — the first one and every
follow-up — lets the research agent use subagents. It stays on for the
conversation until you switch it off.

The research agent decides for itself whether a question is worth splitting,
into how many directions, and whether to send another wave of workers when
something is still missing. A question that one search answers is answered
without workers. You don't plan, approve or steer the workers. The switch only
says that the agent may use them: workers cost computing time on shared
services, so leave it off for simple questions.

With the switch off, the research agent never starts workers.

## 2. Watching the swarm

When the agent sends workers, the **Swarm** column opens beside the chat. In
the chat, the swarm is one row (**Delegate to subagents**) that unfolds to the
same list of workers; a click on a worker opens it in the column.

The column has:

- **A head**: the question, the number of workers and sources, the state
  (running, merging, merged), and a quiet **Situation** line written by a
  small narrator model.
- **One row per worker**: a state icon, its task and its state as a word
  (searching, done, stopped …).
- **Three tabs**: **Work**, **Sources**, **Board**.

### Work

**Work** shows the selected worker exactly like a turn of the chat: its
reasoning and interim reports, one row per tool call with its hits, and at the
end its answer with citations. Each call also says what it brought: "2 new",
"nothing new", or, in amber, "same as step 12" when it repeated an earlier
call.

Workers do not search forever:

- A worker that has found nothing new for four steps in a row writes its
  answer from what it has.
- Every twelve steps a worker takes stock. Its work shows where it stands, in
  three lines (**So far**, **Open**, **Next**), and it searches on from there.
- At its step ceiling a worker writes its answer.

When a worker is done, its full answer stands in its work.

### Sources

**Sources** lists every find of the swarm, by report, numbered the same way as
in the merged answer. A click opens the place in the File column while the
swarm keeps running.

### Board

With two or more workers, the swarm has a **Board**: the workers' message list.
A worker writes on it when it finds something the others should know; every
worker reads what is new for it before its next step.

Every note says what it is:

| Kind | Basis |
| --- | --- |
| **Finding**, **Contradiction**, **Open question** | **as the page says** or **conclusion** |

Each note shows its sender, its recipient (**to all** or **to worker {n}**),
the cited finds as chips, and who has read it. Contradictions and open
questions go to the research agent with the workers' results, so the merged
answer can address them.

## 3. Merging

When every worker is done, the research agent merges the results into one
answer. Places that several workers found independently are named to it first.
Citations are numbered once for the whole swarm: the number in the answer, in a
worker's hit row and in the Sources tab is the same. The merged answer is
verified like any other ([Verification](./research-agent#verification)).

**Answer now** and the square in the question field work as in any research:
they end every worker after its current step, and the agent answers from what
the workers found so far. An interjection in the question field reaches the
research agent, which may send new workers.

A finished swarm is saved with the chat and reopens as it ran: the workers,
their steps, the board and the sources.

## Good questions for a swarm

- Questions with parts that can be researched on their own: several reports,
  several methods, materials or periods to compare.
- Say what belongs together and what doesn't. "Compare series A and B"
  splits better than "tell me about the series".
