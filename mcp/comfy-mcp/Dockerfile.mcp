# ComfyUI MCP only. Build context: mcp/comfy-mcp/ (not the entire repo).
# Pinned upstream + retained validation/image-management fixes from patches/.
FROM node:22-bookworm-slim
# Pin the upstream package, keep it immutable at runtime, and leave no npm
# cache in this layer: comfyui-mcp self-updates on load unless opted out.
RUN npm i -g --no-audit --no-fund comfyui-mcp@0.52.206 \
 && COMFYUI_MCP_AUTOUPDATE=0 comfyui-mcp --version \
 && npm cache clean --force \
 && rm -rf /root/.npm
COPY patches/patch-v1.mjs patches/patch-validator-v2.mjs patches/patch-validator-v2b.mjs patches/patch-validator-v3.mjs patches/patch-validator-v4.mjs patches/patch-validator-v5.mjs patches/patch-validator-v6.mjs patches/patch-validator-v6b.mjs patches/patch-color.mjs /tmp/
RUN set -eux; \
    for patch in patch-v1 patch-validator-v2 patch-validator-v2b patch-validator-v3 patch-validator-v4 patch-validator-v5 patch-validator-v6 patch-validator-v6b patch-color; do \
      node "/tmp/${patch}.mjs"; \
    done; \
    rm -f /tmp/patch-*.mjs
# The attachment source and registration live in this SAME canonical MCP folder.
COPY chatgpt-file-tool.js /usr/local/lib/node_modules/comfyui-mcp/dist/tools/chatgpt-file-tool.js
COPY output-image-refs.js /usr/local/lib/node_modules/comfyui-mcp/dist/tools/output-image-refs.js
COPY patches/patch-chatgpt-upload.mjs /tmp/patch-chatgpt-upload.mjs
RUN node /tmp/patch-chatgpt-upload.mjs && node --check /usr/local/lib/node_modules/comfyui-mcp/dist/tools/chatgpt-file-tool.js && node --check /usr/local/lib/node_modules/comfyui-mcp/dist/tools/output-image-refs.js && rm /tmp/patch-chatgpt-upload.mjs
# TCP readiness probe: no HTTP health endpoint exists upstream and the slim
# image has no curl/wget, so the healthcheck is plain Node.
COPY healthcheck.mjs /usr/local/bin/comfy-mcp-healthcheck.mjs
ENV LOG_LEVEL=info COMFYUI_URL=http://comfyui:8188 COMFYUI_PUBLIC_URL=https://comfy.kompaszbiorek.pl \
    COMFYUI_MCP_AUTOUPDATE=0
EXPOSE 9100
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD ["node", "/usr/local/bin/comfy-mcp-healthcheck.mjs"]
CMD ["comfyui-mcp", "--http", "--host", "0.0.0.0", "--port", "9100", "--allow-unauthenticated-non-loopback"]
