/**
 * What files dropped onto the project list become.
 *
 * A drop is two gestures that look alike: onto a project, the files go into
 * that project; onto the list itself, they become a project — and if there are
 * several, one project or one each. That last question has no default that is
 * right both times (twelve reports of one job are one project, twelve jobs are
 * twelve), so it is asked, and the answer is what this module turns into a
 * plan.
 *
 * The plan is here and not in the dialog because it is the part with an
 * opinion in it: which name a file gives a project, what an empty field falls
 * back to, what an unusable file does to the rest. A dialog is a shape; this
 * is a decision, and a decision is worth a test.
 *
 * Only projects this deployment stores itself are made this way. A project
 * bound to a holder is a reflection of a directory on somebody else's machine
 * — what would be created is a binding, and the files a person dropped are not
 * on that machine.
 */

/** How several dropped files become projects. */
export type DropMode = "each" | "one";

/** One project a drop is about to make: its name, and what goes into it. */
export interface PlannedProject {
    name: string;
    files: File[];
}

/** Whether a drag carries files from outside the browser — an upload, and a
 *  different gesture from dragging a row about inside the tree. Told apart
 *  before anything else is decided, and in one place: the answer is the same
 *  for the tree, its rows and the list beside them. */
export function carriesFiles(event: DragEvent): boolean {
    return Array.from(event.dataTransfer?.types ?? []).includes("Files");
}

/**
 * The project name a file gets when it becomes one on its own.
 *
 * Without the extension: it says how the bytes are encoded, the file keeps it,
 * and a project called "Bericht.pdf" says the same thing twice — the wrong one
 * of the two, because the next file dropped into it may be a photograph. A
 * name that is nothing BUT an extension (".gitignore") keeps it, since what is
 * left otherwise is nothing.
 */
export function projectNameFor(file: File): string {
    const name = file.name.trim();
    const cut = name.lastIndexOf(".");
    return cut > 0 ? name.slice(0, cut) : name;
}

/**
 * The projects a drop makes.
 *
 * `name` is the one the person typed and only matters in "one" mode; empty
 * falls back to the first file's, which is what the field is prefilled with
 * anyway — a blank field is not a reason to refuse a drop that says what it
 * wants.
 *
 * Two files of the same name make two projects of the same name and are left
 * alone: nothing here is addressed by a project's name, and numbering them
 * would invent a name nobody dropped.
 */
export function planDrop(files: File[], mode: DropMode, name = ""): PlannedProject[] {
    const usable = files.filter((file) => file.name.trim());
    if (!usable.length) return [];
    if (mode === "one") {
        return [{ name: name.trim() || projectNameFor(usable[0]), files: usable }];
    }
    return usable.map((file) => ({ name: projectNameFor(file), files: [file] }));
}
