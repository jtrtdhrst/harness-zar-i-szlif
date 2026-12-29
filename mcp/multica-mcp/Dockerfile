FROM ghcr.io/multica-ai/multica-backend:v0.19.0@sha256:dc815ed4b2ca3054bc47adc238c00fc03674e55781449db6a9aaff61ab6d3bca AS multica
FROM node:24.20.0-alpine@sha256:e67514e5d0f6c46656005e1b693b2ec9d52e80b641307de684d4a015ba7a4eaf

ENV NODE_ENV=production PORT=3000 MULTICA_CLI=/usr/local/bin/multica
WORKDIR /app
# Coolify's managed HTTP health probe shells out to `curl` inside the container
# (`/bin/sh: curl: not found` in deployment logs), while the Alpine base image
# ships only busybox `wget`. Install the distribution-provided curl package from
# the pinned Alpine release. `curl --version` is the last command in this RUN, so
# its real exit status fails the build if the binary is missing or not runnable
# (no pipeline that could mask it).
RUN apk add --no-cache curl && curl --version
COPY --chown=node:node package.json catalog.mjs server.mjs ./
COPY --chown=node:node docs/paperclip-tool-baseline.json ./docs/paperclip-tool-baseline.json
COPY --from=multica --chmod=0755 /app/multica /usr/local/bin/multica
RUN /usr/local/bin/multica --version 2>&1 | grep -E 'multica v?0\.19\.0 \(commit: f1decae6d0' >/dev/null
RUN mkdir -p /tmp/multica-mcp-home && chown node:node /tmp/multica-mcp-home
USER node
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD node -e "fetch('http://127.0.0.1:3000/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"
CMD ["node", "server.mjs", "http"]
