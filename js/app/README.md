# @mpa/app — MPA-Corpus frontend

Vue 3 + Vite + TypeScript single-page app for MPA-Corpus, the research assistant.
The developer documentation is [`docs/develop/frontend.md`](../../docs/develop/frontend.md).

## Stack

Vue 3, Vite, TypeScript, Tailwind CSS v4, shadcn-vue (on reka-ui), Pinia,
vue-i18n (de default + en-US), vueuse, `@lucide/vue`, remark/rehype.

## Develop

The dev server is started **in local VSCode** (so VSCode handles port
forwarding) — not on the cluster pod.

```bash
npm install
npm run dev        # Vite dev server; proxies /api to the backend
```

- **API proxy target** is configurable via `MPA_API_TARGET` (see
  [`.env.example`](.env.example)); it defaults to the local backend at
  `http://127.0.0.1:8040`. Copy `.env.example` to `.env` to override.
- `npm run build` type-checks (`vue-tsc`) and produces static output in `dist/`.
- `npm run preview` serves the built `dist/` locally.

## Container (production)

Multi-stage [`../deploy/Dockerfile.gateway`](../deploy/Dockerfile.gateway):
builds the Vite app, then serves the static output with nginx, which also
reverse-proxies `/api` to the backend. Build context is this `js/app/` directory.

```bash
docker build -t mpa-gateway -f ../deploy/Dockerfile.gateway .
docker run -p 8080:8080 -e MPA_API_UPSTREAM=http://<backend>:8040 mpa-gateway
```

- **Backend origin** for the nginx `proxy_pass` is `MPA_API_UPSTREAM`
  (default `http://127.0.0.1:8040`, no trailing slash). nginx renders
  [`deploy/nginx.conf.template`](deploy/nginx.conf.template) at start.
- nginx serves on port `8080` with SPA history fallback and SSE-friendly
  proxy settings for `/api/agent` streaming.

## Layout

```
js/app/
  src/
    components/ui/     shadcn-vue components (generated via the CLI)
    i18n/              vue-i18n instance + de / en-US catalogues
    lib/               utils (cn), markdown render helper
    stores/            Pinia settings store (language, theme, default LLM)
    App.vue
  deploy/nginx.conf.template     (copied into the gateway image)
  steps/               implementation steps (docs)
  context/             mdeo-cloud reference checkout (gitignored)
```
The container image is built from [`../deploy/Dockerfile.gateway`](../deploy/Dockerfile.gateway).

## Conventions

- Add shadcn-vue components with the CLI: `npx shadcn-vue@latest add <name>`.
  Avoid editing generated `components/ui/*` files; build custom only where it
  pays off.
- All user-facing text goes through vue-i18n — no hard-coded strings. German
  strings use real umlauts (ä/ö/ü/ß); no emojis in user-facing strings.
- No app-shell scrolling; scroll inside shadcn `ScrollArea` containers.
