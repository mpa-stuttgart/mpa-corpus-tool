# Projects and groups

## Groups and projects

Documents live in **projects**. A project is a collection of files with a
folder tree — a customer order, a research project, a mirrored directory from a
file server. Every project belongs to exactly one **group**.

A group is a set of people (and directory groups) who research the same
holdings. You read in one group at a time (see
[Switching groups](./getting-started#switching-groups)), and you see:

- the projects of that group,
- the projects shared into that group,
- as a guest, only what was shared with you personally.

Search, research, the history and every citation stay inside these projects. A
research never draws on a project you cannot see, and a link to a document you
may not read leads nowhere.

## Roles

| Role | May |
| --- | --- |
| **Member** | read the group's projects and research in them |
| **Group admin** | also create, rename, delete, share and move projects, upload, rename and delete files, set the analysis scope, and manage the members |
| **Guest** | read what was shared with them personally |
| Global administration | administers every group (create, delete, staff), but reads only in the groups it belongs to |

A person shared into a project with **Write** may upload, rename and delete
files in it. Deleting the project or sharing it further stays with the group
admins.

## The project page

Group admins find **Projects** in the rail. The page lists the projects of the
current group and **Shared into this group**; it shows each person only the
controls their rights allow (**You may read this project, but not change it.**).

### Creating a project

- **New project** — give it a name. If your installation has directory agents
  (machines that offer their directories to the tool), you can also pick a
  **Machine** and a **Directory** to mirror.
- **Drop files** on the project list — the dialog **New project from files**
  asks whether to make **One project per file** or put them **All in one
  project**.

A new project goes into the current group.

### The file tree

The tree shows what the project holds, in its folder structure. Folders are
closed until you open them; a click (or Enter) on a folder opens and closes it.

- Drag files onto a project or a folder to upload them, or use **Upload
  files**. **New folder** creates a folder.
- Right-click for **Rename**, **Download**, **Download as ZIP**, **Delete**.
  Ctrl and Shift select several entries; dragging one of them moves all of
  them.
- **Download project as ZIP** downloads everything.
- Deleting a file removes everything derived from it too.

A **Mirrored directory** belongs to the machine that holds it: names and places
are decided there, and what the tool may do (add, delete, rename files) is
what that machine allows. If the machine is not connected, its files stay
readable; if it no longer offers the directory, the project stays readable but
receives nothing new.

### One file, two views

Selecting a file shows two tabs:

- **File** — the file as its plugin draws it.
- **Analysis** — what the analysis made of it: the parts it was divided into
  (pages, figures, layout blocks …) and, for each, the text the analysis
  published and whether it has a vector.

**Re-analyse** recomputes one file: every step of the pipeline drops its
results for this file and produces them again.

## Sharing a project

**Share** in the project header shares the project beyond its group: with
single accounts (**Accounts**) or with other groups, each with the right
**Read** or **Write**. **Shared with** lists the current shares; **Revoke
share** removes one. A project shared beyond its group is marked **Shared**.

To hand a project over to another group entirely, use the group button in the
header (**Move to …**). Its members then read it, and those of the old group no
longer.

## Analysis scope

Not every file needs the same analysis. A scan of an old report needs OCR; a
photo needs a vision model to be described; a plain text document needs
neither. The **analysis scope** says what the files of a project are analysed
for. It is set with the **Scope** button in the project header.

The scope is chosen as one or more **levels**. A typical installation ships
four:

| Level | Adds |
| --- | --- |
| **Minimal** | the text the file already carries, in the holdings, and its metadata — no vision model, no vector |
| **Minimal with vectors** | the vector of every text minimal publishes, pages included, for searching by meaning — nothing else |
| **Standard** | passages with a vector of their own, and the figures, cut out and described |
| **Full** | what is expensive per page: a vision model reads scans, and a searchable copy is made |

**Everything** is always offered as well: everything the pipeline can do,
including what is added later. Administrators can rename, reorder and extend
the levels (see [Administration](./administration#analysis-levels)).

Scope is inherited downwards:

- The project's scope is the least every file gets.
- A **folder** or a **file** can add levels (**What this folder adds**, **What
  this file adds**), never take any away.

While you choose, **What runs** shows how many steps of the pipeline would run
with the selection.

### Files whose source sets their scope

A project mirrored from a directory agent may contain files whose scope the
agent's configuration already set — large logs kept but analysed for nothing,
for instance. For such a file the source's scope takes the place of the
project's:

- The project's **Scope** says how many files take their scope from their
  source; changing the project's scope does not affect them.
- On such a file, **What this file is analysed for** shows the **Default from
  the source**. You can choose freely — less or more; your choice replaces the
  source's default and stays, whatever the agent reports later.
- **Follow the source again** forgets your choice; the file then follows what
  the source says, now and after every change there.
- Folders above the file still add to it, as for any file.

### Taking scope away

When you remove a level, the tool first works out what would stop and asks:
**This takes analysis away from {n} documents**, with the steps that stop
there. **Change anyway** applies it. What was already computed stays; it is
just not computed any further.

Adding a level needs no confirmation: the open work appears by itself, and a
finished run reopens for it.

### Files with no text

A project may show **{n} file(s) with no text in the corpus**. These files
have no published text in the current dataset, usually because the project is
not analysed for it. Either add the matching level, or have single files
computed on request.

## Computing one thing on request

**Compute one thing now…** on a file computes exactly what you name — even if
the project is not analysed for it:

| What | Does |
| --- | --- |
| **Page texts** | reads the pages and publishes their text |
| **Cut out the figures** | makes the graphics and tables items of their own |
| **Describe the figures** | writes descriptions of them (needs a vision model) |

Give a **Page**, or leave it empty for the whole document. **What would it
cost?** says how many items are open and whether a model would have to be
loaded first. **Compute now** (or **Load the model and compute**) runs it with
priority — ahead of the background analysis, even while the regular analysis
is paused. Nothing beyond what you named is computed.

The research agent can request the same for a document it needs.

## Taking a project out of the analysis

**Analyse regularly** in the project header switches a project in or out of the
regular pipeline runs. Switched off (**Paused**), the runs leave it out; what
was already computed stays, and computing one thing on request still works.

## Chat uploads

A file attached in the chat (paperclip, Ctrl+V, dropping it onto the question
field) does **not** go into a project. It is stored privately for you, in a
folder of its own, and belongs to that chat:

- only you can open it;
- it appears in no project list, search or filter count;
- it is not analysed by the regular runs — it is analysed as far as the agent
  needs it to answer.

To make a document part of the holdings for everybody in the group, upload it
into a project instead.
