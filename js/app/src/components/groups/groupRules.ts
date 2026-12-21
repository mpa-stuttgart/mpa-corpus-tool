import type { GroupMember, GroupSummary, Person } from "@/stores/groups";

/**
 * The decisions of the groups page, kept beside it so they can be tested
 * without drawing it. The page only draws what these answer.
 */

/** Who can still be added to a group: every account not already in it, by
 *  name. */
export function addablePeople(people: Person[], members: GroupMember[]): Person[] {
    const inside = new Set(members.map((m) => m.user_id));
    return people
        .filter((p) => !inside.has(p.id))
        .sort((a, b) => a.username.localeCompare(b.username));
}

/** The groups a deleted group's projects may move to: every other one, by
 *  name. There is no default group to catch them (2026-11-13); the person
 *  picks. */
export function moveTargets(groups: GroupSummary[], group: Pick<GroupSummary, "id">): GroupSummary[] {
    return groups
        .filter((g) => g.id !== group.id)
        .sort((a, b) => a.name.localeCompare(b.name));
}

/** Whether a group may be deleted from this page: by who may create groups,
 *  and — while it holds projects — only when there is another group for them
 *  to go to. */
export function deletable(group: Pick<GroupSummary, "id" | "project_count">,
                          groups: GroupSummary[], canCreate: boolean): boolean {
    return canCreate && (!group.project_count || moveTargets(groups, group).length > 0);
}

/**
 * The confirmation a delete asks, as a catalogue key and its values: an empty
 * group is simply deleted; one that holds projects says how many move, and
 * the dialog asks where to, because that is the part a person would not
 * otherwise decide.
 */
export function deleteQuestion(group: GroupSummary): {
    key: "groups.deleteConfirm" | "groups.deleteConfirmMove";
    values: Record<string, string | number>;
    plural?: number;
} {
    if (!group.project_count) {
        return { key: "groups.deleteConfirm", values: { name: group.name } };
    }
    return {
        key: "groups.deleteConfirmMove",
        values: { name: group.name, n: group.project_count },
        plural: group.project_count,
    };
}
