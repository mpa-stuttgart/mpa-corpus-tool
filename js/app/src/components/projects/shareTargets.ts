import type { ProjectShare } from "@/stores/projects";

/**
 * Who a project can be shared with, as the picker of the share dialog lists
 * them — kept apart from the dialog because what is offered is the decision
 * worth a test, and the dialog only draws it.
 *
 * One picker for both kinds of target, with a value that says which: a share
 * goes to one account OR to one group (the API takes exactly one of the two),
 * and two pickers side by side would invite filling in both.
 */

export type ShareTargetValue = `user:${string}` | `group:${number}`;

export interface ShareTarget {
    value: ShareTargetValue;
    kind: "user" | "group";
    label: string;
}

/** The request body a picked value stands for. */
export function targetBody(value: string): { user_id: string } | { group_id: number } | null {
    if (value.startsWith("user:")) {
        const id = value.slice("user:".length);
        return id ? { user_id: id } : null;
    }
    if (value.startsWith("group:")) {
        const id = Number(value.slice("group:".length));
        return Number.isInteger(id) && id > 0 ? { group_id: id } : null;
    }
    return null;
}

/** The value of an existing share's target — what its row re-sends to change
 *  the role (a second share to the same target changes it). */
export function shareValue(share: ProjectShare): ShareTargetValue | null {
    if (share.user) return `user:${share.user.id}`;
    if (share.group) return `group:${share.group.id}`;
    return null;
}

/**
 * What the picker offers: every account and every group (by name, the
 * asker's or not — `GET /api/groups/names`),
 * less what the project is already shared with and less the group that holds
 * it — its members read it already, and a share to them says nothing. Groups
 * first, because sharing with a department is the common case; each kind by
 * name.
 */
export function shareTargets(opts: {
    people: { id: string; username: string }[];
    groups: { id: number; name: string }[];
    shares: ProjectShare[];
    ownGroupId: number | null | undefined;
    /** The asker, who has the project already. */
    selfId?: string | null;
}): ShareTarget[] {
    const taken = new Set(opts.shares.map(shareValue).filter(Boolean));
    const byName = (a: ShareTarget, b: ShareTarget) => a.label.localeCompare(b.label);
    const groups = opts.groups
        .filter((g) => g.id !== opts.ownGroupId)
        .map((g): ShareTarget => ({ value: `group:${g.id}`, kind: "group", label: g.name }))
        .filter((t) => !taken.has(t.value))
        .sort(byName);
    const people = opts.people
        .filter((p) => p.id !== opts.selfId)
        .map((p): ShareTarget => ({ value: `user:${p.id}`, kind: "user", label: p.username }))
        .filter((t) => !taken.has(t.value))
        .sort(byName);
    return [...groups, ...people];
}
