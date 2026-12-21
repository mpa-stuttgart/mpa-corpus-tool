/**
 * The fields of an MPA corpus, as `GET /api/filters` publishes them — the
 * fixture every query-language test runs against.
 *
 * It exists because the six filter fields stopped being part of the application
 * on 2026-08-29. A field is declared by the step that states it
 * (`mpa_corpus.fields`, seeded in `graph._SEED_FIELDS`), so `FILTER_REGISTRY`
 * holds nothing but the two text scopes and a test that wants to write
 * `typ:Bericht` has to say which corpus it is writing about. Which is the
 * point: these assertions are about a deployment that indexes test reports, and
 * that used to be indistinguishable from an assertion about the code.
 *
 * Kept in step with the seed by
 * `python/app/tests/test_the_filter_surface_is_declared.py`, which holds the
 * two against each other — the same guard `nodes.LIST_COLUMNS` and the SDK's
 * `FIELD_TYPES` have, and for the same reason: two lists that must agree, in
 * two languages.
 */
import type { DeclaredField } from "./registry";
import { registryFor } from "./bridge";

const NUMBER_OPS = [":", ":>", ":>=", ":<", ":<=", ".."];

export const MPA_FIELDS: DeclaredField[] = [
    {
        key: "doc_type",
        id: "doc_type",
        type: "enum",
        multi: true,
        facet: true,
        operators: [":"],
        nullable: true,
        name: { de: "Typ", "en-US": "Type" },
        aliases: ["doctype", "dokumenttyp"],
        values: [
            { value: "Bericht", label: null, docs: 120 },
            { value: "Abschlussbericht", label: null, docs: 40 },
            { value: "Studienarbeit", label: null, docs: 12 },
        ],
    },
    {
        key: "customer",
        id: "customer",
        type: "text",
        multi: false,
        facet: true,
        operators: [":"],
        nullable: true,
        name: { de: "Kunde", "en-US": "Customer" },
        aliases: ["auftraggeber"],
    },
    {
        key: "material_group",
        id: "material_group",
        type: "enum",
        multi: true,
        facet: true,
        operators: [":"],
        nullable: true,
        name: { de: "Werkstoffgruppe", "en-US": "Material group" },
        aliases: ["wsgruppe", "materialgroup"],
        values: [{ value: "Stahl", label: "Stahl", docs: 90 }],
    },
    {
        key: "process",
        id: "process",
        type: "enum",
        multi: true,
        facet: true,
        operators: [":"],
        nullable: true,
        name: { de: "Verfahren", "en-US": "Process" },
        aliases: ["prozess"],
        values: [
            { value: "WPS", label: "Widerstandspreßschweißen", docs: 30 },
            { value: "FSW", label: "Friction Stir Welding", docs: 8 },
        ],
    },
    {
        key: "standard",
        id: "standard",
        type: "enum",
        multi: true,
        facet: true,
        operators: [":"],
        nullable: true,
        name: { de: "Norm", "en-US": "Standard" },
        aliases: ["normen", "standards"],
        values: [{ value: "DIN EN ISO 5817", label: null, docs: 14 }],
    },
    {
        key: "test_date",
        id: "test_date",
        type: "text",
        multi: false,
        facet: false,
        operators: [":"],
        nullable: true,
        name: { de: "Prüfdatum", "en-US": "Test date" },
    },
    {
        key: "test_object",
        id: "test_object",
        type: "text",
        multi: false,
        facet: false,
        operators: [":"],
        nullable: true,
        name: { de: "Prüfgegenstand", "en-US": "Test object" },
    },
    {
        key: "summary",
        id: "summary",
        type: "text",
        multi: false,
        facet: false,
        operators: [":"],
        nullable: true,
        name: { de: "Zusammenfassung", "en-US": "Summary" },
    },
    {
        key: "topic",
        id: "topic",
        type: "enum",
        multi: true,
        facet: false,
        operators: [":"],
        nullable: true,
        name: { de: "Thema", "en-US": "Topic" },
        aliases: ["themen"],
    },
    {
        key: "material",
        id: "material",
        type: "enum",
        multi: true,
        facet: false,
        operators: [":"],
        nullable: true,
        name: { de: "Werkstoff", "en-US": "Material" },
        aliases: ["werkstoff", "werkstoffe"],
    },
    {
        key: "year",
        id: "year",
        type: "number",
        multi: false,
        facet: true,
        operators: NUMBER_OPS,
        nullable: true,
        name: { de: "Jahr", "en-US": "Year" },
        aliases: ["jahre"],
        min: 1976,
        max: 2026,
    },
];

/** The registry a session against that corpus works with. */
export const MPA_REGISTRY = registryFor(MPA_FIELDS);

/** The same corpus with no value lists loaded yet — what a session looks like
 *  before `/api/filters` has answered. */
export const MPA_REGISTRY_BARE = registryFor(
    MPA_FIELDS.map((f) => ({ ...f, values: undefined })),
);
