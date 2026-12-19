#!/usr/bin/env node
// Readiness probe for the ComfyUI MCP HTTP server.
//
// The upstream server exposes no HTTP health endpoint (GET / is 404 and
// GET /mcp without an MCP body is 400), so the only portable signal is that
// the MCP port accepts a TCP connection. The runtime image is a slim Node
// image without curl/wget, so the probe is plain Node and needs no package.
import net from "node:net";

const rawPort = process.env.COMFY_MCP_HEALTHCHECK_PORT ?? "9100";
const port = Number(rawPort);
if (!/^\d+$/.test(rawPort) || !Number.isInteger(port) || port < 1 || port > 65535) {
  console.error(`comfy-mcp healthcheck: invalid port ${JSON.stringify(rawPort)}`);
  process.exit(1);
}

const socket = net.connect({ host: "127.0.0.1", port });
socket.setTimeout(4000);
socket.on("connect", () => {
  console.log(`comfy-mcp healthcheck: tcp 127.0.0.1:${port} ready`);
  socket.end();
  process.exit(0);
});
socket.on("timeout", () => {
  console.error(`comfy-mcp healthcheck: tcp 127.0.0.1:${port} timed out`);
  socket.destroy();
  process.exit(1);
});
socket.on("error", (error) => {
  console.error(`comfy-mcp healthcheck: tcp 127.0.0.1:${port} failed: ${error.code || error.message}`);
  process.exit(1);
});
