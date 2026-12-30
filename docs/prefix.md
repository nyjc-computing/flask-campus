# Gateway namespaces & mounting

The campus gateway (nginx) serves every first-party consumer app under
a namespace — `/timetable/`, `/classroom/`, `/apps/`, `/admin/`,
`/profile/` — on one origin. Apps are **root-first**: routes are
defined as if mounted at the host root, and the namespace is supplied
per request by the gateway's `X-Forwarded-Prefix` header. Since 0.2.8,
`OAuthLoginManager.init_app` installs **PrefixFix**, a WSGI middleware
that moves that header into `SCRIPT_NAME`, so every `url_for` — static
assets, links, the auth blueprint — emits namespace-aware URLs with
zero per-app configuration.

This page explains the mechanism, its trust model, and how first-party
apps consume it. Normative spec of record:
[docs/url-namespacing.md](https://github.com/nyjc-computing/campus/blob/weekly/docs/url-namespacing.md)
(campus repo). Login-flow specifics: [Login & sessions](login.md).

## The mount problem

WSGI expresses a subpath mount with `SCRIPT_NAME`: the app matches
routes against the namespace-stripped path and prefixes the namespace
onto every URL it emits. But HTTP has no wire field that carries it:

- CGI (RFC 3875) carried `SCRIPT_NAME` on the wire; WSGI inherited the
  name, but plain HTTP never got an equivalent header.
- RFC 7239 `Forwarded` standardised `by=`, `for=`, `host=`, `proto=` —
  no path parameter.
- The de-facto convention is `X-Forwarded-Prefix` (popularised by the
  OpenShift router), the same family of unstandardised-but-ubiquitous
  headers as `X-Forwarded-Proto` and `X-Forwarded-Host`.

Without the translation, a root-first app behind a path-dispatching
gateway emits unroutable URLs: `url_for('static')` produces
`/static/style.css`, which the gateway cannot map to the app mounted
under `/timetable/`. The observable failure is a fully unstyled page
behind the gateway (the app stylesheet 404s; CDN-hosted assets mask
it). It breaks links and the login flow the same way.

## PrefixFix semantics

`init_app` wraps the WSGI app once (`app.wsgi_app =
PrefixFix(app.wsgi_app)` — Flask apps only; a Blueprint has no
`wsgi_app`), so the fix runs before routing on every request:

- **Translate once.** With `X-Forwarded-Prefix: /classroom`, the
  middleware sets `SCRIPT_NAME = /classroom` and strips the prefix
  from `PATH_INFO` (`/classroom/connect` → `/connect`). werkzeug
  matches routes against the stripped path; `url_for` reattaches the
  namespace to everything it emits.
- **Consume the header.** It is popped after applying, so nested
  forwarding middleware (the suite's `ProxyFix`, a second gateway hop)
  cannot double-strip.
- **Reject malformed values.** A prefix must be a leading-slash path
  with no trailing slash; empty, `//`, `..` are rejected outright — no
  sanitisation heuristics. The no-op path (header absent) leaves
  standalone and origin-domain deployments byte-identical.

One request through both faces:

| | behind the gateway | origin domain |
|---|---|---|
| request URL | `campus.nyjc.app/classroom/connect` | `classroom.<origin>/connect` |
| `X-Forwarded-Prefix` | `/classroom` | *(absent)* |
| `SCRIPT_NAME` / `PATH_INFO` | `/classroom` / `/connect` | `""` / `/connect` |
| route matched | `/connect` | `/connect` |
| `url_for('connect')` | `/classroom/connect` | `/connect` |

The gateway forwards request paths **unchanged** — all translation
happens in the app, which is why the same deployment serves both faces
correctly.

## What root-first apps must do

1. **Define routes at the root** — no namespace strings
   (`/timetable/`, ...) in routes, templates, or tests. The namespace
   belongs to the gateway, never to app code.
2. **Emit every URL with `url_for`** — static assets included. For
   absolute URLs (OAuth callbacks, share links, emails) use
   `campus.common.utils.url.full_url_for`, which is
   `canonical_origin()` (`PUBLIC_URL`) + `flask.url_for` and inherits
   `SCRIPT_NAME` the same way.
3. **Build `next=` targets namespace-aware**: `request.script_root +
   request.path`. Behind the gateway `request.path` is the stripped
   path; redirecting to it raw lands one namespace short (fc#57). The
   login manager's own decorators do this since 0.2.11 — app-side
   redirects must follow suit.
4. **Never set `login_prefix` behind the gateway** (fc#50,
   do-not-combine; warned since 0.2.9). Combining doubles the
   namespace: PrefixFix strips one `/ns`, so the statically mounted
   `/ns/login` never matches while `url_for` emits `SCRIPT_NAME` +
   mount. `login_prefix` stays valid for header-less deployments only.
5. **No `static_url_path` edits** — superseded for gateway
   deployments; static URLs follow the namespace automatically.

## Trust model

- The header is honored from the **immediately preceding hop** (the
  gateway) — the same exposure class as `X-Forwarded-Proto` /
  `X-Forwarded-Host`.
- A client reaching the app directly on the origin domain can spoof
  it, and only breaks the generated URLs of its **own** requests —
  there is no cross-request or cross-user effect.
- OAuth callback URLs stay registry-validated by campus.auth
  (campus#1291); a spoofed prefix cannot redirect the flow to a
  foreign host.

## Lineage

| release | change | issue |
|---|---|---|
| 0.2.7 | `login_prefix` static mount for the auth blueprint (header-less deployments) | fc#47 |
| 0.2.8 | **PrefixFix** — `X-Forwarded-Prefix` → `SCRIPT_NAME`; supersedes `login_prefix` / `static_url_path` edits for gateway deployments | fc#50 |
| 0.2.9 | do-not-combine warning when `login_prefix` meets a header deployment | fc#53 |
| 0.2.11 | login `next=` is namespace-aware (`script_root`-prefixed) | fc#57 |

## First-party apps (2026-12-30)

| namespace | app | mounting | status |
|---|---|---|---|
| `/timetable/` | nyxchange-timetable-v2 | root-first | reference implementation |
| `/classroom/` | campus-classroom | root-first | model citizen (classroom#204/#205 namespace the server-built URLs) |
| `/apps/` | campus-apphost (campus-classroom repo, `EMBED_MODE=1`) | literal `/apps/*` + rescue hook | migrating to root-first |
| `/admin/` | campus-admin | literal `/admin/*` pages + root auth blueprint | migrating (campus-admin#117: post-login `next=` loses the namespace) |
| `/profile/` | campus-profile | literal `/profile/*` + `login_prefix` (fc 0.2.7) | migrating (campus-profile#87: static 404 behind the gateway) |
| `/auth`, `/api`, `/audit`, `/integrations` | core services | path-first | N/A — the gateway never sets the header on these locations |

The literal-namespace shapes are the campus spec's sanctioned
exception ("app-section under the app's own namespace root") pending
migration; **root-first is the contract** for new and migrated apps.

## Deployer's view: campus-gateway pairing

- The gateway config (`campus/deploy/gateway/` in the campus repo)
  forwards paths unchanged and declares `X-Forwarded-Prefix: /<ns>` on
  the **consumer** locations only.
- **Never set the header on the core trio** (`/auth`, `/api`,
  `/audit`, `/integrations`): they are path-first — PrefixFix would
  strip a path the service actually routes on, 404ing every request.
- Per-environment wiring is the `<NS>_HOST` / `<NS>_PORT` variables on
  the `campus-gateway` service; adding a namespaced app is gateway
  config only, no app change.
