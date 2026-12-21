import { defineStore } from "pinia";
import { ref } from "vue";

/**
 * The shell's own dialogs — the ones that belong to no route and no column.
 *
 * There is one so far, and it is here because something other than the rail
 * now needs to open it: the settings tour has to put the dialog on screen
 * before it can explain it (`Tour.before`), and a `ref` inside Workbench.vue
 * can only be reached by whatever is inside Workbench.vue. Nothing is
 * persisted here; this is what is OPEN, not what is set.
 */
export const useUiStore = defineStore("ui", () => {
    const settingsOpen = ref(false);

    function openSettings() {
        settingsOpen.value = true;
    }

    return { settingsOpen, openSettings };
});
