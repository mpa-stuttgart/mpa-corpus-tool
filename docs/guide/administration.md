# Administration

There are two kinds of administrators:

- **Group admins** manage one group: its members, its projects, how its
  holdings are analysed and what its research agent is told.
- **Global administrators** manage the installation: accounts, groups, what
  the installation sets for every group, the default pipeline, model tags, the
  analysis levels and the comparison lab's question catalogs and methods.
  They administer every group, but *read* only in the groups they belong to.

The rail shows each the entries they need:

| Rail entry | Who | Opens |
| --- | --- | --- |
| **Projects** | group admins of the current group | the group page, titled with the group's name: tabs **Projects**, **Members**, **Research**, **Settings**, **Usage** |
| **Analysis pipeline** | group admins of the current group | the pipeline editor and its runs, for the group's pipeline |
| **Users and groups** | global admins | tabs **Users**, **Groups**, **Feedback**, **Installation** and **Usage** |
| **Default pipeline** | global admins | the editor of the installation's default pipeline |
| **Comparison tool** | group admins of the current group, its members once opened to them, global admins | the live comparison; for global admins also the question catalogs and methods |

## For group admins

### Members

On the group page, tab **Members**: **Add** an account or a directory group and
give it a **Role** — **Member** or **Group admin**. Members read the group's
projects and research in them; group admins also change them and manage the
members. A directory group makes everybody in it a member with that role
(**Signed in: …** lists who from it has signed in so far). **Remove … from the
group** takes someone out.

Projects, sharing and the analysis scope are described in
[Projects and groups](./projects).

### Settings

On the group page, tab **Settings**:

- **Group**: the group's **Name** and **Description**. **Save** applies them;
  the new name shows at once in the page title and the group switcher. The
  description says what the group is for; the research does not read it.
  Creating and deleting a group stay with the global admins.
- **Members may compare**: opens the comparison tool to the group's members
  (see [Comparing datasets](#comparing-datasets)).
- **Holdings**: one or two sentences, in German and in English, on what the
  group's projects hold and who reads the answers. Every research prompt and
  every pipeline prompt of the group carries this description where its
  placeholder stands. Before saving, the field says how many pipeline steps
  compute again, because the pipeline prompts contain it.

### Usage

On the group page, tab **Usage**: what the group's holdings take up, the tokens
its models spent and for what, and how long the pipeline ran for it. See
[What a group uses](./usage).

### The group's pipeline

How a group's holdings are analysed is decided by a **pipeline**, and
**Analysis pipeline** in the rail opens it. There are two cases:

- **This group computes with the default pipeline** — the normal start. Its
  projects are analysed with the installation's default pipeline, research
  reads that pipeline's dataset, and every change to it reaches this group. The
  editor says so instead of showing a canvas.
- **Make a pipeline of its own** — the button there creates a copy of the
  default pipeline, starts it and adopts it. Whatever the two share is not
  recomputed. From then on the group's pipeline no longer follows the default
  pipeline, and you change it in the editor.

**Back to the default pipeline** (the arrow beside the pipeline's name in the
editor) deletes the group's own pipelines and their runs; the default pipeline
computes its projects from then on.

A group's pipeline computes only the projects of that group and those shared
into it.

### Choosing the dataset

The **dataset** is the run that this group's research reads — hits, passages
and vectors all come from it. With an own pipeline you choose it with the star
**Use as dataset**, in the editor or on the **Runs** tab. A run that is
still going can be adopted too: what is finished is already usable. A group
that inherits the default pipeline reads its dataset; that one is chosen at the
default pipeline.

### Research prompts

Tab **Research** — **What the research agent is told**. Every group researches
its own holdings, and the shipped prompts name no department or subject.

The description of the **Holdings**, which every prompt carries, is written on
the tab **Settings** (above).

1. Choose the **Language of the prompts** (German or English) to edit that
   language's version.
2. For more control, pick a prompt with **Adjust a prompt …** and write it
   yourself (**Own text**), or go back with **Reset to default**. The tab lists
   only the prompts the group has changed; while there are none it says so.
   The prompts are:

| Prompt | Used for |
| --- | --- |
| **Research agent** | the standing instruction of every research: how to search, read, cite and answer |
| **Subagent in a swarm** | what a worker is told for its subtask |
| **State of the research** | condensing the course of a research into its state |
| **Citation check** | checking every citing sentence against its page |
| **Sentence correction** | correcting a sentence the check found unsupported |
| **Progress ledger** | judging after every round whether the research moves |
| **Status line** | saying what the agent is on |
| **Narrator per worker** / **Narrator of the swarm** | the situation lines in the swarm column |
| **Picture in the chat** | describing a picture put into the chat |

Only the listed **Placeholders** are filled in (the holdings description, the
maximum number of tool rounds);
every other brace belongs to the text. Changes apply to every new research in
the group. If your installation has dictation set up, the microphone in the
corner of each box adds spoken words at the end of its text.

Below the prompts, the group's **search rings** say which terms its search
treats as the same (a technical term and its abbreviation, a material under
its names). A group without rings of its own searches with the installation's.
A ring that contains a value of a closed list, such as a material group, also
makes its other terms spellings of that value: a filter on any of them finds
the files stored under the value, and the filter buttons count them together.
A ring that contains two values of the same list cannot do that and is marked
with a warning after saving; it is saved all the same and still widens the
search.

### Comparing datasets

The **Comparison tool** in the rail sets two or more of the group's datasets
side by side: one question, one column per dataset (see
[The comparison lab](#the-comparison-lab) for how a column works). Group
admins always have it. To give it to the group's members too, switch on
**Members may compare** on the tab **Settings**; switching it
off takes it away again. Whoever may compare also finds a **Dataset** picker
in the chat box, next to the model, to choose which dataset a research reads.
Question catalogs and methods stay with the global admins.

## For global administrators

### Users

**Users and groups → Users** lists every account, filterable by kind
(**People**, **Directory groups**).

- **Create account** with a name and an **Initial password**. A new account
  belongs to no group yet — add it to one.
- The **Admin** switch gives or takes global admin rights.
- **Delete account** removes an account (not your own).

Directory accounts appear here after their first sign-in (**From the
directory**), and directory groups as soon as somebody from them has signed in.
The tool knows nobody from the directory before that.

A click on an account opens it in a panel to the right of the list:

- **Groups**: the groups it is in, with its role. A person can also be a member
  through a directory group; the panel says through which. A click on a group
  opens it on the **Groups** tab.
- For a directory group, **Last known in it**: the people whose last sign-in
  put them in it, each with the date of that sign-in.
- For a directory person, the directory groups of their last sign-in, with its
  date.

The tool reads the directory only as the person signing in, so the directory
side is a record of sign-ins, not a live answer: somebody who left a directory
group stays listed under it until they sign in again. A name in the panel opens
that account.

### Groups

**Users and groups → Groups**: **New group** with a name and a description;
pick a group to rename it, staff it, and see its projects. **Delete group**
asks where its projects should move (**Projects move to**); memberships and
shares to the group go with it. There is no default group: every project names
its group.

### Feedback

**Users and groups → Feedback** lists what people sent with the rail's
**Feedback** button, the open notes first. Each names who wrote it, when, and
where they were: the page (click it to go there), the document and place in
the viewer, the conversation, the window size and browser. **Mark as done**
closes a note (**Open again** reopens it); **Delete** removes one for good.

### Installation

**Users and groups → Installation** holds what applies to every group that
sets nothing itself: the **installation's holdings**, which the default
pipeline's prompts carry, and the **installation's search rings**. Saving the
holdings first says which pipeline steps it recomputes.

**Models on offer** decides which models the pickers show, in three lists:
language models (the composer, the settings and every step that writes text),
vision models (every step that looks at a picture or a page) and embedding
models. Without a choice a list offers every model that can fill it. The first
box you clear turns it into a choice: from then on a model newly added to the
model store is not offered until you tick it, and **Offer all suitable models**
gives the choice up again. A hidden model is only not offered; a step that
already names it keeps running, and the pipeline editor does not mark it as
missing.

### Usage

**Users and groups → Usage** shows every group side by side, the chat uploads in
a row of their own, and below them what belongs to no group: the database, the
indexes and the blob store. See [What a group uses](./usage).

### Sign-in methods

Which ways in exist is decided by the deployment, not in the interface:

| Method | Notes |
| --- | --- |
| Local account | accounts created here; can be switched off, which also ends open local sessions |
| Directory account | Active Directory or LDAP over an encrypted connection; the tool signs in *as the person* and has no account of its own in the directory |

Self-registration is off; only the first account of an empty installation is
created by the person. The deployment can name logins that become global
admins when they sign in; a directory group is never a global admin. See
[Access and sign-in](../develop/access-and-auth) for the configuration.

### New accounts without a group

When somebody signs in with a directory account for the first time (or
registers, where that is enabled) and ends up in no group, the tool collects
these accounts and sends a digest e-mail to an address the deployment
configures, with a link to the user management. Accounts an administrator
created, and global admins, are not reported.

### Model tags

In the pipeline editor, **Model tags** gives models a name you switch in one
place. A step that names a tag (written `@name`, e.g. `@default-vlm`) instead of
a model computes with the model the tag points at. Moving a tag changes every
such step at once and recomputes nothing: what is computed stays, what is
computed from now on takes the new model. Embedding models have no tags — a
vector space switched without recomputing would mix two. Tags apply to every
group and are maintained by the global admin.

### Analysis levels

**Edit levels …** — offered wherever a scope is chosen — edits the levels that
projects, folders and files choose from (see
[Analysis scope](./projects#analysis-scope)). Each level is an aspect that steps
of the pipeline serve; you give it a name and a description in both languages
and drag the levels into the order they are offered. **Everything** is always
there and is not a level. **Restore defaults** goes back to the shipped levels.
Renaming a level changes no file.

### The pipeline editor

**Default pipeline** (and, for group admins, **Analysis pipeline**) opens the
editor: a canvas on which the analysis is drawn as cards (steps) and lines
(what flows between them), with the tabs **Editor** and **Runs**.

- The editor saves the draft by itself; nothing computes until you choose:
  **Save** writes the draft into the pipeline's run (the dataset, else the
  newest) and recomputes only what changed; **New run** starts it beside that
  one, and the old run keeps its state.
- Before a start, an estimate says per step what it will cost.
- A problem stands on the card it concerns; a model that no service provides is
  marked red.
- A step's prompt can be dictated like a question: the microphone in the corner
  of the box adds the spoken words at the end.
- The star (**Use as dataset**) makes a run the dataset that search and
  research read.
- **Runs** shows the live state: what each step still owes, what failed and why
  (a failed file opens in its project), and one strip per running slice.

How pipelines work underneath is described for developers in
[Pipeline engine](../develop/pipeline-engine).

### The comparison lab

**Comparison tool** compares configurations of the tool — models, datasets,
analysis levels — on the same questions. Everything runs locally. Tabs:

| Tab | For |
| --- | --- |
| **Live comparison** | one question, several columns side by side |
| **Question catalogs** | many questions, answered unattended |
| **Methods** | what each analysis run computed, and whether it is through |
| **Acceptance** | blind human review of catalog answers |
| **Leaderboard** | how each configuration did |

**Live comparison.** Each column is a configuration: a model, a **Dataset**,
and **Analysis levels** — the column reads its dataset *as if* the files had
been analysed only for those levels (**As computed** reads everything). The
shared question goes to every column (**Compare**); a follow-up goes to one
column alone. Columns are added with **Add column**. Each column shows how long
its answer took. Earlier comparisons are in the **Comparison history**.

**Question catalogs.** **Upload catalog** — CSV or XLSX with a question column
and an optional expected-answer column, JSON, TXT (one question per line) or a
Markdown list. **Plan comparison run** lays the run out on a canvas: the
catalog, the configurations (model, dataset, reasoning on or off; **Fan out
variants** creates one configuration per combination), an optional
**Automatic judge** with its model and guidance, and what the run produces.
Every question is answered with every configuration as a full research run —
typically overnight. A run can be paused, resumed and cancelled.

**Acceptance.** Per question the answers appear as A, B, C in a fixed random
order; configuration names and the judge's verdict are shown only after your
own vote (**A is better**, **Equivalent**, **None usable**). Questions
with an expected answer are graded correct / partially / incorrect by the
judge; the others are ranked.

**Leaderboard.** Votes, expected-answer scores, rank, errors and duration per
configuration, with **Export as CSV**.

**Methods.** **Are the runs through?** says per run whether nothing is still
open and nothing failed for good — "finished" alone does not mean that.
**Features and differences** compares the runs' text sources, embedding models,
vectors and search settings and marks what differs.
