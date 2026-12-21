import type { InjectionKey } from "vue";
import type { ColumnId } from "@/stores/workbench";

/**
 * The column a source opened from inside a surface stays beside
 * (2026-10-15): the swarm column draws the chat's own tool rows and answers
 * for its workers, and a find opened there keeps the column on the screen
 * where only two fit — the chat yields (`workbench.keepBeside`). Provided by
 * the surface; the chat itself provides nothing, and nothing is kept.
 */
export const OPENS_BESIDE: InjectionKey<ColumnId> = Symbol("opens-beside");
