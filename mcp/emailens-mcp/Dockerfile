FROM node:24-trixie-slim
# Coolify native HTTP health checks use curl/wget inside the image.
# Keep the health probe executable in the production runtime stage.
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends curl \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY package.json ./
RUN npm install --omit=dev --no-audit --no-fund && npm cache clean --force
COPY bridge.mjs ./
ENV PORT=3100 \
    MCP_PATH=/mcp \
    IDLE_SECONDS=600 \
    EMAILENS_ENTRY=/app/node_modules/@emailens/mcp/dist/index.js
EXPOSE 3100
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD curl -fsS --max-time 3 http://127.0.0.1:3100/healthz >/dev/null || exit 1
CMD ["node", "/app/bridge.mjs"]
