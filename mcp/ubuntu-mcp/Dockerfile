# syntax=docker/dockerfile:1.7.1@sha256:a57df69d0ea827fb7266491f2813635de6f17269be881f696fbfdf2d83dda33e
ARG SOURCE_DATE_EPOCH=0
FROM node:24.20.0-trixie-slim@sha256:50c3b2f6988dfc307b86e5301d69611af31f4789bdf232863b07d3b02fe55ae0
# mcp-ssh-manager ssh_key_manage shells out to ssh-keyscan; without it the
# tool throws ENOENT and kills the stdio child. openssh-client provides it.
# curl is required by Coolify's native HTTP health check even though the
# image also declares a Node-based Docker HEALTHCHECK.
# Fixed Debian snapshot: reproducible apt inputs, but no later Debian security
# updates. Refresh the snapshot date deliberately with the base image digest.
RUN rm -f /etc/apt/sources.list /etc/apt/sources.list.d/debian.sources
RUN printf 'deb http://snapshot.debian.org/archive/debian/20261201T000000Z trixie main\n' > /etc/apt/sources.list.d/snapshot.list \
 && printf 'Acquire::Check-Valid-Until "false";\n' > /etc/apt/apt.conf.d/99snapshot \
 && apt-get update -qq && apt-get install -y -qq --no-install-recommends openssh-client curl \
 && rm -rf /var/lib/apt/lists/* /var/log/apt/* /var/log/dpkg.log \
 && rm -f /var/cache/ldconfig/aux-cache
COPY package.json package-lock.json /opt/
RUN npm ci --omit=dev --no-audit --no-fund --prefix /opt \
 && node -e "const v=require('/opt/node_modules/mcp-ssh-manager/package.json').version; if(v!=='3.8.6'){console.error('version mismatch '+v);process.exit(1)}; console.log('mcp-ssh-manager '+v)" \
 && rm -rf /root/.npm /tmp/node-compile-cache
COPY server.mjs /bridge/server.mjs
ENV BRIDGE_PORT=8765 \
    BRIDGE_TOKEN_FILE=/bridge-config/bridge-bearer-token \
    BRIDGE_CHILD_ARGS="/opt/node_modules/mcp-ssh-manager/src/index.js" \
    BRIDGE_AUDIT_FILE=/audit/ubuntu-mcp-audit.jsonl \
    SSH_MANAGER_KNOWN_HOSTS=/bridge-config/known_hosts
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
  CMD node -e "fetch('http://127.0.0.1:8765/healthz').then(r=>{if(!r.ok)process.exit(1)}).catch(()=>process.exit(1))"
CMD ["node", "/bridge/server.mjs"]
