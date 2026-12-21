import { MessageSquareText } from "@lucide/vue";

/**
 * The research chat's sign, in one import.
 *
 * It used to be the brand mark (then a check-V), which read as a check in
 * the rail. Then Lucide's robot head, then text-under-a-lens, then a radar,
 * then a sobered robot head again (course-corrected in review, 2026-09-01/02).
 * On 2026-09-26 the robot went for good: a face on the column reads as a
 * mascot and looks unprofessional in an engineers' tool, however plainly it is
 * drawn. What the column is, is a conversation over the reports — so its sign
 * is a speech bubble with text in it, a catalog icon like every other.
 *
 * It appears only where a control has nothing but an icon to say what it opens
 * (the rail button, the column header, the hand-off out of the search).
 * Places that merely decorated a sentence with it — the empty
 * chat, the progress line — carry no mark at all.
 */
export const AgentMark = MessageSquareText;
