FROM mcr.microsoft.com/playwright:v1.57.0-noble

WORKDIR /app

ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 \
    NODE_ENV=production \
    IDLE_SECONDS=600 \
    LISTEN_PORTS=8932,8761 \
    HOME=/home/node

COPY package.json ./
RUN npm install --omit=dev --no-audit --no-fund \
    && npm cache clean --force \
    && ln -s /app/node_modules/@playwright/mcp/cli.js /app/cli.js

COPY idle-proxy.cjs ./

EXPOSE 8932 8761
ENTRYPOINT ["node", "/app/idle-proxy.cjs"]


# A missing/weak MCP_AUTH_TOKEN makes /healthz return 503 (fail closed).
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 CMD node -e "require('http').get('http://127.0.0.1:8932/healthz',r=>process.exit(r.statusCode===200?0:1)).on('error',()=>process.exit(1))"
