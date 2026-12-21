<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import { wellFormed } from "./treeContext";

/**
 * The name of one row, while it is being typed.
 *
 * Renaming used to be `window.prompt`: a dialog in the middle of the screen
 * asking for a name, with the file it belongs to hidden behind it. This is the
 * same write with the row still in place — which is where a person is looking,
 * and which is what tells them whether they picked the row they meant.
 *
 * The whole name is editable and only the STEM is selected on open, exactly as
 * a file manager does it: a rename is nearly always of the stem, so typing
 * replaces it and keeps `.pdf` — and the day somebody does mean to change the
 * extension, one keypress to the right is all it costs. Hiding the extension
 * outside the field would make that day impossible.
 *
 * Escape gives up, Enter and leaving the field take the name; an impossible
 * name is refused while it is typed (the field goes red) and giving up is what
 * leaving with one does. There is no "OK" button because there is no dialog.
 */
const props = defineProps<{
    /** The name as it stands. Empty for a node that does not exist yet. */
    name: string;
    /** The names this one may not become — its siblings'. Its own is not
     *  among them: leaving a name alone is not a collision. */
    taken: string[];
    /** What stands in the field before anything is typed. */
    placeholder?: string;
}>();

const emit = defineEmits<{
    submit: [name: string];
    cancel: [];
}>();

const el = ref<HTMLInputElement | null>(null);
const draft = ref(props.name);

/** Whether this field has already said its piece. Three things end a rename —
 *  a key, losing the focus, a press somewhere else — and on a fast click two
 *  of them fire. Without this the same name is sent twice, which is two
 *  requests and, for a rename that renames, one 409 on the second. */
let finished = false;

/** Whether anybody has typed yet. A field that is red before the first
 *  keystroke tells somebody off for not having started — which is what an
 *  empty NEW row would do, since an empty name is not a name. */
const touched = ref(false);

const valid = computed(() => {
    const trimmed = draft.value.trim();
    if (!wellFormed(trimmed)) return false;
    if (trimmed === props.name) return true;
    return !props.taken.some((other) => other === trimmed);
});

/**
 * Take the keyboard, and take it AGAIN a frame later if something took it back.
 *
 * The something is the context menu. A rename started from it mounts this
 * field while reka-ui's menu is still closing, and its focus scope puts the
 * focus back where it found it — so the field appeared, never had the focus,
 * and could therefore never lose it: a box that ignored every click and could
 * only be dismissed with a key nobody knew to press. The menu no longer moves
 * the focus on close ({@link ProjectTreeNode}), and this is the second lock:
 * whoever else takes it, one frame later the field takes it back.
 */
function grab() {
    const input = el.value;
    if (!input || finished) return;
    input.focus();
    // Where the extension begins — a leading dot is not one ("`.gitignore`"
    // is all stem), which is what `lastIndexOf > 0` says.
    const dot = props.name.lastIndexOf(".");
    input.setSelectionRange(0, dot > 0 ? dot : props.name.length);
}

onMounted(async () => {
    await nextTick();
    grab();
    requestAnimationFrame(() => {
        if (el.value && document.activeElement !== el.value) grab();
        // Only now, or the very press that chose "rename" in the menu would
        // count as a press somewhere else and close the field it just opened.
        window.addEventListener("pointerdown", onOutside, true);
    });
});

onBeforeUnmount(() => window.removeEventListener("pointerdown", onOutside, true));

/** The one way out, whichever of the three ways in was taken. */
function finish(name?: string) {
    if (finished) return;
    finished = true;
    if (name === undefined) emit("cancel");
    else emit("submit", name);
}

function submit() {
    if (!valid.value) return;
    finish(draft.value.trim());
}

/** Leaving the field is a decision too — the same one Enter makes, unless
 *  what stands there cannot be a name, in which case it is Escape's. A field
 *  that refuses to be left is the other way to build this, and it traps a
 *  person who only wanted to click something else. */
function onBlur() {
    if (valid.value) submit();
    else finish();
}

/**
 * A press anywhere else ends it, whether or not this field had the focus.
 *
 * Blur alone would be enough if the field always had the keyboard — and it
 * always should. But "should" is what left a stuck box on screen once already,
 * and a person's way out of a text field they are done with is to click
 * something else, not to find the key that dismisses it.
 */
function onOutside(event: PointerEvent) {
    if (el.value && event.target instanceof Node && el.value.contains(event.target)) return;
    if (valid.value) submit();
    else finish();
}
</script>

<template>
    <!-- The keys stop here. The tree above listens for F2, Delete and the
         arrows, and every one of them is an ordinary key inside a text field. -->
    <input
        ref="el"
        v-model="draft"
        type="text"
        :aria-invalid="touched && !valid"
        :placeholder="placeholder"
        class="min-w-0 flex-1 rounded-sm border bg-background px-1 py-0 text-sm outline-none
               border-ring ring-ring/50 ring-[3px]
               aria-invalid:border-destructive aria-invalid:ring-destructive/30"
        @input="touched = true"
        @keydown.stop
        @keydown.enter.prevent="submit"
        @keydown.esc.prevent="finish()"
        @blur="onBlur"
        @click.stop
        @dblclick.stop
    >
</template>
