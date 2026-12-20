FROM node:24-bookworm-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202

WORKDIR /app

ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 \
    NODE_ENV=production \
    IDLE_SECONDS=600 \
    LISTEN_PORTS=8932,8761 \
    HOME=/home/node

# Lock the transitive Playwright browser revision used by @playwright/mcp.
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund \
    && npm cache clean --force \
    && ln -s /app/node_modules/@playwright/mcp/cli.js /app/cli.js

# Install the exact Chromium revision resolved by the pinned Playwright package,
# with its system dependencies. Do not start from the Playwright base image: it
# bakes another Playwright's browsers, so this revision was downloaded twice.
# Fail the build, not a production MCP session, when Chromium is missing.
RUN node -e "if (Number(process.versions.node.split('.')[0]) < 22) process.exit(1)" \
    && PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=0 npx playwright install --with-deps chromium \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/* \
    && timeout 90s node -e 'const {chromium}=require("playwright"); (async()=>{const browser=await chromium.launch({headless:true,args:["--no-sandbox"]}); try {const page=await browser.newPage(); await page.goto("data:text/html,<h1>READY</h1>"); if((await page.locator("h1").textContent())!=="READY")throw Error("browser smoke mismatch");} finally {await browser.close();}})().catch(e=>{console.error(e.message);process.exit(1)})'

COPY idle-proxy.cjs ./
COPY tests/image-smoke.mjs ./tests/
RUN HOME=/tmp/smoke timeout 90s node tests/image-smoke.mjs && rm -rf /tmp/smoke /app/.playwright-mcp

EXPOSE 8932 8761
ENTRYPOINT ["node", "/app/idle-proxy.cjs"]


# A missing/weak MCP_AUTH_TOKEN makes /healthz return 503 (fail closed).
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 CMD node -e "require('http').get('http://127.0.0.1:8932/healthz',r=>process.exit(r.statusCode===200?0:1)).on('error',()=>process.exit(1))"
