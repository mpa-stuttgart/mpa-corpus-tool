/**
 * Run SQL against a REAL Postgres, without a server.
 *
 * The Postgres half of the schema has no coverage at all: `psycopg` is an
 * optional extra that is not installed here, there is no CI, and no test opens
 * a connection. Every change to `PG_SCHEMA` therefore
 * shipped read-but-never-executed — on a dialect where the SQLite
 * habits of the file next door (AUTOINCREMENT, `INSERT OR REPLACE`, a bare
 * `BLOB`) are syntax errors rather than differences of taste.
 *
 * PGlite is Postgres itself compiled to WASM: same parser, same planner, same
 * error messages. It needs no server, no port and no privileges — which is
 * the whole reason it fits an environment that deliberately has none of the
 * three.
 *
 * A workspace of its own, and deliberately not a devDependency of the js root:
 * all three Dockerfiles run `npm ci --include-workspace-root`, so anything at
 * the root is downloaded into every image build. Nothing the deploy does
 * installs this one; a plain `npm install` in `js/` does.
 *
 * Input on stdin, one JSON object: {"statements": [{"id": …, "sql": …}, …]},
 * executed in order against a fresh in-memory database. Output on stdout, one
 * JSON object: {"ok": true} or {"ok": false, "id": …, "error": …} — the FIRST
 * failure, because a schema that failed at statement three tells you nothing
 * useful about statement four.
 *
 * What it does NOT cover: the full-text index (`store.pg_fulltext`) needs the
 * `pg_textsearch` extension, which is Tiger Data's and not part of Postgres.
 * Its absence here is a property of the checker and not a verdict on the
 * index.
 */
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

// Resolved from this package's own manifest rather than from the cwd: the
// caller is a Python test invoking `node js/pgcheck/pgcheck.mjs` from the repo
// stem, and npm hoists the install to the workspace's node_modules.
const require = createRequire(new URL("./package.json", import.meta.url));
const { PGlite } = await import(
    pathToFileURL(require.resolve("@electric-sql/pglite")).href);

const input = await new Promise((resolve, reject) => {
    let buf = "";
    process.stdin.setEncoding("utf8");
    process.stdin.on("data", (chunk) => { buf += chunk; });
    process.stdin.on("end", () => resolve(buf));
    process.stdin.on("error", reject);
});

const job = JSON.parse(input);
const db = await PGlite.create();

for (const statement of job.statements ?? []) {
    try {
        await db.exec(statement.sql);
    } catch (err) {
        process.stdout.write(JSON.stringify({
            ok: false,
            id: statement.id ?? null,
            error: String(err?.message ?? err),
        }));
        process.exit(0);
    }
}

process.stdout.write(JSON.stringify({ ok: true }));
