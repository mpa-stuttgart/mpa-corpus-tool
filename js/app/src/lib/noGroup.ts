import type { AuthUser } from "@/stores/auth";

/**
 * Somebody in no group reads nowhere (2026-11-06).
 *
 * A person reads in the groups they are a member of — in person, or through
 * a directory group — and the global admin is no exception. Somebody new
 * from a directory sign-in is in none until a group's admin adds them, and
 * the empty research page that showed then said nothing about why. So a page
 * that reads in a group (`meta.corpus` on its route) is replaced by a notice
 * that says what is missing and who can change it. The administration pages
 * stay reachable: the global admin may be in no group and still add people
 * to groups, themselves included.
 */
export function inNoGroup(
    user: Pick<AuthUser, "group"> | undefined | null,
    meta: { readonly [key: string]: unknown } | undefined,
): boolean {
    return !!user && user.group == null && meta?.corpus === true;
}
