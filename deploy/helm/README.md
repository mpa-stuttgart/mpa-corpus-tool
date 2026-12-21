# MPA-Corpus with Helm

There is **one** description of the delivery: the chart
`deploy/helm/mpa-corpus`. It does not ship the model services (vLLM); they
belong to the control plane of the model services (the GPU orchestrator),
which the tool reaches via its LLM proxy.

```
gateway (nginx: UI + /api; second port only for directory agents)
  -> backend (/api; analysis worker and scheduler in-process)
       -> postgres (pg_textsearch) -> rustfs (S3, the original files)
       -> pdf / image / office / plaintext   (one service each)
            office -> convert       (helper: LibreOffice, without any network)
       -> the LLM proxy             (gpu-orchestrator; every model call)
```

## Installing

```bash
helm upgrade --install mpa oci://ghcr.io/<owner>/<repo>/charts/mpa-corpus --version 1.2.3 \
  --namespace mpa-corpus --create-namespace \
  -f my-cluster.values.yaml
```

A release (a tag `v1.2.3` on `main`, `.github/workflows/release.yml`) publishes
the images and this chart together; the published chart carries the registry
and every image's digest, so it deploys exactly the builds released with it.
From a checkout, `deploy/helm/mpa-corpus` with
`--set image.registry=ghcr.io/<owner>/<repo> --set image.tag=v1.2.3` deploys
the same images by tag. `my-cluster.values.yaml` stands for the values file of
your own cluster (pull secret, nodes, storage class, NodePorts, neighbours);
`values.yaml` in the chart explains every key.

Once beforehand in the namespace: the control token of the GPU orchestrator
(`kubectl -n mpa-corpus create secret generic mpa-gpu-control
--from-literal=token=…`). Without the token a sleeping model service cannot be
woken; ready services work anyway.

Secrets: without `secrets.existingSecret` the chart creates
`<release>-mpa-corpus-secrets` and generates at random on the first install
whatever is missing (Postgres, S3, import token, pepper, admin password, one
secret per plugin). An upgrade keeps every value; an uninstall deletes neither
the secret nor the volumes (`helm.sh/resource-policy: keep`). The admin
password is in `NOTES.txt` after the install.

## Under a path

If the tool shares a host with other applications
(`https://apps.example.org/mpa-corpus/`), a path applies in two places, and
both name the same one:

- the gateway image is built for it: `MPA_BASE_PATH=/mpa-corpus/` for
  `scripts/release-images.sh`, build argument `MPA_BASE_PATH` in
  `deploy/Dockerfile.gateway`, Vite's `base`. Every asset URL of the bundle
  and the import map carry it; the page puts every `/api/...` under it
  (`js/app/src/lib/apiBase.ts`).
- the release sets `basePath: /mpa-corpus`; the backend scopes the session
  cookie to this path, so that the browser does not send it to the
  neighbours.

The proxy in front strips the path before it goes to the gateway: nginx in the
gateway keeps answering at its root (`/`, `/assets/`, `/api/`). Empty in both
places is the root, as before.

## Sign-in via the directory (Active Directory)

Besides local accounts, people sign in with their directory account (Active
Directory or another LDAP server, `backend/services/directory.py`). Both can
be switched on and off individually: `backend.auth.local` and
`backend.auth.directory.enabled`. The tool binds to the directory as the
person themselves and needs no account of its own there; that is why it only
knows a person after their first sign-in. Then they and the directory groups
they are in appear in "Users and groups", and the admins of a group add the
person or one of their directory groups. Whoever is in no group sees a page
that says so.

To switch it on for a directory whose certificates are issued by an internal
CA:

1. the CA certificate (PEM) as a secret:
   `kubectl -n mpa-corpus create secret generic mpa-directory-ca --from-file=ca.crt=ca.pem`
2. write the block `backend.auth.directory` and an egress entry under
   `networkPolicy.backend.egress` (the domain controllers, port 636) into the
   cluster's values file and roll out.

Every setting — server, bind pattern, search base, filters, attribute names,
label on the sign-in card, session duration — is in `values.yaml` under
`backend.auth.directory`, with an explanation. The defaults of the filters and
attributes are those of Active Directory; `groupBaseDn` set to an OU keeps the
many technical groups of a domain out of the tool.

## The shielding

`networkPolicy.enabled` (default on) puts a deny-all rule over every pod of
the release; open is only what is explicitly listed after that:

| Pod | in | out |
|---|---|---|
| gateway | UI port from `networkPolicy.ingress.from` (empty = anyone), agent port from `syncAgents.from` (empty = nobody) | backend |
| backend | gateway, plugins | postgres, rustfs, plugins, LLM proxy (`networkPolicy.llmProxy`), `networkPolicy.backend.egress` |
| plugin | backend | backend, `plugins.<id>.egress` |
| postgres, rustfs | backend | nothing |
| all | — | DNS |

The backend therefore reaches exactly the LLM proxy and the list in
`networkPolicy.backend.egress` (default: empty). A plugin reaches only the
backend, the PDF plugin additionally the layout parser. Whoever wants to
connect something new — an external database, MLflow, a dictation service —
adds it there; the chart opens nothing by itself.

**Directory agents** (`rust/dir-agent`) call in, not the other way round: the
agent on the file server opens a WebSocket to `/api/connect/<id>`. For this
the gateway has a port of its own (`syncAgents.port`, service
`<release>-mpa-corpus-agents`) that serves nothing else, and the UI port
refuses `/api/connect/`. That way `syncAgents.from` lets in exactly the
agents' machines (or the proxy in front of them) without opening the UI to
them, and vice versa. The agent then has `host: ws://<address>:<port>`. With
`externalTrafficPolicy: Local` the rule sees the real sender address; with
`Cluster` it would see that of a node.

The rules are `networking.k8s.io/v1` and only take effect if the CNI enforces
them.

## Capacity

`plugins.<id>.replicas` (default 1, likewise `helpers.<name>.replicas`) runs
several pods behind a plugin's Service. A plugin keeps nothing between
requests, so replicas multiply its capacity; widen
`backend.config.MPA_SCHEDULER_CPU_SLOTS` (slices per plugin at a time) to
match, and `MPA_SCHEDULER_STEP_SLICES` above 1 so that one plugin step reaches
more than one pod (slices of one step at once, each on files of its own).
Every running slice holds a Postgres connection: `postgres.maxConnections`
(default 200). How much one PDF plugin pod does at once (its OCR seats) is set inside
the pod (`MPA_PDF_OCR_SEATS`). Nothing in the chart assumes one plugin pod: a
plugin has no volume but its `/tmp`, no PodDisruptionBudget and the default
rolling update.

Postgres gets a memory-backed `/dev/shm` of `postgres.shmSize` (default 1Gi):
a parallel query gives each worker a segment of up to 16 MB, and the runtime
default of 64 MB fails under load. It counts against `postgres.resources`'
memory limit.

## What the pods may not do otherwise

Own images do not run as root (backend and plugins 10001, gateway 101 on
`nginx-unprivileged`), with a read-only root file system (writable are `/tmp`
and, for the backend, `/app/data`), without capabilities, without privilege
escalation, with `RuntimeDefault` seccomp and without a service account token.
Postgres and rustfs also run without root and without capabilities, but with a
writable root (their entrypoints need it).

## Checking without a cluster

```bash
helm lint deploy/helm/mpa-corpus
helm template mpa deploy/helm/mpa-corpus | kubeconform -strict -summary
uv run pytest python/app/tests/test_the_release_is_shielded.py
```
