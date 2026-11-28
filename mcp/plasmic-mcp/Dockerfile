FROM node:24-alpine
WORKDIR /app
COPY package.json package-lock.json* ./
COPY libs/contracts/package.json ./libs/contracts/
COPY libs/od-client/package.json ./libs/od-client/
COPY libs/plasmic-client/package.json ./libs/plasmic-client/
COPY libs/mcp-server/package.json ./libs/mcp-server/
COPY services/plasmic-mcp/package.json ./services/plasmic-mcp/
COPY services/opendesign-bridge-mcp/package.json ./services/opendesign-bridge-mcp/
COPY design-sync/package.json ./design-sync/
COPY workflows/package.json ./workflows/
# Reproducible release: never silently fall back to unpinned npm install.
RUN npm ci --omit=dev --ignore-scripts
COPY libs ./libs
COPY services ./services
COPY design-sync ./design-sync
COPY workflows ./workflows
# non-root (Etap 16/23: dedykowany user, read-only fs w compose)
# /state jest punktem montowania nazwanego wolumenu: musi istnieć w obrazie i
# należeć do uid runtime, inaczej Docker tworzy wolumen root:root i pierwszy
# zapis stanu (znacznik "seen", audit, lock projektu) kończy się EACCES.
RUN adduser -D -u 10001 mcp && mkdir -p /state && chown -R mcp:mcp /app /state
USER mcp
EXPOSE 8091 8092

# Git-backed Coolify applications run this image without the Compose command override.
# Missing MCP_AUTH_TOKEN fails closed: /mcp responds 401 until scoped auth is configured.
ENV MCP_HTTP_PORT=8091
CMD ["node", "services/plasmic-mcp/server.ts"]
