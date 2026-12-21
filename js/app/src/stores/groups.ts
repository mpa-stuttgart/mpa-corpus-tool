import { defineStore } from "pinia";
import { ref } from "vue";
import { i18n } from "@/i18n";

/**
 * The access groups (2026-10-14): who belongs to which department's projects.
 *
 * A group holds projects; its members read them and chat about them, its
 * admins change them and decide who is in it. The global admin sees and
 * changes every group, creates and deletes them; a group's admin sees only
 * the groups they are in (`GET /api/groups` already filters) and manages
 * their members.
 *
 * The word for the thing is the catalogue's (`groups.*`) and nowhere else —
 * it may change; the code says `group`.
 */

export type GroupRole = "member" | "admin";

export interface GroupSummary {
    id: number;
    name: string;
    description: string | null;
    created_at: string;
    /** The asker's role in it — `null` for the global admin outside it. */
    role: GroupRole | null;
    can_manage: boolean;
    member_count: number;
    project_count: number;
}

/** Where an account comes from (2026-11-06): made here, or at a sign-in
 *  with a directory account. */
export type AccountSource = "local" | "directory";
/** What an account is: a person, or a directory group, which stands for
 *  everybody in it. */
export type AccountKind = "person" | "group";

export interface GroupMember {
    user_id: string;
    username: string;
    /** The name the directory gives, else the username. */
    display_name?: string;
    kind?: AccountKind;
    source?: AccountSource;
    role: GroupRole;
    added_at: string;
    is_global_admin: boolean;
    /** A directory group: the people who were in it at their last sign-in. */
    members?: { user_id: string; username: string; display_name?: string }[];
}

export interface GroupDetail extends GroupSummary {
    members: GroupMember[];
    projects: { id: number; name: string }[];
}

/** A group by name — what a share to a group is picked from. */
export interface GroupName {
    id: number;
    name: string;
}

/** An account by name — the list members and shares are picked from. */
export interface Person {
    id: string;
    username: string;
    display_name?: string;
    kind?: AccountKind;
    source?: AccountSource;
}

/** A language a group writes its prompts in. */
export type PromptLang = "de" | "en";

/** One prompt a group may rewrite (`agentgraph.research_prompts`): its
 *  placeholders, the catalogue's text and the group's own, per language. */
export interface GroupPrompt {
    key: string;
    /** Names it in the catalogue (`groups.prompts.items.<slug>`). */
    slug: string;
    fills: string[];
    default: Record<PromptLang, string>;
    own: Record<PromptLang, string | null>;
}

/** What a group tells its research agent. */
export interface GroupPrompts {
    languages: PromptLang[];
    holdings: Record<PromptLang, string>;
    prompts: GroupPrompt[];
}

/** What a group stores of it: the holdings and its own texts, whole. */
export interface GroupPromptsBody {
    /** Left out, the stored description stays (2026-12-14). */
    holdings?: Partial<Record<PromptLang, string>>;
    prompts: Record<string, Partial<Record<PromptLang, string | null>>>;
}

/** A step a changed description of holdings computes again (2026-11-30):
 *  its prompt carries `{holdings}` (`mpa_corpus.holdings`). */
export interface RekeyedStep {
    pipeline: number;
    pipeline_name?: string;
    node_id: string;
    kind: string;
    label?: string | null;
}

/** What a ring member does (`backend.data.search.rings`): `both` triggers
 *  the ring and is added, `input` only triggers, `target` is only added. */
export type RingRole = "both" | "input" | "target";
export type RingKind = "synonym" | "material";

export interface SearchRing {
    kind: RingKind;
    members: { term: string; role: RingRole }[];
}

/** A ring that holds two values of one vocabulary group: it spells none of
 *  them (`rings.clashes`). Saved all the same; the editor says so. */
export interface RingWarning {
    terms: string[];
    group: string;
    values: string[];
}

/** The rings a scope's search expands with: its own, or inherited. */
export interface SearchRings {
    own: boolean;
    rings: SearchRing[];
    /** Answered by the server, never sent. */
    warnings?: RingWarning[];
}

/** The locale the server words its refusals in. */
function lang(): string {
    return String(i18n.global.locale.value ?? "de");
}

function withLang(path: string): string {
    return `${path}${path.includes("?") ? "&" : "?"}lang=${encodeURIComponent(lang())}`;
}

async function readDetail(res: Response): Promise<string> {
    try {
        const data = await res.json();
        return typeof data?.detail === "string" ? data.detail : String(res.status);
    } catch {
        return String(res.status);
    }
}

export const useGroupsStore = defineStore("groups", () => {
    const groups = ref<GroupSummary[]>([]);
    /** Whether the asker may create (and rename, and delete) groups — the
     *  global admin. */
    const canCreate = ref(false);
    const loading = ref(false);
    const error = ref<string>();
    const people = ref<Person[]>([]);
    /** Every group by name, the asker's or not — a group admin shares a
     *  project with another department without being in it. */
    const names = ref<GroupName[]>([]);

    async function call(path: string, method = "GET", body?: unknown): Promise<Response | null> {
        error.value = undefined;
        try {
            const res = await fetch(withLang(path), {
                method,
                credentials: "include",
                headers: body === undefined ? undefined : { "Content-Type": "application/json" },
                body: body === undefined ? undefined : JSON.stringify(body),
            });
            if (!res.ok) {
                error.value = await readDetail(res);
                return null;
            }
            return res;
        } catch (e) {
            error.value = e instanceof Error ? e.message : String(e);
            return null;
        }
    }

    async function load(): Promise<void> {
        loading.value = true;
        try {
            const res = await call("/api/groups");
            if (!res) return;
            const data = await res.json();
            groups.value = data.groups ?? [];
            canCreate.value = data.can_create === true;
        } finally {
            loading.value = false;
        }
    }

    /** One group with its members and projects — for who manages it. */
    async function detail(id: number): Promise<GroupDetail | null> {
        const res = await call(`/api/groups/${id}`);
        return res ? ((await res.json()) as GroupDetail) : null;
    }

    async function create(name: string, description?: string): Promise<GroupSummary | null> {
        const res = await call("/api/groups", "POST",
                               { name, description: description?.trim() || null });
        if (!res) return null;
        const made = (await res.json()) as GroupSummary;
        await load();
        return made;
    }

    async function update(id: number,
                          fields: { name?: string; description?: string | null }): Promise<boolean> {
        const ok = (await call(`/api/groups/${id}`, "PATCH", fields)) !== null;
        if (ok) await load();
        return ok;
    }

    /**
     * Delete a group. Its projects move to the group the person picked
     * (`moveTo`) — never nowhere; there is no default group to catch them
     * (2026-11-13). An empty group needs no target. The caller has asked the
     * person first, naming how many projects move.
     */
    async function remove(id: number, moveTo: number | null = null): Promise<number | null> {
        const query = moveTo === null ? "" : `?move_to=${moveTo}`;
        const res = await call(`/api/groups/${id}${query}`, "DELETE");
        if (!res) return null;
        const data = await res.json();
        await load();
        return Number(data.moved_projects ?? 0);
    }

    /** Add an existing account, or change its role. */
    async function setMember(groupId: number, userId: string, role: GroupRole): Promise<boolean> {
        const ok = (await call(`/api/groups/${groupId}/members/${encodeURIComponent(userId)}`,
                               "PUT", { role })) !== null;
        if (ok) await load();
        return ok;
    }

    async function removeMember(groupId: number, userId: string): Promise<boolean> {
        const ok = (await call(`/api/groups/${groupId}/members/${encodeURIComponent(userId)}`,
                               "DELETE")) !== null;
        if (ok) await load();
        return ok;
    }

    /** What the group tells its research agent — for who manages it. */
    async function prompts(id: number): Promise<GroupPrompts | null> {
        const res = await call(`/api/groups/${id}/prompts`);
        return res ? ((await res.json()) as GroupPrompts) : null;
    }

    /** Store it, whole; the answer is the page as the server now has it. */
    async function savePrompts(id: number, body: GroupPromptsBody): Promise<GroupPrompts | null> {
        const res = await call(`/api/groups/${id}/prompts`, "PUT", body);
        return res ? ((await res.json()) as GroupPrompts) : null;
    }

    /** The description of holdings of the installation (the global
     *  admin's; a group's comes with its prompts page). */
    async function holdings(): Promise<Partial<Record<PromptLang, string>> | null> {
        const res = await call("/api/holdings");
        return res ? (((await res.json()) as { holdings: Partial<Record<PromptLang, string>> }).holdings) : null;
    }

    /** Which steps a description would compute again — writes nothing. */
    async function previewHoldings(id: number | null, text: Partial<Record<PromptLang, string>>): Promise<RekeyedStep[] | null> {
        const res = await call(id === null ? "/api/holdings/preview" : `/api/groups/${id}/holdings/preview`, "POST", { holdings: text });
        return res ? (((await res.json()) as { steps: RekeyedStep[] }).steps) : null;
    }

    /** Store a description; the pipelines whose prompts carry it are re-keyed. */
    async function saveHoldings(
        id: number | null,
        text: Partial<Record<PromptLang, string>>,
    ): Promise<{ holdings: Partial<Record<PromptLang, string>>; rekeyed: RekeyedStep[] } | null> {
        const res = await call(id === null ? "/api/holdings" : `/api/groups/${id}/holdings`, "PUT", { holdings: text });
        return res ? await res.json() : null;
    }

    /** The search rings of a group, or of the installation (`null`, the
     *  global admin's) — 2026-11-30. */
    async function searchRings(id: number | null): Promise<SearchRings | null> {
        const res = await call(id === null ? "/api/search-rings" : `/api/groups/${id}/search-rings`);
        return res ? ((await res.json()) as SearchRings) : null;
    }

    /** Store them, whole; `own: false` gives them up. */
    async function saveSearchRings(id: number | null, body: SearchRings): Promise<SearchRings | null> {
        const res = await call(id === null ? "/api/search-rings" : `/api/groups/${id}/search-rings`, "PUT", body);
        return res ? ((await res.json()) as SearchRings) : null;
    }

    /** Whether a group's members may use the direct comparison
     *  (2026-12-14); its admins always may. */
    async function comparison(id: number): Promise<boolean | null> {
        const res = await call(`/api/groups/${id}/comparison`);
        return res ? !!((await res.json()) as { members: boolean }).members : null;
    }

    async function saveComparison(id: number, members: boolean): Promise<boolean | null> {
        const res = await call(`/api/groups/${id}/comparison`, "PUT", { members });
        return res ? !!((await res.json()) as { members: boolean }).members : null;
    }

    /** Every account by name. Only for who manages at least one group; for
     *  anybody else the server refuses and the list stays empty. */
    async function loadPeople(): Promise<Person[]> {
        const res = await call("/api/people");
        people.value = res ? ((await res.json()).people ?? []) : [];
        return people.value;
    }

    /** Every group by name and id, nothing else (`GET /api/groups/names`). */
    async function loadNames(): Promise<GroupName[]> {
        const res = await call("/api/groups/names");
        names.value = res ? ((await res.json()).groups ?? []) : [];
        return names.value;
    }

    return {
        groups, canCreate, loading, error, people, names,
        load, detail, create, update, remove, setMember, removeMember, loadPeople,
        loadNames, prompts, savePrompts, searchRings, saveSearchRings,
        comparison, saveComparison,
        holdings, previewHoldings, saveHoldings,
    };
});
