/**
 * End-to-end check of the query language against a RUNNING backend: the real
 * client parser produces the AST, the backend compiles it, and the numbers have
 * to line up with what the query says.
 *
 *   MPA_API=http://127.0.0.1:8040 npx vite-node scripts/smoke-query.ts
 *
 * Not part of `npm run test` — it needs the index and a server; the unit suites
 * pin the contract, this one proves the wiring.
 */
import { parse } from "../src/lib/query/parser";
import { FILTER_REGISTRY, withFilterValues } from "../src/lib/query/registry";
import { searchParams } from "../src/lib/query/bridge";

const API = process.env.MPA_API ?? "http://127.0.0.1:8040";

async function registry() {
    const data = await (await fetch(`${API}/api/filters`)).json();
    const map = (list: Array<{ value: string; label: string | null }>) =>
        list.map((o) => ({ value: o.value, label: o.label || o.value }));
    return withFilterValues(FILTER_REGISTRY, {
        doc_type: map(data.doc_types),
        process: map(data.process),
        material_group: map(data.material_groups),
        standard: map(data.standards),
    });
}

async function run(query: string, reg: ReturnType<typeof withFilterValues>) {
    const ast = parse(query, reg);
    const errors = ast.diagnostics.filter((d) => d.severity === "error");
    const params = new URLSearchParams({ ...searchParams("advanced", query, ast), limit: "50" });
    const res = await fetch(`${API}/api/search?${params}`);
    const body = await res.json();
    return {
        query,
        status: res.status,
        errors: errors.map((d) => d.code),
        docs: body.doc_total ?? new Set(body.hits?.map((h: any) => h.filename)).size,
        hits: body.hits?.length ?? 0,
        docLevel: body.doc_level,
        hints: body.hints ?? [],
        detail: body.detail,
        files: (body.hits ?? []).slice(0, 3).map((h: any) => h.filename),
    };
}

const QUERIES = [
    "zugversuch",
    "inhalt:zugversuch",
    "titel:zugversuch",
    "titel:/MPA[- ]?\\d+/",
    "/1\\.4\\d{3}/",
    "/1\\.4\\d{3}/ typ:Bericht",
    "-/1\\.4\\d{3}/",
    "/rechnung(/",
    "titel:schweiß*",
];

const reg = await registry();
for (const query of QUERIES) {
    console.log(JSON.stringify(await run(query, reg)));
}
