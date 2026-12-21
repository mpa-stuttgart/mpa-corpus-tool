# Guided tours

Guided tours walk a person through one surface of the tool with
[driver.js](https://driverjs.com/). This page states the rules the tours are built
by. Code comments cite its sections by number ("section 5", "section 7, point 3"),
so the numbering is stable.

Implementation:

| Where | What |
|---|---|
| `js/app/src/lib/tour/tours.ts` | The catalogue: tours, steps, scopes, tiers |
| `js/app/src/lib/tour/anchors.ts` | The declared anchor names (`data-tour="<area>.<name>"`) |
| `js/app/src/lib/tour/driver.ts` | The only module that imports driver.js: placement, end states, settling |
| `js/app/src/stores/tours.ts` | Memory, the running tour, the locks |
| `js/app/src/components/tour/TourMenu.vue` | The question mark in the rail; route tours and `?tour=` links |
| `js/app/src/components/tour/TourHelpButton.vue` | The question mark at the head of a whole page |
| `js/app/src/lib/tour/tours.test.ts`, `driver.test.ts` | The guards |

## 1. What already explains the tool

A tour is not the first help in the tool and must not repeat another one. The
query language has its cheat sheet behind `?` (`QueryHelp.vue`), the pipeline
editor its drawn captions (`EditorHelp.vue`), the run view its legend and the
data-flow dialog, and every control its tooltip. Hence the first rule:

> **A tour explains the way, not the thing.** What a building block is, the legend
> beside it says; how to get from a question to a cited answer, the tour says. Where
> both meet, the tour step points at the existing `?` and adds one sentence — it does
> not copy its content.

## 2. Principles

1. **One tour is one surface and one task.** No tour navigates through half the
   application. The welcome tour is the only one that names several surfaces, and it
   only names them.
2. **Detail tours start where their subject is.** The welcome tour says the agent
   exists; the agent tour runs when somebody opens the agent column.
3. **Unasked exactly once, then never again.** Memory per browser. A tour one wants
   back is fetched through the question mark.
4. **A tour interrupts nothing.** While research is streaming, a dialog is open or
   somebody is typing, no tour starts; it stays unseen and tries again at the next
   quiet moment. Starting a research while a tour is open ends the tour and counts it
   as seen — the reader has answered it.
5. **Never two at once.** One slot, no queue: a trigger that does not get the slot is
   dropped and stays unseen; it fires again the next time the surface is used. A
   queued trigger would arrive exactly when it no longer fits.
6. **A tour changes nothing in the holdings.** It may open a column, unfold a filter
   row, switch a tab or mode — it never sends, releases, deletes or discards.
7. **A missing anchor drops its step, it does not abort.** Not an admin, column
   closed, plugin not loaded: the step disappears silently, and a tour with zero
   valid steps does not start. A step may declare `whenMissing: "float"` and is then
   shown centred instead — reserved for the few whose *subject* is the point before
   the thing exists. A floating step is the exception, not the way out: where the
   thing arrives later, the tour waits for it (the finished answer has its own tour,
   `agent-answer`).
8. **No text in code.** Every tour text is in the i18n catalogues, in both
   languages. A step names a key, and the key is a **name**, not a number, so
   reordering a tour does not reshuffle its prose.
9. **Anchors are declared, not guessed.** `data-tour="<area>.<name>"` in the markup,
   the names in `anchors.ts`; no step hangs on a CSS class or a tree position.

## 3. The catalogue

Fourteen tours in three tiers: tier 1 is the way in, tier 2 the neighbouring
surfaces, tier 3 the admin and machine surfaces. `scope` decides where the help menu
offers a tour (`app` everywhere, `column` while that column stands, `route` while
that page is open).

| Tour | Tier | Scope | Starts on its own |
|---|---|---|---|
| `welcome` | 1 | app | first use, once the holdings list has its first row |
| `sources` | 1 | column `sources` | focus or press in the column's control head (field, mode, filters, order) |
| `agent` | 1 | column `agent` | while the agent column is on screen and the tour unseen |
| `agent-answer` | 1 | column `agent` | when a turn has finished and the answer stands |
| `query` | 2 | column `sources` | switching to the query language |
| `document` | 2 | column `document` | the file column opens for the first time |
| `quotes` | 2 | column `document` | never — help menu only |
| `settings` | 2 | app | never — help menu only (opens the dialog itself) |
| `runs-watch` | 3 | route `runs` | entering the run view |
| `runs-operate` | 3 | route `runs` (admin) | never — the second tour of its page |
| `projects` | 3 | route `projects` (admin) | entering the page |
| `pipeline-editor` | 3 | route `admin-pipelines` (admin) | entering the editor |
| `compare` | 3 | routes `compare`, `compare-run` (admin) | entering the direct comparison |
| `eval` | 3 | catalogue routes (admin) | entering the question catalogues |

No tour on the user administration, the style guide or the download page: where
three tooltips suffice, a tour is decoration.

## 4. When a tour starts, and how it remembers

**Memory.** Two localStorage entries (`STORAGE_KEYS.tours` = `mpa-tours`,
`STORAGE_KEYS.toursAuto` = `mpa-tours-auto`): tour id → seen version, and whether
unprompted tours are wanted at all. Resetting the first is "show me again"; turning
the second off is "never on your own", and the question mark still works. Each tour
has a `version`; it is raised only when a surface changed so much that the old tour
would be *wrong*, never for an edited sentence, because raising it shows the tour
again to everyone.

**Triggers** are "the surface is really being used", not "the route was entered":
`tours.request(id)` from the component that knows (`SourcesBrowser`, `AgentChat`,
`ColumnHost`, `WorkbenchColumns`), route tours from the rail (`TourMenu.vue`, the one
component mounted on every route). A state trigger (the agent column is on screen)
stays offered for as long as the state holds — re-asked when the column unfolds or
another tour frees the screen — so a dropped trigger is not lost while its state lasts.

**Locks.** No tour starts on its own while research is streaming, a dialog is open, the
window is narrower than 640 px, or somebody typed in the last two seconds.
`prefers-reduced-motion` is not a lock: reduced motion means calmer transitions, not
less explanation.

**End states.** A tour ends as `shown`, `interrupted` or `empty` (`TourEnd` in
`driver.ts`). Only `shown` — the reader pressed Done, the close button, Esc or
clicked beside — goes into memory. A tour torn down by code or a navigation, or one
with nothing to show, stays unseen. driver.js calls `onDestroyed` alike in all three
cases; the distinction is made in `onDestroyStarted`, which it calls only for the
reader.

**The route guard reads the route name, not the address.** Pages write what they
show into their own path and query (the editor its graph, the run view run, step and
result); reading `fullPath` would end the tour the page just started.

**Nothing is built while the page is still building** (`settled()`): a
`MutationObserver` waits for 250 ms of quiet, at most 3 s, before the steps are
resolved and counted.

**A link to a tour.** `?tour=<id>` starts that tour whatever is stored and is removed
from the address immediately. It is resolved against the same filtered list as the
menu, so a link to an admin tour does nothing for anyone else.

**Reset.** The settings dialog has a switch "show tours on first visit" and a button
"reset all tours".

## 5. The way back — where the question mark sits

Two places, split by what a header can carry. The glyph is `CircleQuestionMark`
everywhere (section 7, point 5).

**a) At the head of a whole page — "what is shown here".** `TourHelpButton` in the
page header's actions, first in the group: help comes before the things that do
something. One tour: the button starts it and its tooltip names it. Several: a
popover lists them with a tick on the ones already seen (the comparison pages list
`compare` and `eval`).

**No question mark in a column header.** A workbench column head already carries an
icon, its subject, its state, its own controls and collapse/close — at 440 px
minimum width, three abreast. For the columns the rail answers, immediately beside
them and always visible. In one sentence: **a page carries its help at its head, the
workbench carries it in the rail.**

Where a surface already has a `?` (pipeline editor, run view, query language), no
second one is added; the tour becomes the first line of the existing popover.

**b) At the bottom of the rail — "everything, from the start".** A `?` above the
settings cog (`TourMenu.vue`). A popover with two groups: **Here** (tours fitting the
current route and the open columns, in the order the columns stand, each prefixed
with its column's name) and **Everything** (the whole catalogue by tier, admin tours
only for admins). At the bottom, a link to the reset in the settings. The welcome
tour is always available here — it has no other head to hang on.

## 6. Technique

- **Package.** `driver.js` is a dependency of `js/app` only. The pipeline editor
  package does not run tours.
- **Catalogue shape.** `Tour = { id, version, scope, tier, admin?, before?,
  awaitAnchor?, keyBase?, steps }`, a step `{ key, anchor?, whenMissing? }`.
- **Preparing the surface.** `Tour.before()` runs once, ahead of `awaitAnchor` and
  of any step; it may touch a store (open a column, switch the search to the query
  language, open the settings) and nothing that leaves or discards. Anchors are
  resolved once at start, so "3 of 6" stays honest: a step without its anchor is gone
  before counting.
- **Editor-package surfaces.** The texts of `pipeline-editor`, `runs-watch` and
  `runs-operate` live in the editor package's catalogue (`pipeline.tour`,
  `runs.tour.*`, named by `keyBase`), because that catalogue is merged over the app's
  at the top level and a `tours` group there would replace the app's. Anchors and
  step lists stay in the app's catalogue; the guard reads the templates of both
  packages.
- **Plugin surfaces.** The core does not reach into a plugin UI (section 7, point 4).
- **Appearance.** driver.js's sheet is overridden once with the house tokens; the
  popover and the veil animate through the roles of `motion.css` (`motion-anchored`,
  `motion-veil`), never the library's own animation, and the popover's scale-in is
  switched off (`--motion-shrink-anchored: 1`) because driver.js measures it mid-
  animation.
- **Placement.** The workbench is vertical strips with neighbouring columns left and
  right and the composer at the bottom, so `sideFor()` chooses only between top and
  bottom — top whenever there is room. The box carries `tour-placing` and stays
  invisible until the anchor has stood still for three frames (at least 150 ms, at
  most 900 ms, `placingNext()`); only then is the side chosen again and the box
  shown. If the box still covers its anchor, `clearBand()` moves it into the larger
  band and clips its text. Scrolling is listened to in the capture phase.
- **Scrolling is not the reader's.** While a tour runs, scrolls it causes do not
  update the timeline's "following the end" mark; the previous state is restored.
- **Keyboard and screen readers.** Arrow keys and Esc work; focus returns where it
  was; title and text are announced through `aria-live="polite"`.

## 7. Decisions

1. **The question mark sits at the head of a whole page and at the bottom of the
   rail** — not in a column header (section 5).
2. **Admin tours start on their own** like any other. An admin is new the first time
   too, and the pipeline surfaces are the ones most in need of explanation.
3. **No account-bound memory.** localStorage, per browser. Someone on a second machine
   sees the welcome tour again — a smaller price than an endpoint and a schema place
   for a problem nobody reported.
4. **No tour into a plugin UI.** The file viewer is a plugin UI under `UI_SCOPE`; the
   core does not know what is in it, and a core anchor in a foreign sheet would be
   exactly the coupling the plugin contract prevents. The `document` tour stops at
   the edge of the column. Should a plugin surface ever need instructions, the answer
   is a contribution point (`plugin.tour()`, declared by the plugin, run by the core)
   — not before.
5. **One glyph, one name: `CircleQuestionMark`.** `HelpCircle` and `CircleHelp` are
   aliases a major version may remove. The agent's `ask_user` step carries the same
   glyph; the two never appear in the same place (timeline vs. surface header).

## 8. Guards and adding a tour

`tours.test.ts` checks:

- every anchor named in a tour occurs as `data-tour` in exactly **one file** (a
  surface in two shapes may write it twice in the same template);
- no `data-tour` in the markup the catalogue does not know, and no anchor in the list
  that no tour names;
- **no anchor inside a plugin UI** (section 7, point 4);
- every text key exists in `de` and `en-US`, including the editor package's
  catalogue;
- tour ids are unique, every tour has a step, a tier and a scope the menu can group;
- every `<TourHelpButton :tours="[…]">` names existing tours, and every whole-page
  tour is named by a page-head question mark (run view and editor excepted: their
  `?` already means something else).

To add a tour: declare its anchors in `anchors.ts` and the markup, add the `Tour` to
`tours.ts` (id in `TourId`), write the texts in both catalogues, decide the trigger
(`tours.request(id)` where the surface is really used, or a `route` scope), and run
`npm test` in `js/`.
