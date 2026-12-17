# syntax=docker/dockerfile:1.7.1@sha256:a57df69d0ea827fb7266491f2813635de6f17269be881f696fbfdf2d83dda33e
ARG SOURCE_DATE_EPOCH=0
FROM node:24-trixie-slim@sha256:dba4ec110a0d6a2f5c030319586a231e634325e344b80577e25f9cbf303aa6f7
# Coolify native HTTP health checks use curl/wget inside the image.
# Keep the health probe executable in the production runtime stage.
# Resolve Debian packages from a fixed snapshot so apt inputs cannot drift.
# The snapshot is immutable: it does not receive later Debian security updates,
# so refresh this date deliberately (together with the base image digest).
RUN rm -f /etc/apt/sources.list /etc/apt/sources.list.d/debian.sources
RUN printf 'deb http://snapshot.debian.org/archive/debian/20261201T000000Z trixie main\n' > /etc/apt/sources.list.d/snapshot.list \
 && printf 'Acquire::Check-Valid-Until "false";\n' > /etc/apt/apt.conf.d/99snapshot \
 && apt-get update -qq && apt-get install -y -qq --no-install-recommends curl \
 && rm -rf /var/lib/apt/lists/* /var/log/apt/* /var/log/dpkg.log \
 && rm -f /var/cache/ldconfig/aux-cache
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund && rm -rf /root/.npm /tmp/node-compile-cache
COPY bridge.mjs ./
ENV PORT=3100 \
    MCP_PATH=/mcp \
    IDLE_SECONDS=600 \
    EMAILENS_ENTRY=/app/node_modules/@emailens/mcp/dist/index.js
EXPOSE 3100
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD curl -fsS --max-time 3 http://127.0.0.1:3100/healthz >/dev/null || exit 1
CMD ["node", "/app/bridge.mjs"]
