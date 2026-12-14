# plasmic-production

Self-hosted Plasmic (Studio + WAB + codegen) deployed from this repository.
The complete build source is materialized from the pinned
[`plasmicapp/plasmic`](https://github.com/plasmicapp/plasmic) submodule by
`bash apps/plasmic/bootstrap-source.sh`. The current source pin is recorded in
`apps/plasmic/bootstrap-source.sh`; the GitHub App's public client ID and name
are applied as a narrow patch after copying upstream source.

## What runs

| Service | Image | Port | Purpose |
|---|---|---|---|
| `plasmic-db` | `postgres:15` | 5432 | WAB database |
| `plasmic-wab` | built from `platform/wab/Dockerfile` | 3004 | API + auth + publish |
| `plasmic-codegen` | same image, `codegen-backend.ts` | 3005 | `/api/v1/code/*`, `/api/v1/loader/*` |
| `plasmic-studio` | `studio.Dockerfile` (nginx) | 8080 | Studio UI + reverse proxy |

The only local WAB source override is `githubClientId` / `githubAppName` in
`platform/wab/src/wab/shared/devflags.ts` (our GitHub App). The GitHub App private
key is **not** in the image: `plasmic-wab` writes it from
`PLASMIC_GITHUB_SECRETS_B64` at container start.

The pinned upstream includes `platform/shared/`; the build uses its upstream WAB
Dockerfile so new workspace inputs are not silently omitted by a stale local copy.

## Local run

```bash
bash apps/plasmic/bootstrap-source.sh
cp .build/plasmic/.env.example .build/plasmic/.env   # fill in every value
docker compose -f .build/plasmic/docker-compose.yml up -d --build
curl -s http://127.0.0.1:8080/api/v1/app-config
```

First build takes ~30–60 minutes (pnpm install + `make` + rsbuild Studio bundle).

## Coolify

- Resource type: Application, Git repository `miloszspyrka-code/plasmic-production`.
- Build pack: Docker Compose, base directory `/`, compose `docker-compose.yml`.
- Domain: `plasmic-studio` service on port 8080.
- Environment: every key from `.env.example`.
- Persistent volume: `plasmic_pgdata` (database).
- Resource sizing: first build needs ~4 GB RAM and ~8 GB free disk for build cache.

## Data migration from the old instance

```bash
# old host, user docker
docker exec plasmic-plasmic-db-1 pg_dump -U wab -d wab --no-owner --no-privileges > wab.sql
# new instance (container name from `docker ps`)
docker exec -i <new-db-container> psql -U wab -d wab < wab.sql
```

## License

`platform/` is AGPL-3.0 (`LICENSE.platform.md`); everything outside `platform/`
is MIT (`LICENSE.md`). Running this as a public network service means offering
the corresponding source (including local modifications) to its users.

## Upgrade and rollback

The November 2026 `e2e0b744` upgrade runbook is historical and documents the
canary and rollback procedure used for that release. It does not describe or
authorize the current `ce8093f8` candidate; revalidate every command and image
reference before any later release.

## Canvas Host: separate origin (production)

The vendored WAB build checks window.origin to distinguish the Studio top frame
from the Canvas host frame. A host URL under the Studio origin causes the nested
frame to be misclassified, never sending PLASMIC_HOST_REGISTER (blank editor).

- Studio: https://plasmic.kompaszbiorek.pl
- Canvas host: https://plasmic-host.51.89.174.58.sslip.io/static/host.html
- Caddy configuration source: apps/plasmic/host-origin.caddyfile
- Active mounted config: /data/caddy/Caddyfile (automatic Let's Encrypt TLS).
- Only /static/* is exposed on the separate Canvas host vhost.
- Set project.hostUrl to the Canvas host URL and add the host origin to the
  editor user's trusted_host entries. Studio authentication/API stay unchanged.
- Keep compiled Studio and WAB defaultHostUrl aligned; the project override
  is deliberate and independent of that default.

Regression: run apps/plasmic/tests/canvas-host.e2e.cjs in a Playwright environment
and require PLASMIC_HOST_REGISTER. HTTP 200 alone is not sufficient.
The script is read-only and does not assert logged-in artboard rendering.
