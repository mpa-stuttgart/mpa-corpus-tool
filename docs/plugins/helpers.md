# Helpers

Some work a plugin needs is best done by a program nobody would let near a
confidential corpus unguarded: a converter with a large parser written in C++,
a renderer that opens whatever a file tells it to open. A **helper** is that
program behind a door of its own — a separate service, in its own container,
which the deployment gives **no network at all**.

```text
   core  <----->  plugin  ------>  helper
                  (MPA_HOST)       (MPA_HELPER_CONVERT)
                                   no egress, no DNS,
                                   reachable only from its plugin
```

What a crafted file can do to the program, it does inside a box that holds the
one file it was given, and from which nothing can be sent anywhere — not even
a name lookup, which a compromised converter could otherwise use to spell out
what it found.

The SDK support lives in `mpa_plugin_sdk.helpers`. The first helper in the
tool is `convert` of the office plugin (`python/office-convert`), which runs
LibreOffice.

## The contract: bytes in, bytes out

| Call | Answer |
| --- | --- |
| `POST /{op}` with the input as the body | `200` with the output and its media type |
| | `422` — the input is not one this helper does (the **item's** fault) |
| | anything else — the helper is in trouble (the **slice's** problem) |
| `GET /healthz` | `200` when up (`503` when its own readiness check fails) |

There is no secret. The network policy is the door, and a helper holds no
credential worth stealing.

## Writing a helper: `helper_app` and `isolated`

```python
from mpa_plugin_sdk.helpers import Refused, helper_app, isolated, which, workdir

def convert(data: bytes) -> tuple[bytes, str]:
    if not looks_like_word97(data):
        raise Refused("not a Word 97-2003 document")
    with workdir() as tmp:
        root = Path(tmp)
        (root / "in.doc").write_bytes(data)
        ran = isolated([which("soffice"), "--headless", "--convert-to", "docx",
                        "--outdir", str(root), str(root / "in.doc")],
                       cwd=root, timeout=120,
                       memory_bytes=16 * 1024**3,
                       max_file_bytes=512 * 1024**2)
        if ran.timed_out:
            raise Refused("the conversion took too long")
        return (root / "in.docx").read_bytes(), DOCX_MEDIA_TYPE

app = helper_app("convert", {"doc-to-docx": convert},
                 ready_check=lambda: which("soffice") is not None)
```

`helper_app(name, ops, ready_check=None)` builds the ASGI service:

- Each operation takes the input bytes and returns `(output, media_type)`, or
  raises `Refused` (answered as `422`).
- Operations run in worker threads, at most `MPA_HELPER_PARALLEL` (default 2)
  at a time; the rest wait rather than share the memory limit.
- Inputs over `MPA_HELPER_MAX_BYTES` (default 256 MiB) are refused with `413`.
- `ready_check` turns `/healthz` into `503` when the program is missing.

`isolated(argv, *, cwd, timeout, memory_bytes=None, env=None,
max_file_bytes=None)` runs the program the way a helper should — alone,
briefly, small:

- an **empty environment** (only `PATH`, `HOME`/`TMPDIR` set to the working
  directory, `LANG`), plus what you pass in `env` — no credential leaks in by
  inheritance;
- a **session of its own**, so the whole process tree can be killed;
- kernel limits on **address space** (`memory_bytes`) and on the size of each
  written file (`max_file_bytes`);
- a **timeout**, after which everything it started is killed.

It returns `Ran(returncode, stdout, stderr, timed_out)`. `workdir()` gives a
fresh temporary directory for one input, removed with everything in it;
`which(program, env_var="")` finds a binary by an explicit setting first, then
on `PATH`.

**What a call cost.** `isolated` reaps the program with `os.wait4` and counts
its CPU (user and system, with the children it waited for; a program killed
for its time counts too). `helper_app` adds the operation's own thread and
answers the sum in the header `X-Mpa-Cpu-Ms`, on a `422` as well; `call`
charges it to the item the plugin is working on, so the item's `cpu_ms`
includes the conversion (see [What an item cost](./contract#what-an-item-cost)).

## Calling a helper from a plugin: `call` and `ready`

```python
from mpa_plugin_sdk.helpers import HelperRefused, call

def divide(step, item):
    try:
        docx = call("convert", "doc-to-docx", step.fetch(item))
    except HelperRefused as exc:
        return Result(outcome="error", error=f"cannot convert: {exc}")
    return Result(items=sections_of(docx))
```

A plugin finds a helper **by name**, in `MPA_HELPER_<NAME>` (`MPA_HELPER_CONVERT`
for `convert`). The deployment sets it next to the plugin; a plugin never
builds the address itself. `call(name, op, data, timeout=300, media_type=…)`
posts the bytes and returns the output.

| Exception | Meaning | What the core (called host in the SDK) does |
| --- | --- | --- |
| `HelperRefused` (`422`) | This input cannot be done — damaged, encrypted, not this format | The **item** fails with the reason |
| `HelperUnavailable` | No address configured, not reachable, or any other failure | A subclass of `HostUnreachable`: the **slice** goes back, the step is held and retried later, no item is charged |

Let `HelperUnavailable` propagate out of the handler; that is what keeps a
helper restart from marking good documents as failed.

For the readiness report, `ready(name)` returns `(ok, why)`:

```python
from mpa_plugin_sdk import helpers

@plugin.readiness
def ready():
    ok, why = helpers.ready("convert")
    return [Capability(id="doc", ok=ok, detail=why)]
```

Pair it with `node(requires="doc")` and the scheduler holds the step while the
helper is away instead of sending it work.

## What a helper makes is made once

A conversion is expensive and several steps need its result (dividing the
document, cutting its figures, drawing one of them, a viewer). Wrap the call
in `step.derived` and record it as a rendition from the step that declares
it:

```python
@plugin.node(kind="sections", input_type="mpa/file", output_type="section",
             renditions=("docx",), text=True, …)
def sections(step, item):
    got = step.derived(item, "docx",
                       lambda raw: call("convert", "doc-to-docx", raw),
                       media_type=DOCX_MEDIA_TYPE)
    return Result(items=sections_of(got.data), rendition=got.rendition)
```

The helper then runs once per file and generation: later steps and the viewer
read the recorded rendition. See [Core services](./host-services#renditions).

## Deploying a helper

In the Helm chart, a helper is declared under its plugin:

```yaml
plugins:
  office:
    helpers:
      convert:
        enabled: true
        image: { repository: mpa-office-convert, tag: "" }
        port: 8094
```

The chart starts it as its own Deployment and Service, sets
`MPA_HELPER_CONVERT` on the plugin, allows ingress only from the plugin's
pods, gives it `egress: []` and leaves it out of the DNS allowance. Images run
without root, with a read-only root filesystem and no capabilities. A test
renders the chart and checks these properties.

On a development machine, run the helper as an ordinary process and set the
variable by hand:

```bash
uv run uvicorn mpa_office_convert:app --port 8094
MPA_HELPER_CONVERT=http://127.0.0.1:8094   # in the plugin's environment
```

## Worked example: `office-convert`

`python/office-convert` (`mpa_office_convert`) converts the three binary
Office formats into their OOXML packages:

| Operation | In | Out |
| --- | --- | --- |
| `doc-to-docx` | Word 97–2003 | `.docx` |
| `ppt-to-pptx` | PowerPoint 97–2003 | `.pptx` |
| `xls-to-xlsx` | Excel 97–2003 | `.xlsx` |

Design choices worth copying:

- **One operation per format, and only that format gets in.** Each operation
  checks the input's signature first and refuses anything else.
- **The import filter is stated, not guessed.** LibreOffice is told which
  format it reads (Word 97, then Word 6/95; PowerPoint 97; Excel 97, 95,
  5.0/95) rather than sniffing the bytes.
- **A fresh profile per file** in which no macros run and no links are
  updated.
- **The output is checked**: a result that is not a package with the expected
  main part is a refusal, not a success.
- **Limits from the environment**: `MPA_CONVERT_TIMEOUT_S` (default 120),
  `MPA_CONVERT_MEMORY_MB` (address space, default 16384),
  `MPA_CONVERT_OUTPUT_MB` (default 512), `MPA_CONVERT_SOFFICE` (binary path).

The office plugin calls it from its dividing steps through `step.derived`,
records `docx`/`pptx`/`xlsx` renditions, and offers the same conversion to
its viewer via `plugin.rendition(…)`. Without a configured helper, an old
`.doc` becomes an error item saying the converter is missing, and every other
format is unaffected.
