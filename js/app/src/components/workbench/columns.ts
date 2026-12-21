import type { Component } from "vue";
import { FileText, FolderSearch, Network } from "@lucide/vue";
import { AgentMark } from "@/components/agentIcon";
import type { ColumnId } from "@/stores/workbench";

export interface ColumnMeta {
    id: ColumnId;
    icon: Component;
    /** i18n key for the column title / rail tooltip. */
    titleKey: string;
}

/** Icon + title shared by the rail, the column header and the collapsed strip. */
export const COLUMN_META: Record<ColumnId, ColumnMeta> = {
    sources: { id: "sources", icon: FolderSearch, titleKey: "columns.sources.title" },
    agent: { id: "agent", icon: AgentMark, titleKey: "columns.agent.title" },
    // The running research of a swarm (2026-09-26): where the workers head,
    // what they search, what they find, and the steering — beside the chat
    // whose question it answers.
    swarm: { id: "swarm", icon: Network, titleKey: "columns.swarm.title" },
    document: { id: "document", icon: FileText, titleKey: "columns.document.title" },
};
