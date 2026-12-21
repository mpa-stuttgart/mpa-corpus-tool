import { ref, shallowRef } from "vue";
import type { GroupRef } from "@/components/sources/holdingsByGroup";

/**
 * Which group holds each project the asker sees — for the holdings listing,
 * whose rows are projects and say nothing about their group.
 *
 * Read once from the project listing and kept, module-wide like the trees in
 * `useProjectTree`: the rail remounts when the workbench rearranges its
 * columns, and the map does not change while somebody reads. A sign-in as
 * somebody else reloads the page (AccountDialog), and a move into another
 * group forgets it (`lib/groupSwitch`), so it never outlives its asker.
 */
const groupOf = shallowRef<ReadonlyMap<number, GroupRef | null>>(new Map());
const loaded = ref(false);
let pending: Promise<void> | null = null;

/** Enough for every project of an installation; the listing is paged. */
const ALL = 5000;

async function load(): Promise<void> {
    if (loaded.value) return;
    pending ??= (async () => {
        try {
            const res = await fetch(`/api/projects?limit=${ALL}`, { credentials: "include" });
            if (!res.ok) return;
            const data = await res.json();
            const map = new Map<number, GroupRef | null>();
            for (const p of data.projects ?? []) {
                map.set(Number(p.id), p.group ? { id: Number(p.group.id), name: String(p.group.name) } : null);
            }
            groupOf.value = map;
            loaded.value = true;
        } catch {
            // Without the map the listing is simply not divided.
        } finally {
            pending = null;
        }
    })();
    return pending;
}

/** Forget the map: the asker reads in another group now. */
function forget(): void {
    groupOf.value = new Map();
    loaded.value = false;
}

export function useProjectGroups() {
    return { groupOf, loaded, load, forget };
}
