/**
 * A registry fixture for the tests (and only for them).
 *
 * The live registry (`registry.ts`) is derived from the current UI and therefore
 * has no `date`, `boolean` or `ref` field today. Those types are part of the AST
 * contract all the same, so the acceptance suite exercises them here — the day a
 * UI control for one appears, the parser already carries it.
 *
 * The field names follow docs/develop/query-language.md's examples (`status`, `assignee`, `amount`,
 * `created`, `tags`, `archived`) so the criteria of §12 read literally.
 */
import type { FilterField } from "./types";

export const TEST_REGISTRY: FilterField[] = [
    {
        key: "status",
        labelKey: "test.status",
        type: "enum",
        multi: true,
        operators: [":"],
        nullable: true,
        values: [
            { value: "open", label: "Offen" },
            { value: "pending", label: "Wartend" },
            { value: "closed", label: "Geschlossen" },
        ],
    },
    {
        key: "assigned_to",
        labelKey: "test.assignee",
        aliases: ["assignee"],
        type: "ref",
        multi: true,
        operators: [":"],
        nullable: true,
        lookup: { endpoint: "/api/people", minChars: 2 },
    },
    {
        key: "amount",
        labelKey: "test.amount",
        type: "number",
        multi: false,
        operators: [":", ":>", ":>=", ":<", ":<=", ".."],
        nullable: true,
    },
    {
        key: "created",
        labelKey: "test.created",
        type: "date",
        multi: false,
        operators: [":", ":>", ":>=", ":<", ":<=", ".."],
        nullable: false,
    },
    {
        key: "tags",
        labelKey: "test.tags",
        type: "enum",
        multi: true,
        operators: [":"],
        nullable: true,
        // No option list: `tags` is an open vocabulary, so no `unknown_enum_value`.
    },
    {
        key: "archived",
        labelKey: "test.archived",
        type: "boolean",
        multi: false,
        operators: [":"],
        negatable: false,
        nullable: false,
    },
    {
        key: "title",
        labelKey: "test.title",
        type: "text",
        multi: false,
        operators: [":"],
        nullable: true,
    },
];
