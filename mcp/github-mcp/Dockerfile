# Pin upstream GitHub MCP to an immutable OCI index; do not float a tag.
FROM ghcr.io/github/github-mcp-server@sha256:ee8e77d5aef64020a222d95900fc91064259dfd683b71db315c79a618d8eec97 AS github-native

# Build gate: run unit tests and launch the exact upstream child without a token.
FROM node:24-alpine AS verify
RUN apk add --no-cache git
COPY --from=github-native /server/github-mcp-server /usr/local/bin/github-mcp-server
WORKDIR /app
COPY server.mjs ./server.mjs
COPY extended-tools.mjs ./extended-tools.mjs
COPY native-mcp-client.mjs ./native-mcp-client.mjs
COPY tests ./tests
RUN node --check server.mjs \
 && node --check extended-tools.mjs \
 && node --check native-mcp-client.mjs \
 && node --test tests/*.test.mjs \
 && node tests/native-catalog-smoke.mjs

# Runtime image contains only the tested server and pinned native read-only child.
FROM node:24-alpine
ENV NODE_ENV=production PORT=3000
RUN apk add --no-cache git \
 && addgroup -g 10001 -S github-ops \
 && adduser -u 10001 -S -G github-ops -H -s /sbin/nologin github-ops
COPY --from=github-native /server/github-mcp-server /usr/local/bin/github-mcp-server
WORKDIR /app
COPY --from=verify /app/server.mjs ./server.mjs
COPY --from=verify /app/extended-tools.mjs ./extended-tools.mjs
COPY --from=verify /app/native-mcp-client.mjs ./native-mcp-client.mjs
USER 10001:10001
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=4s --start-period=10s CMD node -e "fetch('http://127.0.0.1:3000/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"
CMD ["node", "server.mjs"]
