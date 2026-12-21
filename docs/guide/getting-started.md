# Getting started

## Signing in

Everything in the tool requires a sign-in; without one you only see the sign-in
card. Accounts are not created by yourself: a global administrator creates
local accounts, and directory accounts come from your organisation's directory.
(Only on a brand-new, empty installation does the very first person create an
account, which becomes the first administrator.)

The sign-in card has one tab per sign-in method that your installation offers:

| Tab | Use it when |
| --- | --- |
| **Local account** | an administrator created an account for you in this tool. |
| directory account (named by your installation, e.g. "Company account") | you sign in with the name and password your organisation's directory knows you by. |

If only one method is enabled, there are no tabs. Enter your username and
password and press **Continue**.

With a directory account the tool asks the directory directly, as you; it does
not keep a copy of your directory password. Your directory groups come along
with you and can be members of groups in the tool (see
[Projects and groups](./projects)). A directory account's password is changed in
the directory, not here.

To change the password of a local account, or to log out, click your name at
the bottom of the left rail: **Account → Change password** / **Log out**.

### "Not in any group yet"

After your first sign-in you may see **Not in any group yet** instead of the
holdings. Your account exists, but which projects you see depends on your
groups, and nobody has added you to one yet. Ask an administrator to add you —
or one of your directory groups — and press **Check again**. Administrators are
notified about new accounts that belong to no group.

## The first screen

The first screen is the question and the holdings:

```text
+------+-----------------+-----------------------------------+
| rail |  Holdings       |  Agent                            |
|      |  search, filter |                                   |
|      |  projects and   |     Ask the inspection reports …  |
|      |  their files    |     [examples]                    |
|      |                 |                                   |
+------+-----------------+-----------------------------------+
```

- The **rail** on the left is always there: **Home**, **Open agent** and
  **History** at the top; your group, **Feedback**, **Help**, **Settings**, the
  theme switch and your account at the bottom. Admins see further entries (see
  [Administration](./administration)).
- The **Holdings** column lists the projects of your group with their files.
  Searching, filtering and sorting are explained in
  [Searching the holdings](./search).
- The **Agent** column holds the conversation. Type a question and press Enter.
  Under the field there are **Examples** to start from. See
  [The research agent](./research-agent).

## Columns

The workbench is a row of columns. Besides Holdings and Agent there are:

| Column | Opens when |
| --- | --- |
| **File** | you click a document in the holdings or a citation in an answer; it shows the file in the viewer of the plugin that handles its type (PDF, image, Word, …). |
| **Swarm** | the research agent sends subagents (with subagents switched on); it shows the workers, their finds and the board. |

Next to an answer, the left column has two tabs: **Sources of this answer** and
**Holdings**. A new answer, or a click on a citation number, switches to the
sources; the other tab brings back the full holdings.

### Resizing and folding

- **Drag** the edge between two columns to resize them.
- Dragged **too narrow**, a column folds away to a thin strip at the edge when
  you let go. Click the strip to bring it back.
- **Double-click** an edge to restore the starting widths.
- The conversation itself can be made wider or narrower with the grips at its
  sides; double-click restores its default width.

The tool remembers your widths per combination of open columns in this
browser. When the window is too narrow for two columns, the holdings fold to
the rail by themselves and come back when there is room again.

## Switching groups

You always read in **one group**: its projects, the projects shared into it,
its research history. If you belong to two or more groups, the rail shows
**Group: …**; click it and pick another group (**Switch group**). The switch
does not reload the page.

A chat stays in the group it was started in. The history lists the chats of the
current group.

## Giving feedback

**Feedback** in the rail opens a dialog on top of the current page. Type your
feedback, or click the microphone to dictate it if your installation has
dictation set up. Send it with **Ctrl+Enter** or **Send**.

The current page is sent along automatically. The dialog shows what is
included under **Sent along**: the page, the document open in the viewer and
the position in it, the conversation, and your group. Only global
administrators can read feedback.

**My feedback** in the dialog lists what you sent, newest first, each with the
page it came from and whether it has been dealt with. **New feedback** goes
back to writing; an unsent draft is still there.

## Settings and language

**Settings** (gear icon at the bottom of the rail) apply to this device unless a
section says otherwise:

| Section | Setting |
| --- | --- |
| Appearance | **Language** (German or English (US)), **Color theme** (light or dark), **Show tours on a first visit**, **Reset all tours** |
| Agent | **Default model** — what the agent answers with unless a chat picks another |
| Research | **Dataset** — which analysis run search and research read; normally the adopted one, nothing to set |

The language switches the whole interface, including the agent's fixed texts.
The query language accepts field names and keywords in both languages whatever
the interface language is.

## Next

- [Searching the holdings](./search)
- [The research agent](./research-agent)
