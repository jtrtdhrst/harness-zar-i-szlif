# Self-hosted Supabase MCP — same image recipe as the running container
# `selfhosted-supabase-mcp:latest` (bun runtime, non-root user `mcp`,
# healthcheck on :3100).
FROM docker.io/oven/bun:1.2.23-alpine@sha256:0841c588f6304300baf1d395ae339ce09a6e18c4b6a7cdd4fddcbdb87a2f096a AS builder
WORKDIR /app
COPY package.json bun.lock ./
RUN bun install --frozen-lockfile
COPY src ./src
# The runtime smoke parses the shipped CMD from this Dockerfile, so the image
# default itself is what gets exercised during the build.
COPY Dockerfile ./Dockerfile
COPY tests ./tests
RUN bun run build
RUN bun tests/runtime-http-auth.mjs

FROM docker.io/oven/bun:1.2.23-alpine@sha256:0841c588f6304300baf1d395ae339ce09a6e18c4b6a7cdd4fddcbdb87a2f096a
RUN addgroup -S mcp && adduser -S -G mcp mcp
WORKDIR /app
COPY --from=builder /app/package.json ./
COPY --from=builder /app/node_modules ./node_modules
COPY --from=builder /app/dist ./dist
USER mcp
EXPOSE 3100
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD wget --no-verbose --tries=1 --spider http://127.0.0.1:3100/health || exit 1
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
# Default to authenticated HTTP on the shipped port so a Dockerfile-based
# deployment (Coolify Git candidate) serves /health and /mcp like production.
# An explicit `command` still replaces these args, and `--transport stdio`
# remains available for trusted local CLI clients.
CMD ["bun", "run", "dist/index.js", "--transport", "http", "--port", "3100", "--host", "0.0.0.0"]
